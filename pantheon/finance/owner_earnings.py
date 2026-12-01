"""Recalculate limited owner-earnings scenarios from a point-in-time evidence snapshot."""

import re
from datetime import date
from decimal import Decimal, localcontext

from ..research.draft import DraftValidationError


METHOD_SOURCE = "https://www.berkshirehathaway.com/letters/1986.html"
NET_INCOME_TAGS = {"NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"}
OWNERSHIP_TAGS = {"ProfitLoss", "NetIncomeLossAttributableToNoncontrollingInterest"}
DEPRECIATION_TAGS = {"DepreciationDepletionAndAmortization", "DepreciationAndAmortization"}
ONE_OFF_TAGS = {
    "NetIncomeLoss": "IncomeLossFromDiscontinuedOperationsNetOfTaxAttributableToReportingEntity",
    "NetIncomeLossAvailableToCommonStockholdersBasic": "NetIncomeLossFromDiscontinuedOperationsAvailableToCommonShareholdersBasic",
}
WEIGHTED_SHARES = {
    "WeightedAverageNumberOfDilutedSharesOutstanding": "weighted_average_diluted",
    "WeightedAverageNumberOfSharesOutstandingBasic": "weighted_average_basic",
}
POINT_SHARES = {"CommonStockSharesOutstanding": "us-gaap", "EntityCommonStockSharesOutstanding": "dei"}
CAPEX_TAGS = {"PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"}
CAPEX_BRIDGES = {"reported_cfo_minus_productive_assets_purchases", "reported_cfo_minus_total_capex"}
WORKING_CAPITAL_TAGS = {
    "IncreaseDecreaseInOperatingCapital", "IncreaseDecreaseInAccountsReceivable", "IncreaseDecreaseInInventories",
    "IncreaseDecreaseInAccountsPayable", "AccountsReceivableNetCurrent", "InventoryNet", "AccountsPayableCurrent",
    "ContractWithCustomerLiabilityCurrent",
}
OWNER_EARNINGS_TAGS = (NET_INCOME_TAGS | OWNERSHIP_TAGS | DEPRECIATION_TAGS | set(ONE_OFF_TAGS.values()) | set(WEIGHTED_SHARES)
                      | set(POINT_SHARES) | CAPEX_TAGS | WORKING_CAPITAL_TAGS)
BASIS_FIELDS = {"net_income_id", "depreciation_id", "adjustments"}
SPEC_FIELDS = BASIS_FIELDS | {"shares_id", "maintenance_capex", "working_capital", "low_basis"}
RANGE_FIELDS = {"normal", "low", "rationale", "citations"}
ADJUSTMENT_FIELDS = {"evidence_id", "direction", "reason", "citations"}
DECIMAL = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")
ISSUER = re.compile(r"(?:/companyfacts/CIK|/Archives/edgar/data/)([0-9]{1,10})(?:\.json|/)", re.I)
ASSUMPTION_LABELS = {"maintenance_capex": "维持性资本支出", "working_capital": "所需新增经营性营运资金"}
ASSUMPTION_TERMS = {
    "maintenance_capex": re.compile(
        r"\b(?:maintenance|replacement|sustaining|capital (?:expenditure|spending|investment)|capex|useful li(?:fe|ves))"
        r"|维护|维持|更换|资本支出|固定资产|资产寿命", re.I,
    ),
    "working_capital": re.compile(
        r"\b(?:working capital|receivables?|inventor(?:y|ies)|accounts payable|trade payables?|contract liabilit(?:y|ies)|"
        r"deferred revenue|customer advances?|cash conversion)\b|营运资金|应收|存货|应付|预收|合同负债", re.I,
    ),
}
DISCONTINUED = re.compile(r"\b(?:discontinued operations?|disposal group|held for sale)\b|终止经营|终止运营|处置组", re.I)


def _object(value, allowed, label, *, exact=False):
    if not isinstance(value, dict) or (value.keys() != allowed if exact else value.keys() - allowed):
        raise ValueError(f"{label}字段无效")
    return value


def _identifier(value):
    if not isinstance(value, str) or not value or len(value) > 80:
        raise ValueError("股东盈余的证据编号无效")
    return value


def _references(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 8:
        raise ValueError("每项股东盈余假设或调整需引用一至八条证据")
    ids = [_identifier(key) for key in value]
    if len(set(ids)) != len(ids):
        raise ValueError("股东盈余依据包含重复引用")
    return ids


def _adjustments(value):
    if not isinstance(value, list) or len(value) > 1:
        raise ValueError("每个财年最多调整一条同归属、税后的已终止经营损益")
    return [_object(item, ADJUSTMENT_FIELDS, "非经常项目", exact=True) for item in value]


def evidence_ids(spec, evidence=None):
    """Check the scope of all cited records and retain their IDs for the memo."""
    if spec is None:
        return set()
    spec = _object(spec, SPEC_FIELDS, "股东盈余")
    ids = set()

    def add(identifier, path):
        try:
            identifier = _identifier(identifier)
            if evidence is not None:
                _record(identifier, evidence)
        except ValueError as error:
            raise DraftValidationError.at(path, str(error), [identifier] if isinstance(identifier, str) else []) from None
        ids.add(identifier)

    def add_references(value, path):
        try:
            references = _references(value)
        except ValueError as error:
            raise DraftValidationError.at(path, str(error)) from None
        for index, identifier in enumerate(references):
            add(identifier, f"{path}[{index}]")

    bases = [("", spec)]
    if spec.get("low_basis") is not None:
        bases.append(("low_basis.", _object(spec["low_basis"], BASIS_FIELDS, "低情景历史起点")))
    for prefix, basis in bases:
        for field in ("net_income_id", "depreciation_id", "shares_id"):
            if basis.get(field) is not None:
                add(basis[field], prefix + field)
        for index, item in enumerate(_adjustments(basis.get("adjustments", []))):
            path = f"{prefix}adjustments[{index}]"
            add(item["evidence_id"], f"{path}.evidence_id")
            add_references(item["citations"], f"{path}.citations")
    for field, label in ASSUMPTION_LABELS.items():
        if spec.get(field) is not None:
            assumption = _object(spec[field], RANGE_FIELDS, label, exact=True)
            add_references(assumption["citations"], f"{field}.citations")
    return ids


def _number(value, label):
    if not isinstance(value, str) or len(value) > 220 or not DECIMAL.fullmatch(value):
        raise ValueError(f"{label}须为明确的十进制金额字符串")
    numeric = Decimal(value)
    if abs(numeric.adjusted()) > 100:
        raise ValueError(f"{label}金额超出支持范围")
    return numeric


def _text(value, label):
    if not isinstance(value, str) or not value.strip() or len(value) > 600:
        raise ValueError(f"{label}需要具体说明")
    return value.strip()


def _serial(value):
    raw = format(value, "f") if value else "0"
    return raw.rstrip("0").rstrip(".") if "." in raw else raw


def _record(identifier, evidence):
    row = evidence.get(identifier)
    if not row or row.get("ambiguous"):
        raise ValueError("股东盈余引用了未知或有冲突的证据")
    return row


def _issuer(row):
    if row.get("cik"):
        return int(row["cik"])
    for field in ("source", "filing_source"):
        if found := ISSUER.search(row.get(field) or ""):
            return int(found[1])
    return None


def _observation(identifier, evidence, tags, unit, label):
    row = _record(identifier, evidence)
    taxonomy_by_tag = POINT_SHARES if unit == "shares" else {}
    tag = row.get("tag")
    if (not identifier.startswith("O-") or tag not in tags or row.get("unit") != unit
            or row.get("taxonomy") != taxonomy_by_tag.get(tag, "us-gaap") or not row.get("accession")):
        raise ValueError(f"{label}须引用对应标签和币种的正式财务观察")
    return row, _number(row.get("value"), label)


def _full_year(row, label):
    try:
        start, end = (date.fromisoformat(row[key]) for key in ("start", "end"))
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"{label}需要完整可比的财年") from None
    if row.get("kind") != "annual" or not 350 <= (end - start).days + 1 <= 385:
        raise ValueError(f"{label}需要完整可比的财年")


def _same_issuer(row, anchor):
    issuer, anchor_issuer = _issuer(row), _issuer(anchor)
    if issuer is not None and anchor_issuer is not None and issuer != anchor_issuer:
        raise ValueError("股东盈余的证据属于不同发行人")


def _same_period(row, anchor, label, *, instant=False):
    _same_issuer(row, anchor)
    fields = ("accession", "end") if instant else ("accession", "start", "end")
    if any(row.get(key) != anchor.get(key) for key in fields):
        raise ValueError(f"{label}需要与报告净利润采用同一申报和同一财年")


def _observed_result(identifier, row, value):
    return {"evidence_id": identifier, "value": _serial(value),
            **{key: row[key] for key in ("tag", "unit", "start", "end", "accession")}}


def _one_off(item, evidence, net_income):
    identifier = item["evidence_id"]
    tag = net_income["tag"] if net_income else None
    tags = {ONE_OFF_TAGS[tag]} if tag else set(ONE_OFF_TAGS.values())
    row, amount = _observation(identifier, evidence, tags, "USD", "非经常项目")
    _full_year(row, "非经常项目")
    if net_income:
        _same_period(row, net_income, "非经常项目")
    if not amount or item["direction"] != ("add" if amount < 0 else "subtract"):
        raise ValueError("已终止经营损失须加回，收益须扣除，零额无需调整")
    for key in item["citations"]:
        note = _record(key, evidence)
        if (not key.startswith("T-") or note.get("accession") != row["accession"]
                or not DISCONTINUED.search(note.get("text") or "")):
            raise ValueError("非经常项目需要同一申报的原文支持")
        _same_issuer(note, row)
    return {**_observed_result(identifier, row, amount), "direction": item["direction"],
            "signed_adjustment": _serial(-amount), "reason": _text(item["reason"], "非经常项目理由"),
            "citations": list(item["citations"])}


def _basis(spec, evidence, label, missing, *, prefix=""):
    net_income = None
    items = {}
    for field, tags, title in (("net_income_id", NET_INCOME_TAGS, "报告净利润"),
                               ("depreciation_id", DEPRECIATION_TAGS, "报告折旧及摊销")):
        identifier = spec.get(field)
        if identifier is None:
            missing.append(f"{label}{title}")
            continue
        try:
            row, amount = _observation(identifier, evidence, tags, "USD", title)
            _full_year(row, title)
            if field == "net_income_id":
                net_income = row
            elif amount < 0:
                raise ValueError("报告折旧及摊销不得为负数")
            elif net_income:
                _same_period(row, net_income, title)
        except ValueError as error:
            raise DraftValidationError.at(prefix + field, str(error), [identifier]) from None
        items[field.removesuffix("_id")] = _observed_result(identifier, row, amount)
    adjustments = [_one_off(item, evidence, net_income) for item in _adjustments(spec.get("adjustments", []))]
    return net_income, {**items, "adjustments": adjustments}


def _shares(identifier, evidence, net_income):
    row, amount = _observation(identifier, evidence, WEIGHTED_SHARES.keys() | POINT_SHARES.keys(), "shares", "普通股数")
    if amount <= 0:
        raise ValueError("普通股数必须为正")
    instant = row["tag"] in POINT_SHARES
    if instant:
        if row.get("kind") != "instant" or row.get("start") != "":
            raise ValueError("期末普通股数须为点时观察")
    else:
        _full_year(row, "加权平均普通股数")
    if net_income:
        _same_period(row, net_income, "普通股数", instant=instant)
    return {**_observed_result(identifier, row, amount),
            "basis_kind": WEIGHTED_SHARES.get(row["tag"], "fiscal_year_end_common_shares")}


def _range(value, field, evidence, anchor):
    label = ASSUMPTION_LABELS[field]
    numeric = {case: _number(value[case], label) for case in ("normal", "low")}
    if not 0 <= numeric["normal"] <= numeric["low"]:
        raise ValueError(f"{label}必须为正向扣减，低盈余情景的扣减额不得低于正常情景")
    permitted = CAPEX_TAGS if field == "maintenance_capex" else WORKING_CAPITAL_TAGS
    for identifier in value["citations"]:
        row = _record(identifier, evidence)
        if anchor:
            _same_issuer(row, anchor)
        if (identifier.startswith("T-") and row.get("accession")
                and ASSUMPTION_TERMS[field].search(row.get("text") or "")):
            continue
        if (identifier.startswith("O-") and row.get("taxonomy") == "us-gaap"
                and row.get("tag") in permitted and row.get("unit") == "USD" and row.get("value") is not None):
            continue
        if field == "maintenance_capex" and identifier.startswith("C-") and _has_capex_input(row, evidence):
            continue
        raise ValueError(f"{label}须引用相关原文、可比披露或适用的历史计算，申报索引及无关指标不足以作为依据")
    return {**{case: _serial(amount) for case, amount in numeric.items()}, "citations": list(value["citations"]),
            "rationale": _text(value["rationale"], label + "假设理由")}


def _has_capex_input(bridge, evidence):
    if bridge.get("formula") not in CAPEX_BRIDGES or bridge.get("unit") != "USD":
        return False
    for key in bridge.get("inputs", ()):
        row = evidence.get(key, {})
        if (key.startswith("O-") and row.get("tag") in CAPEX_TAGS and row.get("taxonomy") == "us-gaap"
                and not row.get("ambiguous") and row.get("unit") == "USD" and row.get("value") is not None
                and all(row.get(field) == bridge.get(field) for field in ("accession", "start", "end"))):
            return True
    return False


def _ownership_gaps(anchor, evidence):
    if not anchor:
        return []
    values = {row["tag"]: Decimal(row["value"]) for row in evidence.values()
              if row.get("tag") in OWNERSHIP_TAGS | NET_INCOME_TAGS and row.get("taxonomy") == "us-gaap"
              and row.get("unit") == "USD" and not row.get("ambiguous")
              and all(row.get(key) == anchor.get(key) for key in ("accession", "start", "end"))}
    gaps = []
    parent, consolidated = values.get("NetIncomeLoss"), values.get("ProfitLoss")
    if values.get("NetIncomeLossAttributableToNoncontrollingInterest", 0) or (
        parent is not None and consolidated is not None and parent != consolidated
    ):
        gaps.append("非控制性权益与合并折旧及再投资的归属桥接")
    common = values.get("NetIncomeLossAvailableToCommonStockholdersBasic")
    if anchor["tag"] == "NetIncomeLoss" and common is not None and common != parent:
        gaps.append("普通股归属净利润，已披露金额与归属母公司净利润不同")
    return gaps


def _scenario(basis, shares, assumptions, case, kind):
    starting = Decimal(basis["net_income"]["value"]) + Decimal(basis["depreciation"]["value"])
    starting += sum(Decimal(item["signed_adjustment"]) for item in basis["adjustments"])
    deductions = {field: values[case] for field, values in assumptions.items()}
    total = starting - sum(Decimal(value) for value in deductions.values())
    weights = Decimal(shares["value"])
    return {"basis_kind": kind, "earnings_period_start": basis["net_income"]["start"],
            "earnings_period_end": basis["net_income"]["end"], "shares_period_end": shares["end"],
            "before_required_reinvestment": _serial(starting), **deductions, "owner_earnings": _serial(total),
            "per_share": format(total / weights, ".6f")}


def _historical_cash(evidence, net_income):
    if not net_income:
        return None
    for identifier, row in sorted(evidence.items()):
        if (identifier.startswith("C-") and row.get("formula") in CAPEX_BRIDGES and row.get("unit") == "USD"
                and not row.get("ambiguous") and all(row.get(key) == net_income.get(key)
                                                     for key in ("accession", "start", "end"))):
            return {"evidence_id": identifier, "value": row["value"], "formula": row["formula"],
                    "start": row["start"], "end": row["end"]}
    return None


def calculate(spec, evidence_by_id):
    """Calculate from one issuer's permitted snapshot. Incomplete inputs remain explicit gaps."""
    ids = evidence_ids(spec, evidence_by_id)
    spec = {} if spec is None else spec
    missing = []
    normal_net, normal_basis = _basis(spec, evidence_by_id, "正常情景的", missing)
    low_net, low_basis = None, None
    if spec.get("low_basis") is not None:
        low_net, low_basis = _basis(spec["low_basis"], evidence_by_id, "低情景历史基期的", missing, prefix="low_basis.")
    if low_net and normal_net:
        _same_issuer(low_net, normal_net)
        if low_net["end"] >= normal_net["start"] or low_net["tag"] != normal_net["tag"]:
            raise ValueError("历史低情景需要更早的非重叠财年及相同净利润归属口径")
    shares = None
    if spec.get("shares_id") is None:
        missing.append("正常情景同一年度的普通股数")
    else:
        try:
            shares = _shares(spec["shares_id"], evidence_by_id, normal_net)
        except ValueError as error:
            raise DraftValidationError.at("shares_id", str(error), [spec["shares_id"]]) from None
    assumptions = {}
    for field, label in ASSUMPTION_LABELS.items():
        if spec.get(field) is None:
            missing.append(label + "的有据区间")
        else:
            assumptions[field] = _range(spec[field], field, evidence_by_id, normal_net or low_net)
    for label, anchor in (("正常情景的", normal_net), ("低情景历史基期的", low_net)):
        missing.extend(label + gap for gap in _ownership_gaps(anchor, evidence_by_id))

    result = {"status": "关键输入待补" if missing else "仅限指定情景", "currency": "USD",
              "method": "annual_reported_earnings_less_required_reinvestment", "method_source": METHOD_SOURCE,
              "basis": normal_basis, "low_basis": low_basis, "shares": shares, "assumptions": assumptions,
              "historical_cash_bridge": _historical_cash(evidence_by_id, normal_net), "scenarios": {},
              "missing": missing, "evidence_ids": sorted(ids),
              "limitations": ["维护投入与新增营运资金为指定情景估计。",
                              "估值仍取决于现金归属、股权稀释和重大资金义务的核对。"]}
    if missing:
        return result
    with localcontext() as context:
        context.prec = 220
        normal = _scenario(normal_basis, shares, assumptions, "normal", "reported_annual_anchor")
        low = _scenario(low_basis or normal_basis, shares, assumptions, "low",
                        "historical_low_annual_anchor" if low_basis else "maintenance_and_working_capital_stress")
    if Decimal(low["owner_earnings"]) > Decimal(normal["owner_earnings"]):
        raise ValueError("低情景股东盈余不得高于正常情景")
    result["scenarios"] = {"normal": normal, "low": low}
    return result


def render_lines(cash, *, cited, escape):
    """Markdown lines for checked owner earnings; cited(text, ids) links evidence and escape(text) quotes prose."""
    lines = [escape(cash["status"]), "",
             "本底稿以报告净利润加折旧摊销，经有据调整后扣除维护投入和增量营运资金。"
             f" [伯克希尔 1986 年致股东信](<{cash['method_source']}>)"]
    if bridge := cash.get("historical_cash_bridge"):
        value = (f"{bridge['start']} 至 {bridge['end']}，历史经营现金流减披露购置支出"
                 f"为 {Decimal(bridge['value']):,f} USD。")
        lines.extend(("", cited(value, [bridge["evidence_id"]])))
    lines.append("")
    labels = {"net_income": "报告净利润", "depreciation": "报告折旧摊销"}
    for title, basis in (("正常基期", cash["basis"]), ("历史低盈利基期", cash["low_basis"])):
        for field, label in labels.items():
            if item := basis and basis.get(field):
                text = f"{title} {item['start']} 至 {item['end']} {label} {Decimal(item['value']):,f} USD"
                lines.append("- " + cited(text, [item["evidence_id"]]))
        for item in basis["adjustments"] if basis else ():
            text = f"{title}税后调整 {Decimal(item['signed_adjustment']):+,f} USD。{item['reason']}"
            lines.append("- " + cited(text, [item["evidence_id"], *item["citations"]]))
    if shares := cash["shares"]:
        share_label = {"weighted_average_diluted": "加权平均稀释股数", "weighted_average_basic": "加权平均基本股数",
                       "fiscal_year_end_common_shares": "财年末普通股数"}[shares["basis_kind"]]
        share_period = f"{shares['start']} 至 {shares['end']}" if shares["start"] else shares["end"]
        label = f"{share_period} {share_label} {Decimal(shares['value']):,f} 股"
        lines.append("- " + cited(label, [shares["evidence_id"]]))
    for key, title in (("maintenance_capex", "维护投入"), ("working_capital", "增量营运资金")):
        if assumption := cash["assumptions"].get(key):
            text = (f"正常 {Decimal(assumption['normal']):,f} USD，压力 {Decimal(assumption['low']):,f} USD。"
                    f"{assumption['rationale']}")
            lines.append(f"- **{title}假设** {cited(text, assumption['citations'])}")
    if cash["missing"]:
        return [*lines, "", *(f"- 待核查 {escape(item)}" for item in cash["missing"])]
    lines.extend(("", "两种情景使用同一股数分母。",
                  "", "| 情景 | 盈利基期 | 扣减前现金 | 维护投入 | 增量营运资金 | 股东盈余 | 每股 |",
                  "| --- | --- | ---: | ---: | ---: | ---: | ---: |"))
    for case in ("normal", "low"):
        scenario = cash["scenarios"][case]
        label = "正常假设" if case == "normal" else (
            "历史低盈利基期" if scenario["basis_kind"] == "historical_low_annual_anchor" else "同一盈利基期的投入压力"
        )
        period = f"{scenario['earnings_period_start']} 至 {scenario['earnings_period_end']}"
        amounts = [f"{Decimal(scenario[key]):,.2f}" for key in ("before_required_reinvestment", "maintenance_capex",
                                                               "working_capital", "owner_earnings", "per_share")]
        lines.append("| " + " | ".join([label, period, *amounts]) + " |")
    lines.extend(("", *(escape(item) for item in cash["limitations"])))
    return lines
