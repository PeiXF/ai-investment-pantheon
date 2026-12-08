import hashlib
import json
import subprocess
import sys
from decimal import Decimal, InvalidOperation, localcontext

from ..edgar.facts import CFO
from . import expectations as reverse_dcf
from .price_priority import QUOTE_FIELDS, assess as assess_priority, normalize_priority, normalize_quote
from .scenario_template import missing_fields
from ..edgar.sec import cutoff_time
from ..research import runway
from ..skills import DCF_SCRIPT, VALUATION

GROWTH_FIELDS = {"memo_id", "case", "base_cash_flow"}
# Scenario cash flows are typed by hand and rounded, so their growth may stray this far outside the range.
GROWTH_TOLERANCE = Decimal("0.0005")


def scenario_json(value):
    """Preserve explicit decimal inputs when feeding the plugin JSON contract."""
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("估值参数必须是有限数字")
        return str(value)
    if isinstance(value, dict):
        return "{" + ",".join(json.dumps(key) + ":" + scenario_json(item)
                              for key, item in sorted(value.items())) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(scenario_json, value)) + "]"
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def calculate(skills, scenario):
    if not isinstance(scenario, dict) or scenario.get("status") not in {"可用于估值", "仅限指定情景"}:
        raise ValueError("DCF 需要可用于估值或仅限指定情景的输入。请先处理关键缺口。")
    skills.bundle(VALUATION, [])
    script = skills.path(VALUATION, DCF_SCRIPT)
    script_hash = hashlib.sha256(script.read_bytes()).hexdigest()
    payload = scenario_json(scenario)
    try:
        completed = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", str(script)],
            input=payload, capture_output=True, encoding="utf-8", env={}, timeout=10, check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise ValueError("DCF 脚本超时") from error
    if completed.returncode:
        raise ValueError(f"DCF 输入校验失败：{completed.stderr.strip()}")
    return {
        "inputs": {**json.loads(payload, parse_float=str)},
        "numeric_input_json": payload,
        "result": json.loads(completed.stdout),
        "calculator_sha256": script_hash,
    }


def price_stress(skills, calc, base, *, joint=False):
    """Recalculate fixed stresses against the same common-equity comparison price."""
    original_value = base["result"].get("value_per_share")
    if "comparison_price" not in calc or (original_value is None and not joint):
        return []
    step = Decimal("0.005")
    rate = Decimal(str(calc["discount_rate"]))
    terminal = calc["terminal"]
    cases = []
    if terminal["type"] == "perpetuity":
        growth = Decimal(str(terminal["growth_rate"]))
        growth_rates = [growth] + ([growth - step] if growth - step > -1 else [])
        sensitivity = {"discount_rates": [rate, rate + step], "growth_rates": growth_rates}
        stress = calculate(skills, {**calc, "sensitivity": sensitivity})["result"]["sensitivity"]["rows"]
        cases = [("discount_rate_up", "折现率上调 0.5 个百分点", stress[1]["values"][0])]
        if len(growth_rates) == 2:
            cases.append(("terminal_growth_down", "终值增速下调 0.5 个百分点", stress[0]["values"][1]))
            if joint:
                cases.append(("discount_rate_and_terminal_growth", "折现率上调且终值增速下调各 0.5 个百分点",
                              stress[1]["values"][1]))
    else:
        stressed = calculate(skills, {**calc, "discount_rate": rate + step})["result"]
        cases.append(("discount_rate_up", "折现率上调 0.5 个百分点", stressed["value_per_share"]))

    price = Decimal(str(calc["comparison_price"]))
    original_above_price = original_value is not None and Decimal(original_value) > price
    return [{"case": case, "change": label, "value_per_share": value,
             "status": "nonpositive_equity" if value is None else "ok",
             "price_advantage_lost": original_above_price and (value is None or price >= Decimal(value))}
            for case, label, value in cases]


def _bind_priority_price(calc, item, quote):
    if "comparison_price" in calc:
        try:
            previous_price = Decimal(str(calc["comparison_price"]))
        except InvalidOperation as error:
            raise ValueError("比较价需要和统一报价的价格一致") from error
        if not previous_price.is_finite() or previous_price != Decimal(quote["price"]):
            raise ValueError("比较价需要和统一报价的价格一致")
    if "comparison_price_source" in item and item["comparison_price_source"] != quote["source"]:
        raise ValueError("指定深研情景须使用统一报价的来源")
    if "comparison_price_as_of" in item:
        previous_time = item["comparison_price_as_of"]
        if not isinstance(previous_time, str) or cutoff_time(previous_time) != cutoff_time(quote["as_of"]):
            raise ValueError("指定深研情景须使用统一报价的时点")
    return {**calc, "comparison_price": Decimal(quote["price"])}


def _priority_share_counts(basis):
    cash_basis = {CFO, "OperatingIncomeLoss", "NetIncomeLoss"}
    share_tags = {"EntityCommonStockSharesOutstanding", "CommonStockSharesOutstanding"}
    counts = {Decimal(row["value"]) for row in basis if row["unit"] == "shares" and not row["start"]
              and row["tag"] in share_tags and Decimal(row["value"]) > 0}
    cash = any(row["tag"] in cash_basis and row["unit"] == "USD" and row["start"] for row in basis)
    if not cash or not counts:
        raise ValueError("价格排序情景需要经营现金或利润依据，以及可核对的时点普通股数")
    return counts


def _shared_quote(spec, priority, *, cik, tickers, cutoff):
    """The one quote of a scenario file: top-level `quote`, the price-priority quote, or both when they agree."""
    quote = normalize_quote(spec["quote"], cik=cik, tickers=tickers, cutoff=cutoff) if "quote" in spec else None
    if priority is None:
        return quote
    shared = priority["quote"]
    if quote is None:
        return shared
    if any(quote[key] != shared[key] for key in QUOTE_FIELDS):
        raise ValueError("情景文件的 quote 与 priority.quote 须为同一报价")
    terms = {quote.get("license"), shared.get("license")} - {None}
    if len(terms) > 1:
        raise ValueError("同一报价只能记录一项数据授权")
    return {**shared, **({"license": terms.pop()} if terms else {})}


def _discount_basis(value, name):
    """The declared source of a scenario's discount rate; the risk-free part is checked against Y- evidence later."""
    if value is None:
        return {"status": "unsourced"}
    if not isinstance(value, dict) or value.keys() != {"equity_risk_premium", "source"}:
        raise ValueError(f"情景「{name}」的 discount_rate_basis 需要 equity_risk_premium 和 source")
    try:
        premium = Decimal(str(value["equity_risk_premium"]))
    except InvalidOperation:
        premium = None
    if premium is None or not premium.is_finite() or not Decimal("-0.05") <= premium <= Decimal("0.3"):
        raise ValueError(f"情景「{name}」的风险溢价须为 -0.05–0.3 之间的小数，0.05 表示 5%")
    source = value["source"]
    if not isinstance(source, str) or not source.strip() or len(source) > 300:
        raise ValueError(f"情景「{name}」须用 1–300 字写明风险溢价的来源")
    return {"status": "declared", "equity_risk_premium": format(premium, "f"), "source": source}


def attach_risk_free(valuation, rate):
    """Check each declared discount rate against the 10-year Treasury yield public at the cutoff (a Y- record)."""
    for item in valuation["scenarios"]:
        basis = item["discount_rate_basis"]
        if basis["status"] == "unsourced":
            continue
        if rate is None or rate["status"] != "ok":
            item["discount_rate_basis"] = {**basis, "status": "risk_free_unavailable"}
            continue
        risk_free = Decimal(rate["value"]) / 100
        expected = risk_free + Decimal(basis["equity_risk_premium"])
        actual = Decimal(str(item["inputs"]["discount_rate"]))
        if actual != expected:
            raise ValueError(f"情景「{item['name']}」的折现率 {actual} 应等于 10 年期国债收益率 {rate['value']}%"
                             f"（{rate['id']}）加风险溢价 {basis['equity_risk_premium']}，即 {expected}")
        item["discount_rate_basis"] = {**basis, "status": "sourced", "risk_free": format(risk_free, "f"),
                                       "risk_free_id": rate["id"]}


def _growth_basis(value, name):
    """The saved growth range a scenario's forecast growth is taken from; the memo is resolved later."""
    if value is None:
        return {"status": "unsourced"}
    if not isinstance(value, dict) or value.keys() != GROWTH_FIELDS:
        raise ValueError(f"情景「{name}」的 growth_basis 需要 memo_id、case 和 base_cash_flow")
    memo_id = value["memo_id"]
    if isinstance(memo_id, bool) or not isinstance(memo_id, int) or memo_id <= 0:
        raise ValueError(f"情景「{name}」的 growth_basis.memo_id 须为已保存底稿的编号")
    if value["case"] not in runway.CASES:
        raise ValueError(f"情景「{name}」的 growth_basis.case 只接受 {'、'.join(runway.CASES)}")
    try:
        base = Decimal(str(value["base_cash_flow"]))
    except InvalidOperation:
        base = None
    if base is None or not base.is_finite() or base <= 0 or isinstance(value["base_cash_flow"], bool):
        raise ValueError(f"情景「{name}」的 growth_basis.base_cash_flow 须为正的十进制金额，即预测期第一年之前的基期现金")
    return {"status": "declared", "memo_id": memo_id, "case": value["case"], "base_cash_flow": format(base, "f")}


def attach_growth(valuation, connection, cik, cutoff):
    """Check each scenario's forecast growth against the growth range of the saved memo it names (growth_runway)."""
    for item in valuation["scenarios"]:
        basis, name = item["growth_basis"], item["name"]
        if basis["status"] == "unsourced":
            continue
        row = connection.execute("SELECT * FROM memo WHERE id = ?", (basis["memo_id"],)).fetchone()
        if row is None or row["cik"] != cik:
            raise ValueError(f"情景「{name}」的 growth_basis.memo_id {basis['memo_id']} 不是这家公司已保存的底稿")
        if row["as_of"] > cutoff:
            raise ValueError(f"情景「{name}」引用的底稿 {row['id']} 研究截止晚于本次研究，不能使用")
        document = json.loads(row["document"])
        span = runway.ranges(document)
        if span is None:
            raise ValueError(f"情景「{name}」引用的底稿 {row['id']} 没有通过校验的增长区间（growth_runway）")
        flows = [Decimal(str(value)) for value in item["inputs"]["annual_cash_flows"]]
        base = Decimal(basis["base_cash_flow"])
        if flows[-1] <= 0:
            raise ValueError(f"情景「{name}」的预测期末年现金不为正，无法与增长区间比较")
        with localcontext() as context:
            context.prec = 50
            implied = (flows[-1] / base) ** (Decimal(1) / len(flows)) - 1
        low, high = Decimal(span["low"]), Decimal(span["high"])
        if not low - GROWTH_TOLERANCE <= implied <= high + GROWTH_TOLERANCE:
            raise ValueError(f"情景「{name}」的预测期现金年增速 {implied * 100:.2f}% 不在底稿 {row['id']} 的增长区间 "
                             f"{low * 100:.2f}%–{high * 100:.2f}% 内")
        settings = document.get("settings") or {}
        item["growth_basis"] = {**basis, "status": "sourced", "memo_as_of": row["as_of"],
                                "memo_master": settings.get("master"), "memo_mode": row["mode"], "range": span,
                                "case_rate": span[basis["case"]], "forecast_years": len(flows),
                                "implied_growth": format(implied.quantize(Decimal("0.000001")), "f")}


# A cyclical company's cautious and base scenarios take the low and mid cases of the growth range and may not start
# above full-cycle normalized cash; the optimistic (high) case may, as a stated boom assumption.
NORMAL_CASES = ("low", "mid")


def attach_cycle(valuation, classification, records):
    """Hold a cyclical company's cautious and base scenarios to its full-cycle normalized cash (a P- record)."""
    if not valuation or "cyclical" not in set((classification or {}).get("value") or ()):
        return
    normalized = _ready(records, "cycle_normalized")
    if normalized is None:
        return
    ceiling = Decimal(normalized["value"])
    for item in valuation["scenarios"]:
        basis = item["growth_basis"]
        if basis["status"] != "sourced":
            continue
        above = Decimal(basis["base_cash_flow"]) > ceiling
        if above and basis["case"] in NORMAL_CASES:
            raise ValueError(f"情景「{item['name']}」取增长区间的{runway.CASES[basis['case']]}，基期现金 "
                             f"{basis['base_cash_flow']} 高于全周期正常化现金 {normalized['value']}（{normalized['id']}）："
                             "周期型公司的审慎和基准情景不能以高位现金为常态。请把基期现金降到正常化现金以内，"
                             "或改用高档情景并写明景气假设")
        item["growth_basis"] = {**basis, "normalized_id": normalized["id"], "normalized_cash": normalized["value"],
                                "boom": above}


def _ready(records, kind=None):
    return next((row for row in records or () if row.get("status") == "ok" and (kind is None or row.get("kind") == kind)),
                None)


def valuation_gaps(valuation, classification, evidence=None):
    """What keeps a valuation from being sourced and fit for the company's category."""
    if not valuation:
        return []
    evidence = evidence or {}
    gaps = []
    for item in valuation["scenarios"]:
        status = item.get("discount_rate_basis", {}).get("status")
        if status == "unsourced":
            gaps.append(f"情景「{item['name']}」的折现率没有出处：应为研究截止时点的 10 年期国债收益率加情景文件写明来源的风险溢价")
        elif status == "risk_free_unavailable":
            gaps.append(f"情景「{item['name']}」缺少研究截止时点可用的 10 年期国债收益率，折现率出处无法核对")
        if item.get("growth_basis", {}).get("status", "unsourced") == "unsourced":
            gaps.append(f"情景「{item['name']}」的预测期增长没有取自 growth-runway 的增长区间：在情景文件写 growth_basis，"
                        "引用已保存底稿的增长区间")
    classes = set((classification or {}).get("value") or ())
    if "cyclical" in classes:
        normalized = _ready(evidence.get("cycle"), "cycle_normalized")
        if normalized is None:
            gaps.append("周期型公司须按全周期正常化现金估值，缺少正常化现金计算（P-），DCF 结果只作指定情景参考")
        # Scenarios that start above normalized cash were refused or marked as a boom by attach_cycle.
        for item in valuation["scenarios"] if normalized else ():
            if item.get("growth_basis", {}).get("base_cash_flow") is None:
                gaps.append(f"情景「{item['name']}」须在 growth_basis 写明基期现金，周期型公司的审慎和基准情景不能高于全周期正常化现金")
    if "asset_play" in classes:
        ncav = next((row for row in evidence.get("safety") or () if row["metric"] == "ncav"), None)
        if ncav is None:
            gaps.append("资产型公司须加做资产价值估值，缺少净流动资产价值（S-）")
        elif ncav["status"] != "ok":
            gaps.append(f"资产型公司须加做资产价值估值，净流动资产价值无法计算：{ncav['reason']}")
    return gaps


def plan(skills, spec, evidence, resolve_basis, cutoff, *, cik=None, tickers=()):
    """Validate human-supplied assumptions and attach point-in-time basis before calculating."""
    if not isinstance(spec, dict) or spec.get("currency") != "USD":
        raise ValueError("研究估值需要标明 USD 币种")
    if gaps := missing_fields(spec):
        raise ValueError("情景文件尚有待填字段，程序不代填假设：" + "；".join(gaps))
    base = spec.get("basis")
    scenarios = spec.get("scenarios")
    if not isinstance(base, list) or not 1 <= len(base) <= 12:
        raise ValueError("估值需要 1–12 条财务证据")
    if not isinstance(scenarios, list) or not 1 <= len(scenarios) <= 5:
        raise ValueError("需要 1–5 个有明确假设的情景")
    priority = normalize_priority(spec["priority"], cik=cik, tickers=tickers, cutoff=cutoff) if "priority" in spec else None
    quote = _shared_quote(spec, priority, cik=cik, tickers=tickers, cutoff=cutoff)
    if priority and quote is not None:
        priority = {**priority, "quote": quote}
    priority_names = {priority["conservative_scenario"], priority["downside_scenario"]} if priority else set()
    basis = [resolve_basis(reference, evidence) for reference in base]
    if len({row["id"] for row in basis}) != len(basis):
        raise ValueError("估值依据有重复项")
    share_counts = _priority_share_counts(basis) if priority else set()
    entries = []
    seen = set()
    for item in scenarios:
        name, assumptions, calc = item["name"], item["assumptions"], item["calc"]
        if not isinstance(name, str) or not name.strip() or len(name) > 80 or name in seen:
            raise ValueError("情景名称应唯一，长度为 1–80 字符")
        if not isinstance(assumptions, list) or not 1 <= len(assumptions) <= 8 or any(
            not isinstance(note, str) or not note.strip() or len(note) > 600 for note in assumptions
        ):
            raise ValueError("每个情景需要明确的现金流、股数与净义务等适用假设")
        if not isinstance(calc, dict) or calc.get("status") != "仅限指定情景":
            raise ValueError("底稿中的估值仅支持操作方给定的指定情景")
        priority_case = name in priority_names
        price_source, price_as_of = item.get("comparison_price_source"), item.get("comparison_price_as_of")
        if priority_case:
            quote = priority["quote"]
            calc = _bind_priority_price(calc, item, quote)
            price_source, price_as_of = quote["source"], quote["as_of"]
        elif "comparison_price" in calc:
            if not isinstance(price_source, str) or not price_source.strip() or len(price_source) > 300:
                raise ValueError("比较价格需要说明价格来源、币种和证券")
            if not isinstance(price_as_of, str) or cutoff_time(price_as_of) > cutoff:
                raise ValueError("比较价格需要时点，且不得晚于研究截止时间")
        seen.add(name)
        basis_note = _discount_basis(item.get("discount_rate_basis"), name)
        growth_note = _growth_basis(item.get("growth_basis"), name)
        evaluated = calculate(skills, calc)
        if priority_case and Decimal(str(evaluated["inputs"]["share_count"])) not in share_counts:
            raise ValueError("保守与下行情景的股数都需要对应已核对的时点普通股数")
        entries.append({"name": name, "assumptions": assumptions,
                        "comparison_price_source": price_source, "comparison_price_as_of": price_as_of,
                        "price_stress": price_stress(skills, calc, evaluated, joint=priority_case),
                        "discount_rate_basis": basis_note, "growth_basis": growth_note, **evaluated})
    if not priority_names <= seen:
        raise ValueError("深研报价需要指定已经提交的保守与下行情景")
    result = {"currency": "USD", "basis": basis, "scenarios": entries}
    if quote is not None:
        result["quote"] = quote
    if "expectations" in spec:
        result["expectations_spec"] = reverse_dcf.normalize(spec["expectations"], scenarios)
    if priority:
        result["priority"] = priority
        result["price_assessment"] = assess_priority(result, cik=cik, ticker=priority["quote"]["ticker"], cutoff=cutoff)
    return result
