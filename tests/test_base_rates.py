"""Base rates (B-): the whole-market sample, its windows and versions, the record research reads, and the measurement
of Lynch's thresholds."""

import importlib.util
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from annual_reports import annual, seed_annual_reports
from pantheon.edgar import industry, market
from pantheon.edgar.sec import FRAME_PATH, INDEX_PATH, LISTING_PATH, SecFixture, SecRequestError
from pantheon.finance import base_rates, market_sample
from pantheon.storage.db import database
from test_expectations import db, prepare, sourced_spec  # noqa: F401 (db is a fixture)

ROOT = Path(__file__).resolve().parents[1]
RFC = "RevenueFromContractWithCustomerExcludingAssessedTax"
LICENSE = "合成测试报价，仅用于离线测试"


def grown(start, rate, years):
    """Revenue by year compounding exactly at `rate` from `start` in the first year."""
    first = years[0]
    return {year: Decimal(start) * Decimal(rate) ** (year - first) for year in years}


def company(cik, revenue, *, tag="Revenues", location="US-NY", reports=None, late=(), values=None):
    """A company in the frames. Its 10-K for each revenue year is filed on 15 February of the next year unless
    `reports` lists the years it filed for; years in `late` are filed in November instead."""
    filed = sorted(revenue) if reports is None else reports
    return {"cik": cik, "location": location, "values": {tag: revenue, **(values or {})},
            "reports": [(f"{year + 1}-11-30" if year in late else f"{year + 1}-02-15", "10-K") for year in filed]}


class MarketSec:
    """Frames, the XBRL filing index and SIC lists for a synthetic market, counting every request."""

    dataset = "fixture"

    def __init__(self, companies, financial=()):
        self.companies, self.financial, self.requests = companies, financial, []

    def get(self, path):
        self.requests.append(path)
        tag, period = FRAME_PATH.fullmatch(path).groups()
        year = int(period[2:])
        rows = [{"cik": int(item["cik"]), "val": str(item["values"][tag][year]), "start": f"{year}-01-01",
                 "end": f"{year}-12-31", "accn": "x", "entityName": f"Co {item['cik']}", "loc": item["location"]}
                for item in self.companies if year in item["values"].get(tag, {})]
        if not rows:
            raise SecRequestError("https://data.sec.gov" + path, "http", "HTTP 404")
        return {"data": rows}

    def get_index(self, path):
        self.requests.append(path)
        year, quarter = (int(part) for part in INDEX_PATH.fullmatch(path).groups())
        lines = ["CIK|Company Name|Form Type|Date Filed|Filename", "-" * 80]
        for item in self.companies:
            for filed, form in item["reports"]:
                if int(filed[:4]) == year and (int(filed[5:7]) - 1) // 3 + 1 == quarter:
                    lines.append(f"{int(item['cik'])}|CO {item['cik']}|{form}|{filed}|edgar/data/x.txt")
        return "\n".join(lines).encode()

    def get_listing(self, path):
        self.requests.append(path)
        sic, start = LISTING_PATH.fullmatch(path).groups()
        ciks = [cik for cik, code in self.financial if code == sic][int(start):int(start) + industry.PAGE_SIZE]
        return ("<feed>" + "".join(f"<entry><content><company-info><cik>{cik}</cik><name>CO {cik}</name>"
                                   f"</company-info></content></entry>" for cik in ciks) + "</feed>").encode()


YEARS = range(2011, 2019)
MARKET = [
    company("0000000001", grown(100_000_000, "1.1", YEARS)),
    company("0000000002", {year: 100_000_000 for year in YEARS}),
    # Revenues until 2014, then the post-2018 tag: no tag covers both ends of a window from 2011 or 2012.
    company("0000000003", {year: value for year, value in grown(200_000_000, "1.2", YEARS).items() if year < 2015},
            values={RFC: {year: value for year, value in grown(200_000_000, "1.2", YEARS).items() if year >= 2015}},
            reports=list(YEARS)),
    # Files its last 10-K for 2013: it leaves the sample.
    company("0000000004", {year: 120_000_000 for year in (2011, 2012, 2013)}),
    # Still files 10-Ks after 2014, but reports revenue under no tag the sample reads.
    company("0000000005", {year: 80_000_000 for year in range(2011, 2015)}, reports=list(range(2011, 2019))),
    # Went public with its 2013 10-K; frames still hold its 2011 and 2012 revenue.
    company("0000000006", grown(60_000_000, "1.5", YEARS), reports=list(range(2013, 2019))),
    company("0000000007", grown(90_000_000, "1.1", YEARS), location="GB-ENG"),
    company("0000000008", grown(90_000_000, "1.1", YEARS)),
    # Filed its 2011 10-K eleven months late.
    company("0000000009", {year: 1_000_000_000 for year in YEARS}, late=(2011,)),
]
FINANCIAL = [("0000000008", "6022")]


@pytest.fixture
def collected(tmp_path):
    with database(tmp_path / "cache.sqlite3") as connection:
        return market.collect(connection, MarketSec(MARKET, FINANCIAL), first_year=2011, last_year=2018,
                              today="2019-12-02")


def test_the_index_and_lists_are_read_and_cached_by_date(tmp_path):
    client = MarketSec(MARKET, FINANCIAL)
    with database(tmp_path / "cache.sqlite3") as connection:
        first = market.collect(connection, client, first_year=2011, last_year=2018, today="2019-12-02")
        count = len(client.requests)
        again = market.collect(connection, client, first_year=2011, last_year=2018, today="2019-12-02")
    assert len(client.requests) == count and again["filings"] == first["filings"]
    # Seven frames tags over eight years, 36 quarters of the index, and every financial SIC code.
    assert count == 7 * 8 + 36 + len(market.FINANCIAL_SIC)
    assert first["financial"] == {"0000000008"}
    assert first["filings"]["0000000006"][0] == ("2014-02-15", "10-K")
    row = first["frames"][("Revenues", 2011)][0]
    assert row["location"] == "US-NY" and row["start"] == "2011-01-01"
    assert market.parse_index(b"Description: XBRL Index\nCIK|Company Name|Form Type|Date Filed|Filename\n"
                              b"320193|APPLE INC|10-K|2017-11-03|edgar/data/320193/x.txt\n"
                              b"320193|APPLE INC|10-Q|2017-08-02|edgar/data/320193/y.txt\n") == [
        {"cik": "0000320193", "form": "10-K", "filed": "2017-11-03"}]


def test_the_fixture_client_reads_a_saved_quarter_of_the_index(tmp_path):
    (tmp_path / "index").mkdir()
    (tmp_path / "index" / "2017-QTR1.idx").write_text("1000228|HENRY SCHEIN INC|10-K|2017-02-21|edgar/x.txt\n")
    client = SecFixture(tmp_path)
    assert market.parse_index(client.get_index(market.index_path(2017, 1)))[0]["cik"] == "0001000228"
    assert client.get_index(market.index_path(2017, 2)) == b""
    with pytest.raises(ValueError, match="路径格式"):
        client.get_index("/Archives/edgar/full-index/2017/QTR5/xbrl.gz")


def test_only_years_a_us_non_financial_company_reported_on_a_timely_10k_are_sampled(collected):
    company_map = market_sample.companies(collected)
    summary = market_sample.sample_summary(company_map, first_year=2011, last_year=2018)
    # 0000000007 is outside the US and 0000000008 is a bank, eight years each; 0000000006's 2011 and 2012 come from
    # later filings and 0000000009's 2011 10-K came too late.
    assert summary["non_us"] == 8 and summary["financial"] == 8 and summary["no_10k"] == 3
    assert summary["eligible"] == summary["company_years"] - 19
    assert market_sample.window(company_map["0000000006"], 2012, 5) is None
    assert market_sample.window(company_map["0000000006"], 2013, 5)["outcome"] == "grew"
    assert market_sample.window(company_map["0000000007"], 2011, 5) is None



def test_a_missing_address_in_one_frame_does_not_hide_a_known_one():
    # Frames give "-" when they hold no address for a fact, as for NVIDIA's net income from 2022 on.
    def rows(cik, location):
        return [{"cik": cik, "value": "1", "end": "2018-12-31", "location": location}]

    collected = {"frames": {("Revenues", 2018): rows("0000000010", "US-CA") + rows("0000000011", "-"),
                            ("NetIncomeLoss", 2018): rows("0000000010", "-"),
                            ("NetIncomeLoss", 2019): rows("0000000010", "-")},
                 "filings": {}, "financial": set()}
    company_map = market_sample.companies(collected)
    assert company_map["0000000010"]["location"] == "US-CA" and company_map["0000000010"]["us"] is True
    assert company_map["0000000011"]["location"] is None and company_map["0000000011"]["us"] is False


def test_windows_record_growth_exits_and_revenue_that_cannot_be_read(collected):
    company_map = market_sample.companies(collected)
    outcomes = {cik: market_sample.window(company_map[cik], 2011, 5) for cik in company_map}
    assert outcomes["0000000001"] == {"cik": "0000000001", "bucket": 1, "spliced": False, "outcome": "grew",
                                      "growth": 1000}
    assert outcomes["0000000002"]["growth"] == 0
    assert outcomes["0000000003"]["growth"] == 2000 and outcomes["0000000003"]["spliced"] is True
    assert outcomes["0000000004"]["outcome"] == "exited"
    assert outcomes["0000000005"]["outcome"] == "unavailable"
    assert outcomes["0000000009"] is None
    # From 2014 one tag covers both ends again.
    assert market_sample.window(company_map["0000000003"], 2015, 3)["spliced"] is False
    assert market_sample.growth_points(100, 0, 5) == -10_000


def test_versions_pool_the_windows_ending_by_their_year(collected):
    company_map = market_sample.companies(collected)
    table = market_sample.table(company_map, first_year=2011, last_year=2018, built_on="2019-12-02", minimum=1)
    five = table["horizons"]["5"]
    assert list(table["horizons"]) == ["5"] and list(five["cells"]) == ["2016", "2017", "2018"]
    assert five["cells"]["2016"][1] == {"exited": 1, "unavailable": 1, "spliced": 1, "growth": [0, 1000, 2000]}
    assert five["cells"]["2016"][3] == {"exited": 0, "unavailable": 0, "spliced": 0, "growth": []}
    assert five["cells"]["2017"][3]["growth"] == [0]
    # Empty buckets are smaller than any minimum, so with one 2016 window the buckets all join. 0000000005, whose
    # revenue cannot be read, is counted neither among the windows nor among the companies.
    assert five["versions"]["2016"] == [{"buckets": [0, 1, 2, 3, 4, 5], "windows": 4, "companies": 4}]
    assert five["versions"]["2017"][0] == {"buckets": [0, 1], "windows": 8, "companies": 4}
    assert table["digest"] == market_sample.table(company_map, first_year=2011, last_year=2018,
                                                  built_on="2019-12-02", minimum=1)["digest"]


@pytest.mark.parametrize(("sizes", "groups"), [
    # 20 joins 200 rather than 300; then 40 joins 300; then 90 joins the 220 it now borders.
    ([500, 40, 300, 20, 200, 90], [[0], [1, 2], [3, 4, 5]]),
    ([500, 200, 300, 120, 150, 110], [[0], [1], [2], [3], [4], [5]]),
    ([0, 0, 0, 0, 0, 0], [[0, 1, 2, 3, 4, 5]]),
])
def test_a_bucket_too_small_joins_its_smaller_neighbour(sizes, groups):
    assert market_sample.layout(sizes, 100) == groups


def research_db(tmp_path, revenue=150_000_000):
    path = tmp_path / "research.sqlite3"
    reports = [(year, [annual("Revenues", revenue, year)]) for year in range(2015, 2018)]
    seed_annual_reports(path, "0000000100", reports, prefix="0000000100")
    return path


def expectation(value="0.1", years=5, status="ok"):
    return {"id": "X-0123456789abcdef", "status": status, "value": value if status == "ok" else None,
            "forecast_years": years, "available_at": "2018-08-01T20:00:00.000000+00:00", "tier": 3,
            "license": LICENSE}


def test_the_record_counts_windows_reaching_the_implied_growth(collected, tmp_path):
    table = market_sample.table(market_sample.companies(collected), first_year=2011, last_year=2018,
                                built_on="2019-12-02", minimum=1)
    path = research_db(tmp_path)
    with database(path) as connection:
        record = base_rates.build(connection, "0000000100", "2018-12-31T04:59:59.999999+00:00", expectation(),
                                  table=table)
    assert record["id"].startswith("B-") and record["status"] == "ok" and record["version"] == 2017
    # Bucket 1 holds 0%, 10% and 20% growth, an exit and an unreadable revenue in each of 2016 and 2017.
    assert (record["achieved"], record["not_achieved"], record["exited"], record["revenue_unavailable"]) == (4, 2, 2, 2)
    assert record["value"] == record["share_achieved"] == "0.500000"
    assert record["share_exited"] == "0.250000" and record["survivor_share_achieved"] == "0.666667"
    assert record["survivor_percentile"] == "0.333333"
    assert record["distribution"] == {"0.10": "0.0000", "0.25": "0.0000", "0.50": "0.1000", "0.75": "0.2000",
                                      "0.90": "0.2000"}
    assert record["bucket"]["label"] == "低于 2.5 亿美元" and record["companies"] == 4
    assert record["tier"] == 3 and record["license"] == LICENSE and record["inputs"][0] == "X-0123456789abcdef"
    assert "只有利润率不变时才与收入增长可比" in record["notes"][0] and "2 个窗口首末年用了不同的收入科目" in record["notes"]
    assert "（低于 2.5 亿美元档）：2016–2017 年结束的 8 个 5 年窗口（4 家公司）" in record["reason"]
    assert "达到隐含增速 10.0% 的占 50.0%" in record["reason"] and base_rates.years_label(2016, 2016) == "2016 年"
    # One basis point more than every 10% window: only the 20% windows reach it.
    with database(path) as connection:
        higher = base_rates.build(connection, "0000000100", "2018-12-31T04:59:59.999999+00:00",
                                  expectation("0.1001"), table=table)
    assert higher["achieved"] == 2 and higher["id"] != record["id"]


@pytest.mark.parametrize(("cutoff", "version", "note"), [
    ("2018-10-01T03:59:59.999999+00:00", 2016, None),
    ("2018-10-02T03:59:59.999999+00:00", 2017, None),
    ("2021-06-30T03:59:59.999999+00:00", 2018, "截止日已可用 2019 版，随附的表最新只到 2018 版"),
])
def test_research_reads_the_version_reported_by_its_cutoff(collected, tmp_path, cutoff, version, note):
    table = market_sample.table(market_sample.companies(collected), first_year=2011, last_year=2018,
                                built_on="2019-12-02", minimum=1)
    with database(research_db(tmp_path)) as connection:
        record = base_rates.build(connection, "0000000100", cutoff, expectation(), table=table)
    assert record["version"] == version and record["end_years"] == [2016, version]
    assert (note in record["notes"]) if note else not any("随附的表" in item for item in record["notes"])


@pytest.mark.parametrize(("change", "code"), [
    ({"status": "price_unverified"}, "no_implied_growth"),
    ({"years": 3}, "horizon_unsupported"),
])
def test_without_a_solved_reverse_dcf_or_a_table_horizon_there_is_no_base_rate(collected, tmp_path, change, code):
    table = market_sample.table(market_sample.companies(collected), first_year=2011, last_year=2018,
                                built_on="2019-12-02", minimum=1)
    with database(research_db(tmp_path)) as connection:
        record = base_rates.build(connection, "0000000100", "2018-12-31T04:59:59.999999+00:00",
                                  expectation(**change), table=table)
        early = base_rates.build(connection, "0000000100", "2017-06-30T03:59:59.999999+00:00", expectation(),
                                 table=table)
    assert record["status"] == "missing" and record["code"] == code and record["value"] is None
    assert early["code"] == "no_version" and "最早一版是 2016 版" in early["reason"]


def build_script():
    spec = importlib.util.spec_from_file_location("build_base_rates", ROOT / "scripts" / "build_base_rates.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_build_script_writes_a_table_module_research_can_read(tmp_path):
    script = build_script()
    plan = script.plan("2019-12-02")
    assert plan == {"first_year": 2011, "last_year": 2018, "frames": 56, "index_quarters": 36, "sic_codes": 41}
    with database(tmp_path / "cache.sqlite3") as connection:
        table, calibration, sources = script.build(connection, MarketSec(MARKET, FINANCIAL), today="2019-12-02")
    assert sources["financial_companies"] == 1 and sources["incomplete_listings"] == []
    text = script.module_text(table, calibration, sources)
    namespace = {}
    exec(compile(text, "base_rate_table.py", "exec"), namespace)
    assert namespace["TABLE"] == json.loads(json.dumps(table)) and namespace["TABLE"]["built_on"] == "2019-12-02"
    assert "Do not edit by hand" in text
    summary = script.summary(table, calibration, sources)
    assert "## 5 年期限，2018 版" in summary and "## 林奇门槛" in summary


def cyclical_market():
    """Ten years to 2020: a steady grower, a cyclical, a slow grower with a loss at the start, and a margin swing
    without a revenue decline."""
    years = range(2011, 2021)
    steady = grown(100_000_000, "1.1", years)
    swings = {year: Decimal(100_000_000 if year % 2 else 80_000_000) for year in years}
    slow = grown(500_000_000, "1.03", years)
    rising = grown(2_000_000_000, "1.05", years)
    return [
        company("0000000011", steady, values={"OperatingIncomeLoss": {y: v / 5 for y, v in steady.items()},
                                              "NetIncomeLoss": {y: v / 10 for y, v in steady.items()}}),
        company("0000000012", swings, values={"OperatingIncomeLoss": {y: v * Decimal("0.05" if y % 2 else "0.25")
                                                                      for y, v in swings.items()}}),
        company("0000000013", slow, values={"NetIncomeLoss": {y: (-1 if y == 2015 else 1) * v / 20
                                                              for y, v in slow.items()}}),
        company("0000000014", rising, values={"OperatingIncomeLoss": {y: v * Decimal("0.25" if y > 2015 else "0")
                                                                      for y, v in rising.items()}}),
    ]


def test_lynch_thresholds_are_measured_as_research_classifies(tmp_path):
    with database(tmp_path / "cache.sqlite3") as connection:
        collected = market.collect(connection, MarketSec(cyclical_market()), first_year=2011, last_year=2020,
                                   today="2021-12-01")
    result = market_sample.calibration(market_sample.companies(collected), first_year=2011, last_year=2020)
    assert result["end_years"] == [2020, 2020] and result["observations"] == 4 and result["companies"] == 4
    # Growth over 2015–2020: 10% from earnings, -4.4% for the cyclical, 3% from revenue after a 2015 loss, and 5%.
    growth = result["growth"]
    assert growth["below"] == {"0.07": "0.7500", "0.16": "1.0000"} and growth["earnings_basis"] == 1
    assert result["margin_range"]["below"] == {"0.10": "0.3333", "0.20": "0.3333"}
    assert result["revenue_decline"]["below"] == {"0.10": "0.7500"}
    assert result["classes"] == {"tested": 3, "cyclical": "0.3333", "cycle_unconfirmed": "0.3333"}
    assert result["growth_bands"] == {"observations": 3, "slow_grower": "0.6667", "stalwart": "0.3333",
                                      "fast_grower": "0.0000"}
    assert set(result["by_size"]) == {"1", "2", "3"}


def test_every_evidence_collection_can_be_cited_in_memos_and_committee_materials():
    # The peer comparison (N-) was left out in 2.8.0, so a chair never saw the N- records its members cited.
    from pantheon.research.evidence import EVIDENCE_COLLECTIONS
    from pantheon.research.report import CITED_COLLECTIONS

    assert set(CITED_COLLECTIONS) == set(EVIDENCE_COLLECTIONS)


def test_research_with_a_solved_reverse_dcf_carries_the_base_rate(collected, db, monkeypatch):
    from pantheon.research import codex, report
    from pantheon.research.workflow import show
    from pantheon.skills import Skills
    from test_committee import AS_OF, CIK, member_draft

    table = market_sample.table(market_sample.companies(collected), first_year=2011, last_year=2018,
                                built_on="2019-12-02", minimum=1)
    monkeypatch.setattr(base_rates, "_load", lambda: table)
    spec = sourced_spec()
    spec["scenarios"][0]["calc"]["annual_cash_flows"] = [90_000_000] * 5
    prepared = prepare(db, spec)
    evidence = prepared["research"]["evidence"]
    [x], [b] = evidence["expectations"], evidence["base_rates"]
    assert x["forecast_years"] == 5 and b["status"] == "ok" and b["threshold"] == x["value"]
    # A 2024-08-19 cutoff reads the 2022 version; the synthetic table stops at 2018.
    assert b["version"] == 2018 and b["version_for_cutoff"] == 2022 and b["tier"] == 3
    assert "evidence.base_rates" in prepared["instructions"]

    draft = member_draft(prepared)
    draft["findings"].append({"topic": "市场预期", "kind": "推断", "text": "价格隐含的增速，同规模公司多数做到过。",
                              "citations": [b["id"], x["id"], evidence["facts"][0]["id"]]})
    with database(db) as connection:
        codex.save(connection, Skills(), CIK, AS_OF, "screen", prepared["research_key"], draft, spec=spec,
                   master="buffett")
        document = show(connection, CIK, AS_OF, "screen", master="buffett")
    text = report.render(document)
    assert "## 基准概率" in text and "只有利润率不变时才与收入增长可比" in text and "〔三级〕" in text


def test_without_a_table_the_record_says_so(monkeypatch):
    monkeypatch.setattr(base_rates, "_load", lambda: None)
    record = base_rates.build(None, "0000000100", "2024-08-20T03:59:59.999999+00:00", expectation())
    assert record["status"] == "missing" and record["code"] == "table_unavailable"
