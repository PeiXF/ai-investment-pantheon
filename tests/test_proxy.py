"""Definitive proxy statements give the Munger master evidence about incentives without changing Buffett's."""

import json
import shutil
from pathlib import Path

from pantheon.cli import main
from pantheon.edgar.filing_text import blocks_from, fetch_filing_text, proxy_blocks
from pantheon.edgar.sec import SecFixture, filing_rows, sync
from pantheon.masters import MASTERS
from pantheon.research import codex, report
from pantheon.research.workflow import show
from pantheon.skills import Skills
from pantheon.storage.db import database
from run_offline import sample_draft

CIK = "9999999999"
AS_OF = "2024-08-19"
PROXY = "9999999999-24-000009"
SEC_FIXTURES = Path(__file__).parent / "fixtures" / "sec"
PROXY_PATH = f"/Archives/edgar/data/{CIK}/{PROXY.replace('-', '')}/proxy2024.htm"
PROXY_DOCUMENT = """
<p>Notice of the 2024 Annual Meeting of Stockholders of Fictional Components Inc.</p>
<h2>Proposal 1: Election of Directors</h2>
<p>The board recommends a vote for each nominee because the nominees bring relevant operating experience.</p>
<h2>Compensation Discussion and Analysis</h2>
<p>Our annual incentive plan pays executives on two performance metrics, revenue growth and operating margin,
each weighted equally, and payouts are capped when results exceed the plan.</p>
<table><tr><td>Revenue growth versus the annual operating plan</td><td>Weighting of one half</td></tr></table>
<p>Long-term incentive awards are performance share units that vest after three years based on return on
invested capital and relative total shareholder return against an industry peer index.</p>
<p>Executives must meet stock ownership guidelines and are subject to a clawback policy, and hedging or pledging
of company shares is prohibited.</p>
<h2>Audit Committee Report</h2>
<p>The audit committee reviewed the audited financial statements with management and the independent auditor.</p>
<h2>Certain Relationships and Related Person Transactions</h2>
<p>The brother of our chief executive officer is employed as a regional sales director, and the audit committee
reviewed this related person transaction under the company policy.</p>
"""


def fixture_with_proxy(tmp_path):
    directory = tmp_path / "sec"
    shutil.copytree(SEC_FIXTURES / "initial", directory)
    submissions = directory / f"CIK{CIK}.json"
    data = json.loads(submissions.read_text(encoding="utf-8"))
    recent = data["filings"]["recent"]
    entry = {"accessionNumber": PROXY, "form": "DEF 14A", "filingDate": "2024-04-10", "reportDate": "",
             "acceptanceDateTime": "2024-04-10T16:05:00Z", "primaryDocument": "proxy2024.htm"}
    for key, value in entry.items():
        recent[key].insert(1, value)
    submissions.write_text(json.dumps(data), encoding="utf-8")
    archive = directory / "archive" / PROXY.replace("-", "")
    archive.mkdir(parents=True)
    (archive / "proxy2024.htm").write_text(PROXY_DOCUMENT, encoding="utf-8")
    return directory


def test_sync_keeps_proxy_statements_without_a_financial_period():
    data = {"accessionNumber": [PROXY], "form": ["DEF 14A"], "filingDate": ["2024-04-10"],
            "reportDate": ["2024-05-15"], "acceptanceDateTime": ["2024-04-10T16:05:00Z"],
            "primaryDocument": ["proxy2024.htm"]}
    [row] = filing_rows(data, cik=CIK, source="/submissions/fixture.json")
    assert (row["form"], row["period_end"], row["items"]) == ("DEF 14A", None, "")
    assert row["source"].endswith("/999999999924000009/proxy2024.htm")


def test_proxy_passages_cover_pay_design_and_related_persons():
    blocks = blocks_from(PROXY_DOCUMENT.encode(), PROXY_PATH, proxy=True)
    sections = {block["section"] for block in blocks}
    assert {"Compensation Discussion and Analysis", "Certain Relationships and Related Person Transactions"} <= sections
    chosen = [block["text"] for block in proxy_blocks(blocks)]
    assert len(chosen) == 4 and all(" | " not in text for text in chosen)
    for phrase in ("performance metrics", "performance share units", "clawback", "related person transaction"):
        assert sum(phrase in text for text in chosen) == 1
    assert not any("audited financial statements" in text for text in chosen)


def test_munger_cites_the_proxy_and_buffett_does_not(tmp_path, capsys):
    fixture = fixture_with_proxy(tmp_path)
    client = SecFixture(fixture)
    skills = Skills()
    assert dict(MASTERS["munger"].evidence) == {"proxy": ("financial", "full"), "peers": ("moat", "full")}
    assert dict(MASTERS["buffett"].evidence) == {"growth": ("full",), "peers": ("moat", "full")}
    with database(tmp_path / "research.sqlite3") as connection:
        sync(connection, client, CIK)
        stored = connection.execute("SELECT form, period_end FROM filing WHERE accession=?", (PROXY,)).fetchone()
        assert (stored["form"], stored["period_end"]) == ("DEF 14A", None)
        plain = fetch_filing_text(connection, client, CIK, AS_OF, "financial")
        assert PROXY not in {row["accession"] for row in plain["sources"]}
        buffett = codex.prepare(connection, skills, CIK, AS_OF, "financial")
        assert not [row for row in buffett["research"]["evidence"]["passages"] if row["form"] == "DEF 14A"]
        assert "代理声明（form 为 DEF 14A）" not in buffett["instructions"]

        fetched = fetch_filing_text(connection, client, CIK, AS_OF, "financial", extras=("proxy",))
        assert [row["role"] for row in fetched["sources"] if row["accession"] == PROXY] == ["primary"]
        munger = codex.prepare(connection, skills, CIK, AS_OF, "financial", master="munger")
        proxy = [row for row in munger["research"]["evidence"]["passages"] if row["form"] == "DEF 14A"]
        assert len(proxy) == 4 and {row["label"] for row in proxy} == {"代理声明"}
        assert "代理声明（form 为 DEF 14A）" in munger["instructions"]
        assert codex.prepare(connection, skills, CIK, AS_OF, "screen", master="munger")["research"]["evidence"][
            "passages"] == []

        draft = {key: value for key, value in sample_draft(munger).items() if key not in ("owner_earnings", "growth_runway")}
        cited = next(row for row in proxy if "performance share units" in row["text"])
        incentives = {"text": "长期激励按投入资本回报和相对股东回报授予，方向与每股长期价值一致。", "citations": [cited["id"]]}
        codex.save(connection, skills, CIK, AS_OF, "financial", munger["research_key"],
                   {**draft, "inversion": None, "incentives": incentives}, master="munger")
        document = show(connection, CIK, AS_OF, "financial", master="munger")
        assert document["settings"]["evidence_sources"] == ["proxy"]
        assert document["incentives"]["citations"] == [cited["id"]]
        assert "缺少有据的激励检验" not in document["quality"]["issues"]
        text = report.render(document)
        assert "## 激励检验" in text and "代理声明" in text

    assert main(["--db", str(tmp_path / "cli.sqlite3"), "sync", CIK, "--fixture", str(fixture)]) == 0
    capsys.readouterr()
    assert main(["--db", str(tmp_path / "cli.sqlite3"), "filing-text", CIK, "--as-of", AS_OF, "--mode", "full",
                 "--master", "munger", "--fixture", str(fixture)]) == 0
    assert PROXY in {row["accession"] for row in json.loads(capsys.readouterr().out)["sources"]}
