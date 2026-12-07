"""Growth history (G-), the full-cycle normalized cash (P-) and cyclical companies without a growth band."""

from decimal import Decimal

import pytest

from pantheon.finance import classification, cycle, growth
from pantheon.research.evidence import tier
from pantheon.research.report import growth_lines
from pantheon.storage.db import database
from test_safety import CIK, QUOTE, seed

CAPEX = "PaymentsToAcquirePropertyPlantAndEquipment"
CFO = "NetCashProvidedByUsedInOperatingActivities"


def company(rates=(0.10,) * 6, **columns):
    """Six fiscal years 2019–2024; revenue grows at `rates`, other lines are shares of revenue per column."""
    years, revenue = {}, Decimal(1000)
    for index, year in enumerate(range(2019, 2025)):
        if index:
            revenue *= 1 + Decimal(str(rates[index]))
        row = {"Revenues": revenue.quantize(Decimal(1))}
        for tag, shares in columns.items():
            share = shares[index] if isinstance(shares, (list, tuple)) else shares
            row[tag] = None if share is None else (revenue * Decimal(str(share))).quantize(Decimal(1))
        years[year] = row
    return years


def measures(tmp_path, years, *, extra=(), **options):
    path = tmp_path / "growth.sqlite3"
    seed(path, years, extra=extra)
    with database(path) as connection:
        record = classification.classify(connection, CIK, "2025-06-30", quote=options.get("quote"))
        found = growth.measures(connection, CIK, "2025-06-30", classification=record, **options)
    return record, {row["metric"]: row for row in found}


def test_growth_history_lists_revenue_growth_and_margin_trends(tmp_path):
    years = company(GrossProfit=[0.40, 0.41, 0.42, 0.43, 0.44, 0.45], OperatingIncomeLoss=0.20,
                    ResearchAndDevelopmentExpense=[0.10, 0.09, 0.08, 0.07, 0.06, 0.05],
                    SellingGeneralAndAdministrativeExpense=0.15, NetIncomeLoss=0.10)
    _, found = measures(tmp_path, years)
    assert list(found) == ["revenue_growth", "gross_margin", "operating_margin", "research_intensity",
                           "selling_intensity", "sustainable_growth", "peg"]
    assert found["peg"]["status"] == "price_unverified"
    revenue = found["revenue_growth"]
    assert revenue["id"].startswith("G-") and tier(revenue) == 1 and revenue["status"] == "ok"
    assert Decimal(revenue["value"]) == pytest.approx(Decimal("0.10"), abs=Decimal("0.0005"))
    assert set(revenue["windows"]) == {"3", "5"} and len(revenue["history"]) == 5
    assert revenue["fiscal_years"] == ["2019-12-31", "2024-12-31"]
    gross = found["gross_margin"]
    assert Decimal(gross["value"]) == pytest.approx(Decimal("0.45"), abs=Decimal("0.0001"))
    assert Decimal(gross["change"]) == pytest.approx(Decimal("0.05"), abs=Decimal("0.0001")) and len(gross["history"]) == 6
    research = found["research_intensity"]
    assert Decimal(research["change"]) == pytest.approx(Decimal("-0.05"), abs=Decimal("0.001"))
    assert "百分点" in research["reason"] and all(key.startswith("O-") for key in research["inputs"])
    assert found["sustainable_growth"]["status"] == "missing"
    assert "只在财务和完整研究中计算" in found["sustainable_growth"]["reason"]



def test_a_pre_tax_margin_is_named_as_such(tmp_path):
    years = company(IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest=0.08)
    _, found = measures(tmp_path, years)
    margin = found["operating_margin"]
    assert margin["status"] == "ok" and margin["label"] == "增长·税前利润率"
    assert margin["source"].startswith("IncomeLoss") and "财年税前利润率 8.0%" in margin["reason"]
    assert "营业利润率" not in margin["reason"]
    assert any(line.startswith("- **税前利润率**") for line in growth_lines([margin], {}))
    assert measures(tmp_path / "x", company(OperatingIncomeLoss=0.2))[1]["operating_margin"]["label"] == "增长·营业利润率"

def test_peg_joins_fast_growers_and_stalwarts_with_a_verified_quote(tmp_path):
    years = company((0.15,) * 6, NetIncomeLoss=0.10, OperatingIncomeLoss=0.20)
    shares = (("dei", "EntityCommonStockSharesOutstanding", "shares", "2025-02-01", 100),)
    record, found = measures(tmp_path, years, extra=shares, quote=QUOTE)
    assert record["value"] == ["stalwart"]
    peg = found["peg"]
    # Price 2.50 × 100 shares over net income of about 201; earnings grew 15% a year.
    assert peg["status"] == "ok" and tier(peg) == 3 and peg["license"] == QUOTE["license"]
    assert Decimal(peg["price_to_earnings"]) == pytest.approx(Decimal(250) / Decimal(201), abs=Decimal("0.0001"))
    assert Decimal(peg["value"]) == pytest.approx(Decimal(peg["price_to_earnings"]) / Decimal(15), abs=Decimal("0.001"))
    assert peg["inputs"][:2] == [record["id"], QUOTE["id"]]
    (tmp_path / "unpriced").mkdir()
    _, unpriced = measures(tmp_path / "unpriced", years, extra=shares)
    assert unpriced["peg"]["status"] == "price_unverified" and tier(unpriced["peg"]) == 1
    (tmp_path / "slow").mkdir()
    _, slow = measures(tmp_path / "slow", company((0.02,) * 6, NetIncomeLoss=0.10), quote=QUOTE)
    assert "peg" not in slow


def test_sustainable_growth_reads_the_incremental_return_check():
    window = {"status": "ok", "delta_nopat": "60.00", "delta_invested_capital": "300.00",
              "base": {"nopat": "100.00"}, "latest": {"nopat": "160.00"},
              "fiscal_years": ["2019-12-31", "2022-12-31", "2024-12-31"]}
    review = {"incremental_returns": {"windows": {"3": {"status": "missing"}, "5": window}}}
    checks = [{"id": "R-0000000000000005", "section": "incremental_returns", "window": "5",
               "available_at": "2025-02-15T21:00:00+00:00"}]
    record = growth._sustainable(CIK, review, checks)
    # A 20% incremental return × (300 ÷ 5 a year ÷ average NOPAT of 130).
    assert record["incremental_return"] == "0.200000" and record["reinvestment_rate"] == "0.461538"
    assert record["value"] == "0.092308" and record["inputs"] == ["R-0000000000000005"] and record["window"] == 5


def test_cyclical_companies_get_no_growth_band(tmp_path):
    rows = company((0, 0.3, -0.2, 0.25, 0.1, -0.15), NetIncomeLoss=[0.02, 0.12, 0.03, 0.15, 0.10, 0.05],
                   OperatingIncomeLoss=[0.04, 0.20, 0.05, 0.25, 0.18, 0.08])
    record, _ = measures(tmp_path, rows)
    assert record["value"] == ["cyclical"] and "周期型不按增长分档" in record["basis"]["cyclical"]
    assert record["metrics"]["earnings_cagr"] is not None and record["metrics"]["growth_basis"] == "earnings"


def test_normalized_cash_uses_the_average_free_cash_margin_of_the_cycle(tmp_path):
    years = company((0.10,) * 6, **{CFO: [0.10, 0.20, 0.30, 0.10, 0.20, 0.30], CAPEX: 0.05})
    path = tmp_path / "cycle.sqlite3"
    seed(path, years)
    with database(path) as connection:
        record = cycle.normalized_cash(connection, CIK, "2025-06-30")
        everything = cycle.records(connection, CIK, "2025-06-30")
    assert record["id"].startswith("P-") and record["status"] == "ok" and tier(record) == 1
    assert Decimal(record["average_margin"]) == pytest.approx(Decimal("0.15"), abs=Decimal("0.001"))
    latest = Decimal(years[2024]["Revenues"])
    assert Decimal(record["value"]) == pytest.approx(latest * Decimal(record["average_margin"]), abs=Decimal("0.01"))
    assert Decimal(record["latest_margin"]) == pytest.approx(Decimal("0.25"), abs=Decimal("0.001"))
    assert [row["kind"] for row in everything] == ["cycle_position", "cycle_position", "cycle_normalized"]
    (tmp_path / "short").mkdir()
    short = dict(years)
    for year in (2019, 2020):
        short[year] = {**short[year], CFO: None}
    seed(tmp_path / "short" / "cycle.sqlite3", short)
    with database(tmp_path / "short" / "cycle.sqlite3") as connection:
        missing = cycle.normalized_cash(connection, CIK, "2025-06-30")
    assert missing["status"] == "missing" and missing["value"] is None and "不足" in missing["reason"]
