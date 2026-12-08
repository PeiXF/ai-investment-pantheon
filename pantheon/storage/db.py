import sqlite3
from contextlib import contextmanager
from pathlib import Path

from ..edgar.dimensions import DIMENSION_SCHEMA
from ..edgar.filing_text import FILING_TEXT_SCHEMA
from ..edgar.treasury import TREASURY_SCHEMA

SCHEMA = """
CREATE TABLE IF NOT EXISTS company (
    cik TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    tickers TEXT NOT NULL,
    exchanges TEXT NOT NULL,
    sic TEXT,
    dataset TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS filing (
    cik TEXT NOT NULL REFERENCES company(cik),
    accession TEXT NOT NULL,
    form TEXT NOT NULL,
    filed TEXT NOT NULL,
    period_end TEXT,
    accepted_at TEXT,
    available_at TEXT NOT NULL,
    source TEXT NOT NULL,
    submissions_source TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (cik, accession)
);
CREATE INDEX IF NOT EXISTS filing_asof ON filing (cik, available_at, accession);
CREATE TABLE IF NOT EXISTS observation (
    id TEXT PRIMARY KEY,
    cik TEXT NOT NULL,
    accession TEXT NOT NULL,
    taxonomy TEXT NOT NULL,
    tag TEXT NOT NULL,
    unit TEXT NOT NULL,
    start TEXT NOT NULL,
    end TEXT NOT NULL,
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    fact_filed TEXT NOT NULL,
    available_at TEXT NOT NULL,
    source TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    FOREIGN KEY (cik, accession) REFERENCES filing (cik, accession)
);
CREATE INDEX IF NOT EXISTS observation_asof ON observation (cik, available_at, end);
CREATE TABLE IF NOT EXISTS sync_run (
    id INTEGER PRIMARY KEY,
    cik TEXT NOT NULL REFERENCES company(cik),
    fetched_at TEXT NOT NULL,
    archive_since TEXT,
    pages INTEGER NOT NULL,
    new_filings INTEGER NOT NULL,
    new_observations INTEGER NOT NULL,
    skipped_unindexed_facts INTEGER NOT NULL
);
"""


# Keep the historical columns so databases and earlier memo versions still open.
RESEARCH_SCHEMA = """
CREATE TABLE IF NOT EXISTS research_attempt (
    id INTEGER PRIMARY KEY,
    cik TEXT NOT NULL REFERENCES company(cik),
    mode TEXT NOT NULL,
    backend TEXT NOT NULL,
    as_of TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    model TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('pending', 'succeeded', 'failed', 'abandoned')),
    request_id TEXT,
    response_id TEXT,
    usage TEXT,
    rates TEXT,
    estimated_usd TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS research_scope ON research_attempt (cik, mode, backend, status);
CREATE INDEX IF NOT EXISTS research_quota ON research_attempt (backend, started_at);
CREATE TABLE IF NOT EXISTS memo (
    id INTEGER PRIMARY KEY REFERENCES research_attempt(id),
    cik TEXT NOT NULL REFERENCES company(cik),
    mode TEXT NOT NULL,
    backend TEXT NOT NULL,
    as_of TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    created_at TEXT NOT NULL,
    baseline_id INTEGER REFERENCES memo(id),
    document TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS memo_scope ON memo (cik, mode, backend, as_of DESC, id DESC);
"""


MONITOR_SCHEMA = """
ALTER TABLE filing ADD COLUMN items TEXT NOT NULL DEFAULT '';
CREATE TABLE monitor_run (
    id INTEGER PRIMARY KEY,
    backend TEXT NOT NULL,
    started_at TEXT NOT NULL,
    heartbeat_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('running', 'succeeded', 'partial', 'failed', 'abandoned'))
);
CREATE UNIQUE INDEX monitor_one_running ON monitor_run (backend) WHERE status = 'running';
CREATE TABLE research_job (
    id INTEGER PRIMARY KEY,
    cik TEXT NOT NULL REFERENCES company(cik),
    backend TEXT NOT NULL,
    as_of TEXT NOT NULL,
    evidence_hash TEXT NOT NULL,
    analysis_mode TEXT NOT NULL,
    reason TEXT NOT NULL,
    detected_run_id INTEGER NOT NULL REFERENCES monitor_run(id),
    run_id INTEGER REFERENCES monitor_run(id),
    memo_id INTEGER REFERENCES memo(id),
    priority INTEGER NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'succeeded', 'failed')),
    next_attempt_at TEXT NOT NULL,
    error TEXT,
    UNIQUE (cik, backend, evidence_hash)
);
CREATE INDEX research_job_ready ON research_job (backend, status, next_attempt_at);
ALTER TABLE research_attempt ADD COLUMN job_id INTEGER REFERENCES research_job(id);
CREATE TABLE monitor_trace (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES monitor_run(id),
    job_id INTEGER REFERENCES research_job(id),
    recorded_at TEXT NOT NULL,
    stage TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX monitor_trace_run ON monitor_trace (run_id, id);
"""


# Research written before masters were recorded was Buffett's. Memo chains, baselines and monitoring
# jobs are kept apart per master from here on.
MASTER_SCHEMA = """
ALTER TABLE research_attempt ADD COLUMN master TEXT NOT NULL DEFAULT 'buffett';
ALTER TABLE memo ADD COLUMN master TEXT NOT NULL DEFAULT 'buffett';
ALTER TABLE research_job ADD COLUMN master TEXT NOT NULL DEFAULT 'buffett';
DROP INDEX IF EXISTS research_scope;
CREATE INDEX research_scope ON research_attempt (cik, master, mode, backend, status);
DROP INDEX IF EXISTS memo_scope;
CREATE INDEX memo_scope ON memo (cik, master, mode, backend, as_of DESC, id DESC);
"""


# An investment committee: members write memos independently on one evidence package (saved in memo with
# backend 'committee', so they never join a master's own research chain) and a chair compares them.
COMMITTEE_SCHEMA = """
CREATE TABLE IF NOT EXISTS committee (
    id INTEGER PRIMARY KEY,
    cik TEXT NOT NULL REFERENCES company(cik),
    mode TEXT NOT NULL,
    members TEXT NOT NULL,
    as_of TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    created_at TEXT NOT NULL,
    baseline_id INTEGER REFERENCES committee(id),
    document TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS committee_scope ON committee (cik, mode, members, as_of DESC, id DESC);
CREATE TABLE IF NOT EXISTS committee_member (
    committee_id INTEGER NOT NULL REFERENCES committee(id),
    master TEXT NOT NULL,
    memo_id INTEGER NOT NULL UNIQUE REFERENCES memo(id),
    PRIMARY KEY (committee_id, master)
);
"""
# Peer comparison: SEC listings (companies under an SIC code, XBRL frames) cached by the New York date they were
# fetched, and the peer set saved for one company and cutoff: competitors it names in its 10-K, then SIC peers.
PEER_SCHEMA = """
CREATE TABLE IF NOT EXISTS sec_listing (
    key TEXT NOT NULL,
    fetched_on TEXT NOT NULL,
    rows TEXT NOT NULL,
    source TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (key, fetched_on)
);
CREATE TABLE IF NOT EXISTS peer_set (
    id INTEGER PRIMARY KEY,
    cik TEXT NOT NULL REFERENCES company(cik),
    as_of TEXT NOT NULL,
    created_at TEXT NOT NULL,
    document TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS peer_set_scope ON peer_set (cik, as_of, id DESC);
"""
SCHEMA_VERSION = 10


@contextmanager
def database(path, *, read_only=False):
    path = Path(path)
    if read_only:
        connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)
    else:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        connection = sqlite3.connect(path, timeout=15)
    connection.row_factory = sqlite3.Row
    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if not 0 <= version <= SCHEMA_VERSION:
            raise ValueError(f"SQLite 架构版本不兼容：{version}")
        if read_only:
            if version != SCHEMA_VERSION:
                raise ValueError("数据库需要升级。请先运行 codex-prepare，再预检底稿。")
            yield connection
            return
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        if version == 0:
            connection.executescript(f"BEGIN IMMEDIATE; {SCHEMA} PRAGMA user_version = 1; COMMIT;")
        if version < 2:
            connection.executescript(f"BEGIN IMMEDIATE; {RESEARCH_SCHEMA} PRAGMA user_version = 2; COMMIT;")
        if version < 3:
            connection.executescript(f"BEGIN IMMEDIATE; {MONITOR_SCHEMA} PRAGMA user_version = 3; COMMIT;")
        if version < 4:
            connection.executescript(f"BEGIN IMMEDIATE; {FILING_TEXT_SCHEMA} PRAGMA user_version = 4; COMMIT;")
        if version < 5:
            connection.executescript(f"BEGIN IMMEDIATE; {DIMENSION_SCHEMA} PRAGMA user_version = 5; COMMIT;")
        if version < 6:
            # Preserve the format used by earlier databases.
            connection.executescript("BEGIN IMMEDIATE; ALTER TABLE research_attempt ADD COLUMN rejected_draft TEXT; "
                                     "PRAGMA user_version = 6; COMMIT;")
        if version < 7:
            connection.executescript(f"BEGIN IMMEDIATE; {MASTER_SCHEMA} PRAGMA user_version = 7; COMMIT;")
        if version < 8:
            connection.executescript(f"BEGIN IMMEDIATE; {COMMITTEE_SCHEMA} PRAGMA user_version = 8; COMMIT;")
        if version < 9:
            # Official Treasury yields shared by every company's research; stored once, read by cutoff.
            connection.executescript(f"BEGIN IMMEDIATE; {TREASURY_SCHEMA} PRAGMA user_version = 9; COMMIT;")
        if version < 10:
            connection.executescript(f"BEGIN IMMEDIATE; {PEER_SCHEMA} PRAGMA user_version = 10; COMMIT;")
        yield connection
    finally:
        connection.close()
