"""Peer comparison (N-): the peer list saved before research, and the values read for every peer at the cutoff."""

import json
import re
from pathlib import Path

import pytest

from annual_reports import add_annual_report, add_company, annual, instant
from pantheon.cli import main
from pantheon.common import canonical
from pantheon.edgar import industry
from pantheon.edgar.filing_text import competition_passages
from pantheon.edgar.sec import COMPANY_TICKERS_PATH, FRAME_PATH, LISTING_PATH, SecRequestError
from pantheon.finance import peers as comparison
from pantheon.research import codex, marks, peers, report
from pantheon.research.draft import DraftValidationError
from pantheon.research.evidence import tier
from pantheon.research.workflow import PEERS_INSTRUCTIONS
from pantheon.skills import Skills
from pantheon.storage.db import database

TARGET = "0000000101"
AS_OF = "2025-03-31"
CUTOFF = "2025-04-01T03:59:59.999999+00:00"
ACCESSION = "0000000101-24-000005"
PASSAGE = ("We compete with Steel Dynamics, Inc., Rival Metals Corporation and POSCO, among others, on price, "
           "quality and delivery.")
YEARS = range(2019, 2025)


def margins(*values):
    return dict(zip(YEARS, values))


def facts(year, revenue, margin, *, start=None, end=None, opening=False):
    start, end = start or f"{year}-01-01", end or f"{year}-12-31"
    rows = [("us-gaap", "Revenues", "USD", start, end, "annual", revenue),
            ("us-gaap", "OperatingIncomeLoss", "USD", start, end, "annual", int(revenue * margin)),
            ("us-gaap", "GrossProfit", "USD", start, end, "annual", int(revenue * (margin + 0.15))),
            instant("Assets", revenue, end)]
    if opening:
        rows.append(instant("Assets", revenue, f"{int(end[:4]) - 1}{end[4:]}"))
    return rows


def seed_company(connection, cik, name, sic, revenue, by_year, *, june=False, late=()):
    """Annual reports with a flat revenue and the given margins; `late` years are filed after the cutoff."""
    add_company(connection, cik, name=name, ticker=name[:4].upper(), sic=sic)
    for index, (year, margin) in enumerate(sorted(by_year.items())):
        if june:
            rows = facts(year, revenue, margin, start=f"{year - 1}-07-01", end=f"{year}-06-30", opening=not index)
            filed = f"{year}-08-15"
        else:
            rows = facts(year, revenue, margin, opening=not index)
            filed = "2025-05-01" if year in late else f"{year + 1}-02-15"
        add_annual_report(connection, cik, f"{cik}-{year % 100:02d}-{index:06d}", year, rows, filed=filed)


def cache_annual_text(connection, cik, accession, blocks):
    document = {"source": f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/10k.htm",
                "document": "10k.htm", "sha256": "0" * 64, "parser_version": 2,
                "blocks": [{"section": section, "locator": f"段落 {index + 1}", "anchor": "", "text": text}
                           for index, (section, text) in enumerate(blocks)]}
    connection.execute("INSERT INTO filing_text (cik, accession, documents, complete, fetched_at) VALUES (?, ?, ?, 1, ?)",
                       (cik, accession, canonical({"primary": document}), "2025-03-01T00:00:00+00:00"))


ANNUAL_BLOCKS = [
    ("Item 1. Business", "We make flat-rolled steel for automotive and construction customers."),
    ("Item 1. Business", "Competition"),
    ("Item 1. Business", PASSAGE),
    ("Item 1. Business", "Our plants run near capacity."),
    ("Item 1A. Risk Factors", "Imports compete on price when the dollar is strong."),
]


@pytest.fixture
def market(tmp_path):
    """A steel company, two competitors it names, SIC peers and one SIC peer whose latest 10-K came after the cutoff."""
    path = tmp_path / "peers.sqlite3"
    with database(path) as connection:
        seed_company(connection, TARGET, "Target Steel", "3312", 10_000_000_000,
                     margins(0.05, 0.06, 0.08, 0.09, 0.10, 0.12))
        cache_annual_text(connection, TARGET, ACCESSION, ANNUAL_BLOCKS)
        seed_company(connection, "0000000201", "Steel Dynamics Inc", "3312", 9_000_000_000,
                     margins(0.04, 0.05, 0.06, 0.07, 0.08, 0.10))
        seed_company(connection, "0000000202", "Rival Metals Corp", "3312", 4_000_000_000,
                     margins(0.10, 0.09, 0.08, 0.07, 0.06, 0.05), june=True)
        seed_company(connection, "0000000301", "Alpha Steel", "3312", 9_000_000_000,
                     margins(0.02, 0.03, 0.04, 0.05, 0.06, 0.08))
        seed_company(connection, "0000000302", "Beta Steel", "3312", 12_000_000_000,
                     margins(0.08, 0.07, 0.06, 0.05, 0.04, 0.03))
        seed_company(connection, "0000000303", "Gamma Steel", "3312", 5_000_000_000,
                     margins(0.06, 0.05, 0.07, 0.04, 0.09, 0.20), late=(2024,))
        connection.commit()
    return path


class FakeSec:
    """The SEC company directory, SIC listings and revenue frames, counting every request."""

    dataset = "fixture"

    def __init__(self, listings, frames):
        self.listings, self.frames, self.requests = listings, frames, []

    def get(self, path):
        self.requests.append(path)
        if path == COMPANY_TICKERS_PATH:
            names = {"0000000101": ("TGT", "TARGET STEEL"), "0000000201": ("STLD", "STEEL DYNAMICS INC"),
                     "0000000202": ("RVM", "RIVAL METALS CORP")}
            return {str(index): {"cik_str": int(cik), "ticker": ticker, "title": title}
                    for index, (cik, (ticker, title)) in enumerate(names.items())}
        frame = FRAME_PATH.fullmatch(path)
        rows = self.frames.get((frame[1], frame[2]))
        if rows is None:
            raise SecRequestError("https://data.sec.gov" + path, "http", "HTTP 404")
        default = f"{frame[2][2:]}-12-31"
        return {"data": [{"cik": int(cik), "val": value[0] if isinstance(value, tuple) else value,
                          "end": value[1] if isinstance(value, tuple) else default, "accn": "x",
                          "entityName": f"Co {cik}"} for cik, value in rows.items()]}

    def get_listing(self, path):
        self.requests.append(path)
        sic, start = LISTING_PATH.fullmatch(path).groups()
        ciks = self.listings.get(sic, [])[int(start):int(start) + industry.PAGE_SIZE]
        entries = "".join(f"<entry><title>COMPANY {cik}</title><content><company-info><cik>{cik}</cik>"
                          f"<name>COMPANY {cik}</name></company-info></content></entry>" for cik in ciks)
        return f"<feed>{entries}</feed>".encode()


def sec(**listings):
    # 0000000306 is a twentieth of the target's size and 0000000308's latest value ended in mid-2023: neither is
    # eligible. Gamma's 2023 value ends a year before the target's year, as a report not yet filed leaves it.
    frames = {("Revenues", "CY2024"): {"0000000101": 10_000_000_000, "0000000201": 9_000_000_000,
                                       "0000000301": 9_000_000_000, "0000000302": 12_000_000_000,
                                       "0000000304": 10_500_000_000, "0000000999": 10_000_000_000,
                                       "0000000306": 500_000_000},
              ("RevenueFromContractWithCustomerExcludingAssessedTax", "CY2024"): {"0000000305": 11_000_000_000},
              ("Revenues", "CY2023"): {"0000000303": 5_000_000_000, "0000000301": 1,
                                       "0000000308": (10_000_000_000, "2023-06-30")}}
    default = {"3312": ["0000000101", "0000000201", "0000000301", "0000000302", "0000000303", "0000000304",
                        "0000000305", "0000000306", "0000000307", "0000000308"]}
    return FakeSec({**default, **listings}, frames)


def synced(failing=()):
    def sync_company(connection, client, cik):
        if cik in failing:
            raise SecRequestError("https://data.sec.gov/submissions/x.json", "http", "HTTP 503")
        if not connection.execute("SELECT 1 FROM company WHERE cik = ?", (cik,)).fetchone():
            add_company(connection, cik, name=f"Synced {cik}", ticker="SYNC", sic="3312")
            connection.commit()
    return sync_company


NAMED = {"competitors": [{"name": "Steel Dynamics, Inc.", "passage": None, "cik": None},
                         {"name": "Rival Metals", "passage": None},
                         {"name": "POSCO", "passage": None}]}


def named(prepared, competitors=NAMED["competitors"]):
    passage = next(row["id"] for row in prepared["passages"] if row["text"] == PASSAGE)
    return {"competitors": [{**item, "passage": item["passage"] or passage} for item in competitors]}


def save_peers(path, client=None, *, failing=("0000000304",)):
    with database(path) as connection:
        prepared = peers.prepare(connection, None, TARGET, AS_OF)
        return prepared, peers.save(connection, client or sec(), prepared, named(prepared),
                                    sync_company=synced(failing), today="2025-04-02")


# SEC listings ------------------------------------------------------------------------------------------------------

def test_listing_pages_yield_companies_from_atom_entries_or_company_links():
    atom = (b"<feed><title>SIC 3312</title><entry><title>ACME STEEL &amp; CO</title><link href='x?CIK=0000000005'/>"
            b"<content><company-info><cik>0000000005</cik><name>ACME STEEL &amp; CO</name></company-info></content>"
            b"</entry><entry><title>LINK ONLY</title><link href='/cgi-bin/browse-edgar?CIK=77&amp;x=1'/></entry></feed>")
    assert industry.parse_listing(atom) == [{"cik": "0000000005", "name": "ACME STEEL & CO"},
                                            {"cik": "0000000077", "name": "LINK ONLY"}]
    page = b"<table><a href='/cgi-bin/browse-edgar?action=getcompany&CIK=0000000009'>9</a></table>"
    assert industry.parse_listing(page) == [{"cik": "0000000009", "name": ""}]
    assert industry.parse_listing(b"<html>No matching companies</html>") == []
    # Fiscal years are filed under the calendar year they mostly cover, as SEC frames align them.
    assert industry.frame_period("2024-01-29", "2025-01-26") == "CY2024"
    assert industry.frame_period("2023-07-01", "2024-06-30") == "CY2023"


def test_sic_peers_are_ranked_by_revenue_and_lists_are_cached_by_date(market):
    client = sec()
    with database(market) as connection:
        chosen = industry.choose(connection, client, sic="3312", start="2024-01-01", end="2024-12-31",
                                 target_revenue="10000000000", excluded={TARGET, "0000000201"}, today="2025-04-02",
                                 limit=4)
        # 10.5bn, 11bn (another revenue tag), 9bn and 12bn sit nearest 10bn; Gamma's 5bn comes from the year before,
        # 0000000307 has no frame revenue and 0000000999 is not in the SIC listing.
        assert [row["cik"] for row in chosen["selected"]] == ["0000000304", "0000000305", "0000000301", "0000000302"]
        assert chosen["selected"][1]["frame_tag"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
        assert chosen["candidates"] == 5 and chosen["listed"] == 10 and not chosen["widened"]
        assert (chosen["outside_size_band"], chosen["stale"], chosen["size_ratio"]) == (1, 1, 10)
        assert "1/10 到 10 倍" in chosen["method"]
        assert (chosen["period"], chosen["fallback_period"]) == ("CY2024", "CY2023")
        assert "frames 是各公司最后一次申报的数值" in chosen["method"]
        requests = len(client.requests)
        again = industry.choose(connection, client, sic="3312", start="2024-01-01", end="2024-12-31",
                                target_revenue="10000000000", excluded={TARGET}, today="2025-04-02")
        assert len(client.requests) == requests and again["candidates"] == 6
        industry.choose(connection, client, sic="3312", start="2024-01-01", end="2024-12-31",
                        target_revenue="10000000000", excluded={TARGET}, today="2025-04-03")
        assert len(client.requests) > requests


def test_too_few_sic_candidates_widen_the_search_to_the_three_digit_group(market):
    # Five companies in 3312 have frame revenue, but one is too small and one stale, so the search widens.
    client = sec(**{"3312": ["0000000301", "0000000302", "0000000303", "0000000306", "0000000308"],
                    "3317": ["0000000304", "0000000305"]})
    with database(market) as connection:
        chosen = industry.choose(connection, client, sic="3312", start="2024-01-01", end="2024-12-31",
                                 target_revenue="10000000000", excluded={TARGET}, today="2025-04-02")
    assert chosen["widened"] and chosen["codes"] == [f"331{digit}" for digit in range(10)]
    assert (chosen["outside_size_band"], chosen["stale"]) == (1, 1)
    assert {row["cik"]: row["sic"] for row in chosen["selected"]} == {
        "0000000304": "3317", "0000000305": "3317", "0000000301": "3312", "0000000302": "3312", "0000000303": "3312"}


# The named competitors ---------------------------------------------------------------------------------------------

def test_competition_passages_prefer_paragraphs_that_name_competitors(market):
    with database(market) as connection:
        filing = connection.execute("SELECT * FROM filing WHERE accession = ?", (ACCESSION,)).fetchone()
        passages = competition_passages(connection, TARGET, dict(filing))
    assert [passage["text"] for passage in passages] == [PASSAGE, ANNUAL_BLOCKS[4][1]]
    assert all(passage["id"].startswith("T-") and tier(passage) == 1 for passage in passages)


def test_the_named_list_must_quote_its_passage_before_anything_is_downloaded(market):
    client = sec()
    with database(market) as connection:
        prepared = peers.prepare(connection, None, TARGET, AS_OF)
        assert prepared["annual"]["accession"] == ACCESSION and "征得用户同意" in prepared["download_notice"]
        passage = prepared["passages"][0]["id"]
        wrong = {"competitors": [{"name": "Nucor", "passage": passage}, {"name": "Imports", "passage": "T-missing"},
                                 {"name": "posco", "passage": passage}, {"name": "POSCO", "passage": passage, "cik": "x"}]}
        result = peers.save(connection, client, prepared, wrong, sync_company=synced())
        assert result["status"] == "invalid" and client.requests == []
        assert [issue["path"] for issue in result["issues"]] == [
            "competitors[0].name", "competitors[1].passage", "competitors[3].cik", "competitors[3].name"]
        assert "没有出现在" in result["issues"][0]["message"] and "重复" in result["issues"][3]["message"]
        assert peers.check_named(prepared, {"competitors": [{"name": "rival  METALS corporation", "passage": passage}]}) == []
        assert peers.check_named(prepared, {"peers": []})[0]["path"] == ""
        stale = {**prepared, "fingerprint": "changed"}
        assert peers.save(connection, client, stale, named(prepared), sync_company=synced())["status"] == "stale"


def test_saving_resolves_named_competitors_and_adds_sic_peers(market):
    client = sec()
    _, result = save_peers(market, client)
    assert result["status"] == "saved" and result["named"] == 3 and result["sic"] == 5
    by_name = {row["name_in_filing"] or row["cik"]: row for row in result["peers"]}
    assert by_name["Steel Dynamics, Inc."]["cik"] == "0000000201" and by_name["Steel Dynamics, Inc."]["status"] == "synced"
    assert by_name["Rival Metals"]["cik"] == "0000000202"
    assert by_name["POSCO"]["status"] == "no_sec_data" and "私营或境外" in by_name["POSCO"]["reason"]
    assert by_name["0000000304"]["status"] == "sync_failed" and "HTTP 503" in by_name["0000000304"]["reason"]
    # Named competitors take no SIC places: Steel Dynamics is not chosen twice.
    assert [row["cik"] for row in result["peers"] if row["source"] == "sic"] == [
        "0000000304", "0000000305", "0000000301", "0000000302", "0000000303"]
    with database(market) as connection:
        document = json.loads(connection.execute("SELECT document FROM peer_set").fetchone()["document"])
    assert document["as_of"] == CUTOFF and document["annual"]["accession"] == ACCESSION
    assert [passage["text"] for passage in document["passages"]] == [PASSAGE]


# The comparison at the cutoff --------------------------------------------------------------------------------------

def test_peers_are_compared_in_the_nearest_fiscal_year_filed_before_the_cutoff(market):
    save_peers(market)
    with database(market) as connection:
        summary, *rows = comparison.records(connection, TARGET, CUTOFF)
    assert summary["kind"] == "peer_comparison" and summary["status"] == "ok" and summary["id"].startswith("N-")
    assert tier(summary) == 1 and summary["fiscal_year_end"] == "2024-12-31"
    by_cik = {row["peer_cik"]: row for row in rows if row.get("peer_cik")}
    # Rival's June year is six months off; Gamma's 2024 report came after the cutoff, so its 2023 year is used.
    assert by_cik["0000000202"]["fiscal_year_end"] == "2024-06-30" and by_cik["0000000202"]["period_flag"]
    assert by_cik["0000000303"]["fiscal_year_end"] == "2023-12-31" and by_cik["0000000303"]["period_gap_days"] == -366
    assert by_cik["0000000303"]["metrics"]["margin"] == "0.090000"
    assert not by_cik["0000000201"]["period_flag"] and by_cik["0000000201"]["source_label"] == "年报点名"
    assert by_cik["0000000304"]["status"] == "no_sec_data"
    # Synced but without any 10-K, as a foreign issuer filing 20-F would be.
    assert by_cik["0000000305"]["status"] == "missing" and by_cik["0000000305"]["code"] == "no_10k"
    assert "20-F" in by_cik["0000000305"]["reason"] and summary["stale_peers"] == []
    posco = next(row for row in rows if row.get("name_in_filing") == "POSCO")
    assert posco["status"] == "no_sec_data" and posco["passage"].startswith("T-")
    margin = summary["comparisons"]["margin"]
    # Peers' margins: 10%, 5%, 8%, 3% and Gamma's 9%; the company's 12% ranks first of six.
    assert margin["target"] == "0.120000" and margin["median"] == "0.080000" and (margin["rank"], margin["of"]) == (1, 6)
    assert summary["comparisons"]["revenue_growth"]["target"] == "0.000000"
    assert summary["comparisons"]["asset_return"]["target"] == "0.120000"
    assert summary["comparisons"]["gross_margin"]["median"] == "0.230000"
    # Steel Dynamics, Alpha and Gamma at their own highs, Rival and Beta at their lows: the median peer is high.
    assert summary["industry_position"] == {"range_position": "1.000000", "position": "high",
                                            "position_label": "高位", "peers": 5}
    assert summary["list_revenue_share"] == "0.204082" and "名单不等于行业" in summary["reason"]
    assert summary["by_source"] == {"named": 2, "sic": 3} and summary["period_flags"] == ["0000000202", "0000000303"]
    assert [passage["text"] for passage in summary["passages"]] == [PASSAGE]


def test_peers_far_from_the_period_or_without_revenue_are_listed_but_not_compared(market):
    save_peers(market)
    with database(market) as connection:
        # Old Steel stopped filing after its 2022 report; New Steel's only 10-K reports no revenue.
        seed_company(connection, "0000000401", "Old Steel", "3312", 8_000_000_000, {2021: 0.07, 2022: 0.08})
        add_company(connection, "0000000402", name="New Steel", ticker="NEW", sic="3312")
        add_annual_report(connection, "0000000402", "0000000402-24-000001", 2023,
                          [instant("Assets", 1_000_000_000, "2023-12-31")])
        row = connection.execute("SELECT id, document FROM peer_set").fetchone()
        document = json.loads(row["document"])
        document["peers"] += [{"source": "sic", "cik": cik, "name": name, "status": "synced", "reason": None,
                               "sic": "3312"} for cik, name in (("0000000401", "Old Steel"), ("0000000402", "New Steel"))]
        connection.execute("UPDATE peer_set SET document = ? WHERE id = ?", (canonical(document), row["id"]))
        connection.commit()
        summary, *rows = comparison.records(connection, TARGET, CUTOFF)
    by_cik = {row["peer_cik"]: row for row in rows if row.get("peer_cik")}
    old = by_cik["0000000401"]
    assert (old["status"], old["code"], old["fiscal_year_end"], old["period_gap_days"]) == (
        "missing", "stale_period", "2022-12-31", -731)
    assert "超过 400 天" in old["reason"] and "metrics" not in old and old["inputs"] == []
    assert by_cik["0000000402"]["code"] == "no_annual_revenue"
    assert summary["stale_peers"] == ["0000000401"] and "1 家同行最近财年与公司相差超过 400 天" in summary["reason"]
    # Neither changes the comparison: the same five peers, the company first of six on margin.
    assert summary["peers_with_data"] == 5 and summary["comparisons"]["margin"]["of"] == 6


def test_research_without_a_saved_peer_list_says_what_is_missing(market):
    with database(market) as connection:
        [missing] = comparison.records(connection, TARGET, CUTOFF)
        assert missing["status"] == "missing" and missing["code"] == "no_peer_set" and "peers-prepare" in missing["reason"]
    save_peers(market)
    with database(market) as connection:
        # A later annual report needs its own peer list.
        add_annual_report(connection, TARGET, "0000000101-26-000007", 2025, facts(2025, 10_000_000_000, 0.1),
                          filed="2026-02-15")
        connection.commit()
        [later] = comparison.records(connection, TARGET, "2026-03-31")
        assert later["code"] == "no_peer_set" and "0000000101-26-000007" in later["reason"]
        assert comparison.records(connection, TARGET, CUTOFF)[0]["status"] == "ok"


def test_fewer_than_three_peers_with_data_are_listed_but_not_compared(market):
    with database(market) as connection:
        prepared = peers.prepare(connection, None, TARGET, AS_OF)
        only = named(prepared, [{"name": "Steel Dynamics, Inc.", "passage": None}])
        client = sec(**{"3312": [TARGET]})
        assert peers.save(connection, client, prepared, only, sync_company=synced(), today="2025-04-02")["sic"] == 0
        summary, *rows = comparison.records(connection, TARGET, CUTOFF)
    assert summary["status"] == "missing" and summary["code"] == "insufficient_peers" and len(rows) == 1
    assert "少于 3 家" in summary["reason"] and "comparisons" not in summary


# Research, the memo and Marks's cycle position ---------------------------------------------------------------------

def test_moat_and_full_research_carry_the_comparison_and_a_screen_does_not(market):
    save_peers(market)
    with database(market) as connection:
        moat = codex.prepare(connection, Skills(), TARGET, AS_OF, "moat")
        screen = codex.prepare(connection, Skills(), TARGET, AS_OF, "screen")
        full = codex.prepare(connection, Skills(), TARGET, AS_OF, "full", master="marks")
    assert moat["research"]["evidence"]["peers"][0]["status"] == "ok" and PEERS_INSTRUCTIONS in moat["instructions"]
    assert "peers" not in screen["research"]["evidence"] and PEERS_INSTRUCTIONS not in screen["instructions"]
    assert "industry-research" in full["skills"] and "industry-research" not in moat["skills"]
    assert "industry_position" in full["instructions"] and "行业位置待补" in full["instructions"]


def test_marks_cites_the_industry_position_whenever_the_peers_give_one(market):
    save_peers(market)
    with database(market) as connection:
        records = comparison.records(connection, TARGET, CUTOFF)
    summary = records[0]
    evidence = {row["id"]: row for row in records}
    evidence.update({"P-own": {"status": "ok", "kind": "cycle_position", "position_label": "高位"},
                     "O-revenue": {"value": "1"}})
    value = {"text": "利润率处在自身历史高位，同行也普遍处在高位，公司与行业同步。", "position": "高位",
             "citations": ["P-own", "O-revenue"]}
    with pytest.raises(DraftValidationError, match="N- 同行对比"):
        marks.check_cycle_position(value, evidence)
    result = marks.check_cycle_position({**value, "citations": ["P-own", summary["id"], "O-revenue"]}, evidence)
    assert result["status"] == "ready"
    without = {key: row for key, row in evidence.items() if not key.startswith("N-")}
    assert marks.check_cycle_position(value, without)["status"] == "ready"


def test_the_memo_shows_the_comparison_and_the_industry_s_place_in_its_cycle(market):
    save_peers(market)
    with database(market) as connection:
        records = comparison.records(connection, TARGET, CUTOFF)
    evidence = {row["id"]: row for row in records}
    lines = report.peer_lines(records, evidence)
    text = "\n".join(lines)
    assert "| 利润率 | 12.0% | 8.0% | 3.0%–10.0% | 1/6 |" in text
    assert re.search(r"\| Rival Metals Corp \| 年报点名 \| 2024-06-30（期末相差超过 3 个月） \| 4,000\.0 \| 5\.0% \|", text)
    assert "POSCO" in text and "名单不等于行业" in text
    cycle = report.cycle_lines([], evidence, records)
    assert "行业位置：5 家同行" in cycle[0] and "高位" in cycle[0]
    assert "行业位置待补" in report.cycle_lines([], evidence, ())[0]
    assert {row["id"] for row in records if row["status"] == "ok"} <= report.derived_ids({"peers": records})


def test_the_cli_writes_materials_and_refuses_a_list_that_misquotes_its_passage(market, tmp_path, capsys):
    data = ["--data-dir", str(tmp_path / "data"), "--db", str(market)]
    assert main([*data, "peers-prepare", TARGET, "--as-of", AS_OF, "--cached-only"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["passages"] == 2 and "peers-save" in summary["next"] and "征得用户同意" in summary["download_notice"]
    assert summary["output"] == str((tmp_path / "data/prepared" / f"{TARGET}-peers.json").resolve())
    assert summary["named_file"] == str((tmp_path / "data/prepared" / f"{TARGET}-named.json").resolve())
    assert summary["next"].endswith(summary["named_file"])
    prepared = json.loads(Path(summary["output"]).read_text(encoding="utf-8"))
    listed = tmp_path / "named.json"
    listed.write_text(json.dumps({"competitors": [{"name": "Nucor", "passage": prepared["passages"][0]["id"]}]}))
    save = ["peers-save", "--prepared", summary["output"], "--named", str(listed), "--fixture", str(tmp_path)]
    assert main([*data, *save]) == 1
    assert json.loads(capsys.readouterr().out)["issues"][0]["path"] == "competitors[0].name"
    assert main(["--data-dir", str(tmp_path / "data"), "--db", str(tmp_path / "other.sqlite3"), *save]) == 1
    assert "另一个数据库" in capsys.readouterr().err
