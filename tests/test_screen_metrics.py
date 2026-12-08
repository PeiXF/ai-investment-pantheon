from datetime import date, timedelta

import pytest

from pantheon.storage.db import database
from pantheon.finance.metrics import (
    CASH, CFO, DEPRECIATION, EQUITY, FINANCE_LEASES, LONG_CURRENT, LONG_DEBT,
    LONG_NONCURRENT, OPERATING_INCOME, PRETAX_INCOME, REVENUE, TAX_EXPENSE,
    TOTAL_DEBT_WITH_LEASES, PredecessorHistory, extract_metrics,
)


CIK = "0000000042"
OTHER = "0000000043"
CUT = "2026-04-01"
PRODUCTIVE = "PaymentsToAcquireProductiveAssets"
PPE = "PaymentsToAcquirePropertyPlantAndEquipment"
PERIODS = (("2025-01-27", "2026-02-01", "2026-03-01"),
           ("2024-01-29", "2025-01-26", "2025-03-01"),
           ("2023-01-30", "2024-01-28", "2024-03-01"),
           ("2022-01-31", "2023-01-29", "2023-03-01"))


def issuer(connection, cik=CIK):
    connection.execute("INSERT INTO company VALUES (?, 'Example', '[\"EX\"]', '[\"NYSE\"]', '3570', 'fixture', 'now')",
                       (cik,))


def filing(connection, cik, filed, end, *, form="10-K", sequence=1):
    accession = f"{cik}-{filed[2:4]}-{sequence:06d}"
    stamp = filed + "T20:00:00.000000+00:00"
    link = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/report.htm"
    connection.execute(
        """INSERT INTO filing (cik, accession, form, filed, period_end, accepted_at, available_at,
                              source, submissions_source, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (cik, accession, form, filed, end, stamp, stamp, link, "submissions", stamp),
    )
    return accession, stamp


def observations(connection, cik, document, start, end, values, *, kind=None):
    accession, stamp = document
    for tag, value in values.items():
        identifier = f"{accession}/{start}/{end}/{tag}/{value}"
        connection.execute(
            """INSERT INTO observation (id, cik, accession, taxonomy, tag, unit, start, end, kind, value,
                                       fact_filed, available_at, source, fetched_at)
               VALUES (?, ?, ?, 'us-gaap', ?, 'USD', ?, ?, ?, ?, ?, ?, 'companyfacts', ?)""",
            (identifier, cik, accession, tag, start, end, kind or ("annual" if start else "instant"),
             str(value), stamp[:10], stamp, stamp),
        )


def annual(connection, cik, period, *, equity=140):
    start, end, filed = period
    document = filing(connection, cik, filed, end)
    observations(connection, cik, document, start, end, {
        CFO: 100, PRODUCTIVE: 25, PPE: 20, OPERATING_INCOME: 50, DEPRECIATION[0]: 10,
        PRETAX_INCOME[1]: 100, TAX_EXPENSE: 20, REVENUE[0]: 400,
    })
    previous_end = (date.fromisoformat(start) - timedelta(days=1)).isoformat()
    for balance_date in (previous_end, end):
        observations(connection, cik, document, "", balance_date, {
            CASH: 30, TOTAL_DEBT_WITH_LEASES: 100, FINANCE_LEASES[0]: 10, EQUITY[0]: equity,
        })
    return document


def test_screen_metrics_linked_years_and_auditable_proxies():
    with database(":memory:") as connection:
        issuer(connection)
        for period in PERIODS[:4]:
            annual(connection, CIK, period)
        result = extract_metrics(connection, CIK, CUT, years=5)
    assert result["fiscal_year_end"] == "2026-02-01"
    assert result["data_as_of"] == "2026-03-01"
    assert result["source"].endswith("report.htm")
    assert [year["days"] for year in result["fiscal_years"]] == [371, 364, 364, 364, None]
    assert [result[f"fcf_y{index}"] for index in range(1, 6)] == ["75", "75", "75", "75", None]
    assert result["ebitda"] == "60" and result["net_debt"] == "60" and result["net_debt_to_ebitda"] == "1"
    assert result["roic_pct"] == "20" and result["roic_y3_pct"] == "20" and result["revenue_y1"] == "400"
    assert result["invested_capital_y1"] == "200"
    assert result["fiscal_years"][0]["invested_capital"]["details"]["both_positive"]
    debt = result["metrics"]["net_debt"]
    assert debt["details"]["funded_debt"] == "90"
    assert {source["tag"] for source in debt["sources"]} == {CASH, TOTAL_DEBT_WITH_LEASES, FINANCE_LEASES[0]}
    assert result["fiscal_years"][0]["fcf"]["details"]["capex_tag"] == PRODUCTIVE
    assert len({source["accession"] for source in result["metrics"]["roic_pct"]["sources"]}) == 1


def test_restatement_does_not_combine_changed_cfo_and_old_capex():
    start, end, _ = PERIODS[0]
    with database(":memory:") as connection:
        issuer(connection)
        annual(connection, CIK, PERIODS[0])
        amendment = filing(connection, CIK, "2026-03-10", end, form="10-K/A", sequence=2)
        observations(connection, CIK, amendment, start, end, {CFO: 150})
        assert extract_metrics(connection, CIK, "2026-03-09")["fcf_y1"] == "75"
        mixed = extract_metrics(connection, CIK, CUT)
        assert mixed["fcf_y1"] is None and mixed["fiscal_years"][0]["fcf"]["code"] == "conflicting_versions"
        observations(connection, CIK, amendment, start, end, {PPE: 0})
        result = extract_metrics(connection, CIK, CUT)
    assert result["fcf_y1"] == "150"
    assert {item["accession"] for item in result["fiscal_years"][0]["fcf"]["sources"]} == {amendment[0]}


def test_cash_bridge_ignores_quarterly_and_different_period_capex():
    start, end, filed = PERIODS[0]
    with database(":memory:") as connection:
        issuer(connection)
        report = filing(connection, CIK, filed, end)
        observations(connection, CIK, report, start, end, {CFO: 90})
        observations(connection, CIK, report, "2025-11-01", end, {PPE: 30}, kind="quarter")
        quarter = filing(connection, CIK, "2026-03-11", end, form="10-Q", sequence=3)
        observations(connection, CIK, quarter, start, end, {CFO: 50, PPE: 20})
        for period in PERIODS[2:4]:
            annual(connection, CIK, period)
        result = extract_metrics(connection, CIK, CUT)
    assert result["fcf_y1"] is None and result["fcf_y2"] is None
    assert result["fcf_y3"] == "75"
    assert result["fiscal_years"][1]["consecutive"] is False


def test_cross_year_capex_definition_change_is_visible_to_ranker():
    start, end, filed = PERIODS[0]
    with database(":memory:") as connection:
        issuer(connection)
        report = filing(connection, CIK, filed, end)
        observations(connection, CIK, report, start, end, {CFO: 100, PPE: 20})
        for period in PERIODS[1:3]:
            annual(connection, CIK, period)
        result = extract_metrics(connection, CIK, CUT)
    assert result["fcf_y1"] == "80" and result["fcf_y2"] == "75"
    assert set(result["noncomparable"]) >= {"fcf_y1", "fcf_y2", "fcf_y3"}


def test_absent_short_borrowings_differs_from_disclosed_zero():
    start, end, filed = PERIODS[0]
    with database(":memory:") as connection:
        issuer(connection)
        report = filing(connection, CIK, filed, end)
        observations(connection, CIK, report, start, end, {OPERATING_INCOME: 50, DEPRECIATION[0]: 10})
        observations(connection, CIK, report, "", end, {CASH: 40, LONG_DEBT: 40, LONG_CURRENT: 10, LONG_NONCURRENT: 30})
        missing = extract_metrics(connection, CIK, CUT)
        assert missing["net_debt"] is None and missing["metrics"]["net_debt"]["status"] == "missing"
        observations(connection, CIK, report, "", end, {"ShortTermBorrowings": 0, "CommercialPaper": 0})
        known = extract_metrics(connection, CIK, CUT)
    assert known["net_debt"] == "0" and known["net_debt_to_ebitda"] == "0"


def test_predecessor_history_without_a_current_issuer_annual_report():
    with database(":memory:") as connection:
        issuer(connection)
        issuer(connection, OTHER)
        for period in PERIODS[:4]:
            annual(connection, OTHER, period)
        predecessor = PredecessorHistory(OTHER, "2025-02-01", "https://www.sec.gov/example")
        result = extract_metrics(connection, CIK, CUT, predecessor=predecessor)
    assert result["predecessor"]["history_only"] is True
    assert result["cik"] == CIK and result["fiscal_year_end"] == "2025-01-26"
    assert result["fcf_y1"] == "75" and result["fcf_y3"] == "75"
    assert {year["cik"] for year in result["fiscal_years"]} == {OTHER}
    assert result["roic_pct"] is None and result["net_debt"] is None
    assert result["metrics"]["net_debt_to_ebitda"]["code"] == "predecessor_history_only"


def test_nonpositive_invested_capital_is_structural_and_auditable():
    with database(":memory:") as connection:
        issuer(connection)
        annual(connection, CIK, PERIODS[0], equity=-70)
        result = extract_metrics(connection, CIK, CUT)
    assert result["invested_capital_y1"] == "-10"
    assert "roic_y1_pct" in result["noncomparable"]
    assert result["metrics"]["roic_pct"]["code"] == "nonpositive_invested_capital"
    assert result["fiscal_years"][0]["invested_capital"]["details"]["both_positive"] is False


def test_reconciles_reported_commercial_paper_and_cash_without_zero_fill():
    start, end, filed = PERIODS[0]
    with database(":memory:") as connection:
        issuer(connection)
        report = filing(connection, CIK, filed, end)
        observations(connection, CIK, report, start, end, {"GrossProfit": 100, "OperatingExpenses": 50, DEPRECIATION[0]: 10})
        observations(connection, CIK, report, "", end, {
            LONG_DEBT: 40, LONG_CURRENT: 10, LONG_NONCURRENT: 30, "CommercialPaper": 5,
            "LiabilitiesCurrent": 100, "AccountsPayableCurrent": 60, "OtherLiabilitiesCurrent": 15,
            "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents": 32,
            "RestrictedCashAndCashEquivalents": 2,
        })
        incomplete = extract_metrics(connection, CIK, CUT)
        assert incomplete["net_debt"] is None
        observations(connection, CIK, report, "", end, {"ContractWithCustomerLiabilityCurrent": 10})
        complete = extract_metrics(connection, CIK, CUT)
    assert complete["net_debt"] == "15" and complete["ebitda"] == "60" and complete["net_debt_to_ebitda"] == "0.25"
    sources = complete["metrics"]["net_debt_to_ebitda"]["sources"]
    assert {"GrossProfit", "OperatingExpenses", "CommercialPaper", "RestrictedCashAndCashEquivalents"} <= {
        source["tag"] for source in sources
    }


def test_supplementary_views_add_leases_investments_and_sbc_without_changing_core_measures():
    from pantheon.finance.metrics import OPERATING_LEASES, SHARE_BASED_COMPENSATION

    with database(":memory:") as connection:
        issuer(connection)
        documents = [annual(connection, CIK, period) for period in PERIODS[:3]]
        baseline = extract_metrics(connection, CIK, CUT)
        start, end, _ = PERIODS[0]
        previous_end = (date.fromisoformat(start) - timedelta(days=1)).isoformat()
        observations(connection, CIK, documents[0], start, end, {SHARE_BASED_COMPENSATION: 30})
        observations(connection, CIK, documents[0], "", end, {OPERATING_LEASES: 120, "ShortTermInvestments": 20})
        observations(connection, CIK, documents[0], "", previous_end, {"ShortTermInvestments": 20})
        result = extract_metrics(connection, CIK, CUT)

    core = ("fcf_y1", "fcf_y2", "fcf_y3", "net_debt", "ebitda", "net_debt_to_ebitda", "roic_pct", "roic_y2_pct")
    assert {key: result[key] for key in core} == {key: baseline[key] for key in core}
    assert result["data_available_at"] == baseline["data_available_at"]
    views = result["supplementary"]
    leases = views["net_debt_with_leases"]
    assert leases["value"] == "190" and leases["method"] == "funded_debt_plus_finance_and_operating_leases_minus_cash"
    assert leases["details"]["operating_lease_tag"] == OPERATING_LEASES and leases["details"]["finance_leases"] == "10"
    assert views["net_debt_with_leases_to_ebitda"]["value"] == "3.16666667"
    investments = views["net_debt_less_investments"]
    assert investments["value"] == "40" and investments["details"]["investments_tag"] == "ShortTermInvestments"
    assert views["roic_y1_pct_less_investments"]["value"] == "22.22222222"
    assert views["fcf_after_sbc_y1"]["value"] == "45"
    assert SHARE_BASED_COMPENSATION in {source["tag"] for source in views["fcf_after_sbc_y1"]["sources"]}
    # Absent tags stay missing rather than being read as zero.
    for key in ("fcf_after_sbc_y2", "roic_y2_pct_less_investments"):
        assert views[key]["status"] == "missing" and views[key]["value"] is None
    assert baseline["supplementary"]["net_debt_with_leases"]["status"] == "missing"
    assert baseline["supplementary"]["net_debt_less_investments"]["value"] is None


# Funded debt when filers fold finance leases into their debt lines ------------------------------------------------
CONFLICT = ("noncomparable", "debt_scope_conflict")


@pytest.mark.parametrize("balance, expected", [
    # Combined debt with leases, less the current and noncurrent finance leases reported apart.
    ({TOTAL_DEBT_WITH_LEASES: 100, "FinanceLeaseLiabilityCurrent": 4, "FinanceLeaseLiabilityNoncurrent": 6},
     ("90", "combined_funded_debt_and_finance_leases_less_reported_finance_leases")),
    # Only one side of the leases is reported, so the combined line cannot be cleaned and nothing else is there.
    ({TOTAL_DEBT_WITH_LEASES: 100, "FinanceLeaseLiabilityCurrent": 4}, ("missing", "missing_inputs")),
    # Long-term debt lines that include finance leases, cleaned line by line.
    ({"LongTermDebtAndCapitalLeaseObligationsCurrent": 12, "FinanceLeaseLiabilityCurrent": 2, LONG_NONCURRENT: 30,
      "ShortTermBorrowings": 5}, ("45", "long_term_debt_plus_short_term_borrowings")),
    ({LONG_CURRENT: 10, "LongTermDebtAndCapitalLeaseObligations": 38, "FinanceLeaseLiabilityNoncurrent": 8,
      "ShortTermBorrowings": 0}, ("40", "long_term_debt_plus_short_term_borrowings")),
    ({"LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities": 50, FINANCE_LEASES[0]: 10,
      "ShortTermBorrowings": 5}, ("45", "long_term_debt_plus_short_term_borrowings")),
    # DebtCurrent with finance leases inside, beside the noncurrent debt or the current portion of long-term debt.
    ({LONG_NONCURRENT: 30, "DebtCurrent": 12, "FinanceLeaseLiabilityCurrent": 2},
     ("40", "noncurrent_funded_debt_plus_current_debt_less_finance_leases")),
    ({LONG_DEBT: 40, LONG_CURRENT: 10, LONG_NONCURRENT: 30, "DebtCurrent": 17, "FinanceLeaseLiabilityCurrent": 2},
     ("45", "long_term_debt_plus_reconciled_short_term_borrowings")),
    # Lines that cannot all be true are a scope conflict, not a guess.
    ({TOTAL_DEBT_WITH_LEASES: 5, FINANCE_LEASES[0]: 10}, CONFLICT),
    ({LONG_DEBT: 50, LONG_CURRENT: 10, LONG_NONCURRENT: 30, "ShortTermBorrowings": 0}, CONFLICT),
    ({LONG_DEBT: 40, "ShortTermBorrowings": 5, "CommercialPaper": 8}, CONFLICT),
    ({LONG_NONCURRENT: 30, "DebtCurrent": 12, "FinanceLeaseLiabilityCurrent": 2, "CommercialPaper": 11}, CONFLICT),
    ({LONG_DEBT: 40, LONG_CURRENT: 10, LONG_NONCURRENT: 30, "DebtCurrent": 11, "FinanceLeaseLiabilityCurrent": 2},
     CONFLICT),
])
def test_finance_leases_leave_funded_debt_or_stop_at_a_scope_conflict(balance, expected):
    start, end, filed = PERIODS[0]
    with database(":memory:") as connection:
        issuer(connection)
        report = filing(connection, CIK, filed, end)
        observations(connection, CIK, report, start, end, {OPERATING_INCOME: 50, DEPRECIATION[0]: 10})
        observations(connection, CIK, report, "", end, {CASH: 30, **balance})
        metric = extract_metrics(connection, CIK, CUT)["metrics"]["net_debt"]
    if expected[0] in ("missing", "noncomparable"):
        assert (metric["status"], metric.get("code")) == expected and metric["value"] is None
    else:
        funded, method = expected
        assert metric["details"]["funded_debt"] == funded and metric["details"]["debt_method"] == method
        assert metric["value"] == str(int(funded) - 30)
        assert {source["tag"] for source in metric["sources"]} == {CASH, *balance}
