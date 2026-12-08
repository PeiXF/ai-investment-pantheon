"""Market evidence: the official 10-year Treasury yield (Y-) and a licensed quote (Q-) join the evidence package."""

import io
import json
from copy import deepcopy
from pathlib import Path

import pytest

from pantheon import cli
from pantheon.edgar import treasury
from pantheon.edgar.sec import SecFixture, sync
from pantheon.research import codex, market, report
from pantheon.research.evidence import tier
from pantheon.research.workflow import show
from pantheon.skills import Skills
from pantheon.storage.db import database
from test_committee import AS_OF, CIK, member_draft, run
from test_sec import Scripted, refusal

FIXTURES = Path(__file__).parent / "fixtures"
RATES = FIXTURES / "treasury"
YEAR_FILE = RATES / "par-yield-curve-rates-2024.xml"
MASTER = "buffett"
LICENSE = "合成测试报价，仅用于离线测试"


def quote(**change):
    return {"cik": CIK, "ticker": "FCTN", "currency": "USD", "price": "20", "kind": "close", "as_of": "2024-08-16",
            "source": "https://example.invalid/quotes/FCTN", "license": LICENSE, **change}


def spec(**top):
    data = json.loads((FIXTURES / "scenarios.json").read_text(encoding="utf-8"))
    return {**data, **top}


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "research.sqlite3"
    with database(path) as connection:
        sync(connection, SecFixture(FIXTURES / "sec" / "initial"), CIK)
        treasury.sync(connection, treasury.TreasuryFixture(RATES), [2024])
    return path


def prepare(db, scenario, as_of=AS_OF):
    with database(db) as connection:
        return codex.prepare(connection, Skills(), CIK, as_of, "screen", spec=scenario, master=MASTER)


def validate(db, prepared, scenario, draft):
    with database(db, read_only=True) as connection:
        return codex.validate(connection, Skills(), CIK, AS_OF, "screen", prepared["research_key"], draft,
                              spec=scenario, master=MASTER)


def priced_draft(prepared, identifier):
    draft = member_draft(prepared)
    draft["findings"].append({"topic": "价格", "kind": "披露", "text": "操作方提供的收盘价已记录来源和数据授权。",
                              "citations": [identifier]})
    return draft


def test_yearly_file_parses_into_rates_by_tenor():
    rows = treasury.parse(YEAR_FILE.read_bytes())
    assert len(rows) == 44 and rows[0]["date"] == "2024-08-01" and rows[-1]["date"] == "2024-10-31"
    assert rows[0]["rates"]["10Y"] == "3.99" and "30YDISPLAY" not in str(rows[0]["rates"])
    assert set(rows[0]["rates"]) >= {"1M", "3M", "1Y", "2Y", "10Y", "30Y"}
    fraction = YEAR_FILE.read_text(encoding="utf-8").replace(
        "<d:BC_2MONTH", '<d:BC_1_5MONTH m:type="Edm.Double">5.50</d:BC_1_5MONTH>\n<d:BC_2MONTH', 1)
    assert treasury.parse(fraction.encode())[0]["rates"]["1.5M"] == "5.50"
    blank = YEAR_FILE.read_text(encoding="utf-8").replace(
        '<d:BC_10YEAR m:type="Edm.Double">3.99</d:BC_10YEAR>', '<d:BC_10YEAR m:type="Edm.Double" m:null="true" />', 1)
    assert "10Y" not in treasury.parse(blank.encode())[0]["rates"]


@pytest.mark.parametrize(("raw", "message"), [
    (b'<?xml version="1.0"?><!DOCTYPE feed [<!ENTITY x "y">]><feed/>', "实体声明"),
    (b"<html><body>Page not found</body></html>", "Atom"),
    (b"not xml", "有效 XML"),
])
def test_unexpected_responses_are_refused(raw, message):
    with pytest.raises(ValueError, match=message):
        treasury.parse(raw)


def test_sync_stores_once_and_counts_revisions(tmp_path, capsys):
    data = ["--data-dir", tmp_path / "data"]
    first = run(capsys, *data, "treasury-sync", "--year", "2024", "--fixture", RATES)
    assert first == {"dataset": "fixture", "years": [2024], "added": 44, "revised": 0, "latest": "2024-10-31"}
    assert run(capsys, *data, "treasury-sync", "--as-of", AS_OF, "--fixture", RATES)["added"] == 0
    revised = tmp_path / "revised"
    revised.mkdir()
    (revised / YEAR_FILE.name).write_text(YEAR_FILE.read_text(encoding="utf-8").replace(
        '<d:BC_10YEAR m:type="Edm.Double">3.99</d:BC_10YEAR>', '<d:BC_10YEAR m:type="Edm.Double">4.01</d:BC_10YEAR>', 1),
        encoding="utf-8")
    assert run(capsys, *data, "treasury-sync", "--year", "2024", "--fixture", revised)["revised"] == 1
    # A year with no saved file is skipped rather than reported as fetched.
    assert run(capsys, *data, "treasury-sync", "--year", "2023", "--fixture", RATES)["years"] == []


def test_ten_year_rate_is_the_latest_published_by_the_cutoff(db):
    with database(db, read_only=True) as connection:
        same_day = treasury.ten_year(connection, AS_OF)
        before_close = treasury.ten_year(connection, "2024-08-19T15:00:00-04:00")
        weekend = treasury.ten_year(connection, "2024-08-18")
        stale = treasury.ten_year(connection, "2024-09-30")
        before_data = treasury.ten_year(connection, "2024-07-01")
    assert same_day["id"] == "Y-2024-08-19-10Y" and same_day["status"] == "ok" and tier(same_day) == 1
    assert same_day["unit"] == "percent" and same_day["source"] == treasury.ARCHIVE.format(year=2024)
    # A curve counts as public at the end of its New York day, so an intraday cutoff reads the day before.
    assert before_close["date"] == "2024-08-16" and weekend["date"] == "2024-08-16"
    assert stale["date"] == "2024-08-30" and stale["status"] == "stale" and stale["ambiguous"]
    assert stale["age_days"] == 31 and "treasury-sync" in stale["reason"]
    assert before_data is None


def test_research_without_a_scenario_file_has_no_market_evidence(db):
    prepared = prepare(db, None)
    evidence = prepared["research"]["evidence"]
    assert "market" not in evidence and "market_status" not in evidence
    assert "evidence.market" not in prepared["instructions"]


def test_a_licensed_quote_and_the_yield_are_citable_evidence(db):
    scenario = spec(quote=quote())
    prepared = prepare(db, scenario)
    evidence = prepared["research"]["evidence"]
    assert evidence["market_status"] == {"quote": "verified", "treasury_10y": "ok"}
    q, y = evidence["market"]
    assert q["id"] == "Q-FCTN-2024-08-16" and q["status"] == "ok" and q["age_days"] == 3 and not q["ambiguous"]
    assert q["value"] == "20" and q["unit"] == "USD/shares" and tier(q) == 3 and q["license"] == LICENSE
    assert y["id"] == "Y-2024-08-19-10Y" and y["value"] == "3.86"
    assert market.INSTRUCTIONS in prepared["instructions"] and "Y- 国债收益率" in prepared["instructions"]
    assert prepared["research"]["valuation"]["quote"]["license"] == LICENSE
    assert market.verified_quote(evidence)["id"] == q["id"]

    draft = priced_draft(prepared, q["id"])
    draft["findings"].append({"topic": "机会成本", "kind": "披露", "text": "研究截止时的 10 年期国债收益率已列出。",
                              "citations": [y["id"]]})
    checked = validate(db, prepared, scenario, draft)
    assert checked["status"] == "valid", checked
    with database(db) as connection:
        codex.save(connection, Skills(), CIK, AS_OF, "screen", prepared["research_key"], draft, spec=scenario,
                   master=MASTER)
        document = show(connection, CIK, AS_OF, "screen", master=MASTER)
    assert document["evidence_audit"]["cited"]["3"] == 1
    text = report.render(document)
    assert "## 市场数据" in text and "报价：已核实；10 年期国债收益率：可用" in text
    assert "〔三级〕" in text and "home.treasury.gov" in text and "价格未核实" not in text


def test_a_stale_quote_cannot_support_price_conclusions(db):
    scenario = spec(quote=quote(as_of="2024-08-09"))
    prepared = prepare(db, scenario)
    evidence = prepared["research"]["evidence"]
    [q] = [row for row in evidence["market"] if row["id"].startswith("Q-")]
    assert evidence["market_status"]["quote"] == "stale" and market.verified_quote(evidence) is None
    assert q["status"] == "stale" and q["code"] == "stale_quote" and q["ambiguous"] and q["age_days"] == 10
    checked = validate(db, prepared, scenario, priced_draft(prepared, q["id"]))
    assert checked["status"] == "invalid" and "无效证据引用" in json.dumps(checked, ensure_ascii=False)
    report_lines = market.render_lines(evidence, escape=str)
    assert "价格未核实：涉及价格的结论不据此判断。" in report_lines


def test_stale_priority_quote_marks_price_fields_unverified(db):
    scenario = spec()
    conservative = scenario["scenarios"][0]
    downside = deepcopy(conservative)
    downside.update(name="下行情景", assumptions=["虚构案例，销量走弱使可持续现金下降。"])
    downside["calc"]["annual_cash_flows"] = [80_000_000] * 3
    downside["calc"]["terminal"]["base_cash_flow"] = 80_000_000
    scenario["scenarios"] = [conservative, downside]
    scenario["priority"] = {"conservative_scenario": conservative["name"], "downside_scenario": downside["name"],
                            "quote": quote(as_of="2024-08-09")}
    evidence = prepare(db, scenario)["research"]
    assessment = evidence["valuation"]["price_assessment"]
    assert assessment["status"] == "price_unverified" and assessment["code"] == "stale_quote"
    assert evidence["evidence"]["market_status"]["quote"] == "stale"
    fresh = deepcopy(scenario)
    fresh["priority"]["quote"] = quote()
    priced = prepare(db, fresh)["research"]
    assert priced["valuation"]["price_assessment"]["quote_status"] == "usable"
    assert priced["evidence"]["market_status"]["quote"] == "verified"


def test_a_quote_without_a_license_stays_out_of_the_evidence(db):
    unlicensed = quote()
    del unlicensed["license"]
    prepared = prepare(db, spec(quote=unlicensed))
    evidence = prepared["research"]["evidence"]
    assert evidence["market_status"] == {"quote": "unlicensed", "treasury_10y": "ok"}
    assert [row["id"] for row in evidence["market"]] == ["Y-2024-08-19-10Y"]
    assert "Q-" not in json.dumps(evidence["market"])
    with pytest.raises(ValueError, match="第三方证据须先记录数据授权"):
        tier({"id": "Q-X", "tier": 3})


def test_a_missing_yield_is_reported_instead_of_guessed(tmp_path):
    path = tmp_path / "research.sqlite3"
    with database(path) as connection:
        sync(connection, SecFixture(FIXTURES / "sec" / "initial"), CIK)
    evidence = prepare(path, spec())["research"]["evidence"]
    assert evidence["market_status"] == {"quote": "missing", "treasury_10y": "missing"}
    assert "market" not in evidence
    assert "价格未核实" in "\n".join(market.render_lines(evidence, escape=str))


@pytest.mark.parametrize(("top", "message"), [
    ({"quote": quote(license="")}, "数据授权"),
    ({"quote": quote(license="x" * 301)}, "数据授权"),
    ({"quote": quote(extra="1")}, "可另附数据授权"),
])
def test_quote_contract_checks_the_license(db, top, message):
    with pytest.raises(ValueError, match=message):
        prepare(db, spec(**top))


def test_top_level_and_priority_quotes_must_be_the_same_quote(db):
    scenario = spec(quote=quote(price="21"))
    conservative = scenario["scenarios"][0]
    downside = deepcopy(conservative)
    downside.update(name="下行情景")
    downside["calc"]["annual_cash_flows"] = [80_000_000] * 3
    scenario["scenarios"] = [conservative, downside]
    scenario["priority"] = {"conservative_scenario": conservative["name"], "downside_scenario": "下行情景",
                            "quote": quote()}
    with pytest.raises(ValueError, match="同一报价"):
        prepare(db, scenario)
    unlicensed = quote()
    del unlicensed["license"]
    scenario["priority"]["quote"] = unlicensed
    scenario["quote"] = quote()
    # The license recorded once applies to the shared quote.
    assert prepare(db, scenario)["research"]["valuation"]["priority"]["quote"]["license"] == LICENSE


def test_doctor_checks_the_treasury_domain(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(treasury.TreasuryHTTP, "get_year", lambda self, year: YEAR_FILE.read_bytes())
    data = ["--data-dir", tmp_path / "data"]
    result = run(capsys, *data, "doctor", "--check-treasury")
    assert result["treasury_connection"] == {"home.treasury.gov": {"status": "ok", "latest": "2024-10-31"}}

    def refused(self, year):
        raise treasury.TreasuryRequestError("http", "HTTP 404")

    monkeypatch.setattr(treasury.TreasuryHTTP, "get_year", refused)
    failed = run(capsys, *data, "doctor", "--check-treasury", code=1)
    assert failed["treasury_connection"]["home.treasury.gov"]["category"] == "http"


def test_treasury_requests_retry_only_what_can_recover(monkeypatch):
    waits = []
    opener = Scripted(refusal(503), TimeoutError("slow"), YEAR_FILE.read_bytes())
    client = treasury.TreasuryHTTP(opener=opener, sleep=waits.append)
    assert client.get_year(2024) == YEAR_FILE.read_bytes() and waits == [1, 2]

    for answer, category, calls in ((refusal(404), "http", 1), (PermissionError("denied"), "permission", 1),
                                    (TimeoutError("slow"), "timeout", 3)):
        opener = Scripted(*[answer] * calls)
        with pytest.raises(treasury.TreasuryRequestError, match="home.treasury.gov") as error:
            treasury.TreasuryHTTP(opener=opener, sleep=lambda _: None).get_year(2024)
        assert error.value.category == category and opener.calls == calls

    monkeypatch.setattr(treasury, "MAX_BYTES", 1024 * 1024)
    with pytest.raises(ValueError, match="财政部响应超过 1 MiB：2024"):
        treasury.TreasuryHTTP(opener=Scripted(b" " * (1024 * 1024 + 1)), sleep=lambda _: None).get_year(2024)


def test_treasury_requests_carry_no_user_identity():
    class Recording:
        def open(self, request, timeout):
            self.request = request
            return io.BytesIO(b"<feed/>")

    opener = Recording()
    treasury.TreasuryHTTP(opener=opener).get_year(2024)
    assert opener.request.get_header("User-agent") == "AI Investment Pantheon"
    assert opener.request.full_url.endswith("/par-yield-curve-rates-2024.xml")


def test_prepare_refreshes_yields_only_for_sec_companies_and_never_offline(db, monkeypatch):
    calls = []
    monkeypatch.setattr(treasury, "sync", lambda *args, **kwargs: calls.append(args) or {"added": 0})

    class Args:
        cik, as_of, cached_only = CIK, "2024-12-31", False

    with database(db) as connection:
        assert cli.refresh_treasury(connection, Args, None) is None
        assert cli.refresh_treasury(connection, Args, {}) is None  # the fixture company is not SEC data
        connection.execute("UPDATE company SET dataset = 'sec' WHERE cik = ?", (CIK,))
        Args.cached_only = True
        assert cli.refresh_treasury(connection, Args, {}) is None
        Args.cached_only, Args.as_of = False, AS_OF
        assert cli.refresh_treasury(connection, Args, {}) is None  # a current yield is already stored
        Args.as_of = "2025-01-03"
        assert cli.refresh_treasury(connection, Args, {}) == {"added": 0}
    assert calls[0][2] == [2024, 2025]
