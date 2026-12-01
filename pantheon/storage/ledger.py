import json

from ..common import canonical, now
from ..masters import DEFAULT_MASTER


def attempts_at(connection, *, limit=30):
    return [dict(row) for row in connection.execute(
        """SELECT id, cik, master, mode, backend, as_of, started_at, finished_at, status, error
           FROM research_attempt ORDER BY id DESC LIMIT ?""", (limit,),
    )]


def latest_memo(connection, scope, cutoff, *, master=DEFAULT_MASTER):
    """The latest memo of one master's research chain for a company, mode and backend."""
    cik, mode, backend = scope
    return connection.execute(
        """SELECT * FROM memo WHERE cik = ? AND master = ? AND mode = ? AND backend = ? AND as_of <= ?
           ORDER BY as_of DESC, id DESC LIMIT 1""", (cik, master, mode, backend, cutoff),
    ).fetchone()


def latest_monitor_memo(connection, cik, cutoff, *, master=DEFAULT_MASTER):
    """A completed Codex job advances the master's monitoring baseline in any research mode."""
    return connection.execute(
        """SELECT m.* FROM memo m
           WHERE m.cik=? AND m.master=? AND m.backend='codex' AND m.as_of<=?
             AND (m.mode='full' OR EXISTS (
                  SELECT 1 FROM research_job j
                  WHERE j.memo_id=m.id AND j.backend='codex' AND j.status='succeeded'))
           ORDER BY m.as_of DESC, m.id DESC LIMIT 1""", (cik, master, cutoff),
    ).fetchone()


def codex_job(connection, job_id):
    row = connection.execute("SELECT * FROM research_job WHERE id=? AND backend='codex'", (job_id,)).fetchone()
    if row is None or row["status"] not in {"pending", "failed", "succeeded"}:
        raise ValueError("找不到可由 Codex 会话处理的监测任务")
    return {**dict(row), "events": json.loads(row["reason"])}


def codex_job_scope(job):
    return {"cik": job["cik"], "as_of": job["as_of"], "mode": job["analysis_mode"], "master": job["master"],
            "job_id": job["id"],
            "accessions": tuple(dict.fromkeys(event["accession"] for event in job["events"]
                                              if event.get("mode") and "accession" in event))}


def complete_codex_job(connection, job_id, memo_id, *, reused=False):
    updated = connection.execute(
        """UPDATE research_job SET status='succeeded', memo_id=?, attempts=attempts+1, error=NULL
           WHERE id=? AND backend='codex' AND status IN ('pending', 'failed')
             AND EXISTS (SELECT 1 FROM memo m WHERE m.id=? AND m.cik=research_job.cik AND m.backend='codex'
                         AND m.master=research_job.master AND m.mode=research_job.analysis_mode
                         AND m.as_of<=research_job.as_of)""",
        (memo_id, job_id, memo_id),
    )
    if updated.rowcount != 1:
        raise ValueError("监测任务或对应底稿的范围已变化，请重新准备")
    connection.execute(
        """INSERT INTO monitor_trace (run_id, job_id, recorded_at, stage, detail)
           SELECT detected_run_id, id, ?, 'codex_completed', ? FROM research_job WHERE id=?""",
        (now(), canonical({"memo_id": memo_id, "reused": reused}), job_id),
    )


def memo_index(connection, *, cik=None, backend=None, master=None, limit=20):
    rows = connection.execute(
        """SELECT m.id, m.cik, c.name, c.tickers, m.master, m.mode, m.backend, m.as_of, m.baseline_id
           FROM memo AS m JOIN company AS c ON c.cik = m.cik
           WHERE (? IS NULL OR m.cik = ?) AND (? IS NULL OR m.backend = ?) AND (? IS NULL OR m.master = ?)
           ORDER BY m.created_at DESC, m.id DESC LIMIT ?""",
        (cik, cik, backend, backend, master, master, limit),
    )
    return [{**dict(row), "tickers": json.loads(row["tickers"])} for row in rows]


def _insert_memo(connection, attempt, document, created_at):
    connection.execute(
        """INSERT INTO memo (id, cik, master, mode, backend, as_of, fingerprint, created_at, baseline_id, document)
           SELECT id, cik, master, mode, backend, as_of, fingerprint, ?, ?, ?
           FROM research_attempt WHERE id=?""",
        (created_at, document["baseline_id"], canonical(document), attempt),
    )


COMMITTEE_BACKEND = "committee"


def latest_committee(connection, cik, mode, cutoff, *, members=None):
    """The latest committee for a company and mode, optionally with exactly these members in registry order."""
    panel = canonical(list(members)) if members is not None else None
    return connection.execute(
        """SELECT * FROM committee WHERE cik = ? AND mode = ? AND (? IS NULL OR members = ?) AND as_of <= ?
           ORDER BY as_of DESC, id DESC LIMIT 1""",
        (cik, mode, panel, panel, cutoff),
    ).fetchone()


def committee_memos(connection, committee_id):
    """Member memo rows of a committee, keyed by master."""
    rows = connection.execute(
        """SELECT c.master AS member, m.* FROM committee_member AS c JOIN memo AS m ON m.id = c.memo_id
           WHERE c.committee_id = ? ORDER BY c.rowid""", (committee_id,),
    )
    return {row["member"]: row for row in rows}


def save_committee(connection, scope, documents, committee_document):
    """Save every member memo and the committee in the caller's transaction; return (committee ID, memo IDs)."""
    cik, mode = scope
    memo_ids = {master: save_codex_memo(connection, (cik, mode, COMMITTEE_BACKEND), document, master=master)
                for master, document in documents.items()}
    document = {**committee_document, "member_memos": memo_ids}
    committee_id = connection.execute(
        """INSERT INTO committee (cik, mode, members, as_of, fingerprint, created_at, baseline_id, document)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (cik, mode, canonical(document["members"]), document["as_of"], document["fingerprint"], now(),
         document["baseline_id"], canonical(document)),
    ).lastrowid
    connection.executemany("INSERT INTO committee_member (committee_id, master, memo_id) VALUES (?, ?, ?)",
                           [(committee_id, master, memo_id) for master, memo_id in memo_ids.items()])
    return committee_id, memo_ids


def save_codex_memo(connection, scope, document, *, job_id=None, master=DEFAULT_MASTER):
    timestamp = now()
    attempt = connection.execute(
        """INSERT INTO research_attempt (cik, mode, backend, master, as_of, fingerprint, model, started_at,
                                         finished_at, status, job_id)
           VALUES (?, ?, ?, ?, ?, ?, 'Codex', ?, ?, 'succeeded', ?)""",
        (*scope, master, document["as_of"], document["fingerprint"], timestamp, timestamp, job_id),
    ).lastrowid
    _insert_memo(connection, attempt, document, timestamp)
    return attempt
