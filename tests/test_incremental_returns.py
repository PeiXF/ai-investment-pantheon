from copy import deepcopy

import pytest

from pantheon.storage.db import database
from pantheon.finance.incremental_returns import ACQUISITION_TOTAL_TAGS, SEPARATE_ACQUISITION, calculate
from pantheon.finance.metrics import CASH, PRETAX_INCOME, TOTAL_DEBT, extract_incremental_history, extract_metrics


ISSUER = "0000000001"
CUTOFF = "2026-11-24T04:59:59.999999+00:00"


def observation(year, tag, amount):
    return {
        "id": f"{year}-{tag}", "cik": ISSUER, "accession": f"annual-{year}", "form": "10-K",
        "taxonomy": "us-gaap", "tag": tag, "unit": "USD", "value": str(amount),
        "start": f"{year}-01-01", "end": f"{year}-12-31", "available_at": f"{year + 1}-02-01T00:00:00+00:00",
    }


def year_report(year, capital, operating, *, debt=50, cash=20, tax=25):
    operating_source = observation(year, "OperatingIncomeLoss", operating)
    pretax_source = observation(year, PRETAX_INCOME[0], 100)
    tax_source = observation(year, "IncomeTaxExpenseBenefit", tax)
    closing_equity = {**observation(year, "StockholdersEquity", capital - debt + cash), "start": ""}
    report = {
        "cik": ISSUER, "start": f"{year}-01-01", "end": f"{year}-12-31", "days": 365, "consecutive": True,
        "capital_earnings": {
            "status": "ok", "details": {
                "operating_income_method": "OperatingIncomeLoss", "pretax_income_tag": PRETAX_INCOME[0],
                "closing": str(capital), "equity_tag": "StockholdersEquity",
                "closing_net_debt_details": {"funded_debt": str(debt), "cash_equivalents": str(cash),
                                             "debt_method": "reported_funded_debt", "cash_method": "reported_cash"},
            }, "sources": [operating_source, pretax_source, tax_source, closing_equity],
        },
        "revenue": {"status": "ok", "value": "1000", "sources": [observation(year, "Revenues", 1000)]},
    }
    return report


@pytest.fixture
def history():
    return {"cik": ISSUER, "as_of": CUTOFF,
            "fiscal_years": [year_report(2020 + i, 200 + 30 * i, 100 + 20 * i) for i in reversed(range(6))]}


def test_computes_endpoint_change_with_exact_reported_tax_and_capital(history):
    output = calculate(history)
    assert output["status"] == "ready"
    three, five = (output["windows"][key] for key in ("3", "5"))
    assert three["fiscal_years"] == [f"{year}-12-31" for year in (2022, 2023, 2024, 2025)]
    assert (three["value"], three["delta_nopat"], three["delta_invested_capital"]) == ("50.00", "45.00", "90.00")
    assert (five["value"], five["base"]["end"], five["latest"]["end"]) == ("50.00", "2020-12-31", "2025-12-31")
    assert three["base"]["nopat"] == "105.00" and three["latest"]["nopat"] == "150.00"
    assert three["latest"]["effective_tax_rate_pct"] == "25.00"
    assert three["latest"]["equity"] == "320.00"
    assert {row["id"] for row in three["sources"]} >= set(three["latest"]["evidence_ids"])


@pytest.mark.parametrize(("capital", "reason"), [(275, "capital_change_too_small"), (250, "nonpositive_capital_change"),
                                               (10, "capital_base_too_low")])
def test_keeps_amounts_but_guards_small_or_nonpositive_denominators(history, capital, reason):
    history["fiscal_years"][0] = year_report(2025, capital, 200)
    three = calculate(history)["windows"]["3"]
    assert three["status"] == "noncomparable" and three["code"] == reason and three["value"] is None
    assert three["delta_nopat"] == "45.00" and three["delta_invested_capital"] == f"{capital - 260:.2f}"


def test_real_profit_decline_keeps_negative_return_when_capital_increases(history):
    history["fiscal_years"][0] = year_report(2025, 350, 120)
    three = calculate(history)["windows"]["3"]
    assert three["status"] == "ok" and three["value"] == "-16.67"
    assert three["delta_nopat"] == "-15.00"


def test_does_not_jump_gaps_or_combine_different_issuer_scopes(history):
    history["fiscal_years"][5]["consecutive"] = False
    assert calculate(history)["windows"]["5"]["code"] == "incomplete_fiscal_history"
    history["fiscal_years"][2]["cik"] = "0000000002"
    assert calculate(history)["windows"]["3"]["code"] == "issuer_scope_changed"


def test_missing_intermediate_annual_basis_and_inconsistent_scope_are_reported(history):
    gap = deepcopy(history["fiscal_years"][4]["capital_earnings"])
    history["fiscal_years"][4]["capital_earnings"].update(status="missing", code="missing_inputs", reason="缺少债务合计")
    missing_year_acquisition = observation(2021, ACQUISITION_TOTAL_TAGS[0], 40)
    output = calculate(history, acquisition_rows=[missing_year_acquisition])
    assert output["status"] == "ready"
    assert output["windows"]["5"]["value"] == "50.00"
    flagged = output["windows"]["5"]["flags"][0]
    assert flagged["code"] == "intermediate_capital_earnings_gap"
    assert "2021-12-31" in flagged["message"] and flagged["evidence_ids"]
    assert any(flag["code"] == "material_acquisition_cash" and
               missing_year_acquisition["id"] in flag["evidence_ids"] for flag in output["windows"]["5"]["flags"])
    history["fiscal_years"][4]["capital_earnings"].update(status="noncomparable", code="conflicting_versions")
    output = calculate(history)
    assert output["status"] == "partial"
    assert output["windows"]["5"]["code"] == "insufficient_annual_inputs"
    assert "2021-12-31" in output["windows"]["5"]["reason"]
    history["fiscal_years"][4]["capital_earnings"] = gap
    history["fiscal_years"][4]["capital_earnings"]["details"]["equity_tag"] = "EquityIncludingMinority"
    assert calculate(history)["windows"]["5"]["code"] == "annual_measurement_scope_changed"


def test_flags_tax_margin_financing_and_acquisition_without_looking_ahead(history):
    history["fiscal_years"][0] = year_report(2025, 350, 280, debt=120, cash=20, tax=38)
    net, gross = ACQUISITION_TOTAL_TAGS
    edited = {**observation(2023, net, 0), "id": "superseded-2023", "available_at": "2024-01-01T00:00:00+00:00"}
    future = {**observation(2025, net, 40), "available_at": "2027-02-01T00:00:00+00:00"}
    independent = [observation(2023, net, 25), observation(2023, gross, 27), edited,
                   observation(2024, net, 0), observation(2024, SEPARATE_ACQUISITION, 50), future]
    three = calculate(history, acquisition_rows=independent)["windows"]["3"]
    by_code = {flag["code"]: flag for flag in three["flags"]}
    assert by_code.keys() == {"tax_rate_shift", "operating_margin_shift", "financing_or_cash_shift",
                             "material_acquisition_cash", "acquisition_coverage_gap"}
    assert by_code["material_acquisition_cash"]["evidence_ids"] == [f"2023-{net}", f"2024-{SEPARATE_ACQUISITION}"]
    assert "2025-12-31" in by_code["acquisition_coverage_gap"]["message"]
    assert "2023-12-31" not in by_code["acquisition_coverage_gap"]["message"]
    assert f"2025-{net}" not in {row["id"] for row in three["sources"]}


def test_extracts_incremental_return_when_reported_closing_values_are_complete_but_opening_is_absent():
    with database(":memory:") as connection:
        connection.execute("INSERT INTO company VALUES (?, 'Example', '[\"EX\"]', '[\"NYSE\"]', '3570', 'fixture', 'now')",
                           (ISSUER,))
        for year in range(2022, 2026):
            report = year_report(year, 200 + 30 * (year - 2022), 100 + 20 * (year - 2022))
            rows = report["capital_earnings"]["sources"] + report["revenue"]["sources"]
            rows.extend({**observation(year, tag, amount), "start": ""} for tag, amount in ((CASH, 20), (TOTAL_DEBT, 50)))
            accession, stamp = rows[0]["accession"], rows[0]["available_at"]
            connection.execute(
                """INSERT INTO filing (cik, accession, form, filed, period_end, accepted_at, available_at,
                                       source, submissions_source, fetched_at)
                   VALUES (?, ?, '10-K', ?, ?, ?, ?, 'annual report', 'index', ?)""",
                (ISSUER, accession, stamp[:10], report["end"], stamp, stamp, stamp),
            )
            connection.executemany(
                """INSERT INTO observation (id, cik, accession, taxonomy, tag, unit, start, end, kind, value,
                                            fact_filed, available_at, source, fetched_at)
                   VALUES (?, ?, ?, 'us-gaap', ?, 'USD', ?, ?, ?, ?, ?, ?, 'companyfacts', ?)""",
                [(row["id"], ISSUER, accession, row["tag"], row["start"], row["end"],
                  "annual" if row["start"] else "instant", row["value"], stamp[:10], stamp, stamp) for row in rows],
            )
        assert extract_metrics(connection, ISSUER, CUTOFF)["roic_pct"] is None
        increment = calculate(extract_incremental_history(connection, ISSUER, CUTOFF))
        assert increment["windows"]["3"]["value"] == "50.00"
        assert increment["windows"]["5"]["code"] == "incomplete_fiscal_history"
        earlier = calculate(extract_incremental_history(connection, ISSUER, "2026-01-31T23:59:59Z"))
        assert earlier["windows"]["3"]["code"] == "incomplete_fiscal_history"
