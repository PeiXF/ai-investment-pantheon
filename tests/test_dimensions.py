import io
import json
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

from pantheon.cli import main
from pantheon.edgar import dimensions
from pantheon.edgar.facts import filings_at
from pantheon.edgar.filing_text import fetch_filing_text
from pantheon.edgar.sec import SecFixture, sync
from pantheon.research.claims import render_claim, validate_claims
from pantheon.storage.db import SCHEMA_VERSION, database


CIK = "9999999999"
SEC = Path(__file__).parent / "fixtures" / "sec" / "revised"
ANNUAL = "9999999999-24-000001"
QUARTER = "9999999999-24-000004"
CONTROLLERS = {"StatementBusinessSegmentsAxis": "fctn:ControllersMember"}
SERVICES = {"StatementBusinessSegmentsAxis": "fctn:ServicesMember"}
CUSTOMER = {"ConcentrationRiskByBenchmarkAxis": "us-gaap:RevenueFromContractWithCustomerMember",
            "ConcentrationRiskByTypeAxis": "us-gaap:CustomerConcentrationRiskMember",
            "MajorCustomersAxis": "fctn:CustomerAMember"}
AXIS_PREFIX = {"MajorCustomersAxis": "srt", "StatementGeographicalAxis": "srt"}


def context(identifier, start, end, members=None, extra=""):
    explicit = "".join(
        f'<xbrldi:explicitMember dimension="{AXIS_PREFIX.get(axis, "us-gaap")}:{axis}">{member}</xbrldi:explicitMember>'
        for axis, member in (members or {}).items()
    )
    segment = f"<xbrli:segment>{explicit}{extra}</xbrli:segment>" if explicit or extra else ""
    period = (f"<xbrli:instant>{end}</xbrli:instant>" if start is None
              else f"<xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate>")
    return (f'<xbrli:context id="{identifier}"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">'
            f"{CIK}</xbrli:identifier>{segment}</xbrli:entity><xbrli:period>{period}</xbrli:period></xbrli:context>")


def instance(contexts, facts):
    return f"""<?xml version="1.0" encoding="utf-8"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi"
  xmlns:us-gaap="http://fasb.org/us-gaap/2023" xmlns:srt="http://fasb.org/srt/2023"
  xmlns:iso4217="http://www.xbrl.org/2003/iso4217" xmlns:fctn="http://fictional.example/2023"
  xmlns:other="http://other.example/2023" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  {''.join(facts[:2])}
  {''.join(contexts)}
  <xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
  <xbrli:unit id="pure"><xbrli:measure>xbrli:pure</xbrli:measure></xbrli:unit>
  {''.join(facts[2:])}
</xbrli:xbrl>""".encode()


def fact(concept, context_id, value, unit="usd", *, prefix="us-gaap", nil=False):
    if nil:
        return f'<{prefix}:{concept} contextRef="{context_id}" unitRef="{unit}" xsi:nil="true"/>'
    return f'<{prefix}:{concept} contextRef="{context_id}" unitRef="{unit}" decimals="-6">{value}</{prefix}:{concept}>'


FY23, FY22, FY21 = ("2023-01-01", "2023-12-31"), ("2022-01-01", "2022-12-31"), ("2021-01-01", "2021-12-31")
ANNUAL_INSTANCE = instance([
    context("total23", *FY23), context("total22", *FY22),
    context("ctl23", *FY23, CONTROLLERS), context("ctl22", *FY22, CONTROLLERS), context("ctl21", *FY21, CONTROLLERS),
    context("svc23", *FY23, SERVICES), context("svc22", *FY22, SERVICES),
    context("us23", *FY23, {"StatementGeographicalAxis": "country:US"}),
    context("cust23", *FY23, CUSTOMER),
    context("typed23", *FY23, extra='<xbrldi:typedMember dimension="us-gaap:StatementBusinessSegmentsAxis">'
                                    '<fctn:Code>7</fctn:Code></xbrldi:typedMember>'),
    context("other23", *FY23, {"StatementBusinessSegmentsAxis": "fctn:ControllersMember"},
            extra='<xbrldi:explicitMember dimension="other:ChannelAxis">other:RetailMember</xbrldi:explicitMember>'),
    context("assets23", None, "2023-12-31", CONTROLLERS),
], [
    # Facts before their contexts, as instance documents allow.
    fact("Revenues", "ctl23", "600000000"), fact("Revenues", "ctl23", "600000000"),
    fact("Revenues", "total23", "800000000"), fact("Revenues", "total22", "650000000"),
    fact("Revenues", "ctl22", "500000000"), fact("Revenues", "ctl21", "420000000"),
    fact("Revenues", "svc23", "200000000"), fact("Revenues", "svc22", "150000000"),
    fact("OperatingIncomeLoss", "ctl23", "150000000"), fact("OperatingIncomeLoss", "total23", "180000000"),
    fact("Revenues", "us23", "480000000"), fact("ConcentrationRiskPercentage1", "cust23", "0.14", "pure"),
    fact("Revenues", "typed23", "5"), fact("Revenues", "other23", "6"), fact("GrossProfit", "svc23", "", nil=True),
    fact("NetIncomeLoss", "ctl23", "70000000"), fact("Revenues", "ctl23", "1", prefix="fctn"),
    fact("NoncurrentAssets", "assets23", "900000000"),
])
QUARTER_INSTANCE = instance([
    context("q3", "2024-07-01", "2024-09-30", CONTROLLERS), context("q3prior", "2023-07-01", "2023-09-30", CONTROLLERS),
    context("ytd", "2024-01-01", "2024-09-30", CONTROLLERS),
], [fact("Revenues", "q3", "160000000"), fact("Revenues", "q3prior", "140000000"), fact("Revenues", "ytd", "470000000")])


@pytest.fixture
def sec(tmp_path):
    directory = tmp_path / "sec"
    shutil.copytree(SEC, directory)
    annual = directory / "archive" / ANNUAL.replace("-", "")
    quarter = directory / "archive" / QUARTER.replace("-", "")
    for folder in (annual, quarter):
        folder.mkdir(parents=True)
    (annual / "sample2023.htm").write_text("<p>Item 1. Business. Fictional Components sells factory controllers.</p>")
    (annual / "sample2023_htm.xml").write_bytes(ANNUAL_INSTANCE)
    (quarter / "sampleq3.htm").write_text("<p>Management's Discussion. Operating activities improved this quarter.</p>")
    # The quarterly report has no inline-XBRL extract, so its instance is found through the filing index.
    (quarter / f"{QUARTER}-index.htm").write_text(
        '<table><tr><td>6</td><td>XBRL INSTANCE DOCUMENT</td><td><a href="fctn-20240930.xml">fctn-20240930.xml</a>'
        "</td><td>EX-101.INS</td><td>1000</td></tr></table>")
    (quarter / "fctn-20240930.xml").write_bytes(QUARTER_INSTANCE)
    return directory


def stored(connection):
    return [dict(row) for row in connection.execute("SELECT * FROM dimension_fact ORDER BY concept, members, end")]


def test_parses_whitelisted_dimensions_and_skips_typed_unlisted_nil_and_duplicates():
    rows = dimensions.parse_instance(ANNUAL_INSTANCE)
    members = [json.loads(row["members"]) for row in rows]
    assert {row["value"] for row in rows} == {"600000000", "800000000", "650000000", "500000000", "420000000",
                                             "200000000", "150000000", "480000000", "0.14", "900000000"}
    assert sum(row["concept"] == "Revenues" and row["value"] == "600000000" for row in rows) == 1
    assert CUSTOMER in members and {"StatementGeographicalAxis": "country:US"} in members
    concentration = next(row for row in rows if row["concept"] == "ConcentrationRiskPercentage1")
    assert concentration["unit"] == "pure" and len(json.loads(concentration["members"])) == 3
    # Consolidated totals are kept only for revenue, as the denominator of segment shares.
    assert not any(row["concept"] == "OperatingIncomeLoss" and row["members"] == "{}" for row in rows)
    assert not any(row["value"] in {"5", "6", "1", "70000000"} for row in rows)


@pytest.mark.parametrize("payload", [
    b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>',
    b'<?xml version="1.0"?><x><!ENTITY b "b"></x>',
])
def test_rejects_entity_declarations_before_parsing(payload):
    with pytest.raises(ValueError, match="DOCTYPE"):
        dimensions.parse_instance(payload)


def test_fetch_stores_instances_and_snapshot_respects_filing_visibility(tmp_path, sec):
    client = SecFixture(sec)
    with database(tmp_path / "dims.sqlite3") as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        sync(connection, client, CIK)
        early = fetch_filing_text(connection, client, CIK, "2024-02-19", "full")
        assert early["dimensions"]["sources"] == [] and not stored(connection)
        result = fetch_filing_text(connection, client, CIK, "2024-11-05", "full")
        sources = {row["accession"]: row for row in result["dimensions"]["sources"]}
        assert sources[ANNUAL]["source"].endswith("/sample2023_htm.xml") and sources[ANNUAL]["status"] == "loaded"
        assert sources[QUARTER]["source"].endswith("/fctn-20240930.xml") and sources[QUARTER]["facts"] == 3
        assert "dimensions" not in fetch_filing_text(connection, client, CIK, "2024-11-05", "screen")

        snapshot = dimensions.snapshot(connection, CIK, filings_at(connection, CIK, "2024-11-05"))
        assert dimensions.snapshot(connection, CIK, filings_at(connection, CIK, "2024-02-19")) == []
        assert dimensions.snapshot(connection, CIK, filings_at(connection, CIK, "2024-02-20")) != []

    annual = [row for row in snapshot if row["accession"] == ANNUAL]
    quarter = [row for row in snapshot if row["accession"] == QUARTER]
    assert all(row["id"].startswith("D-") and row["available_at"].startswith("2024-02-20") for row in annual)
    assert {row["end"] for row in annual} == {"2023-12-31", "2022-12-31"}
    assert {(row["start"], row["value"]) for row in quarter} == {("2024-07-01", "160000000"), ("2023-07-01", "140000000")}
    assert next(row for row in annual if row["category"] == "concentration")["label"] == (
        "10-K XBRL · 集中度基准 Revenue From Contract With Customer · 集中度类型 Customer Concentration Risk · "
        "主要客户 Customer A")
    assert {row["category"] for row in annual} == {"total", "segments", "geographic", "concentration"}
    assert annual[0]["category"] == "concentration" or annual[0]["tag"] == "ConcentrationRiskPercentage1"


def test_late_partial_annual_amendment_replaces_only_its_contexts_and_keeps_newer_quarter(tmp_path, sec):
    amendment = "9999999999-24-000007"
    relative = amendment.replace("-", "") + "/amended.htm"
    document = sec / "archive" / relative
    document.parent.mkdir()
    document.write_text("<h2>Item 8. Financial Statements and Supplementary Data</h2>"
                        "<p>This Amendment restates annual segment revenue for factory controllers.</p>")
    document.with_name("amended_htm.xml").write_bytes(instance(
        [context("ctl23", *FY23, CONTROLLERS)], [fact("Revenues", "ctl23", "601000000")],
    ))
    earlier_year_amendment = "9999999999-24-000008"
    client = SecFixture(sec)
    with database(tmp_path / "amended-dimensions.sqlite3") as connection:
        sync(connection, client, CIK)
        with connection:
            for accession, period, availability in (
                (amendment, FY23[1], "2024-11-06T15:00:00+00:00"),
                (earlier_year_amendment, FY22[1], "2024-11-07T15:00:00+00:00"),
            ):
                source = f"https://www.sec.gov/Archives/edgar/data/{CIK}/{accession.replace('-', '')}/amended.htm"
                connection.execute(
                    """INSERT INTO filing (cik, accession, form, filed, period_end, accepted_at, available_at,
                                           source, submissions_source, fetched_at)
                       SELECT cik, ?, '10-K/A', ?, ?, ?, ?, ?, submissions_source, fetched_at
                       FROM filing WHERE cik=? AND accession=?""",
                    (accession, availability[:10], period, availability, availability, source, CIK, ANNUAL),
                )
        fetched = fetch_filing_text(connection, client, CIK, "2024-11-08", "full")
        assert {row["accession"] for row in fetched["dimensions"]["sources"]} == {amendment, ANNUAL, QUARTER}

        before = dimensions.snapshot(connection, CIK, filings_at(connection, CIK, "2024-11-05"))
        after = dimensions.snapshot(connection, CIK, filings_at(connection, CIK, "2024-11-08"))
    assert any(row["value"] == "600000000" and row["accession"] == ANNUAL for row in before)
    assert all(row["value"] != "600000000" for row in after)
    assert any(row["value"] == "601000000" and row["accession"] == amendment for row in after)
    assert any(row["value"] == "200000000" and row["accession"] == ANNUAL for row in after)
    assert any(row["value"] == "160000000" and row["accession"] == QUARTER for row in after)
    assert {row["accession"] for row in before} == {ANNUAL, QUARTER}


def test_definitive_misses_are_recorded_and_not_requested_again(tmp_path, sec):
    (sec / "archive" / ANNUAL.replace("-", "") / "sample2023_htm.xml").unlink()

    class Counting(SecFixture):
        requests = []

        def get_archive(self, path):
            self.requests.append(path)
            return super().get_archive(path)

        def get_instance(self, path):
            self.requests.append(path)
            return super().get_instance(path)

    client = Counting(sec)

    def instance_requests():
        return [path for path in client.requests if path.endswith((".xml", f"{ANNUAL}-index.htm"))]

    with database(tmp_path / "miss.sqlite3") as connection:
        sync(connection, client, CIK)
        first = fetch_filing_text(connection, client, CIK, "2024-11-05", "financial")
        status = {row["accession"]: row["status"] for row in first["dimensions"]["sources"]}
        assert status == {ANNUAL: "absent", QUARTER: "loaded"} and not first["dimensions"]["unavailable"]
        count = len(instance_requests())
        fetch_filing_text(connection, client, CIK, "2024-11-05", "financial")
        assert len(instance_requests()) == count
        fetch_filing_text(connection, client, CIK, "2024-11-05", "financial", refresh=True)
        assert len(instance_requests()) > count


def test_schema_v4_database_migrates_to_current(tmp_path):
    path = tmp_path / "old.sqlite3"
    with database(path):
        pass
    raw = sqlite3.connect(path)
    raw.executescript("DROP INDEX research_scope; DROP INDEX memo_scope; "
                      "ALTER TABLE research_attempt DROP COLUMN master; ALTER TABLE memo DROP COLUMN master; "
                      "ALTER TABLE research_job DROP COLUMN master; "
                      "DROP TABLE dimension_fact; DROP TABLE dimension_instance; "
                      "ALTER TABLE research_attempt DROP COLUMN rejected_draft; PRAGMA user_version = 4;")
    raw.close()
    with database(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        columns = {row[1] for row in connection.execute("PRAGMA table_info(research_attempt)")}
        assert {"rejected_draft", "master"} <= columns
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"dimension_fact", "dimension_instance", "filing_text"} <= tables


def segment_evidence():
    base = {"accession": ANNUAL, "taxonomy": "us-gaap", "unit": "USD", "kind": "annual", "ambiguous": False}
    rows = [
        {"id": "D-ctl23", "tag": "Revenues", "start": FY23[0], "end": FY23[1], "value": "600000000", "members": CONTROLLERS},
        {"id": "D-ctl22", "tag": "Revenues", "start": FY22[0], "end": FY22[1], "value": "500000000", "members": CONTROLLERS},
        {"id": "D-svc22", "tag": "Revenues", "start": FY22[0], "end": FY22[1], "value": "150000000", "members": SERVICES},
        {"id": "D-total23", "tag": "Revenues", "start": FY23[0], "end": FY23[1], "value": "800000000", "members": {}},
        {"id": "D-oi23", "tag": "OperatingIncomeLoss", "start": FY23[0], "end": FY23[1], "value": "150000000",
         "members": CONTROLLERS},
        {"id": "D-cust23", "tag": "ConcentrationRiskPercentage1", "start": FY23[0], "end": FY23[1], "value": "0.14",
         "members": CUSTOMER, "unit": "pure"},
    ]
    evidence = {row["id"]: {**base, **row} for row in rows}
    evidence["O-rev23"] = {**base, "id": "O-rev23", "tag": "RevenueFromContractWithCustomerExcludingAssessedTax",
                           "start": FY23[0], "end": FY23[1], "value": "800000000"}
    evidence["O-rev23-other"] = {**evidence["O-rev23"], "id": "O-rev23-other", "accession": QUARTER}
    return evidence


def claim(operation, evidence_id, comparison_id, evidence):
    row = evidence[evidence_id]
    return {"operation": operation, "evidence_id": evidence_id, "metric": row["tag"], "unit": row["unit"],
            "start": row["start"], "end": row["end"], "value": row["value"], "comparison_id": comparison_id}


def test_dimension_claims_require_matching_members_and_share_uses_same_filing_revenue():
    evidence = segment_evidence()
    share, yoy, margin, value = validate_claims([
        claim("share", "D-ctl23", "D-total23", evidence), claim("yoy", "D-ctl23", "D-ctl22", evidence),
        claim("operating_margin", "D-oi23", "D-ctl23", evidence), claim("value", "D-cust23", None, evidence),
    ], evidence)
    assert share["result"] == "75.00" and yoy["result"] == "20.00" and margin["result"] == "25.00"
    assert validate_claims([claim("share", "D-ctl23", "O-rev23", evidence)], evidence)[0]["result"] == "75.00"
    assert render_claim(share) == ("2023-01-01 至 2023-12-31，营收（分部 Controllers）占合并营收 75.00%"
                                   "（600,000,000 美元 ÷ 合并营收 800,000,000 美元）。")
    assert render_claim(value).endswith("集中度占比（集中度基准 Revenue From Contract With Customer · 集中度类型 "
                                        "Customer Concentration Risk · 主要客户 Customer A）为 14%。")

    for bad, message in [
        (claim("yoy", "D-ctl23", "D-svc22", evidence), "维度和成员"),
        (claim("yoy", "D-total23", "O-rev23", evidence), "维度和成员"),
        (claim("operating_margin", "D-oi23", "O-rev23", evidence), "维度和成员"),
        (claim("share", "D-ctl23", "O-rev23-other", evidence), "同一申报"),
        (claim("share", "D-ctl23", "D-ctl22", evidence), "同一申报"),
        (claim("share", "D-total23", "O-rev23", evidence), "同一申报"),
    ]:
        with pytest.raises(ValueError, match=message):
            validate_claims([bad], evidence)


def test_codex_research_carries_segment_facts_and_renders_checked_share(tmp_path, sec, monkeypatch, capsys):
    data = tmp_path / "app-data"

    def cli(*args, draft=None, markdown=False):
        if draft is not None:
            monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(draft, ensure_ascii=False)))
        code = main(["--data-dir", str(data), *map(str, args)])
        output = capsys.readouterr()
        assert code == 0, output.err
        return output.out if markdown else json.loads(output.out)

    scope = (CIK, "--as-of", "2024-11-05")
    cli("sync", CIK, "--fixture", sec)
    cli("filing-text", *scope, "--fixture", sec)
    screen = cli("codex-prepare", *scope, "--mode", "screen", "--cached-only")
    assert "segment_facts" not in screen["research"]["evidence"] and "D- 开头" not in screen["instructions"]
    prepared = cli("codex-prepare", *scope, "--mode", "financial", "--cached-only")
    assert prepared["draft_version"] == 5 and "operation=share" in prepared["instructions"]
    facts = prepared["research"]["evidence"]["segment_facts"]
    segment = next(row for row in facts if row["members"] == CONTROLLERS and row["end"] == "2023-12-31"
                   and row["tag"] == "Revenues")
    total = next(row for row in facts if row["members"] == {} and row["end"] == "2023-12-31")
    filing = prepared["research"]["evidence"]["filings"][0]["id"]
    draft = {
        "status": "等待", "claims": [claim("share", segment["id"], total["id"], {row["id"]: row for row in facts})],
        "findings": [{"topic": "分部结构", "kind": "推断", "text": "控制器分部贡献了大部分营收。", "citations": [segment["id"]]},
                     {"topic": "申报", "kind": "披露", "text": "年报已入库。", "citations": [filing]}],
        "next_evidence": ["核对服务分部的续约"], "business_check": None, "owner_earnings": None, "growth_runway": None,
        "text_figures": [],
        "judgment": {"summary": "营收集中在控制器分部。", "confidence": "低", "thesis": None, "counterevidence": None,
                     "falsification": None, "priority_gap": None, "change": None},
    }
    cli("codex-save", *scope, "--mode", "financial", "--research-key", prepared["research_key"], draft=draft)
    report = cli("show", *scope, "--mode", "financial", "--codex", "--format", "markdown", markdown=True)
    assert "营收（分部 Controllers）占合并营收 75.00%" in report
    assert "[10-K XBRL · 分部 Controllers](<https://www.sec.gov/Archives/edgar/data/9999999999/" in report
