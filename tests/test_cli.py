import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from pantheon import cli
from run_offline import sample_draft


def test_sec_contact_defaults_and_overrides(tmp_path, monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setattr(cli, "DEFAULT_SEC_USER_AGENT", "AI Investment Pantheon default@example.com")
    config = tmp_path / ".pantheon" / "sec-user-agent"
    assert cli.sec_client(config.parent).user_agent == "AI Investment Pantheon default@example.com"
    assert cli.sec_client(config.parent, optional=True).user_agent == "AI Investment Pantheon default@example.com"

    config.parent.mkdir()
    config.write_text("Local Project local@example.com\n", encoding="utf-8")

    assert cli.sec_client(config.parent).user_agent == "Local Project local@example.com"

    monkeypatch.setenv("SEC_USER_AGENT", "Other Project other@example.com")
    assert cli.sec_client(config.parent).user_agent == "Other Project other@example.com"


SAMPLE_ACCESSION = "0000320193-24-000123"
SAMPLE_REPLIES = {
    "/files/company_tickers.json": {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}},
    "/submissions/CIK0000320193.json": {"cik": "320193", "filings": {"recent": {
        "accessionNumber": [SAMPLE_ACCESSION], "form": ["10-K"], "filingDate": ["2024-11-01"],
        "reportDate": ["2024-09-28"], "acceptanceDateTime": ["2024-11-01T06:01:36.000Z"],
        "primaryDocument": ["aapl-20240928.htm"]}}},
    "/api/xbrl/companyfacts/CIK0000320193.json": {"cik": 320193, "facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        {"start": "2023-10-01", "end": "2024-09-28", "val": 391035000000, "accn": SAMPLE_ACCESSION, "form": "10-K",
         "filed": "2024-11-01"}]}}}}},
    "/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm": b"<html>Annual report</html>",
    "/cgi-bin/browse-edgar?action=getcompany&SIC=3571&owner=include&count=100&start=0&output=atom":
        b"<feed><entry><title>APPLE INC</title><content><company-info><cik>0000320193</cik>"
        b"<name>APPLE INC</name></company-info></content></entry></feed>",
    "/api/xbrl/frames/us-gaap/Revenues/USD/CY2023.json": {"data": [
        {"cik": 320193, "val": 383285000000, "end": "2023-09-30", "accn": "0000320193-23-000106",
         "entityName": "Apple Inc."}]},
}


class ProbeSec:
    """Answers each SEC path doctor --check-sec reads; a reply that is an exception is raised."""

    def __init__(self, **changed):
        self.replies = SAMPLE_REPLIES | changed
        self.calls = []

    def get(self, path):
        self.calls.append(path)
        reply = self.replies[path]
        if isinstance(reply, Exception):
            raise reply
        return reply

    get_archive = get_listing = get


def test_doctor_checks_every_sec_endpoint_only_when_requested(tmp_path, monkeypatch, capsys):
    from pantheon.edgar.sec import COMPANY_TICKERS_PATH, SecRequestError

    clients = []

    def client(*_args, **_kwargs):
        return clients[-1]

    monkeypatch.setattr(cli, "sec_client", client)
    args = ["--data-dir", str(tmp_path), "doctor"]
    clients.append(ProbeSec())
    assert cli.main(args) == 0
    assert "sec_connection" not in json.loads(capsys.readouterr().out)
    assert not clients[-1].calls

    assert cli.main([*args, "--check-sec"]) == 0
    checks = json.loads(capsys.readouterr().out)["sec_connection"]
    assert list(checks) == ["company_directory", "submissions", "company_facts", "filing_document", "sic_listing",
                            "frames"]
    assert {name: check["status"] for name, check in checks.items()} == dict.fromkeys(checks, "ok")
    assert [check["host"] for check in checks.values()] == ["www.sec.gov", "data.sec.gov", "data.sec.gov",
                                                            "www.sec.gov", "www.sec.gov", "data.sec.gov"]
    assert checks["filing_document"]["document"] == "/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm"
    assert checks["sic_listing"]["companies"] == checks["sic_listing"]["named"] == 1
    assert checks["frames"]["companies"] == 1 and checks["company_facts"]["observations"] == 1
    assert sorted(clients[-1].calls) == sorted(SAMPLE_REPLIES)

    # A failed request reports its category; an answer the parsers cannot read is a format change, and checks that
    # need the filing list are skipped rather than guessed.
    clients.append(ProbeSec(**{
        COMPANY_TICKERS_PATH: SecRequestError("https://www.sec.gov" + COMPANY_TICKERS_PATH, "dns", "DNS 解析失败"),
        "/submissions/CIK0000320193.json": {"cik": "320193", "filings": {}},
        "/cgi-bin/browse-edgar?action=getcompany&SIC=3571&owner=include&count=100&start=0&output=atom":
            SecRequestError("https://www.sec.gov/cgi-bin/browse-edgar", "http", "HTTP 403，请核查 SEC 联系方式"),
        "/api/xbrl/frames/us-gaap/Revenues/USD/CY2023.json": {"data": []},
    }))
    assert cli.main([*args, "--check-sec"]) == 1
    checks = json.loads(capsys.readouterr().out)["sec_connection"]
    assert {name: (check["status"], check.get("category")) for name, check in checks.items()} == {
        "company_directory": ("failed", "dns"), "submissions": ("failed", "format"),
        "company_facts": ("skipped", None), "filing_document": ("skipped", None),
        "sic_listing": ("failed", "http"), "frames": ("failed", "format")}
    assert "recent" in checks["submissions"]["message"] and "403" in checks["sic_listing"]["message"]


def test_missing_company_error_names_the_research_library(tmp_path, capsys):
    assert cli.main(["--data-dir", str(tmp_path), "peers-prepare", "789019", "--as-of", "2026-12-08",
                     "--cached-only"]) == 1
    error = capsys.readouterr().err
    assert f"研究库 {tmp_path / 'research.sqlite3'} 里没有这家公司的申报" in error
    assert "pantheon sync 0000789019" in error and "--data-dir 或 --db" in error


def test_cached_resolve_uses_only_previously_synced_sec_issuers(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "sec_client", lambda *_args, **_kwargs: pytest.fail("unexpected SEC request"))
    args = ["--data-dir", str(tmp_path), "resolve", "AMZN", "--cached-only"]
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "not_found"
    db = tmp_path / "research.sqlite3"
    assert not db.exists()
    with cli.database(db) as connection:
        with connection:
            connection.executemany(
                "INSERT INTO company (cik, name, tickers, exchanges, dataset, fetched_at) VALUES (?, ?, ?, '[]', ?, ?)",
                [("0001018724", "AMAZON COM INC", '["AMZN"]', "sec", "2026-12-01T10:00:00+00:00"),
                 ("9999999999", "AMAZON TEST", '["AMZN"]', "fixture", "2026-12-01T10:00:00+00:00")],
            )
    assert cli.main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "resolved" and result["source"] == "sec_cache"
    assert result["matches"] == [{"cik": "0001018724", "ticker": "AMZN", "name": "AMAZON COM INC",
                                  "fetched_at": "2026-12-01T10:00:00+00:00"}]


@pytest.mark.parametrize("reply, source", [("reader+sec@example.org", "file"), ("", "default")])
def test_first_live_lookup_remembers_contact_choice(tmp_path, monkeypatch, capsys, reply, source):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.sys.stderr, "isatty", lambda: True)
    replies = iter(["bad address", reply])
    monkeypatch.setattr("builtins.input", lambda: next(replies))
    monkeypatch.setattr(cli, "resolve_company", lambda client, query: {"agent": client.user_agent})
    args = ["--data-dir", str(tmp_path)]
    for first_lookup in (True, False):
        assert cli.main([*args, "resolve", "NVDA"]) == 0
        output = capsys.readouterr()
        assert json.loads(output.out)["agent"] == (f"AI Investment Pantheon {reply}" if reply else cli.DEFAULT_SEC_USER_AGENT)
        assert ("Enter a valid email address" in output.err) == first_lookup
    assert cli.main([*args, "doctor"]) == 0
    status = json.loads(capsys.readouterr().out)["sec_contact"]
    assert status["needs_choice"] is False and status["source"] == source
    assert cli.main([*args, "sec-contact", "later@example.net"]) == 0
    assert cli.sec_client(tmp_path).user_agent == "AI Investment Pantheon later@example.net"


def test_chat_contact_choices_and_noninteractive_lookup(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    args = ["--data-dir", str(tmp_path)]
    monkeypatch.setattr("builtins.input", lambda: pytest.fail("unexpected prompt"))
    assert cli.sec_client(tmp_path).user_agent == cli.DEFAULT_SEC_USER_AGENT
    assert cli.main([*args, "sec-contact", "--status"]) == 0
    assert json.loads(capsys.readouterr().out)["needs_choice"] is True
    assert cli.main([*args, "sec-contact", "--continue"]) == 0
    assert json.loads(capsys.readouterr().out)["needs_choice"] is False
    assert cli.main([*args, "sec-contact", "user@example.net"]) == 0
    assert "user@example.net" not in capsys.readouterr().out
    for invalid in ("invalid", "user@example.net\r\nX-Test: value", "user@-host.invalid"):
        assert cli.main([*args, "sec-contact", invalid]) == 1
        assert cli.sec_client(tmp_path).user_agent == "AI Investment Pantheon user@example.net"
    monkeypatch.setenv("SEC_USER_AGENT", "My project https://example.com")
    assert cli.main([*args, "sec-contact", "next@example.com"]) == 0
    assert json.loads(capsys.readouterr().out)["source"] == "environment"
    monkeypatch.delenv("SEC_USER_AGENT")
    assert cli.sec_client(tmp_path).user_agent == "AI Investment Pantheon next@example.com"


@pytest.mark.parametrize("checkout", (False, True))
def test_data_dir_is_home_pantheon_unless_chosen(tmp_path, monkeypatch, capsys, checkout):
    from pantheon import cli

    home = tmp_path / "home"
    source = tmp_path / "source"
    source.mkdir()
    monkeypatch.setattr(cli, "__file__", str(source / "pantheon/cli.py"))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv(cli.DATA_DIR_VARIABLE, raising=False)
    if checkout:
        # A source checkout shares the user's library instead of keeping its own.
        (source / "pyproject.toml").touch()
        (source / ".pantheon").mkdir()
    root = home

    def data_dir(*args):
        assert cli.main([*args, "storage"]) == 0
        return Path(json.loads(capsys.readouterr().out)["data_dir"])

    # Directories and variables named after the project's earlier names are not read.
    for name in (".pondux", ".buffett", ".ai-buffett"):
        (root / name).mkdir(parents=True)
        (root / name / "research.sqlite3").touch()
    monkeypatch.setenv("PONDUX_DATA_DIR", str(root / ".pondux"))
    monkeypatch.setenv("BUFFETT_DATA_DIR", str(root / ".buffett"))
    assert data_dir() == root / ".pantheon"
    monkeypatch.setenv("PANTHEON_DATA_DIR", str(tmp_path / "configured"))
    assert data_dir() == tmp_path / "configured"
    assert data_dir("--data-dir", str(tmp_path / "chosen")) == tmp_path / "chosen"


def test_codex_entrypoint_without_api_dependencies(tmp_path):
    root = Path(__file__).resolve().parents[1]
    database = str(tmp_path / "codex.sqlite3")
    env = {key: value for key, value in os.environ.items()
           if key not in {"OPENAI_API_KEY", "BUFFETT_API_KEY", "ZAI_API_KEY", "BUFFETT_API_BASE_URL"}}
    cik = "9999999999"
    filters = ("--as-of", "2024-11-04", "--mode", "financial")
    request = (cik, *filters, "--scenarios", "tests/fixtures/scenarios.json")

    def cli(*args, draft=None, error=None):
        result = subprocess.run(
            [sys.executable, "-S", "-m", "pantheon", "--db", database, *args],
            cwd=root, env=env, capture_output=True, encoding="utf-8", timeout=15,
            input=json.dumps(draft) if draft is not None else None,
        )
        if error is not None:
            assert result.returncode == 1 and error in result.stderr
            return None
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    cli("sync", cik, "--fixture", "tests/fixtures/sec/initial")
    first = cli("codex-prepare", *request)
    assert first["status"] == "ready" and "财务核查" in first["instructions"]
    assert first["baseline"] is None
    assert first["skills"] == ["buffett-investing", "financial-forensics", "intrinsic-valuation"]
    assert first["research"]["valuation"]["scenarios"][0]["result"]["value_per_share"] == "35.383492"
    draft = sample_draft(first)
    prior_schema = {key: value for key, value in draft.items() if key not in {"business_check", "owner_earnings", "growth_runway"}}
    cli("codex-save", *request, "--research-key", first["research_key"], draft=prior_schema,
        error="business_check、owner_earnings 和 growth_runway")
    invalid = {**draft, "findings": [dict(draft["findings"][0], citations=["forged"]), draft["findings"][1]]}
    cli("codex-save", *request, "--research-key", first["research_key"], draft=invalid, error="无效证据引用")
    real_id = next(row["id"] for row in first["research"]["evidence"]["facts"] if row["unit"] == "USD")
    incorrect = {**draft, "findings": [
        dict(draft["findings"][0], text="该金额是1美元。", citations=[real_id]), draft["findings"][1],
    ]}
    cli("codex-save", *request, "--research-key", first["research_key"], draft=incorrect, error="结构化 claims")
    assert cli("usage") == []
    saved = cli("codex-save", *request, "--research-key", first["research_key"], draft=draft)
    assert saved["backend"] == "codex"
    assert cli("codex-prepare", *request)["model_calls"] == 0
    assert cli("show", cik, *filters, "--codex")["memo"] == draft

    cli("sync", cik, "--fixture", "tests/fixtures/sec/revised")
    watch = cli("watch", "tests/fixtures/watchlist.csv", *filters, "--codex")
    assert watch["companies"][0]["new_earnings_announcements"][0]["form"] == "8-K"
    assert watch["model_calls"] == 0
    cli("codex-save", *request, "--research-key", first["research_key"], draft=draft, error="重新准备")
    updated = cli("codex-prepare", *request)
    assert updated["baseline"] == {"memo_id": saved["memo_id"], "as_of": saved["as_of"]}
    assert cli("show", cik, "--as-of", updated["baseline"]["as_of"], "--mode", "financial", "--codex")["memo"] == draft
    new_draft = sample_draft(updated)
    second = cli("codex-save", *request, "--research-key", updated["research_key"], draft=new_draft)
    assert second["memo_id"] != saved["memo_id"]
    assert cli("show", cik, *filters, "--codex")["baseline_id"] == saved["memo_id"]
    retry = cli("codex-save", *request, "--research-key", updated["research_key"], draft=new_draft)
    assert retry["memo_id"] == second["memo_id"] and retry["status"] == "unchanged"
    usage = cli("usage")
    assert len(usage) == 2
    assert all(row["backend"] == "codex" and row["status"] == "succeeded" for row in usage)


def test_filing_text_refresh_flag_reaches_the_fetcher(tmp_path, monkeypatch):
    from pantheon import cli as entry

    calls = []
    monkeypatch.setattr(entry, "fetch_filing_text", lambda *args, **options: calls.append(options) or {"sources": []})
    entry.execute(entry.parser().parse_args(["--data-dir", str(tmp_path), "filing-text", "9999999999",
                                             "--as-of", "2024-11-04", "--fixture", "tests/fixtures/sec/revised",
                                             "--refresh"]))
    entry.execute(entry.parser().parse_args(["--data-dir", str(tmp_path), "filing-text", "9999999999",
                                             "--as-of", "2024-11-04", "--fixture", "tests/fixtures/sec/revised"]))
    assert [call["refresh"] for call in calls] == [True, False]


def test_text_formats_read_without_json(tmp_path, capsys):
    from pantheon.cli import main
    from pantheon.monitoring.scheduler import status_text

    data = ["--data-dir", str(tmp_path)]
    manifest = tmp_path / "universe.csv"
    manifest.write_text("ticker,cik\nFCTN,9999999999\nWRONG,9999999999\n", encoding="utf-8")
    assert main([*data, "sync", "9999999999", "--fixture", "tests/fixtures/sec/initial"]) == 0
    capsys.readouterr()
    assert main([*data, "screen", str(manifest), "--as-of", "2024-08-19", "--format", "text",
                 "--output", str(tmp_path / "screen.json")]) == 0
    text = capsys.readouterr().out
    assert text.startswith("筛查截至 2024-08-19（美东时间日终） · 名单 2 行、1 家发行人")
    assert "证据不足：\n  FCTN  " in text and "名单排除 1 行" in text and "完整结果和逐项证据：" in text
    assert json.loads((tmp_path / "screen.json").read_text())["rows"]
    assert main([*data, "watch", "tests/fixtures/watchlist.csv", "--as-of", "2024-08-19", "--codex", "--format", "text"]) == 0
    watch = capsys.readouterr().out
    assert "FCTN  尚无底稿，需要研究 · 最近定期报告 10-Q 2024-06-30" in watch
    assert main([*data, "monitor-status", "--format", "text"]) == 0
    assert capsys.readouterr().out.strip() == "最近检查：无\n\n研究任务：无"
    status = status_text({"runs": [{"id": 2, "status": "partial", "backend": "codex", "started_at": "s",
                                    "finished_at": "f", "trace": [{}, {}]}],
                          "jobs": [{"id": 7, "cik": "0000000001", "backend": "codex", "analysis_mode": "moat",
                                    "status": "pending", "attempts": 0, "memo_id": None, "error": None}]})
    assert "#2 partial · codex · s → f · 记录 2 条" in status
    assert "#7 CIK 0000000001 · 沃伦·巴菲特 · moat · pending · 尝试 0 次 · 待在 Codex 会话中研究" in status


def test_common_setup_errors_carry_a_fix_command(tmp_path, monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setattr(cli, "DEFAULT_SEC_USER_AGENT", "")
    with pytest.raises(ValueError) as error:
        cli.sec_client(tmp_path / "data")
    message = str(error.value)
    assert f"mkdir -p {tmp_path / 'data'}" in message and f"> {tmp_path / 'data' / 'sec-user-agent'}" in message


def test_retired_research_command_is_unavailable_even_with_a_model_key(monkeypatch, capsys):
    from pantheon.cli import main

    monkeypatch.setenv("OPENAI_API_KEY", "test-credential-never-used")
    with pytest.raises(SystemExit) as error:
        main(["research", "9999999999", "--as-of", "2024-08-19"])
    assert error.value.code == 2
    assert "invalid choice: 'research'" in capsys.readouterr().err


def test_monitor_job_can_resume_and_finish_from_codex_cli(tmp_path):
    root = Path(__file__).resolve().parents[1]
    fixtures = root / "tests/fixtures"
    data = tmp_path / "codex data"
    monitor = ("monitor", fixtures / "watchlist.csv", "--once", "--fixture", fixtures / "sec/revised",
               "--as-of", "2024-11-04")

    def cli(*args, code=0, stdin=""):
        result = subprocess.run(
            [sys.executable, "-S", "-m", "pantheon", "--data-dir", str(data), *map(str, args)],
            cwd=root, input=stdin, capture_output=True, encoding="utf-8", timeout=20,
        )
        assert result.returncode == code, (result.stdout, result.stderr)
        return json.loads(result.stdout) if result.stdout and "--format" not in args else result.stdout or result.stderr

    company, = cli(*monitor)["companies"]
    job_id = company["queued_job_id"]
    assert "codex-prepare --job" in cli("monitor-status", "--format", "text")
    assert "固定研究范围" in cli("codex-prepare", "--job", job_id, "--mode", "financial", code=1)

    preparation = cli("codex-prepare", "--job", job_id, "--cached-only")
    prepared = data / "prepared" / f"job-{job_id}.json"
    assert preparation["output"] == str(prepared)
    package = json.loads(prepared.read_text(encoding="utf-8"))
    assert package["request"]["job_id"] == job_id
    assert package["request"]["mode"] == "full"
    assert package["research"]["monitor_job"]
    draft = sample_draft(package)
    ready = json.dumps(draft, ensure_ascii=False)
    draft["findings"][0]["citations"] = ["F-unavailable"]
    broken = json.dumps(draft, ensure_ascii=False)
    resume = ("--prepared", prepared)

    assert cli("codex-validate", *resume, stdin=broken, code=1)["status"] == "invalid"
    cli("codex-save", *resume, stdin=broken, code=1)
    assert cli("monitor-status")["jobs"][0]["status"] == "pending"
    assert cli("memos") == []
    assert cli("codex-validate", *resume, stdin=ready)["status"] == "valid"
    assert cli("monitor-status")["jobs"][0]["status"] == "pending"

    with ThreadPoolExecutor(max_workers=2) as workers:
        submissions = [workers.submit(cli, "codex-save", *resume, stdin=ready) for _ in range(2)]
        responses = [submission.result() for submission in submissions]
    assert {result["status"] for result in responses} == {"saved", "unchanged"}
    saved = next(result for result in responses if result["status"] == "saved")
    assert {result["memo_id"] for result in responses} == {saved["memo_id"]}
    assert saved["job_id"] == job_id
    job, = cli("monitor-status")["jobs"]
    assert job["status"] == "succeeded" and job["memo_id"] == saved["memo_id"]
    rendered = cli("show", "9999999999", "--as-of", "2024-11-04", "--format", "markdown")
    assert f"**监测待办** #{job_id}" in rendered
    assert cli("codex-save", *resume)["memo_id"] == saved["memo_id"]
    assert cli("codex-prepare", "--job", job_id)["status"] == "unchanged"
    assert len(cli("memos")) == 1
    assert cli(*monitor)["companies"][0]["queued_job_id"] is None
