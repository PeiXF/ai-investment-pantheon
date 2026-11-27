"""Validate financial assertions against snapshot records before rendering them."""

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext
from unicodedata import normalize

from ..edgar.dimensions import members_label
from .draft import DraftValidationError, draft_issue, evidence_ids, issues_at


CLAIM_FIELDS = {
    "operation", "evidence_id", "metric", "unit", "start", "end", "value", "comparison_id",
}
OPERATIONS = {"value", "change", "yoy", "operating_margin", "net_margin", "share"}
DIMENSIONS = ("unit", "start", "end")
VALUE = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")
REVENUE_TAGS = {"Revenues", "SalesRevenueNet", "RevenueFromContractWithCustomerExcludingAssessedTax"}
MARGIN_TAGS = {"operating_margin": "OperatingIncomeLoss", "net_margin": "NetIncomeLoss"}
LABELS = {
    **{tag: "营收" for tag in REVENUE_TAGS},
    "OperatingIncomeLoss": "营业利润",
    "NetIncomeLoss": "净利润",
    "NetCashProvidedByUsedInOperatingActivities": "经营现金流",
    "PaymentsToAcquireProductiveAssets": "生产性资产购置支出",
    "PaymentsToAcquirePropertyPlantAndEquipment": "固定资产购置支出",
    "reported_cfo_minus_productive_assets_purchases": "经营现金流扣除生产性资产购置",
    "reported_cfo_minus_total_capex": "经营现金流扣除固定资产购置",
    "PaymentsForRepurchaseOfCommonStock": "普通股回购支出",
    "CashAndCashEquivalentsAtCarryingValue": "现金及现金等价物",
    "Assets": "资产总额",
    "LongTermDebtCurrent": "长期债务流动部分",
    "LongTermDebtNoncurrent": "长期债务非流动部分",
    "EntityCommonStockSharesOutstanding": "流通在外普通股数",
    "CommonStockSharesOutstanding": "流通在外普通股数",
    "operating_margin": "营业利润率",
    "net_margin": "净利率",
    "GrossProfit": "毛利",
    "ConcentrationRiskPercentage1": "集中度占比",
    "RevenueRemainingPerformanceObligation": "剩余履约义务",
    "NoncurrentAssets": "非流动资产",
    "PropertyPlantAndEquipmentNet": "固定资产净值",
    "DepreciationDepletionAndAmortization": "折旧摊销",
    "DepreciationAndAmortization": "折旧摊销",
}
UNITS = {"USD": "美元", "shares": "股", "USD/shares": "美元/股"}

HAN_NUMBER = "零〇一二两三四五六七八九十百千万亿点"
QUANTITY = rf"(?<![0-9{HAN_NUMBER}])(?<![0-9][.,])(?:[0-9]+(?:[.,][0-9]+)*|[{HAN_NUMBER}]+)"
CURRENCY = r"(?:美元|美金|欧元|港元|人民币|英镑|日元|元\b|USD\b|EUR\b|dollars?\b|euros?\b)"
ENGLISH_NUMBER = (
    r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
    r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
    r"hundred|thousand|million|billion|trillion)"
)
METRIC = (
    r"(?:营业利润(?:率)?|净利润(?:率)?|净利率|营业收入|营收|收入|盈利|毛利率?|现金流|回购额?|每股收益|"
    r"资本支出|债务|承诺金额|应收(?:账款)?|每股价值|市值|operating margin|net margin|operating income|"
    r"operating profit|net income|revenue|cash flow|EPS)"
)
DATE_OR_FORM = r"(?!(?:19|20)[0-9]{2}(?:\s*年|-[0-9]{2})|8-K\b|10-[KQ]\b)"
FINANCIAL_NUMBER = re.compile(
    rf"(?:US\$|[$€£¥]|\b(?:USD|EUR))\s*[-+−]?\s*{QUANTITY}"
    rf"|{QUANTITY}\s*(?:(?:百?万|亿|千|billion|million|thousand)\s*)?{CURRENCY}"
    rf"|{QUANTITY}\s*(?:%|个百分点|个?基点|成|倍|股(?!东|[一两多]票)|percent\b|bps\b|basis points?\b|shares\b)"
    rf"|百分之\s*{QUANTITY}"
    rf"|\b{ENGLISH_NUMBER}(?:[ -]+(?:and[ -]+)?{ENGLISH_NUMBER}){{0,12}}\s+"
    rf"(?:dollars?|euros?|percent|basis points?|shares)\b"
    rf"|{METRIC}\s*(?:(?:为|达到?|约|[=:]|was\b|were\b|totaled\b|of\b)\s*)?"
    rf"[-+−]?\s*{DATE_OR_FORM}{QUANTITY}",
    re.I,
)
PROSE_FORMATTING = str.maketrans("", "", "*_`\u200b\ufeff")


def has_financial_number(text):
    return bool(FINANCIAL_NUMBER.search(normalize("NFKC", text).translate(PROSE_FORMATTING)))


def validate_qualitative_text(text):
    """Keep quantitative financial assertions in claims while allowing dates and form names in prose."""
    if has_financial_number(text):
        raise ValueError("正文中的财务金额、比率或股数请使用结构化 claims")


def metric_of(row):
    return row.get("tag") or row.get("formula")


def numeric_source(identifier, evidence_by_id, field):
    row = evidence_by_id.get(identifier)
    if (not identifier.startswith(("O-", "C-", "D-")) or not row or row.get("ambiguous")
            or not metric_of(row) or "value" not in row):
        raise DraftValidationError.at(field, "财务论断需要无冲突的财务观察或计算证据")
    return row


def day_distance(new, old):
    return (date.fromisoformat(new) - date.fromisoformat(old)).days


def compare(current, previous, operation):
    if operation == "share":
        # A dimensional revenue row over the consolidated revenue of the same filing and period.
        if (not current.get("members") or previous.get("members") or metric_of(current) not in REVENUE_TAGS
                or metric_of(previous) not in REVENUE_TAGS or current["unit"] != "USD" or previous["unit"] != "USD"
                or current["accession"] != previous["accession"] or not current["start"]
                or any(current[key] != previous[key] for key in DIMENSIONS)):
            raise ValueError("占比需要同一申报、同一期间的分部营收和合并营收")
        return
    if current.get("members") != previous.get("members"):
        raise ValueError("维度数据的比较需要完全相同的维度和成员")
    if operation in MARGIN_TAGS:
        if (metric_of(current) != MARGIN_TAGS[operation] or metric_of(previous) not in REVENUE_TAGS
                or current.get("taxonomy") != "us-gaap" or previous.get("taxonomy") != "us-gaap"
                or current["unit"] != "USD" or current["accession"] != previous["accession"]
                or not current["start"] or any(current[key] != previous[key] for key in DIMENSIONS)):
            raise ValueError("利润率需要同一申报、同单位及同期间的利润和营收")
        return

    if (metric_of(current) != metric_of(previous) or current.get("taxonomy") != previous.get("taxonomy")
            or current["unit"] != previous["unit"] or current["kind"] != previous["kind"]
            or bool(current["start"]) != bool(previous["start"]) or current["end"] <= previous["end"]):
        raise ValueError("财务比较需要先后有序的同指标、同单位和同口径期间")
    if current["start"]:
        current_length = day_distance(current["end"], current["start"])
        previous_length = day_distance(previous["end"], previous["start"])
        if abs(current_length - previous_length) > 7:
            raise ValueError("财务比较的期间长度不一致")
    if operation == "yoy" and any(
        current[key] and not 350 <= day_distance(current[key], previous[key]) <= 380
        for key in ("start", "end")
    ):
        raise ValueError("同比比较需要相隔一年的可比期间")


def percent(numerator, denominator):
    if denominator <= 0:
        raise ValueError("百分比计算需要正数基准，其他情况请用金额差额表述")
    result = (numerator * 100 / denominator).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return format(result if result else abs(result), "f")


def validate_claim(claim, evidence_by_id):
    shape = "财务论断需要明确的计算类型、证据、指标、单位、期间和十进制数值"
    if not isinstance(claim, dict) or claim.keys() != CLAIM_FIELDS:
        raise DraftValidationError.at("", shape)
    fields = [field for field in sorted(CLAIM_FIELDS - {"comparison_id"}) if not isinstance(claim[field], str)]
    if claim["comparison_id"] is not None and not isinstance(claim["comparison_id"], str):
        fields.append("comparison_id")
    if fields:
        raise DraftValidationError([draft_issue(field, shape) for field in fields])
    if claim["operation"] not in OPERATIONS:
        raise DraftValidationError.at("operation", shape)
    if len(claim["value"]) > 256 or not VALUE.fullmatch(claim["value"]):
        raise DraftValidationError.at("value", shape)
    current = numeric_source(claim["evidence_id"], evidence_by_id, "evidence_id")
    value = Decimal(current["value"])
    expected = {"metric": metric_of(current), **{key: current[key] for key in DIMENSIONS}, "value": current["value"]}
    wrong = [key for key in expected
             if (Decimal(claim[key]) != value if key == "value" else claim[key] != expected[key])]
    stated_result = None
    if wrong and set(wrong) <= {"unit", "value"} and claim["comparison_id"] is not None:
        # Models often write the ratio or difference they expect in place of the cited input. When it agrees with
        # the program's result, keep the claim; the program's figures are what the report shows.
        stated_result = claim["value"]
        claim = {**claim, "unit": current["unit"], "value": current["value"]}
        wrong = []
    if wrong:
        # Name each field so a rejected memo shows what the model copied wrong.
        prefix = "财务论断的指标、单位、期间或数值与证据不符："
        raise DraftValidationError([draft_issue(key, f"{prefix}{key} 应为 {expected[key]!r}，实为 {claim[key]!r}")
                                    for key in wrong])

    operation = claim["operation"]
    comparison_id = claim["comparison_id"]
    if (operation == "value") != (comparison_id is None):
        raise DraftValidationError.at("comparison_id", "比较类财务论断必须提供比较证据，单值论断只需一条证据")
    previous = None
    result = current["value"]
    if comparison_id is not None:
        previous = numeric_source(comparison_id, evidence_by_id, "comparison_id")
        try:
            compare(current, previous, operation)
        except ValueError as error:
            raise DraftValidationError.at("comparison_id", str(error)) from None
        with localcontext() as context:
            context.prec = 220
            prior_value = Decimal(previous["value"])
            change = value - prior_value
            if operation == "yoy":
                result = percent(change, prior_value)
            elif operation in MARGIN_TAGS or operation == "share":
                result = percent(value, prior_value)
            else:
                result = format(change, "f")

    if stated_result is not None and not _agrees(stated_result, result, operation):
        raise DraftValidationError.at("value", f"财务论断的数值与证据不符：value 应为证据原值 {current['value']!r}，"
                                      f"按结果理解时程序算得 {result!r}，实为 {stated_result!r}")
    comparison = ({**{key: previous[key] for key in (*DIMENSIONS, "value")}, "metric": metric_of(previous),
                   **({"members": previous["members"]} if "members" in previous else {})}
                  if previous else None)
    verified = {**claim, "value": current["value"], "comparison": comparison, "result": result}
    if stated_result is not None:
        verified["stated_result"] = stated_result
    if "members" in current:
        verified["members"] = current["members"]
    return verified


PERCENT_OPERATIONS = {"yoy", "operating_margin", "net_margin", "share"}
PERCENT_TOLERANCE = Decimal("0.1")


def _agrees(stated, result, operation):
    """A model-stated result counts when it matches the program to 0.1 point, or exactly for amounts."""
    stated, result = Decimal(stated), Decimal(result)
    if operation in PERCENT_OPERATIONS:
        return abs(stated - result) <= PERCENT_TOLERANCE
    return stated == result


def validate_claims(claims, evidence_by_id):
    if not isinstance(claims, list) or len(claims) > 16:
        raise ValueError("底稿财务论断应为最多十六条的列表")
    verified, issues = [], []
    for index, claim in enumerate(claims):
        try:
            verified.append(validate_claim(claim, evidence_by_id))
        except ValueError as error:
            identifier = claim.get("evidence_id") if isinstance(claim, dict) else None
            for item in issues_at(error, f"[{index}]", evidence_ids(claim, "evidence_id", "comparison_id")):
                issues.append({**item, "message": f"第 {index + 1} 条 claims（{identifier or '无证据编号'}）"
                                                   + item["message"]})
    if issues:
        raise DraftValidationError(issues)
    return verified


def period_text(claim):
    return f"{claim['start']} 至 {claim['end']}" if claim["start"] else f"截至 {claim['end']}"


def amount_text(value, unit):
    if unit == "pure":
        # XBRL stores shares of a total as fractions; concentration of 0.12 reads as 12%.
        return f"{format((Decimal(value) * 100).normalize(), 'f')}%"
    return f"{Decimal(value):,f} {UNITS.get(unit, unit)}"


def change_text(value, unit):
    if unit == "pure":
        return f"{format((Decimal(value) * 100).normalize(), 'f')} 个百分点"
    return amount_text(value, unit)


def render_claim(claim):
    """Render verified figures so their written labels and values cannot diverge from the source."""
    operation = claim["operation"]
    metric = LABELS.get(claim["metric"], claim["metric"])
    if "members" in claim:
        metric = f"{metric}（{members_label(claim['members'])}）"
    value = amount_text(claim["value"], claim["unit"])
    current = f"{period_text(claim)}，{metric}为 {value}"
    if operation == "value":
        return current + "。"
    previous = claim["comparison"]
    prior_value = amount_text(previous["value"], previous["unit"])
    if operation == "share":
        return f"{period_text(claim)}，{metric}占合并营收 {claim['result']}%（{value} ÷ 合并营收 {prior_value}）。"
    if operation in MARGIN_TAGS:
        return f"{period_text(claim)}，{LABELS[operation]}为 {claim['result']}%（{metric} {value} ÷ 营收 {prior_value}）。"
    comparison = f"{period_text(previous)}为 {prior_value}"
    if operation == "yoy":
        return f"{current}，同比变动 {claim['result']}%（{comparison}）。"
    return f"{current}，变动 {change_text(claim['result'], claim['unit'])}（{comparison}）。"
