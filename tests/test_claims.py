import pytest

from pantheon.research.claims import render_claim, validate_claims, validate_qualitative_text


def observation(identifier, *, metric="Revenues", value="96221000000", start="2026-04-27", end="2026-07-26"):
    return {
        "id": identifier, "tag": metric, "taxonomy": "us-gaap", "unit": "USD", "kind": "quarter",
        "value": value, "start": start, "end": end, "accession": "0001045810-26-000075", "ambiguous": False,
    }


@pytest.fixture
def evidence():
    rows = [
        observation("O-revenue"),
        observation("O-previous", value="81000000000", start="2025-04-28", end="2025-07-27"),
        observation("O-profit", metric="OperatingIncomeLoss", value="63734000000"),
    ]
    return {row["id"]: row for row in rows}


def claim(row, *, operation="value", comparison_id=None):
    return {
        "operation": operation, "comparison_id": comparison_id, "evidence_id": row["id"],
        "metric": row.get("tag") or row["formula"],
        **{key: row[key] for key in ("unit", "start", "end", "value")},
    }


@pytest.mark.parametrize(("key", "wrong"), [
    ("metric", "OperatingIncomeLoss"), ("start", "2026-01-01"), ("end", "2026-06-30"),
    ("unit", "USD/shares"), ("value", "96221"),
])
def test_financial_claim_does_not_accept_an_amount_with_wrong_dimensions(evidence, key, wrong):
    draft = {**claim(evidence["O-revenue"]), key: wrong}
    with pytest.raises(ValueError, match="与证据不符"):
        validate_claims([draft], evidence)


def test_claims_require_unambiguous_numeric_evidence(evidence):
    draft = claim(evidence["O-revenue"])
    evidence["O-revenue"]["ambiguous"] = True
    with pytest.raises(ValueError, match="无冲突"):
        validate_claims([draft], evidence)
    with pytest.raises(ValueError, match="无冲突"):
        validate_claims([{**draft, "evidence_id": "F-index"}], evidence)


def test_yoy_change_and_margin_are_computed_and_rendered_from_matching_evidence(evidence):
    rows = validate_claims([
        claim(evidence["O-revenue"], operation="yoy", comparison_id="O-previous"),
        claim(evidence["O-revenue"], operation="change", comparison_id="O-previous"),
        claim(evidence["O-profit"], operation="operating_margin", comparison_id="O-revenue"),
    ], evidence)
    assert [row["result"] for row in rows] == ["18.79", "15221000000", "66.24"]
    assert "2025-04-28 至 2025-07-27为 81,000,000,000 美元" in render_claim(rows[0])
    assert "15,221,000,000 美元" in render_claim(rows[1])
    assert "营业利润率为 66.24%" in render_claim(rows[2])


def test_comparisons_reject_wrong_metrics_intervals_and_nonpositive_denominators(evidence):
    yoy = claim(evidence["O-revenue"], operation="yoy", comparison_id="O-previous")
    with pytest.raises(ValueError, match="同指标"):
        validate_claims([{**yoy, "metric": "OperatingIncomeLoss", "value": "63734000000",
                          "evidence_id": "O-profit"}], evidence)

    evidence["O-previous"]["start"] = "2025-02-01"
    with pytest.raises(ValueError, match="期间长度"):
        validate_claims([yoy], evidence)
    evidence["O-previous"].update(start="2026-01-26", end="2026-04-26")
    with pytest.raises(ValueError, match="相隔一年"):
        validate_claims([yoy], evidence)
    evidence["O-previous"].update(start="2025-04-28", end="2025-07-27", value="0")
    with pytest.raises(ValueError, match="正数基准"):
        validate_claims([yoy], evidence)

    margin = claim(evidence["O-profit"], operation="operating_margin", comparison_id="O-revenue")
    evidence["O-revenue"]["accession"] = "0001045810-26-000088"
    with pytest.raises(ValueError, match="同一申报"):
        validate_claims([margin], evidence)


def test_cash_bridge_keeps_the_verified_cash_outlay_definition(evidence):
    cash = observation("C-bridge", value="69987000000")
    del cash["tag"]
    cash["formula"] = "reported_cfo_minus_productive_assets_purchases"
    evidence[cash["id"]] = cash
    row, = validate_claims([claim(cash)], evidence)
    assert "经营现金流扣除生产性资产购置为 69,987,000,000 美元" in render_claim(row)


@pytest.mark.parametrize("text", [
    "营业利润为 962.21 亿美元。", "该季营业利润率为 99%。", "Net income was $1.",
    "营收为一百亿元。", "同比增长 50 个基点。", "减值额为 USD 1 million。", "利润率百分之九十九。",
    "营业利润63734000000。", "Operating profit 637.34bn.",
    "利润率 **９９**%。", "reported ninety-nine percent", "减值额 USD300M。",
])
def test_numerical_assertions_in_prose_require_claims(text):
    with pytest.raises(ValueError, match="结构化 claims"):
        validate_qualitative_text(text)


def test_ordinary_references_and_concrete_followups_are_allowed():
    validate_qualitative_text("复查 2026-11-23 的 8-K Item 5.02，并核对前 3 大客户和次季度 10-Q 附注。")
    validate_qualitative_text("现金流 10-K 附注。收入 2026 年相关分部披露。按一股一票处理。")


def test_rejected_claims_name_the_claim_and_the_mismatched_fields():
    import pytest

    from pantheon.research.claims import validate_claims

    evidence = {"O-1": {"id": "O-1", "tag": "Revenues", "unit": "USD", "start": "", "end": "2024-12-31",
                        "value": "100", "kind": "instant", "accession": "A", "taxonomy": "us-gaap"}}
    good = {"operation": "value", "evidence_id": "O-1", "metric": "Revenues", "unit": "USD", "start": "",
            "end": "2024-12-31", "value": "100", "comparison_id": None}
    bad = {**good, "start": "2024-01-01", "value": "100.0", "unit": "usd"}
    with pytest.raises(ValueError) as error:
        validate_claims([good, bad], evidence)
    message = str(error.value)
    assert message.startswith("第 2 条 claims（O-1）财务论断的指标、单位、期间或数值与证据不符：")
    assert "unit 应为 'USD'，实为 'usd'" in message and "start 应为 ''，实为 '2024-01-01'" in message
    assert "value" not in message.split("：", 1)[1]


def test_a_stated_result_is_accepted_only_when_it_matches_the_program():
    import pytest

    from pantheon.research.claims import render_claim, validate_claims

    base = {"accession": "A", "taxonomy": "us-gaap", "unit": "USD", "start": "2024-01-29", "end": "2025-01-26",
            "kind": "annual"}
    evidence = {"O-oi": {**base, "id": "O-oi", "tag": "OperatingIncomeLoss", "value": "81453000000"},
                "O-rev": {**base, "id": "O-rev", "tag": "Revenues", "value": "130497000000"}}
    stated = {"operation": "operating_margin", "evidence_id": "O-oi", "metric": "OperatingIncomeLoss",
              "unit": "percent", "start": "2024-01-29", "end": "2025-01-26", "value": "62.45", "comparison_id": "O-rev"}
    [claim] = validate_claims([stated], evidence)
    assert claim["result"] == "62.42" and claim["value"] == "81453000000" and claim["stated_result"] == "62.45"
    assert "营业利润率为 62.42%" in render_claim(claim)
    with pytest.raises(ValueError, match="程序算得 '62.42'，实为 '70'"):
        validate_claims([{**stated, "value": "70"}], evidence)
    with pytest.raises(ValueError, match="与证据不符"):
        validate_claims([{**stated, "operation": "value", "comparison_id": None}], evidence)
