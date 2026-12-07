"""Financial safety (S-): Graham's measures from annual SEC data, with his figures kept only as references."""

from pantheon.finance import safety
from pantheon.research.evidence import tier
from pantheon.research.report import safety_lines
from pantheon.storage.db import database

CIK = "0000000042"
QUOTE = {"id": "Q-0000000000000001", "value": "2.50", "license": "fixture license",
         "available_at": "2025-03-01T21:00:00+00:00"}


def seed(path, years, *, extra=()):
    """One 10-K per fiscal year. `years` maps a year to {tag: value} for duration facts and {"@tag": value} for
    instants at the fiscal year end; `extra` adds (taxonomy, tag, unit, end, value) instants to the last filing."""
    with database(path) as connection:
        connection.execute("INSERT INTO company VALUES (?, 'Safety Co', '[\"SAFE\"]', '[\"NYSE\"]', '3500', "
                           "'fixture', '2025-01-01T00:00:00+00:00')", (CIK,))
        ordered = sorted(years)
        for index, year in enumerate(ordered):
            accession = f"0000000042-{year % 100:02d}-{index:06d}"
            filed, available = f"{year + 1}-02-15", f"{year + 1}-02-15T21:00:00.000000+00:00"
            connection.execute(
                "INSERT INTO filing (cik, accession, form, filed, period_end, accepted_at, available_at, source, "
                "submissions_source, fetched_at) VALUES (?, ?, '10-K', ?, ?, ?, ?, 'https://www.sec.gov/x', 'x', ?)",
                (CIK, accession, filed, f"{year}-12-31", available, available, available))
            rows = [("us-gaap", tag.lstrip("@"), "USD", "" if tag.startswith("@") else f"{year}-01-01",
                     f"{year}-12-31", "instant" if tag.startswith("@") else "annual", value)
                    for tag, value in years[year].items() if value is not None]
            if year == ordered[-1]:
                rows.extend((taxonomy, tag, unit, "", end, "instant", value) for taxonomy, tag, unit, end, value in extra)
            for taxonomy, tag, unit, start, end, kind, value in rows:
                connection.execute(
                    "INSERT INTO observation VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'x', ?)",
                    (f"{year}{taxonomy}{tag}{end}", CIK, accession, taxonomy, tag, unit, start, end, kind, str(value),
                     filed, available, available))
        connection.commit()


def measures(tmp_path, years, *, extra=(), quote=None):
    path = tmp_path / "safety.sqlite3"
    seed(path, years, extra=extra)
    with database(path) as connection:
        return {row["metric"]: row for row in safety.measures(connection, CIK, "2025-06-30", quote=quote)}


INCOME = [50, 60, -10, 40, 80, 90, 30, 100, 110, 120]
OPERATING = [100, 100, 20, 100, 100, 100, 100, 100, 100, 100]


def history(**latest):
    years = {}
    for index, year in enumerate(range(2015, 2025)):
        years[year] = {"Revenues": 1000, "NetIncomeLoss": INCOME[index], "OperatingIncomeLoss": OPERATING[index],
                       "InterestExpense": 10, "PaymentsOfDividendsCommonStock": 20 if year >= 2019 else None}
    years[2024].update({f"@{tag}": value for tag, value in latest.items()})
    return years


SHARES = (("dei", "EntityCommonStockSharesOutstanding", "shares", "2025-02-01", 100),)


def test_graham_measures_are_computed_with_references_beside_them(tmp_path):
    found = measures(tmp_path, history(AssetsCurrent=600, LiabilitiesCurrent=200, LongTermDebtNoncurrent=300,
                                       Liabilities=700), extra=SHARES)
    assert list(found) == ["current_ratio", "working_capital_to_long_term_debt", "interest_coverage",
                           "earnings_stability", "dividend_record", "ncav"]
    for record in found.values():
        assert record["id"].startswith("S-") and tier(record) == 1 and record["fiscal_year_end"] == "2024-12-31"
        assert record["label"].startswith("财务安全·") and all(key.startswith("O-") for key in record["inputs"])
    current = found["current_ratio"]
    assert current["value"] == "3.000000" and current["meets_reference"] is True
    assert current["reference"]["value"] == "2" and "页码待核对" in current["reference"]["source"]
    working = found["working_capital_to_long_term_debt"]
    assert working["value"] == "1.333333" and working["working_capital"] == "400.00"
    assert working["long_term_debt_tag"] == "LongTermDebtNoncurrent"
    coverage = found["interest_coverage"]
    assert coverage["value"] == "10.000000" and coverage["lowest"]["end"] == "2017-12-31"
    assert coverage["lowest"]["value"] == "2.000000" and len(coverage["history"]) == 10
    stability = found["earnings_stability"]
    assert stability["value"] == "9" and stability["years_covered"] == 10 and stability["loss_years"] == ["2017-12-31"]
    assert stability["largest_decline"] == {"from": "2016-12-31", "to": "2017-12-31", "value": "1.166667"}
    assert stability["meets_reference"] is False
    dividends = found["dividend_record"]
    assert dividends["value"] == "6" and dividends["consecutive_years"] == 6
    assert dividends["unreported_years"] == ["2015-12-31", "2016-12-31", "2017-12-31", "2018-12-31"]
    assert dividends["meets_reference"] is None and "2018-12-31，是否中断派息须查当年现金流量表" in dividends["reason"]
    ncav = found["ncav"]
    assert ncav["value"] == "-100.00" and ncav["per_share"] == "-1.000000" and ncav["shares_end"] == "2025-02-01"
    assert ncav["assumptions"] == ["未申报优先股科目，按没有优先股计算"]


def test_ncav_falls_back_to_liabilities_and_equity_and_a_quote_adds_price_to_ncav(tmp_path):
    found = measures(tmp_path, history(AssetsCurrent=900, LiabilitiesCurrent=200, LiabilitiesAndStockholdersEquity=2000,
                                       StockholdersEquity=1500, PreferredStockValue=100),
                     extra=SHARES, quote=QUOTE)
    ncav = found["ncav"]
    # 900 current assets − (2,000 − 1,500) liabilities − 100 preferred.
    assert ncav["value"] == "300.00" and ncav["per_share"] == "3.000000"
    assert ncav["liabilities_method"] == "liabilities_and_equity_minus_parent_equity"
    assert ncav["assumptions"] == ["未单列非控股权益；若存在，负债被高估，净流动资产价值偏保守"]
    price = found["price_to_ncav"]
    assert price["value"] == "0.833333" and price["meets_reference"] is False and price["market_cap"] == "250.00"
    assert tier(price) == 3 and price["license"] == "fixture license"
    assert price["inputs"][:2] == [ncav["id"], QUOTE["id"]] and price["available_at"] == QUOTE["available_at"]
    debt = found["working_capital_to_long_term_debt"]
    assert debt["status"] == "missing" and debt["code"] == "debt_not_reported" and "须查资产负债表" in debt["reason"]


def test_missing_and_noncomparable_inputs_are_reported_not_guessed(tmp_path):
    years = history(AssetsCurrent=600, LiabilitiesCurrent=200, LongTermDebtNoncurrent=0, Liabilities=500)
    for year in range(2015, 2025):
        years[year]["PaymentsOfDividendsCommonStock"] = None
    years[2024]["InterestExpense"] = None
    found = measures(tmp_path, years)
    assert found["working_capital_to_long_term_debt"]["status"] == "noncomparable"
    assert found["working_capital_to_long_term_debt"]["code"] == "no_long_term_debt"
    assert found["interest_coverage"]["status"] == "missing" and "须查附注" in found["interest_coverage"]["reason"]
    dividends = found["dividend_record"]
    assert dividends["status"] == "partial" and dividends["code"] == "no_dividend_reported" and dividends["value"] == "0"
    assert found["ncav"]["status"] == "partial" and found["ncav"]["code"] == "shares_missing"
    assert "price_to_ncav" not in found

    (tmp_path / "short").mkdir()
    short = measures(tmp_path / "short", {year: {"Revenues": 1000, "NetIncomeLoss": 10} for year in range(2021, 2025)})
    assert short["earnings_stability"]["code"] == "insufficient_history"
    assert short["current_ratio"]["status"] == "missing" and "流动资产和流动负债" in short["current_ratio"]["reason"]


def steady(first, last, *, dividends=20):
    return {year: {"Revenues": 1000, "NetIncomeLoss": 50, "OperatingIncomeLoss": 100, "InterestExpense": 10,
                   "PaymentsOfDividendsCommonStock": dividends} for year in range(first, last + 1)}


def test_short_coverage_without_a_failure_cannot_be_held_against_grahams_period(tmp_path):
    found = measures(tmp_path, steady(2017, 2024))
    stability, dividends = found["earnings_stability"], found["dividend_record"]
    assert stability["years_covered"] == 8 and stability["loss_years"] == [] and stability["meets_reference"] is None
    assert dividends["consecutive_years"] == 8 and dividends["meets_reference"] is None
    for record in (stability, dividends):
        assert "已入库的年报只连续覆盖 8 年" in record["reason"] and "--archive-since" in record["reason"]
        assert "XBRL" in record["reason"]
    lines = "\n".join(safety_lines(list(found.values()), {}))
    assert "过去十年每年都有盈利，已入库的年报不足以对照" in lines
    assert "至少连续二十年不间断派息，已入库的年报不足以对照" in lines and "未达到" not in lines


def test_a_loss_or_a_zero_dividend_within_the_coverage_fails_the_reference(tmp_path):
    years = steady(2017, 2024)
    years[2019]["NetIncomeLoss"] = -5
    years[2021]["PaymentsOfDividendsCommonStock"] = 0
    found = measures(tmp_path, years)
    assert found["earnings_stability"]["meets_reference"] is False
    dividends = found["dividend_record"]
    assert dividends["consecutive_years"] == 3 and dividends["meets_reference"] is False
    assert "2021-12-31 申报的股息支付不为正" in dividends["reason"] and "--archive-since" not in dividends["reason"]


def test_long_enough_coverage_meets_the_reference(tmp_path):
    found = measures(tmp_path, steady(2005, 2024))
    assert found["earnings_stability"]["years_covered"] == 20 and found["earnings_stability"]["meets_reference"] is True
    assert found["dividend_record"]["consecutive_years"] == 20 and found["dividend_record"]["meets_reference"] is True
    assert "--archive-since" not in found["dividend_record"]["reason"]

    (tmp_path / "xbrl").mkdir()
    early = measures(tmp_path / "xbrl", steady(2007, 2024))["dividend_record"]
    assert early["meets_reference"] is None and "已到 XBRL 财务数据的起点" in early["reason"]
    assert "--archive-since" not in early["reason"]
