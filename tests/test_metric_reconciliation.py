"""Annual screening accepts exact, traced reconciliations and leaves ambiguous balances unresolved."""

from datetime import date, timedelta

from pantheon.finance import scenario_template
from pantheon.finance.metrics import (
    CASH, CASH_WITH_RESTRICTED, CFO, CURRENT_DEBT, DEPRECIATION, EQUITY, LONG_CURRENT, LONG_DEBT, LONG_NONCURRENT,
    OPERATING_INCOME, PRETAX_INCOME, REVENUE, TAX_EXPENSE, TOTAL_DEBT, extract_metrics,
)
from pantheon.storage.db import database
from test_screen_metrics import CIK, CUT, PERIODS, filing, issuer, observations


START, END, FILED = PERIODS[0]
OPENING = (date.fromisoformat(START) - timedelta(days=1)).isoformat()
PPE = "PaymentsToAcquirePropertyPlantAndEquipment"
INCOME = {CFO: 100, PPE: 20, OPERATING_INCOME: 50, DEPRECIATION[0]: 10, PRETAX_INCOME[0]: 100, TAX_EXPENSE: 20,
          REVENUE[0]: 400}
NO_SHORT_DEBT = {LONG_DEBT: 40, LONG_NONCURRENT: 40, "LiabilitiesCurrent": 100, "AccountsPayableCurrent": 50,
                 "AccruedLiabilitiesCurrent": 45, "EmployeeRelatedLiabilitiesCurrent": 20,
                 "OperatingLeaseLiabilityCurrent": 5, CASH: 30, EQUITY[1]: 140}


def report(connection, closing, opening, *, income=INCOME):
    document = filing(connection, CIK, FILED, END)
    observations(connection, CIK, document, START, END, income)
    for day, values in ((END, closing), (OPENING, opening)):
        if values:
            observations(connection, CIK, document, "", day, values)
    return document


def balance_metrics(closing, opening):
    with database(":memory:") as connection:
        issuer(connection)
        report(connection, closing, opening)
        return extract_metrics(connection, CIK, CUT)


def test_matches_disjoint_current_liabilities_with_both_columns_as_sources():
    result = balance_metrics(NO_SHORT_DEBT, NO_SHORT_DEBT)
    debt = result["metrics"]["net_debt"]
    assert result["net_debt"] == "10" and result["roic_pct"] == "26.66666667"
    assert debt["details"]["debt_components"] == {LONG_DEBT: 1}
    [check] = debt["details"]["reconciliations"]
    assert check["dates"] == [END, OPENING]
    assert check["other_lines"] == ["AccountsPayableCurrent", "AccruedLiabilitiesCurrent", "OperatingLeaseLiabilityCurrent"]
    assert {row["end"] for row in debt["sources"] if row["tag"] == "LiabilitiesCurrent"} == {END, OPENING}


def test_rejects_lone_column_overlapping_subtotal_and_separately_disclosed_debt():
    overlap = {**NO_SHORT_DEBT, "LiabilitiesCurrent": 120}
    unexplained_debt = {**NO_SHORT_DEBT, "ShortTermBankLoansAndNotesPayable": 20}
    conflicting_split = {**NO_SHORT_DEBT, LONG_NONCURRENT: 39}
    for closing, opening in ((NO_SHORT_DEBT, {}), (overlap, overlap),
                             (NO_SHORT_DEBT, unexplained_debt), (NO_SHORT_DEBT, conflicting_split)):
        assert balance_metrics(closing, opening)["metrics"]["net_debt"]["status"] == "missing"


def test_only_the_arithmetic_observations_are_prefilled_in_valuation_template():
    common = {LONG_DEBT: 45, LONG_CURRENT: 5, LONG_NONCURRENT: 40, "AccountsPayableCurrent": 50,
              "OtherLiabilitiesCurrent": 45, CASH: 30, EQUITY[1]: 140}
    with database(":memory:") as connection:
        issuer(connection)
        report(connection, {**common, "CommercialPaper": 10, "LiabilitiesCurrent": 110},
               {**common, "CommercialPaper": 0, "LiabilitiesCurrent": 100})
        debt = extract_metrics(connection, CIK, CUT)["metrics"]["net_debt"]
        assert debt["value"] == "25"
        assert {row["tag"] for row in debt["sources"]} >= {"LiabilitiesCurrent", "CommercialPaper", LONG_CURRENT}
        template = scenario_template.build(connection, CIK, CUT)
        components = {row["tag"]: (row["role"], row["component_sign"]) for row in template["basis"]
                      if row["role"] in ("debt_component", "cash_component")}
    assert components == {LONG_DEBT: ("debt_component", 1), "CommercialPaper": ("debt_component", 1),
                          CASH: ("cash_component", 1)}


def test_short_debt_requires_exact_reported_parts_with_no_guessed_rounding():
    debt = {CURRENT_DEBT: 9512, LONG_CURRENT: 5377, LONG_NONCURRENT: 24995, "CommercialPaper": 4108,
            "OtherShortTermBorrowings": 27, CASH: 9000, EQUITY[1]: 50000}
    closing = {tag: value * 1_000_000 for tag, value in debt.items()}
    exact = balance_metrics(closing, {})
    assert exact["metrics"]["net_debt"]["details"]["funded_debt"] == "34507000000"
    assert balance_metrics({**closing, CURRENT_DEBT: 9513 * 1_000_000}, {})["net_debt"] is None
    # A named bank loan can already be a part of the catch-all "other short-term borrowings".
    overlap = {**closing, CURRENT_DEBT: 9539 * 1_000_000, "ShortTermBankLoansAndNotesPayable": 27 * 1_000_000}
    assert balance_metrics(overlap, {})["net_debt"] is None


def test_arithmetic_does_not_establish_the_scope_of_combined_cash():
    closing = {TOTAL_DEBT: 20, EQUITY[1]: 50, CASH_WITH_RESTRICTED: 10, "AssetsCurrent": 35,
               "AccountsReceivableNetCurrent": 6, "InventoryNet": 7, "PrepaidExpenseAndOtherAssetsCurrent": 12}
    assert balance_metrics(closing, closing)["net_debt"] is None
    separated = {**closing, "RestrictedCashAndCashEquivalents": 2}
    assert balance_metrics(separated, separated)["net_debt"] == "12"


def test_pretax_bridge_requires_each_annual_column_and_keeps_origins():
    costs = {"CostOfGoodsAndServicesSold": 100, "ResearchAndDevelopmentExpense": 80,
             "SellingGeneralAndAdministrativeExpense": 60}
    annuals = ((START, END), ("2024-01-29", "2025-01-26"), ("2023-01-30", "2024-01-28"))
    balance = {TOTAL_DEBT: 60, CASH: 30, EQUITY[1]: 100}
    income = {CFO: 100, PPE: 20, DEPRECIATION[0]: 10, TAX_EXPENSE: 30}
    with database(":memory:") as connection:
        issuer(connection)
        document = report(connection, balance, balance, income=income)
        for start, end in annuals:
            observations(connection, CIK, document, start, end,
                         {REVENUE[0]: 400, **costs, "NonoperatingIncomeExpense": -10, PRETAX_INCOME[0]: 150})
        result = extract_metrics(connection, CIK, CUT)
        observations(connection, CIK, document, *annuals[1], {OPERATING_INCOME: 159})
        mismatch = extract_metrics(connection, CIK, CUT)

    ebitda = result["metrics"]["ebitda"]
    assert ebitda["value"] == "170" and result["roic_pct"] == "98.46153846"
    [proof] = ebitda["details"]["reconciliations"]
    assert proof["cost_lines"] == list(costs) and proof["periods"] == [list(period) for period in annuals]
    assert {row["end"] for row in ebitda["sources"] if row["tag"] in costs} == {end for _, end in annuals}
    assert mismatch["metrics"]["ebitda"]["status"] == "missing"
