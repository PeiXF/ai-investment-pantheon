import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from pantheon.edgar.sec import SecFixture, sync
from pantheon.monitoring import scheduler as monitor
from pantheon.monitoring.scheduler import cycle, quarterly_change_kind, status, watchlist
from pantheon.research import codex
from pantheon.research.draft import DraftValidationError
from pantheon.research.workflow import show
from pantheon.skills import Skills
from pantheon.storage import ledger
from pantheon.storage.db import database
from run_offline import sample_draft

ROOT = Path(__file__).resolve().parents[1]
CIK = "9999999999"
BEFORE = "2024-08-19"
AFTER = "2024-11-04"
WATCH = ROOT / "tests/fixtures/watchlist.csv"
INITIAL = SecFixture(ROOT / "tests/fixtures/sec/initial")
REVISED = SecFixture(ROOT / "tests/fixtures/sec/revised")


def seed(path):
    with database(path) as connection:
        sync(connection, INITIAL, CIK)
        skills = Skills()
        prepared = codex.prepare(connection, skills, CIK, BEFORE, "full")
        return codex.save(connection, skills, CIK, BEFORE, "full", prepared["research_key"],
                          sample_draft(prepared))["memo_id"]


def test_scheduler_detects_and_queues_changes_without_writing_a_memo(tmp_path):
    path = tmp_path / "monitor.sqlite3"
    baseline = seed(path)
    runs = subprocess.run(
        [sys.executable, "-S", "-m", "pantheon", "--db", str(path), "monitor", str(WATCH),
         "--fixture", str(REVISED.directory), "--as-of", AFTER, "--interval-seconds", "1", "--cycles", "2"],
        cwd=ROOT, capture_output=True, text=True, check=True, timeout=30,
    )
    first, repeat = [json.loads(line) for line in runs.stdout.splitlines()]
    company, = first["companies"]
    assert first["status"] == repeat["status"] == "succeeded"
    assert company["queued_job_id"] is not None and repeat["companies"][0]["queued_job_id"] is None
    with database(path) as connection:
        result = status(connection, 10)
        job, = result["jobs"]
        assert job["id"] == company["queued_job_id"]
        assert job["backend"] == "codex" and job["status"] == "pending" and job["attempts"] == 0
        assert job["research_attempts"] == []
        stages = {row["stage"] for row in result["runs"][-1]["trace"]}
        assert {"scheduler", "sec_begin", "sec_complete", "screen"} <= stages
        assert any(item["type"] == "management_change" for item in job["reason"])
        assert show(connection, CIK, AFTER, "full")["id"] == baseline
        assert connection.execute("SELECT COUNT(*) FROM memo").fetchone()[0] == 1


def test_earnings_exhibit_is_queued_for_financial_research(tmp_path, monkeypatch):
    def archives(connection, client, cik, as_of, mode, *, accessions=()):
        return {"cik": cik, "unavailable": [], "sources": [{"accession": key, "role": "exhibit"}
                                                         for key in accessions]}

    monkeypatch.setattr(monitor, "fetch_filing_text", archives)
    path = tmp_path / "earnings.sqlite3"
    seed(path)
    with database(path) as connection:
        result = cycle(connection, WATCH, AFTER, REVISED)
        assert result["status"] == "succeeded"
        candidates = result["companies"][0]["candidates"]
        assert any(row["type"] == "earnings_announcement" and row["mode"] == "financial" for row in candidates)
        assert any(row["stage"] == "earnings_filing_text" for row in status(connection, 1)["runs"][0]["trace"])


def test_expired_monitoring_run_recovers_without_duplicating_work(tmp_path):
    path = tmp_path / "monitor.sqlite3"
    seed(path)
    with database(path) as connection:
        cycle(connection, WATCH, AFTER, REVISED)
        with connection:
            connection.execute("UPDATE monitor_run SET status='running', heartbeat_at='2000-01-01T00:00:00+00:00'")
        assert cycle(connection, WATCH, AFTER, REVISED)["companies"][0]["queued_job_id"] is None
        assert connection.execute("SELECT status FROM monitor_run WHERE id=1").fetchone()[0] == "abandoned"
        assert connection.execute("SELECT COUNT(*) FROM research_job").fetchone()[0] == 1


def test_watchlist_groups_issuers_keeps_valid_rows_and_skips_paused(tmp_path):
    path = tmp_path / "companies.csv"
    path.write_text("ticker,cik,status\nFCTN,9999999999,active\nFCTN.A,9999999999,active\n"
                    "BAD,,active\nSTOP,8888888888,paused\nCONFLICT,11,active\nCONFLICT,22,active\n")
    companies, ignored = watchlist(path)
    assert companies == {CIK: ["FCTN", "FCTN.A"]}
    assert [row["status"] for row in ignored] == ["invalid", "paused", "conflict"]


def test_stable_periodic_comparison():
    filing = {"accession": "new", "period_end": "2026-07-01"}
    facts = [
        {"tag": tag, "unit": "USD", "taxonomy": "us-gaap", "kind": "quarter", "ambiguous": False,
         "accession": accession, "end": date, "value": amount}
        for tag in ("Revenues", "NetIncomeLoss")
        for accession, date, amount in (("new", "2026-07-01", "103"), ("old", "2025-07-01", "100"))
    ]
    assert quarterly_change_kind(filing, facts) is None
    facts[0]["value"] = "111"
    assert quarterly_change_kind(filing, facts) == "quarterly_metric_moved_10_percent"


def test_job_scope_preflight_and_save_are_atomic(tmp_path, monkeypatch):
    path = tmp_path / "handoff.sqlite3"
    baseline = seed(path)
    cutoff = "2024-08-20"
    with database(path) as connection:
        result = cycle(connection, WATCH, cutoff, REVISED)
        job_id = result["companies"][0]["queued_job_id"]
        scope = monitor.job_scope(connection, job_id)
        assert scope["mode"] == "financial"
        assert scope["accessions"] == ("9999999999-24-000003",)
        skills = Skills()
        prepared = codex.prepare(connection, skills, **scope)
        reasons = prepared["research"]["monitor_job"]
        assert reasons["job_id"] == job_id
        assert reasons["events"][0]["type"] == "periodic_amendment"
        draft = sample_draft(prepared)
        key = prepared["research_key"]
        assert codex.validate(connection, skills, **{**scope, "accessions": ()}, key=key, draft=draft)["status"] == "stale"
        assert codex.validate(connection, skills, **scope, key=key, draft={})["status"] == "invalid"
        with pytest.raises(DraftValidationError):
            codex.save(connection, skills, **scope, key=key, draft={})
        assert codex.validate(connection, skills, **scope, key=key, draft=draft)["status"] == "valid"
        assert monitor.job_scope(connection, job_id, include_status=True)["status"] == "pending"
        assert connection.execute("SELECT COUNT(*) FROM research_attempt").fetchone()[0] == 1

        def interrupt(*args, **kwargs):
            raise sqlite3.IntegrityError("interrupted before linking")

        with monkeypatch.context() as patch:
            patch.setattr(ledger, "complete_codex_job", interrupt)
            with pytest.raises(sqlite3.IntegrityError, match="interrupted"):
                codex.save(connection, skills, **scope, key=key, draft=draft)
        assert connection.execute("SELECT COUNT(*) FROM memo").fetchone()[0] == 1
        assert monitor.job_scope(connection, job_id, include_status=True)["status"] == "pending"

        saved = codex.save(connection, skills, **scope, key=key, draft=draft)
        memo_id = saved["memo_id"]
        assert saved["status"] == "saved" and saved["job_id"] == job_id
        assert show(connection, CIK, cutoff, "financial")["monitor_job"] == reasons
        job, = status(connection, 10)["jobs"]
        assert (job["status"], job["memo_id"], job["attempts"]) == ("succeeded", memo_id, 1)
        assert job["research_attempts"][0]["id"] == memo_id
        assert codex.save(connection, skills, **scope, key=key, draft=draft)["memo_id"] == memo_id
        assert codex.prepare(connection, skills, **scope)["status"] == "unchanged"
        completed = connection.execute("SELECT detail FROM monitor_trace WHERE stage='codex_completed'").fetchall()
        assert [json.loads(row["detail"]) for row in completed] == [{"memo_id": memo_id, "reused": False}]
        assert connection.execute("SELECT COUNT(*) FROM memo").fetchone()[0] == 2
        assert ledger.latest_monitor_memo(connection, CIK, scope["as_of"])["id"] == memo_id
        assert ledger.latest_monitor_memo(connection, CIK, "2024-08-20T20:14:59.000000+00:00")["id"] == baseline
        repeat = cycle(connection, WATCH, cutoff, REVISED)
        assert repeat["companies"][0]["candidates"] == []


def test_monitor_links_already_verified_memo_without_creating_another(tmp_path):
    path = tmp_path / "existing.sqlite3"
    seed(path)
    with database(path) as connection:
        job_id = cycle(connection, WATCH, "2024-08-20", REVISED)["companies"][0]["queued_job_id"]
        scope = monitor.job_scope(connection, job_id)
        manual_scope = {key: value for key, value in scope.items() if key != "job_id"}
        skills = Skills()
        prepared = codex.prepare(connection, skills, **manual_scope)
        manual = codex.save(connection, skills, **manual_scope, key=prepared["research_key"],
                            draft=sample_draft(prepared))
        attached = codex.prepare(connection, skills, **scope)
        assert attached["status"] == "ready" and attached["reusable_memo_id"] == manual["memo_id"]
        assert codex.validate(connection, skills, **scope, key=prepared["research_key"], draft={})["status"] == "stale"
        key = attached["research_key"]
        assert codex.validate(connection, skills, **scope, key=key, draft={})["status"] == "unchanged"
        with pytest.raises(DraftValidationError):
            codex.save(connection, skills, **scope, key=key, draft={"invalid": True})
        assert monitor.job_scope(connection, job_id, include_status=True)["status"] == "pending"

        saved = codex.save(connection, skills, **scope, key=key, draft={})
        assert (saved["status"], saved["memo_id"], saved["job_id"]) == ("unchanged", manual["memo_id"], job_id)
        assert monitor.job_scope(connection, job_id, include_status=True)["status"] == "succeeded"
        assert connection.execute("SELECT COUNT(*) FROM research_attempt").fetchone()[0] == 2
        completed = connection.execute("SELECT detail FROM monitor_trace WHERE stage='codex_completed'").fetchall()
        assert [json.loads(row["detail"]) for row in completed] == [{"memo_id": manual["memo_id"], "reused": True}]


def test_monitor_deduplicates_filings_and_delayed_facts_when_snapshot_changes(tmp_path):
    path = tmp_path / "events.sqlite3"
    seed(path)
    with database(path) as connection:
        run_id = monitor.begin_run(connection)
        cutoff = "2024-11-05T04:59:59.999999+00:00"
        filings = [
            {"type": "material_agreement", "mode": "moat", "accession": f"9999999999-24-{i:06}", "item": "1.01"}
            for i in range(1, 6)
        ]
        delays = {"type": "updated_financial_evidence", "mode": "financial", "accession": filings[0]["accession"],
                  "fact_ids": ["O-first", "O-second"]}
        first = monitor.enqueue(connection, CIK, cutoff, "initial", [*filings, delays], run_id)
        assert len(first) == 2
        caps = [monitor.job_scope(connection, job_id)["accessions"] for job_id in first]
        assert [len(accessions) for accessions in caps] == [4, 1]
        assert monitor.enqueue(connection, CIK, cutoff, "different evidence", [*filings, delays], run_id) == []

        reported_later = {**delays, "fact_ids": ["O-second", "O-third"]}
        later, = monitor.enqueue(connection, CIK, cutoff, "yet another snapshot", [*filings, reported_later], run_id)
        assert ledger.codex_job(connection, later)["events"] == [{**reported_later, "fact_ids": ["O-third"]}]


def test_pending_initial_study_does_not_block_new_filings(tmp_path):
    with database(tmp_path / "initial-pending.sqlite3") as connection:
        first = cycle(connection, WATCH, BEFORE, INITIAL)["companies"][0]["queued_job_id"]
        second = cycle(connection, WATCH, "2024-08-20", REVISED)["companies"][0]["queued_job_id"]
        assert first != second
        assert {row["type"] for row in ledger.codex_job(connection, first)["events"]} == {"first_research"}
        assert {row["type"] for row in ledger.codex_job(connection, second)["events"]} == {"periodic_amendment"}
        assert cycle(connection, WATCH, "2024-08-20", REVISED)["companies"][0]["queued_job_ids"] == []
        assert connection.execute("SELECT COUNT(*) FROM memo").fetchone()[0] == 0
