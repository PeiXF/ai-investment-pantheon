"""Reverse DCF (X- evidence): what a verified price implies about growth, its duration and the return it offers.

The model is the one the bundled DCF script uses, run backwards: year-end cash flows grow from a declared base at a
constant rate for the scenario's forecast years, then a perpetuity at the terminal growth rate. Python solves for the
implied growth, for the years the historical growth would have to last, and for the return the price offers if that
growth lasts the forecast years. Whether the expectation is too high or too low is left to the research.
"""

from decimal import Decimal, InvalidOperation, localcontext

from ..common import digest

FIELDS = {"scenario", "base_cash_flow", "rationale"}
GROWTH_RANGE = (Decimal("-0.5"), Decimal("1"))
RETURN_CEILING = Decimal("1")
MAX_YEARS = 40
RATE_STEP, GROWTH_STEP = Decimal("0.01"), Decimal("0.005")
PRECISION = Decimal("0.000001")
METHOD = ("反向 DCF：沿用随附 DCF 脚本的年末时点，从声明的基期现金按固定增速走完情景预测期，再接永续终值；"
          "解出价格隐含的增速、历史增速须延续的年数和价格隐含的回报；情景引用了 growth-runway 的增长区间时，"
          "另写明隐含增速低于、落在还是高于该区间")
RANGE_LABELS = {"below": "低于增长区间", "within": "在增长区间内", "above": "高于增长区间"}


def normalize(value, scenarios):
    """Check the `expectations` block of a scenario file against the scenario it names."""
    if not isinstance(value, dict) or value.keys() != FIELDS:
        raise ValueError("expectations 需要 scenario、base_cash_flow 和 rationale")
    named = [item for item in scenarios if item["name"] == value["scenario"]]
    if len(named) != 1:
        raise ValueError("expectations.scenario 须是情景文件中的一个情景")
    calc = named[0]["calc"]
    terminal = calc.get("terminal") or {}
    if terminal.get("type") != "perpetuity" or "share_count" not in calc:
        raise ValueError("反向 DCF 需要永续终值和股数")
    if calc["cash_flow_type"] == "FCFF" and "equity_adjustments" not in calc:
        raise ValueError("FCFF 情景的反向 DCF 需要 equity_adjustments")
    try:
        base = Decimal(str(value["base_cash_flow"]))
    except InvalidOperation:
        base = None
    if base is None or not base.is_finite() or base <= 0:
        raise ValueError("expectations.base_cash_flow 须为正的十进制金额")
    reason = value["rationale"]
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 600:
        raise ValueError("expectations.rationale 须用 1–600 字说明基期现金的来源")
    return {"scenario": value["scenario"], "base_cash_flow": format(base, "f"), "rationale": reason}


def per_share(base, growth, years, rate, terminal_growth, shares, adjustment):
    """Value per share of `years` cash flows growing at `growth`, then a perpetuity growing at `terminal_growth`."""
    with localcontext() as context:
        context.prec = 60
        discount = 1 + rate
        flow, total = base, Decimal(0)
        for year in range(1, years + 1):
            flow *= 1 + growth
            total += flow / discount**year
        total += flow * (1 + terminal_growth) / (rate - terminal_growth) / discount**years
        return (total + adjustment) / shares


def _solve(function, low, high, *, rising):
    """Bisection on a monotonic function; None when the root lies outside [low, high]."""
    f_low, f_high = function(low), function(high)
    if (f_low > 0 if rising else f_low < 0):
        return "below"
    if (f_high < 0 if rising else f_high > 0):
        return "above"
    for _ in range(120):
        middle = (low + high) / 2
        value = function(middle)
        if (value < 0) == rising:
            low = middle
        else:
            high = middle
    return ((low + high) / 2).quantize(PRECISION)


def implied_growth(price, base, years, rate, terminal_growth, shares, adjustment):
    return _solve(lambda growth: per_share(base, growth, years, rate, terminal_growth, shares, adjustment) - price,
                  *GROWTH_RANGE, rising=True)


def implied_years(price, base, growth, rate, terminal_growth, shares, adjustment):
    """Fewest years of `growth` before the terminal rate that justify the price, or None past MAX_YEARS."""
    for years in range(MAX_YEARS + 1):
        if per_share(base, growth, years, rate, terminal_growth, shares, adjustment) >= price:
            return years
    return None


def implied_return(price, base, growth, years, terminal_growth, shares, adjustment):
    floor = terminal_growth + Decimal("0.0001")
    return _solve(lambda rate: per_share(base, growth, years, rate, terminal_growth, shares, adjustment) - price,
                  floor, RETURN_CEILING, rising=False)


def _text(value):
    return None if value is None else format(value, "f")


def build(spec, valuation, quote, rate, classification):
    """One X- record from the scenario file's expectations block, the verified quote and the class record."""
    scenario = next(item for item in valuation["scenarios"] if item["name"] == spec["scenario"])
    inputs = scenario["inputs"]
    rate_value = Decimal(str(inputs["discount_rate"]))
    terminal_growth = Decimal(str(inputs["terminal"]["growth_rate"]))
    years = len(inputs["annual_cash_flows"])
    shares = Decimal(str(inputs["share_count"]))
    adjustment = sum((Decimal(str(item)) for item in inputs.get("equity_adjustments", ())), Decimal(0))
    base = Decimal(spec["base_cash_flow"])
    basis = scenario.get("discount_rate_basis", {"status": "unsourced"})
    record = {
        "label": "市场隐含预期", "kind": "reverse_dcf", "unit": "ratio", "method": METHOD,
        "scenario": spec["scenario"], "base_cash_flow": spec["base_cash_flow"], "rationale": spec["rationale"],
        "cash_flow_type": inputs["cash_flow_type"], "forecast_years": years, "discount_rate": _text(rate_value),
        "discount_rate_basis": basis.get("status"), "terminal_growth": _text(terminal_growth),
        "share_count": _text(shares), "equity_adjustment": _text(adjustment), "tier": 1,
    }
    sources = [row["id"] for row in (rate, classification) if row]
    growth_basis = scenario.get("growth_basis") or {}
    growth_range = ({**growth_basis["range"], "memo_id": growth_basis["memo_id"], "case": growth_basis["case"]}
                    if growth_basis.get("status") == "sourced" else None)
    record["growth_range"] = growth_range
    if quote is None:
        return {**record, "id": "X-" + digest({"spec": spec, "inputs": sources, "range": growth_range})[:16],
                "value": None, "range_position": None, "range_position_label": None,
                "status": "price_unverified", "code": "price_unverified",
                "reason": "没有已核实报价，未计算价格隐含的预期", "inputs": sources,
                "available_at": max((row["available_at"] for row in (rate, classification) if row and row["available_at"]),
                                    default=None)}
    price = Decimal(quote["value"])
    growth = implied_growth(price, base, years, rate_value, terminal_growth, shares, adjustment)
    historical, history_basis = _historical(classification)
    duration = (implied_years(price, base, historical, rate_value, terminal_growth, shares, adjustment)
                if historical is not None and historical > terminal_growth else None)
    offered = (implied_return(price, base, historical, years, terminal_growth, shares, adjustment)
               if historical is not None else None)
    grid = []
    for step in (-RATE_STEP, 0, RATE_STEP):
        row_rate = rate_value + step
        cells = []
        for change in (-GROWTH_STEP, 0, GROWTH_STEP):
            cell_growth = terminal_growth + change
            cells.append(None if row_rate <= cell_growth else _bound(implied_growth(
                price, base, years, row_rate, cell_growth, shares, adjustment)))
        grid.append({"discount_rate": _text(row_rate), "implied_growth": cells})
    status, code, reason = "ok", "implied", f"价格 {quote['value']} 美元隐含预测期年增速 {_bound(growth)}"
    if isinstance(growth, str):
        status, code = "out_of_range", f"implied_growth_{growth}"
        reason = f"价格隐含的增速{'低于' if growth == 'below' else '高于'}求解区间 {GROWTH_RANGE[0]}–{GROWTH_RANGE[1]}"
    ids = [quote["id"], *sources]
    position = None
    if growth_range and status == "ok":
        position = ("below" if growth < Decimal(growth_range["low"]) else
                    "above" if growth > Decimal(growth_range["high"]) else "within")
        reason += f"，{RANGE_LABELS[position]}（底稿 {growth_range['memo_id']}）"
    return {
        **record, "id": "X-" + digest({"spec": spec, "inputs": ids, "price": quote["value"],
                                       "range": growth_range})[:16],
        "value": _bound(growth), "status": status, "code": code, "reason": reason, "price": quote["value"],
        "range_position": position, "range_position_label": RANGE_LABELS.get(position),
        "historical_growth": _text(historical), "historical_basis": history_basis,
        "growth_gap": _text(growth - historical) if historical is not None and not isinstance(growth, str) else None,
        "implied_years_at_historical_growth": duration,
        "implied_years_note": _years_note(historical, terminal_growth, duration),
        "implied_return_at_historical_growth": _bound(offered) if offered is not None else None,
        "hurdle_rate": _text(rate_value),
        "sensitivity": {"terminal_growth": [_text(terminal_growth + change) for change in (-GROWTH_STEP, 0, GROWTH_STEP)],
                        "rows": grid},
        "inputs": ids, "available_at": max(row["available_at"] for row in (quote, rate, classification)
                                           if row and row["available_at"]),
        "tier": 3, "license": quote["license"],
    }


def _bound(value):
    return value if isinstance(value, str) or value is None else format(value, "f")


def _historical(classification):
    if not classification or classification["status"] == "missing":
        return None, None
    metrics = classification["metrics"]
    basis = metrics.get("growth_basis")
    value = metrics.get("earnings_cagr" if basis == "earnings" else "revenue_cagr")
    if value is None:
        return None, None
    years = len(metrics["fiscal_years"]) - 1
    label = "净利润" if basis == "earnings" else "收入"
    return Decimal(value), f"{metrics['fiscal_years'][0]} 至 {metrics['fiscal_years'][-1]} 的{label}复合增长（{years} 年）"


def _years_note(historical, terminal_growth, duration):
    if historical is None:
        return "缺少历史增长，无法求隐含持续期"
    if historical <= terminal_growth:
        return "历史增长不高于终值增速，隐含持续期不适用"
    if duration is None:
        return f"历史增速延续 {MAX_YEARS} 年仍不足以支撑价格"
    return f"历史增速须延续 {duration} 年才能支撑价格"
