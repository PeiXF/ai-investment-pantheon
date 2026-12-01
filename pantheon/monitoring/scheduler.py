"""Scheduled SEC checks and durable evidence-change notices for Codex."""

import csv
import json
import re
import sched
import sqlite3
from datetime import datetime, timedelta
from decimal import Decimal

from .. import masters
from ..common import canonical, digest, now
from ..masters import DEFAULT_MASTER
from ..edgar.facts import CAPEX_FORMULAS, CFO
from ..edgar.filing_text import MAX_EXPLICIT_FILINGS, fetch_filing_text
from ..storage import ledger
from ..research.workflow import issuer_scope, snapshot_at
from ..edgar.sec import EVENT_ITEMS, PERIODIC_FORMS, cik_number, cutoff_time, sync

LEASE = timedelta(minutes=15)
BACKEND = "codex"
MATERIAL_TAGS = {
    CFO, *CAPEX_FORMULAS, "Assets", "OperatingIncomeLoss", "NetIncomeLoss",
    "LongTermDebtCurrent", "LongTermDebtNoncurrent", "CashAndCashEquivalentsAtCarryingValue",
    "RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
}
REVENUE_TAGS = {"RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet"}
PERFORMANCE_TAGS = {CFO, "OperatingIncomeLoss", "NetIncomeLoss"}


def watchlist(path):
    entries, ignored, conflicts = {}, [], set()
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if not reader.fieldnames or not {"ticker", "cik"}.issubset(reader.fieldnames):
            raise ValueError("观察名单 CSV 需要 ticker、cik 两列")
        for row in reader:
            ticker = (row.get("ticker") or "").strip().upper()
            try:
                if not re.fullmatch(r"[A-Z0-9.-]{1,16}", ticker):
                    raise ValueError("ticker 无效")
                cik = cik_number((row.get("cik") or "").strip())
                state = (row.get("status") or "active").strip().lower()
                if state not in {"active", "paused"}:
                    raise ValueError("status 需要为 active 或 paused")
            except ValueError as error:
                ignored.append({"line": reader.line_num, "status": "invalid", "reason": str(error)})
                continue
            if ticker in entries and entries[ticker][0] != cik:
                conflicts.add(ticker)
            if ticker in entries and entries[ticker][1] == "paused":
                state = "paused"
            entries[ticker] = (cik, state)
    companies = {}
    for ticker, (cik, state) in entries.items():
        if ticker in conflicts or state == "paused":
            ignored.append({"ticker": ticker, "status": "conflict" if ticker in conflicts else "paused"})
            continue
        companies.setdefault(cik, []).append(ticker)
    return companies, ignored


def quarterly_change_kind(periodic, facts):
    current = [row for row in facts if row["accession"] == periodic["accession"]
               and row["tag"] in MATERIAL_TAGS and row["unit"] == "USD"
               and row["end"] == periodic["period_end"] and row["kind"] in {"instant", "quarter"}
               and not row["ambiguous"]]
    comparisons = set()
    for row in current:
        date = datetime.fromisoformat(row["end"])
        peers = [peer for peer in facts if peer["tag"] == row["tag"]
                 and peer["unit"] == row["unit"] and peer["kind"] == row["kind"]
                 and peer["taxonomy"] == row["taxonomy"] and not peer["ambiguous"]
                 and abs((date - datetime.fromisoformat(peer["end"])).days - 365) <= 14]
        if not peers:
            continue
        previous = max(peers, key=lambda peer: peer["end"])
        before, after = Decimal(previous["value"]), Decimal(row["value"])
        moved = abs(after - before) >= abs(before) * Decimal("0.1") if before else after != 0
        if moved:
            return "quarterly_metric_moved_10_percent"
        comparisons.add(row["tag"])
    return None if comparisons & REVENUE_TAGS and comparisons & PERFORMANCE_TAGS else "quarterly_comparison_incomplete"


def classify(evidence, prior, facts=None):
    """Classify candidates from filing metadata and comparable statement values."""
    if prior is None:
        return ([{"type": "first_research", "mode": "full"}]
                if any(row["form"] in PERIODIC_FORMS for row in evidence["filings"]) else [])
    old = prior["evidence"]
    if digest(evidence) == prior["snapshot_hash"]:
        return []
    original = {row["accession"]: row for row in old["filings"]}
    newest_prior = max((row["available_at"] for row in old["filings"]), default=prior["as_of"])
    candidates = []
    for filing in evidence["filings"]:
        accession, form = filing["accession"], filing["form"]
        previous = original.get(accession)
        if previous == filing or (previous is None and filing["available_at"] < newest_prior):
            continue
        origin = {key: filing[key] for key in ("accession", "form", "available_at", "source")}
        if form in {"10-K", "10-K/A", "10-Q/A"}:
            candidates.append({"type": "periodic_amendment" if form.endswith("/A") else "annual_filing",
                               "mode": "financial" if form.endswith("/A") else "full", **origin})
        elif form == "10-Q":
            change = quarterly_change_kind(filing, facts if facts is not None else evidence["facts"])
            if change:
                candidates.append({"type": change, "mode": "financial", **origin})
        else:
            for code in filing.get("items", "2.02").split(","):
                mode, name = EVENT_ITEMS[code]
                candidates.append({"type": name, "mode": mode, "item": code, **origin})
    # Company Facts can arrive after the corresponding filing index.
    before = {row["id"] for row in old["facts"]}
    known = set(original)
    delayed = {}
    for row in evidence["facts"]:
        if row["id"] not in before and row["accession"] in known and row["tag"] in MATERIAL_TAGS:
            delayed.setdefault(row["accession"], []).append(row["id"])
    for accession, identifiers in delayed.items():
        candidates.append({"type": "updated_financial_evidence", "mode": "financial",
                           "accession": accession, "fact_ids": sorted(set(identifiers))})
    return candidates


def begin_run(connection):
    stamp = now()
    expiration = (datetime.fromisoformat(stamp) - LEASE).isoformat(timespec="microseconds")
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        connection.execute(
            """UPDATE monitor_run SET status='abandoned', finished_at=?
               WHERE backend=? AND status='running' AND heartbeat_at<=?""",
            (stamp, BACKEND, expiration),
        )
        if connection.execute("SELECT 1 FROM monitor_run WHERE backend=? AND status='running'", (BACKEND,)).fetchone():
            return None
        return connection.execute(
            "INSERT INTO monitor_run (backend, started_at, heartbeat_at, status) VALUES (?, ?, ?, 'running')",
            (BACKEND, stamp, stamp),
        ).lastrowid


def record(connection, run_id, stage, detail, job_id=None):
    stamp = now()
    with connection:
        updated = connection.execute(
            "UPDATE monitor_run SET heartbeat_at=? WHERE id=? AND status='running'", (stamp, run_id),
        )
        if updated.rowcount != 1:
            raise ValueError("监测运行租期已过")
        connection.execute(
            "INSERT INTO monitor_trace (run_id, job_id, recorded_at, stage, detail) VALUES (?, ?, ?, ?, ?)",
            (run_id, job_id, stamp, stage, canonical(detail)),
        )


def job_scope(connection, job_id, *, include_status=False):
    job = ledger.codex_job(connection, job_id)
    scope = ledger.codex_job_scope(job)
    return {**scope, "status": job["status"]} if include_status else scope


def _event_key(event):
    if "accession" in event:
        return (event["accession"], event.get("item", ""))
    return (event["type"],)


def _new_events(candidates, earlier):
    seen_events = {_event_key(event) for event in earlier if event.get("mode") and not event.get("fact_ids")}
    seen_facts = {identifier for event in earlier for identifier in event.get("fact_ids", ())}
    for event in candidates:
        if not event["mode"]:
            continue
        if identifiers := event.get("fact_ids"):
            remaining = [identifier for identifier in identifiers if identifier not in seen_facts]
            seen_facts.update(remaining)
            if remaining:
                yield {**event, "fact_ids": remaining}
        elif (key := _event_key(event)) not in seen_events:
            seen_events.add(key)
            yield event


def _event_groups(events):
    by_accession = {}
    for event in events:
        by_accession.setdefault(event.get("accession"), []).append(event)
    batch, accessions = [], set()
    for accession, entries in by_accession.items():
        if accession and len(accessions) == MAX_EXPLICIT_FILINGS:
            yield batch
            batch, accessions = [], set()
        batch.extend(entries)
        if accession:
            accessions.add(accession)
    if batch:
        yield batch


def enqueue(connection, cik, cutoff, static_hash, candidates, run_id, *, master=DEFAULT_MASTER):
    if not any(event["mode"] for event in candidates):
        return []
    supported = masters.get(master).modes
    queued = []
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        if connection.execute("SELECT status FROM monitor_run WHERE id=?", (run_id,)).fetchone()["status"] != "running":
            raise ValueError("监测运行租期已过")
        existing = connection.execute(
            "SELECT reason FROM research_job WHERE cik=? AND backend=? AND master=?", (cik, BACKEND, master),
        )
        earlier = [event for row in existing for event in json.loads(row["reason"])]
        for batch in _event_groups(_new_events(candidates, earlier)):
            modes = {event["mode"] for event in batch}
            mode = next(iter(modes)) if len(modes) == 1 else "full"
            # Every master supports full research; it covers a mode the master leaves out.
            mode = mode if mode in supported else "full"
            priority = 0 if any(event["type"] == "accounting_non_reliance" for event in batch) else 1
            # Each master queues the same evidence once. Buffett's jobs keep the hash they had before masters.
            hashed = {"snapshot": static_hash, "events": batch}
            job_hash = digest(hashed if master == DEFAULT_MASTER else {**hashed, "master": master})
            inserted = connection.execute(
                """INSERT INTO research_job (cik, backend, master, as_of, evidence_hash, analysis_mode, reason,
                                              detected_run_id, priority, next_attempt_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(cik, backend, evidence_hash) DO NOTHING""",
                (cik, BACKEND, master, cutoff, job_hash, mode, canonical(batch), run_id, priority, now()),
            )
            if inserted.rowcount:
                queued.append(inserted.lastrowid)
    return queued


def _monitor_prior(connection, cik, cutoff, dataset, master):
    latest = ledger.latest_monitor_memo(connection, cik, cutoff, master=master)
    if latest:
        return json.loads(latest["document"])
    initial_jobs = connection.execute(
        "SELECT as_of, reason FROM research_job WHERE cik=? AND backend=? AND master=? AND as_of<? ORDER BY as_of, id",
        (cik, BACKEND, master, cutoff),
    )
    # A pending first study is a detection checkpoint while the user has not written a baseline.
    for row in initial_jobs:
        if any(event["type"] == "first_research" for event in json.loads(row["reason"])):
            earlier, _, _ = snapshot_at(connection, cik, row["as_of"], dataset)
            return {"evidence": earlier, "snapshot_hash": digest(earlier), "as_of": row["as_of"]}
    return None


def cycle(connection, path, as_of, client, *, master=DEFAULT_MASTER):
    masters.get(master)
    cutoff = cutoff_time(as_of)
    companies, ignored = watchlist(path)
    run_id = begin_run(connection)
    if run_id is None:
        return {"status": "already_running"}
    status = "failed"
    processed = []
    try:
        record(connection, run_id, "scheduler", {"cutoff": cutoff, "master": master, "issuers": len(companies),
                                                  "ignored": ignored})
        for cik, tickers in companies.items():
            record(connection, run_id, "sec_begin", {"cik": cik})
            try:
                downloaded = sync(connection, client, cik)
                sync_row = connection.execute("SELECT id FROM sync_run WHERE cik=? AND fetched_at=?",
                                              (cik, downloaded["fetched_at"])).fetchone()
                record(connection, run_id, "sec_complete", {**downloaded, "sync_run_id": sync_row["id"],
                       "sources": [f"/submissions/CIK{cik}.json", f"/api/xbrl/companyfacts/CIK{cik}.json"]})
                actual = connection.execute("SELECT tickers FROM company WHERE cik=?", (cik,)).fetchone()
                valid = set(json.loads(actual["tickers"])) & set(tickers)
                if not valid:
                    raise ValueError("观察名单的股票代码与 SEC 发行人不符")
                dataset = issuer_scope(connection, cik)
                evidence, facts, _ = snapshot_at(connection, cik, cutoff, dataset)
                previous = _monitor_prior(connection, cik, cutoff, dataset, master)
                candidates = classify(evidence, previous, facts)
                earnings = tuple(row["accession"] for row in candidates if row["type"] == "earnings_announcement")
                if earnings:
                    sources = fetch_filing_text(connection, client, cik, cutoff, "financial", accessions=earnings)
                    published = {row["accession"] for row in sources["sources"] if row["role"] == "exhibit"}
                    for event in candidates:
                        if event["type"] == "earnings_announcement" and event["accession"] in published:
                            event["mode"] = "financial"
                    record(connection, run_id, "earnings_filing_text", sources)
                queued = enqueue(connection, cik, cutoff, digest(evidence), candidates, run_id, master=master)
                item = {"cik": cik, "candidates": candidates, "queued_job_id": queued[0] if queued else None,
                        "queued_job_ids": queued,
                        "mismatched_tickers": sorted(set(tickers) - valid)}
            except (ValueError, OSError, KeyError, TypeError, sqlite3.IntegrityError) as exc:
                item = {"cik": cik, "error": str(exc)}
            record(connection, run_id, "screen", item)
            processed.append(item)

        status = "partial" if any("error" in item for item in processed) else "succeeded"
        return {"status": status, "run_id": run_id, "master": master, "companies": processed, "ignored": ignored}
    finally:
        with connection:
            connection.execute("UPDATE monitor_run SET status=?, finished_at=? WHERE id=? AND status='running'",
                               (status, now(), run_id))


def run_schedule(callback, emit, interval, cycles=None):
    scheduler = sched.scheduler()
    count = 0

    def tick():
        nonlocal count
        emit(callback())
        count += 1
        if cycles is None or count < cycles:
            scheduler.enter(interval, 0, tick)

    scheduler.enter(interval, 0, tick)
    scheduler.run()


def status(connection, limit):
    result = {"runs": [], "jobs": []}
    for row in connection.execute("SELECT * FROM monitor_run ORDER BY id DESC LIMIT ?", (limit,)):
        entries = [dict(item) for item in connection.execute(
            "SELECT id, job_id, recorded_at, stage, detail FROM monitor_trace WHERE run_id=? ORDER BY id", (row["id"],),
        )]
        for item in entries:
            item["detail"] = json.loads(item["detail"])
        result["runs"].append({**dict(row), "trace": entries})
    for row in connection.execute(
        """SELECT * FROM research_job
           ORDER BY CASE WHEN backend='codex' AND status IN ('pending', 'failed') THEN 0 ELSE 1 END,
                    CASE WHEN backend='codex' AND status IN ('pending', 'failed') THEN priority END,
                    id DESC LIMIT ?""", (limit,),
    ):
        attempts = [dict(item) for item in connection.execute(
            """SELECT id, status, started_at, finished_at, error
               FROM research_attempt WHERE job_id=? ORDER BY id""", (row["id"],),
        )]
        result["jobs"].append({**dict(row), "reason": json.loads(row["reason"]), "research_attempts": attempts})
    return result


def status_text(result):
    """Recent checks and queued research in plain lines; the JSON keeps the redacted trace."""
    lines = ["最近检查：" if result["runs"] else "最近检查：无"]
    for run in result["runs"]:
        finished = f" → {run['finished_at']}" if run.get("finished_at") else ""
        lines.append(f"  #{run['id']} {run['status']} · {run['backend']} · {run['started_at']}{finished} · "
                     f"记录 {len(run['trace'])} 条")
    lines.extend(("", "研究任务：" if result["jobs"] else "研究任务：无"))
    for job in result["jobs"]:
        key = job.get("master", DEFAULT_MASTER)
        master = masters.MASTERS.get(key)
        parts = [f"#{job['id']} CIK {job['cik']}", master.name if master else key, job["analysis_mode"],
                 job["status"], f"尝试 {job['attempts']} 次"]
        if job.get("memo_id"):
            parts.append(f"底稿 #{job['memo_id']}")
        if job.get("error"):
            parts.append(f"错误：{job['error']}")
        if job["backend"] == BACKEND and job["status"] == "pending":
            parts.extend(("待在 Codex 会话中研究", f"pantheon codex-prepare --job {job['id']}"))
        if job["backend"] == BACKEND and job["status"] == "failed":
            parts.append(f"pantheon codex-prepare --job {job['id']}")
        lines.append("  " + " · ".join(parts))
    return "\n".join(lines)
