from copy import deepcopy

import pytest

from pantheon.finance.owner_earnings import calculate, evidence_ids


ACCESSION = "0000320193-25-000100"
PREVIOUS = "0000320193-24-000100"
SOURCE = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json"


def observation(tag, value, *, unit="USD", year=2024, accession=ACCESSION, taxonomy="us-gaap", instant=False):
    return {"tag": tag, "value": value, "unit": unit, "accession": accession, "taxonomy": taxonomy,
            "source": SOURCE, "start": "" if instant else f"{year}-01-01", "end": f"{year}-12-31",
            "kind": "instant" if instant else "annual", "ambiguous": False}


@pytest.fixture
def snapshot():
    rows = {
        "O-net": observation("NetIncomeLoss", "100"),
        "O-da": observation("DepreciationDepletionAndAmortization", "12"),
        "O-shares": observation("WeightedAverageNumberOfDilutedSharesOutstanding", "20", unit="shares"),
        "O-discontinued": observation("IncomeLossFromDiscontinuedOperationsNetOfTaxAttributableToReportingEntity", "-4"),
        "O-capex": observation("PaymentsToAcquirePropertyPlantAndEquipment", "24"),
        "O-inventory": observation("IncreaseDecreaseInInventories", "3"),
        "O-previous-net": observation("NetIncomeLoss", "70", year=2023, accession=PREVIOUS),
        "O-previous-da": observation("DepreciationAndAmortization", "10", year=2023, accession=PREVIOUS),
        "T-capex": {"accession": ACCESSION, "source": SOURCE, "text": "Replacement capital spending continued."},
        "T-wc": {"accession": ACCESSION, "source": SOURCE, "text": "Inventory growth absorbed working capital."},
        "T-discontinued": {"accession": ACCESSION, "source": SOURCE, "text": "Note on discontinued operations."},
        "T-unrelated": {"accession": ACCESSION, "source": SOURCE, "text": "The directors meet on an annual basis."},
        "F-index": {"accession": ACCESSION, "source": SOURCE},
        "C-history": {**observation("", "91"), "formula": "reported_cfo_minus_total_capex",
                      "inputs": ["O-cfo", "O-capex"]},
    }
    return rows


@pytest.fixture
def plan():
    return {
        "net_income_id": "O-net", "depreciation_id": "O-da", "shares_id": "O-shares",
        "adjustments": [{"evidence_id": "O-discontinued", "direction": "add", "reason": "已结束的业务亏损",
                         "citations": ["T-discontinued"]}],
        "maintenance_capex": {"normal": "8", "low": "15", "rationale": "参考现金投入及替换计划",
                              "citations": ["O-capex", "T-capex"]},
        "working_capital": {"normal": "2", "low": "4", "rationale": "按库存资金正常需求与压力范围",
                            "citations": ["O-inventory", "T-wc"]},
        "low_basis": None,
    }


def test_recomputes_annual_owner_earnings_and_keeps_historical_cfo_proxy_separate(plan, snapshot):
    result = calculate(plan, snapshot)
    assert result["status"] == "仅限指定情景"
    assert result["historical_cash_bridge"]["value"] == "91"
    assert result["basis"]["adjustments"][0]["signed_adjustment"] == "4"
    assert result["shares"]["basis_kind"] == "weighted_average_diluted"
    normal, low = (result["scenarios"][case] for case in ("normal", "low"))
    assert (normal["before_required_reinvestment"], normal["owner_earnings"], normal["per_share"]) == ("116", "106", "5.300000")
    assert (low["owner_earnings"], low["per_share"]) == ("97", "4.850000")
    assert low["basis_kind"] == "maintenance_and_working_capital_stress"
    assert result["evidence_ids"] == sorted(evidence_ids(plan))


def test_historical_low_uses_an_earlier_period_and_the_same_audited_share_count(plan, snapshot):
    plan["low_basis"] = {"net_income_id": "O-previous-net", "depreciation_id": "O-previous-da", "adjustments": []}
    result = calculate(plan, snapshot)
    low = result["scenarios"]["low"]
    assert (low["basis_kind"], low["owner_earnings"], low["per_share"]) == (
        "historical_low_annual_anchor", "61", "3.050000",
    )
    assert (low["earnings_period_end"], low["shares_period_end"]) == ("2023-12-31", "2024-12-31")
    assert {"O-previous-net", "O-previous-da"} <= evidence_ids(plan)
    snapshot["O-previous-net"]["value"] = "180"
    with pytest.raises(ValueError, match="不得高于正常情景"):
        calculate(plan, snapshot)


def test_historical_low_rejects_overlapping_periods_and_other_issuers(plan, snapshot):
    plan["low_basis"] = {"net_income_id": "O-net", "depreciation_id": "O-da", "adjustments": []}
    with pytest.raises(ValueError, match="非重叠财年"):
        calculate(plan, snapshot)
    plan["low_basis"] = {"net_income_id": "O-previous-net", "depreciation_id": "O-previous-da", "adjustments": []}
    for key in ("O-previous-net", "O-previous-da"):
        snapshot[key]["source"] = SOURCE.replace("0000320193", "0001045810")
    with pytest.raises(ValueError, match="不同发行人"):
        calculate(plan, snapshot)


def test_rejects_wrong_tags_cross_period_values_and_wrong_share_date(plan, snapshot):
    with pytest.raises(ValueError, match="对应标签"):
        calculate({**plan, "net_income_id": "O-capex"}, snapshot)
    with pytest.raises(ValueError, match="同一申报和同一财年"):
        calculate({**plan, "depreciation_id": "O-previous-da"}, snapshot)
    shares = observation("EntityCommonStockSharesOutstanding", "20", unit="shares", taxonomy="dei", instant=True)
    snapshot["O-shares"] = shares
    assert calculate(plan, snapshot)["shares"]["basis_kind"] == "fiscal_year_end_common_shares"
    shares["end"] = "2025-01-29"
    with pytest.raises(ValueError, match="同一申报和同一财年"):
        calculate(plan, snapshot)


def test_one_offs_retain_signed_effect_and_reject_overlapping_or_economic_cost_addbacks(plan, snapshot):
    snapshot["O-discontinued"]["value"] = "4"
    with pytest.raises(ValueError, match="收益须扣除"):
        calculate(plan, snapshot)
    plan["adjustments"][0]["direction"] = "subtract"
    result = calculate(plan, snapshot)
    assert result["basis"]["adjustments"][0]["signed_adjustment"] == "-4"
    assert result["scenarios"]["normal"]["owner_earnings"] == "98"
    plan["adjustments"][0]["citations"] = ["T-unrelated"]
    with pytest.raises(ValueError, match="同一申报的原文支持"):
        calculate(plan, snapshot)
    plan["adjustments"][0]["citations"] = ["T-discontinued"]
    duplicates = [deepcopy(plan["adjustments"][0]) for _ in range(2)]
    with pytest.raises(ValueError, match="最多调整一条"):
        calculate({**plan, "adjustments": duplicates}, snapshot)
    snapshot["O-discontinued"]["tag"] = "ShareBasedCompensation"
    with pytest.raises(ValueError, match="对应标签"):
        calculate(plan, snapshot)


@pytest.mark.parametrize("citation", ["F-index", "O-net", "O-da", "T-unrelated", "absent"])
def test_maintenance_capex_requires_relevant_actual_evidence(plan, snapshot, citation):
    plan["maintenance_capex"]["citations"] = [citation]
    with pytest.raises(ValueError, match="相关原文|未知"):
        calculate(plan, snapshot)


def test_historical_cash_bridge_only_supports_capex_if_its_reinvestment_input_is_traceable(plan, snapshot):
    plan["maintenance_capex"]["citations"] = ["C-history"]
    assert calculate(plan, snapshot)["scenarios"]["normal"]["maintenance_capex"] == "8"
    snapshot["C-history"]["inputs"] = ["O-net"]
    with pytest.raises(ValueError, match="相关原文"):
        calculate(plan, snapshot)


def test_missing_and_disabled_inputs_are_not_treated_as_zero(plan, snapshot):
    missing = calculate(None, snapshot)
    assert missing["status"] == "关键输入待补" and not missing["scenarios"] and len(missing["missing"]) == 5
    delayed = calculate({**plan, "maintenance_capex": None}, snapshot)
    assert delayed["status"] == "关键输入待补" and not delayed["scenarios"]
    assert delayed["missing"] == ["维持性资本支出的有据区间"]
    plan["working_capital"]["normal"] = False
    with pytest.raises(ValueError, match="十进制金额字符串"):
        calculate(plan, snapshot)
    plan["working_capital"]["normal"] = "5"
    with pytest.raises(ValueError, match="不得低于正常情景"):
        calculate(plan, snapshot)


def test_material_parent_and_consolidated_ownership_difference_blocks_the_result(plan, snapshot):
    snapshot["O-consolidated"] = observation("ProfitLoss", "120")
    result = calculate(plan, snapshot)
    assert result["status"] == "关键输入待补" and not result["scenarios"]
    assert "非控制性权益" in result["missing"][0]
