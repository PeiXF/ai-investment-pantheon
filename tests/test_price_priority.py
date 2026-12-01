from copy import deepcopy
from decimal import Decimal

import pytest

from pantheon.finance.price_priority import assess, normalize_priority, rules, sort_key


CUTOFF = "2024-08-19"
CIK = "9999999999"
TICKER = "FCTN"


def priority():
    return {"conservative_scenario": "保守", "downside_scenario": "下行",
            "quote": {"cik": CIK, "ticker": TICKER, "currency": "USD", "price": "60", "as_of": "2024-08-16",
                      "source": "https://market.example/quotes/FCTN/2024-08-16", "kind": "close"}}


def stress(case, value, *, status="ok"):
    return {"case": case, "status": status, "value_per_share": value}


def scenario(name, val, path, shock, *, terminal="finite"):
    terminal_spec = {"type": terminal}
    if terminal == "finite":
        terminal_spec.update(net_proceeds="0")
    else:
        terminal_spec.update(base_cash_flow=path[-1], growth_rate="0.01")
    stresses = [stress(case, shock) for case in rules()["required_stress_by_terminal_type"][terminal]]
    return {"name": name, "inputs": {"cash_flow_type": "FCFE", "share_count": "10", "comparison_price": "60",
                                    "annual_cash_flows": path, "terminal": terminal_spec},
            "result": {"value_per_share": val, "equity_value": str(Decimal(val) * 10) if val else "0"},
            "price_stress": stresses}


def valuation(terminal="finite"):
    return {"currency": "USD", "priority": priority(), "scenarios": [
        scenario("保守", "100", ["500", "600"], "95", terminal=terminal),
        scenario("下行", "90", ["450", "550"], "75", terminal=terminal),
    ]}


def check(state, cutoff=CUTOFF):
    return assess(state, cik=CIK, ticker=TICKER, cutoff=cutoff)


def test_comparison_keeps_both_scenarios_and_the_lowest_stress_value():
    state = valuation()
    reviewed = check(state)
    assert reviewed["status"] == "robust_margin" and reviewed["quote_status"] == "usable"
    assert reviewed["quote_age_days"] == 3 and reviewed["quote"]["price"] == "60"
    assert reviewed["quote"]["as_of"] == "2024-08-16"
    assert reviewed["conservative_value_per_share"] == "100" and reviewed["downside_value_per_share"] == "90"
    assert reviewed["safety_margin_pct"] == "40.00000000"
    assert reviewed["stress_floor_per_share"] == "75" and reviewed["stress_safety_margin_pct"] == "20.00000000"
    assert reviewed["stress_values_per_share"] == {"conservative": {"discount_rate_up": "95"},
                                                 "downside": {"discount_rate_up": "75"}}
    assert state["priority"]["quote"]["as_of"] == "2024-08-16"


@pytest.mark.parametrize(("change", "quote_status", "code"), [
    ({"as_of": "2024-08-11"}, "stale", "stale_quote"),
    ({"as_of": "2024-08-20"}, "invalid", "invalid_priority"),
    ({"as_of": "2024-08-16", "kind": "intraday"}, "invalid", "invalid_priority"),
    ({"as_of": "2024-08-16T15:55:00"}, "invalid", "invalid_priority"),
    ({"ticker": "FCTNB"}, "invalid", "invalid_priority"),
    ({"cik": "123"}, "invalid", "invalid_priority"),
    ({"currency": "EUR"}, "invalid", "invalid_priority"),
    ({"source": "https://username@market.example/prices"}, "invalid", "invalid_priority"),
    ({"price": "NaN"}, "invalid", "invalid_priority"),
])
def test_rejects_unusable_quote_metadata_without_creating_price_advantage(change, quote_status, code):
    state = valuation()
    state["priority"]["quote"].update(change)
    reviewed = check(state)
    assert reviewed["status"] == "price_unverified"
    assert reviewed["quote_status"] == quote_status and reviewed["code"] == code


def test_accepts_canonical_stock_class_alias_and_enforces_timestamp_cutoff():
    item = priority()
    item["quote"].update(ticker="CLSS.B", price=Decimal("60.50"), as_of="2024-08-19T14:00:00-04:00", kind="intraday")
    valid = normalize_priority(item, cik=CIK, tickers=["CLSS-A", "CLSS-B"], cutoff="2024-08-19T18:00:00Z")
    assert valid["quote"]["ticker"] == "CLSS-B" and valid["quote"]["price"] == "60.5"
    assert valid["quote"]["as_of"] == "2024-08-19T18:00:00.000000+00:00"
    with pytest.raises(ValueError, match="时点晚于"):
        normalize_priority(item, cik=CIK, tickers=["CLSS.B"], cutoff="2024-08-19T17:59:59Z")


def test_perpetuity_needs_joint_shock_for_both_designated_cases():
    state = valuation("perpetuity")
    state["scenarios"][1]["price_stress"].pop()
    reviewed = check(state)
    assert reviewed["status"] == "price_unverified" and reviewed["code"] == "stress_incomplete"
    assert reviewed["missing_stresses"] == {"downside": ["discount_rate_and_terminal_growth"]}
    assert reviewed["stress_floor_per_share"] is None


def test_evaluated_nonpositive_equity_and_unknown_null_stress_are_distinct():
    state = valuation("perpetuity")
    final_case = state["scenarios"][1]["price_stress"][-1]
    final_case["value_per_share"] = None
    assert check(state)["status"] == "price_unverified"
    final_case["status"] = "nonpositive_equity"
    reviewed = check(state)
    assert reviewed["status"] == "stress_failed" and reviewed["stress_floor_per_share"] == "0"
    assert reviewed["stress_safety_margin_pct"] is None
    assert not reviewed["missing_stresses"]


def test_nonpositive_downside_base_blocks_uplift_even_if_it_has_no_stress():
    state = valuation()
    state["scenarios"][1]["result"] = {"value_per_share": None, "equity_value": "-50"}
    state["scenarios"][1]["price_stress"] = []
    result = check(state)
    assert result["status"] == "stress_failed" and result["downside_value_per_share"] == "0"


def test_requires_varying_operating_cash_path_and_matching_share_basis():
    state = valuation()
    state["scenarios"][1]["inputs"]["share_count"] = "20"
    assert check(state)["code"] == "incomparable_scenarios"
    state["scenarios"][1]["inputs"] = deepcopy(state["scenarios"][0]["inputs"])
    state["scenarios"][1]["inputs"]["discount_rate"] = "0.20"
    assert check(state)["code"] == "downside_not_adverse"


def test_status_and_worst_stress_margin_set_research_order():
    robust = valuation()
    weaker_robust = deepcopy(robust)
    robust["scenarios"][1]["price_stress"][0]["value_per_share"] = "80"
    thin = valuation()
    thin["scenarios"][0]["result"]["value_per_share"] = "74"
    thin["scenarios"][1]["result"]["value_per_share"] = "71"
    thin["scenarios"][1]["price_stress"][0]["value_per_share"] = "69"
    failed = valuation()
    failed["scenarios"][1]["price_stress"][0]["value_per_share"] = "60"
    no_margin = deepcopy(thin)
    for entry in no_margin["scenarios"]:
        entry["result"]["value_per_share"] = "60"
    expected = [check(item) for item in (robust, weaker_robust, thin, None, failed, no_margin)]
    assert [item["status"] for item in expected] == ["robust_margin", "robust_margin", "thin_margin",
                                                     "price_unverified", "stress_failed", "no_margin"]
    assert sorted(reversed(expected), key=sort_key) == expected


def test_small_remaining_price_room_under_stress_stays_thin_despite_large_base_margin():
    state = valuation()
    state["scenarios"][1]["price_stress"][0]["value_per_share"] = "60.01"
    reviewed = check(state)
    assert reviewed["safety_margin_pct"] == "40.00000000"
    assert reviewed["stress_safety_margin_pct"] == "0.01666389"
    assert reviewed["status"] == "thin_margin"
