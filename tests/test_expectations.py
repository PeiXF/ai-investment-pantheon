"""Company classes (K-), the reverse DCF (X-) and sourced discount rates for intrinsic-valuation 0.3."""

import json
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest

from annual_reports import annual, instant, seed_annual_reports
from pantheon.edgar import treasury
from pantheon.edgar.sec import SecFixture, sync
from pantheon.finance import classification, expectations
from pantheon.finance.valuation import calculate
from pantheon.research import codex, conditions, report
from pantheon.research.evidence import tier
from pantheon.research.workflow import show
from pantheon.skills import Skills
from pantheon.storage.db import database
from test_committee import AS_OF, CIK, member_draft

FIXTURES = Path(__file__).parent / "fixtures"
LICENSE = "合成测试报价，仅用于离线测试"
QUOTE = {"cik": CIK, "ticker": "FCTN", "currency": "USD", "price": "20", "kind": "close", "as_of": "2024-08-16",
         "source": "https://example.invalid/quotes/FCTN", "license": LICENSE}


# Reverse and forward DCF ---------------------------------------------------------------------------------------

def forward(base, growth, years, rate, terminal_growth, shares, adjustments=None):
    """Value per share from the bundled DCF script, for cash flows growing at `growth` from `base`."""
    flows = [base * (1 + growth) ** year for year in range(1, years + 1)]
    scenario = {"status": "仅限指定情景", "cash_flow_type": "FCFF" if adjustments is not None else "FCFE",
                "annual_cash_flows": flows, "discount_rate": rate,
                "terminal": {"type": "perpetuity", "base_cash_flow": flows[-1], "growth_rate": terminal_growth},
                "share_count": shares}
    if adjustments is not None:
        scenario["equity_adjustments"] = adjustments
    return Decimal(calculate(Skills(), scenario)["result"]["value_per_share"])


@pytest.mark.parametrize("growth", ["-0.05", "0", "0.03", "0.12", "0.30"])
@pytest.mark.parametrize("adjustments", [None, [Decimal("-150"), Decimal("40")]])
def test_reverse_dcf_recovers_the_growth_behind_a_forward_value(growth, adjustments):
    base, rate, terminal_growth, shares = Decimal("100"), Decimal("0.09"), Decimal("0.02"), Decimal("50")
    price = forward(base, Decimal(growth), 5, rate, terminal_growth, shares, adjustments)
    adjustment = sum(adjustments or (), Decimal(0))
    implied = expectations.implied_growth(price, base, 5, rate, terminal_growth, shares, adjustment)
    # The script rounds the value to six decimals; the growth comes back within a millionth of a percent point.
    assert abs(implied - Decimal(growth)) < Decimal("0.00001")
    assert abs(expectations.per_share(base, implied, 5, rate, terminal_growth, shares, adjustment) - price) < Decimal("0.0001")


def test_implied_return_and_duration_match_the_forward_model():
    base, growth, rate, terminal_growth, shares = Decimal("100"), Decimal("0.08"), Decimal("0.1"), Decimal("0.02"), Decimal("50")
    price = forward(base, growth, 7, rate, terminal_growth, shares)
    offered = expectations.implied_return(price, base, growth, 7, terminal_growth, shares, Decimal(0))
    assert abs(offered - rate) < Decimal("0.00001")
    years = expectations.implied_years(price, base, growth, rate, terminal_growth, shares, Decimal(0))
    assert years in (7, 8)  # the price is rounded to six decimals
    assert expectations.per_share(base, growth, years, rate, terminal_growth, shares, Decimal(0)) >= price
    assert expectations.per_share(base, growth, years - 1, rate, terminal_growth, shares, Decimal(0)) < price
    assert expectations.implied_growth(Decimal("1e9"), base, 5, rate, terminal_growth, shares, Decimal(0)) == "above"
    assert expectations.implied_growth(Decimal("0.0001"), base, 5, rate, terminal_growth, shares, Decimal(0)) == "below"
    assert expectations.implied_years(Decimal("1e9"), base, growth, rate, terminal_growth, shares, Decimal(0)) is None


# Lynch classes ---------------------------------------------------------------------------------------------------

def seed(path, years, *, equity=None, shares=None, revenue_tag=lambda year: "Revenues",
         operating_tag="OperatingIncomeLoss"):
    """A company with one 10-K per fiscal year and the given revenue, net income and operating income."""
    reports = []
    for index, (year, revenue, net, operating) in enumerate(years):
        facts = [annual(revenue_tag(year), revenue, year), annual("NetIncomeLoss", net, year),
                 annual(operating_tag, operating, year)]
        if index == len(years) - 1:
            facts += [instant("StockholdersEquity", equity, f"{year}-12-31"),
                      instant("EntityCommonStockSharesOutstanding", shares, f"{year}-12-31", taxonomy="dei",
                              unit="shares")]
        reports.append((year, facts))
    seed_annual_reports(path, CIK, reports, prefix="0000000001")


def history(rate, *, start=1000, margin=Decimal("0.2"), years=range(2019, 2025)):
    rows, revenue = [], Decimal(start)
    for year in years:
        rows.append((year, revenue, revenue * margin / 2, revenue * margin))
        revenue *= 1 + Decimal(rate)
    return rows


def classify(tmp_path, rows, quote=None, **instant):
    path = tmp_path / "classes.sqlite3"
    seed(path, rows, **instant)
    with database(path) as connection:
        return classification.classify(connection, CIK, "2025-06-30", quote=quote)


@pytest.mark.parametrize(("rate", "expected"), [("0.03", "slow_grower"), ("0.10", "stalwart"), ("0.25", "fast_grower")])
def test_growth_bands_follow_the_stated_thresholds(tmp_path, rate, expected):
    record = classify(tmp_path, history(rate))
    assert record["value"] == [expected] and record["status"] == "ok" and tier(record) == 1
    assert record["metrics"]["growth_basis"] == "earnings" and record["metrics"]["fiscal_years"][0] == "2019-12-31"
    assert Decimal(record["metrics"]["earnings_cagr"]) == pytest.approx(Decimal(rate), abs=Decimal("0.000001"))
    assert record["thresholds"] == classification.THRESHOLDS and record["id"].startswith("K-")
    assert len(record["inputs"]) == 18 and record["available_at"] == "2025-02-15T21:00:00.000000+00:00"


def test_cyclical_and_turnaround_are_added_with_their_basis(tmp_path):
    rows = [(2019, 1000, 50, 100), (2020, 800, -40, -20), (2021, 900, -10, 30), (2022, 1100, 60, 150),
            (2023, 1200, 90, 200), (2024, 1250, 100, 220)]
    record = classify(tmp_path, rows)
    assert set(record["value"]) >= {"cyclical"} and "turnaround" not in record["value"]
    assert record["metrics"]["loss_years"] == ["2020-12-31", "2021-12-31"]
    assert "营业利润率波幅" in record["basis"]["cyclical"]

    recovered = [(2020, 900, 30, 60), (2021, 950, 35, 70), (2022, 1000, -20, -5), (2023, 1050, 10, 40),
                 (2024, 1100, 40, 80)]
    (tmp_path / "again").mkdir()
    record = classify(tmp_path / "again", recovered)
    assert "turnaround" in record["value"] and "2022-12-31" in record["basis"]["turnaround"]


def test_asset_play_needs_a_verified_quote_and_inherits_its_tier(tmp_path):
    quote = {"id": "Q-SYNT-2025-06-27", "value": "10", "available_at": "2025-06-27T23:59:59.999999+00:00",
             "license": LICENSE}
    record = classify(tmp_path, history("0.03"), quote, equity=2000, shares=100)
    assert "asset_play" in record["value"] and record["metrics"]["asset_check"]["book_to_market"] == "2.000000"
    assert tier(record) == 3 and record["license"] == LICENSE and quote["id"] in record["inputs"]
    (tmp_path / "unpriced").mkdir()
    unpriced = classify(tmp_path / "unpriced", history("0.03"), None, equity=2000, shares=100)
    assert unpriced["metrics"]["asset_check"]["status"] == "price_unverified" and tier(unpriced) == 1


def test_pre_tax_margin_stands_in_when_operating_income_is_not_reported(tmp_path):
    """Some companies, such as steelmakers, report no operating income; the cyclical test then reads pre-tax income."""
    path = tmp_path / "classes.sqlite3"
    pretax = "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"
    rows = [(2019, 1000, 50, 80), (2020, 800, 20, 30), (2021, 1400, 200, 260), (2022, 1500, 220, 290),
            (2023, 1200, 120, 160), (2024, 1100, 80, 110)]
    seed(path, rows, operating_tag=pretax)
    with database(path) as connection:
        record = classification.classify(connection, CIK, "2025-06-30")
    assert "cyclical" in record["value"] and record["metrics"]["margin_tag"] == pretax
    assert record["basis"]["cyclical"].startswith("2019-12-31 至 2024-12-31 共 6 个财年中税前利润率波幅")


def test_the_revenue_tag_with_the_latest_years_is_used(tmp_path):
    """Companies change revenue tags; a tag left behind years ago must not cut the history short."""
    path = tmp_path / "classes.sqlite3"
    current = "RevenueFromContractWithCustomerExcludingAssessedTax"
    seed(path, history("0.10", years=range(2018, 2025)),
         revenue_tag=lambda year: "Revenues" if year == 2018 else current)
    with database(path) as connection:
        record = classification.classify(connection, CIK, "2025-06-30")
    assert record["status"] == "ok" and record["value"] == ["stalwart"]
    assert record["metrics"]["revenue_tag"] == current
    assert record["metrics"]["fiscal_years"] == [f"{year}-12-31" for year in range(2019, 2025)]


def test_the_cyclical_test_reads_ten_years_while_growth_bands_read_six(tmp_path):
    """A downturn eight years back makes a company cyclical; its growth is still measured over the latest six years."""
    rows = history("0.10", years=range(2015, 2025))
    rows[2] = (2017, rows[1][1] * Decimal("0.8"), rows[1][1] * Decimal("-0.02"), rows[1][1] * Decimal("-0.04"))
    record = classify(tmp_path, rows)
    assert record["value"] == ["cyclical"] and record["notices"] == {}
    assert record["metrics"]["cycle_fiscal_years"][0] == "2015-12-31" and len(record["metrics"]["cycle_fiscal_years"]) == 10
    assert record["metrics"]["fiscal_years"] == [f"{year}-12-31" for year in range(2019, 2025)]
    assert record["basis"]["cyclical"].startswith("2015-12-31 至 2024-12-31 共 10 个财年中营业利润率波幅 25.0 个百分点")
    assert "收入最大同比降幅 20.0%" in record["basis"]["cyclical"]
    assert record["thresholds"]["cycle_notice_min_margin_range"] == "0.20"


@pytest.mark.parametrize(("dip", "change"), [(None, "收入没有下降过"), (Decimal("0.95"), "收入最大同比降幅 5.0%，未达 10%")])
def test_a_wide_margin_swing_without_a_revenue_decline_leaves_cyclicality_unconfirmed(tmp_path, dip, change):
    rows = [(year, revenue, revenue * margin / 2, revenue * margin) for year, revenue, margin in zip(
        range(2019, 2025), (Decimal(1000), Decimal(1200), Decimal(1500), Decimal(2000), Decimal(2600), Decimal(3500)),
        (Decimal("0.15"), Decimal("0.20"), Decimal("0.25"), Decimal("0.30"), Decimal("0.40"), Decimal("0.50")))]
    if dip:
        rows[2] = (2021, rows[1][1] * dip, rows[2][2], rows[2][3])
    record = classify(tmp_path, rows)
    assert record["value"] == ["fast_grower"] and "cyclical" not in record["basis"]
    notice = record["notices"]["cycle_unconfirmed"]
    assert "营业利润率波幅 35.0 个百分点，不低于 20 个百分点，但" + change in notice and "周期性未确认" in record["reason"]
    assert conditions.met({"classification": [record]}) >= {"cycle_unconfirmed", "class:fast_grower"}
    lines = report.classification_lines(record, {record["id"]: record})
    assert any(line.startswith("- **周期性未确认**") for line in lines)


def test_short_history_is_reported_as_missing(tmp_path):
    record = classify(tmp_path, history("0.10", years=range(2023, 2025)))
    assert record["status"] == "missing" and record["value"] == [] and "不足 3 年" in record["reason"]


# Research with a sourced discount rate and an expectations block -----------------------------------------------

@pytest.fixture
def db(tmp_path):
    path = tmp_path / "research.sqlite3"
    with database(path) as connection:
        sync(connection, SecFixture(FIXTURES / "sec" / "initial"), CIK)
        treasury.sync(connection, treasury.TreasuryFixture(FIXTURES / "treasury"), [2024])
    return path


def sourced_spec(*, quote=True, outlook=True):
    spec = json.loads((FIXTURES / "scenarios.json").read_text(encoding="utf-8"))
    # The 10-year yield public at the cutoff is 3.86%; each premium makes the scenario's stated rate.
    for item, premium in zip(spec["scenarios"], ("0.0714", "0.0614")):
        item["discount_rate_basis"] = {"equity_risk_premium": premium, "source": "合成测试的风险溢价"}
    if quote:
        spec["quote"] = dict(QUOTE)
    if outlook:
        spec["expectations"] = {"scenario": "审慎情景", "base_cash_flow": "90000000",
                                "rationale": "取审慎情景的年度 FCFE 作为基期正常化现金。"}
    return spec


def prepare(db, spec, master="buffett"):
    with database(db) as connection:
        return codex.prepare(connection, Skills(), CIK, AS_OF, "screen", spec=spec, master=master)


def test_sourced_rates_and_the_reverse_dcf_reach_the_materials(db):
    prepared = prepare(db, sourced_spec())
    research = prepared["research"]
    bases = [item["discount_rate_basis"] for item in research["valuation"]["scenarios"]]
    assert [basis["status"] for basis in bases] == ["sourced", "sourced"]
    assert bases[0]["risk_free"] == "0.0386" and bases[0]["risk_free_id"] == "Y-2024-08-19-10Y"
    [k] = research["evidence"]["classification"]
    [x] = research["evidence"]["expectations"]
    assert k["id"].startswith("K-") and x["id"].startswith("X-") and x["status"] == "ok"
    assert x["discount_rate_basis"] == "sourced" and x["hurdle_rate"] == "0.11" and tier(x) == 3
    # 20 USD is below the no-growth value of the cautious scenario, so the price implies shrinking cash.
    assert Decimal(x["value"]) < 0 and x["price"] == "20" and x["inputs"][0] == "Q-FCTN-2024-08-16"
    assert len(x["sensitivity"]["rows"]) == 3 and all(len(row["implied_growth"]) == 3 for row in x["sensitivity"]["rows"])
    assert "## market-expectations/SKILL.md" in prepared["instructions"]
    assert "## intrinsic-valuation/references/method-by-class.md" in prepared["instructions"]
    assert "evidence.expectations" in prepared["instructions"] and "evidence.classification" in prepared["instructions"]

    draft = member_draft(prepared)
    fact = research["evidence"]["facts"][0]["id"]
    draft["findings"].append({"topic": "市场预期", "kind": "推断", "text": "价格隐含的现金增速低于零，预期偏低。",
                              "citations": [x["id"], k["id"], fact]})
    with database(db) as connection:
        saved = codex.save(connection, Skills(), CIK, AS_OF, "screen", prepared["research_key"], draft,
                           spec=sourced_spec(), master="buffett")
        document = show(connection, CIK, AS_OF, "screen", master="buffett")
    assert not any("折现率" in gap for gap in saved["quality"]["issues"])
    text = report.render(document)
    assert "## 公司类别" in text and "## 市场隐含预期" in text


def test_without_a_verified_quote_the_expectations_stop_at_price_unverified(db):
    prepared = prepare(db, sourced_spec(quote=False))
    [x] = prepared["research"]["evidence"]["expectations"]
    assert x["status"] == "price_unverified" and x["value"] is None and tier(x) == 1
    assert "## market-expectations/SKILL.md" not in prepared["instructions"]


def test_a_stated_rate_must_equal_the_yield_plus_the_premium(db):
    spec = sourced_spec()
    spec["scenarios"][0]["discount_rate_basis"]["equity_risk_premium"] = "0.07"
    with pytest.raises(ValueError, match="应等于 10 年期国债收益率 3.86%"):
        prepare(db, spec)


def test_unsourced_or_unverifiable_rates_limit_the_memo(db, tmp_path):
    spec = sourced_spec(quote=False, outlook=False)
    del spec["scenarios"][0]["discount_rate_basis"]
    prepared = prepare(db, spec)
    statuses = [item["discount_rate_basis"]["status"] for item in prepared["research"]["valuation"]["scenarios"]]
    assert statuses == ["unsourced", "sourced"]
    with database(db) as connection:
        saved = codex.save(connection, Skills(), CIK, AS_OF, "screen", prepared["research_key"],
                           member_draft(prepared), spec=spec, master="buffett")
    assert any("「审慎情景」的折现率没有出处" in gap for gap in saved["quality"]["issues"])

    offline = tmp_path / "no-rates.sqlite3"
    with database(offline) as connection:
        sync(connection, SecFixture(FIXTURES / "sec" / "initial"), CIK)
    unverifiable = prepare(offline, sourced_spec(quote=False, outlook=False))
    assert {item["discount_rate_basis"]["status"] for item in unverifiable["research"]["valuation"]["scenarios"]} == {
        "risk_free_unavailable"}


@pytest.mark.parametrize(("change", "message"), [
    ({"scenario": "没有这个情景"}, "须是情景文件中的一个情景"),
    ({"base_cash_flow": "-1"}, "须为正的十进制金额"),
    ({"rationale": ""}, "说明基期现金的来源"),
    ({"extra": 1}, "需要 scenario、base_cash_flow 和 rationale"),
])
def test_expectations_block_is_checked(db, change, message):
    spec = sourced_spec()
    spec["expectations"] = {**spec["expectations"], **change}
    with pytest.raises(ValueError, match=message):
        prepare(db, spec)


def test_premium_must_be_declared_with_a_source(db):
    spec = sourced_spec()
    spec["scenarios"][1]["discount_rate_basis"] = {"equity_risk_premium": "0.0614", "source": " "}
    with pytest.raises(ValueError, match="写明风险溢价的来源"):
        prepare(db, spec)
    spec["scenarios"][1]["discount_rate_basis"] = deepcopy(spec["scenarios"][0]["discount_rate_basis"]) | {
        "equity_risk_premium": "0.5"}
    with pytest.raises(ValueError, match="-0.05–0.3"):
        prepare(db, spec)


def test_only_a_formed_class_and_a_solved_reverse_dcf_back_a_judgment():
    snapshot = {"classification": [{"id": "K-a", "status": "partial"}, {"id": "K-b", "status": "missing"}],
                "expectations": [{"id": "X-a", "status": "ok"}, {"id": "X-b", "status": "price_unverified"},
                                 {"id": "X-c", "status": "out_of_range"}]}
    assert report.derived_ids(snapshot) == {"K-a", "X-a"}


def test_class_section_states_basis_and_thresholds(tmp_path):
    record = classify(tmp_path, history("0.10"))
    text = "\n".join(report.classification_lines(record, {record["id"]: record}))
    assert "类别：稳定增长" in text and "不评价企业好坏" in text and "2019-12-31 至 2024-12-31" in text
    assert "稳定增长不低于 7%，快速增长不低于 16%" in text and "没有已核实报价，资产型无法判断" in text
