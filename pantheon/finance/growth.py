"""How a company has grown and what its growth has rested on, from point-in-time SEC annual data (G- evidence).

The growth-runway skill judges how long growth can last and hands a low, middle and high growth rate to valuation.
This module gives it the history to judge from: revenue growth over several windows; gross margin, operating margin,
research and selling-and-administrative intensity year by year; a sustainable-growth proxy from the incremental
return on capital (R-); and, for fast growers and stalwarts with a verified quote, the PEG ratio as a cross-check.
None of these is a forecast.
"""

from decimal import Decimal, localcontext

from ..common import digest
from ..edgar.facts import compact_fact
from .classification import NET_INCOME, SHARE_TAGS, annual_rows, consecutive, margin_source, revenue_series

MAX_YEARS = 10
MIN_YEARS = 3
WINDOWS = (3, 5)
GROSS_PROFIT = "GrossProfit"
COST_OF_REVENUE = ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold")
RESEARCH = ("ResearchAndDevelopmentExpense", "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost")
SELLING = ("SellingGeneralAndAdministrativeExpense",)
PEG_CLASSES = ("fast_grower", "stalwart")
LABELS = {
    "revenue_growth": "收入复合增长", "gross_margin": "毛利率", "operating_margin": "营业利润率",
    "research_intensity": "研发费用÷收入", "selling_intensity": "销售管理费用÷收入",
    "sustainable_growth": "可持续增长代理", "peg": "PEG",
}
METHODS = {
    "revenue_growth": f"最多 {MAX_YEARS} 个连续财年的收入复合增长，另列最近 3 年、5 年的复合增长和逐年增速",
    "gross_margin": "毛利 ÷ 收入，未申报毛利时用收入减营业成本；逐年列示，change 为最近财年减首年",
    "operating_margin": "营业利润（未申报时用税前利润）÷ 收入；逐年列示，change 为最近财年减首年",
    "research_intensity": "研发费用 ÷ 收入；逐年列示，change 为最近财年减首年",
    "selling_intensity": "销售、一般及管理费用 ÷ 收入；逐年列示，change 为最近财年减首年",
    "sustainable_growth": "增量资本回报 × 再投资率。增量资本回报 = 区间税后经营利润增量 ÷ 投入资本增量（取自 R- 核查，"
                          "优先 5 年窗口）；再投资率 = 投入资本年均增量 ÷ 两端税后经营利润的平均。只描述历史",
    "peg": "市盈率 ÷（净利润复合增长 × 100）。市盈率 = 已核实报价 × 最近可见的流通股数 ÷ 最近财年净利润；"
           "只用于快速增长和稳定增长型，作交叉检查，不作估值方法",
}


def _ratio(value):
    return format(value.quantize(Decimal("0.000001")), "f")


def _cagr(first, last, years):
    if first <= 0 or last <= 0 or years <= 0:
        return None
    with localcontext() as context:
        context.prec = 50
        return (last / first) ** (Decimal(1) / Decimal(years)) - 1


def _record(cik, metric, unit, inputs, **fields):
    ids = list(dict.fromkeys(row["id"] for row in inputs))
    return {
        "id": "G-" + digest({"cik": cik, "metric": metric, "inputs": ids})[:16],
        "label": f"增长·{LABELS[metric]}", "kind": "growth_history", "metric": metric, "unit": unit,
        "method": METHODS[metric], "tier": 1, **fields, "inputs": ids,
        "available_at": max((row["available_at"] for row in inputs if row.get("available_at")), default=None),
    }


def _missing(cik, metric, unit, code, reason, inputs=()):
    return _record(cik, metric, unit, list(inputs), value=None, status="missing", code=code, reason=reason)


def _revenue_growth(cik, ends, revenue, revenue_tag):
    rows = [compact_fact(revenue[end]) for end in ends]
    if len(ends) < MIN_YEARS:
        return _missing(cik, "revenue_growth", "ratio", "insufficient_history",
                        f"连续可比的全年收入不足 {MIN_YEARS} 年，无法计算增长", rows)
    sales = [Decimal(revenue[end]["value"]) for end in ends]
    full = _cagr(sales[0], sales[-1], len(sales) - 1)
    windows = {}
    for width in WINDOWS:
        if len(sales) > width:
            value = _cagr(sales[-1 - width], sales[-1], width)
            windows[str(width)] = _ratio(value) if value is not None else None
    yearly = [{"end": end, "value": _ratio(current / previous - 1)}
              for end, previous, current in zip(ends[1:], sales, sales[1:]) if previous > 0]
    if full is None:
        return _record(cik, "revenue_growth", "ratio", rows, value=None, status="noncomparable",
                       code="nonpositive_revenue", reason="首末年收入不全为正，无法计算复合增长", windows=windows,
                       history=yearly, revenue_tag=revenue_tag, fiscal_years=[ends[0], ends[-1]])
    reason = f"{ends[0]} 至 {ends[-1]} 共 {len(sales) - 1} 年收入复合增长 {full * 100:.1f}%"
    reason += "".join(f"，最近 {width} 年 {Decimal(value) * 100:.1f}%" for width, value in windows.items()
                      if value is not None)
    return _record(cik, "revenue_growth", "ratio", rows, value=_ratio(full), status="ok", code="calculated",
                   reason=reason, windows=windows, history=yearly, revenue_tag=revenue_tag,
                   fiscal_years=[ends[0], ends[-1]])


def _trend(cik, metric, ends, revenue, parts, source, name=None):
    """A ratio to revenue year by year. `parts(end)` returns (value, rows) or None for a year without data.

    `name` replaces the metric's label when the numerator is a fallback, such as pre-tax income for operating income.
    """
    history, rows = [], []
    for end in ends:
        sales = Decimal(revenue[end]["value"])
        found = parts(end)
        if found is None or sales <= 0:
            continue
        value, used = found
        history.append({"end": end, "value": _ratio(value / sales)})
        rows.extend(compact_fact(row) for row in (*used, revenue[end]))
    named = {"label": f"增长·{name}"} if name else {}
    name = name or LABELS[metric]
    if not history:
        return {**_missing(cik, metric, "ratio", "not_reported", f"所覆盖财年都没有申报计算{name}所需的科目", rows),
                **named}
    if len(history) < MIN_YEARS or history[-1]["end"] != ends[-1]:
        reason = (f"有数据的财年不足 {MIN_YEARS} 年" if len(history) < MIN_YEARS
                  else f"最近一个财年（截至 {ends[-1]}）缺少计算{name}所需的科目")
        return _record(cik, metric, "ratio", rows, value=None, status="missing", code="insufficient_history",
                       reason=reason, history=history, source=source, **named)
    first, latest = Decimal(history[0]["value"]), Decimal(history[-1]["value"])
    change = latest - first
    reason = (f"截至 {ends[-1]} 的财年{name} {latest * 100:.1f}%，{history[0]['end']} 为 {first * 100:.1f}%，"
              f"变化 {change * 100:+.1f} 个百分点")
    return _record(cik, metric, "ratio", rows, value=_ratio(latest), status="ok", code="calculated", reason=reason,
                   change=_ratio(change), history=history, source=source, **named)


def _first_flow(annual, tags, end):
    return next(((tag, row) for tag in tags if (row := annual.get(("us-gaap", tag), {}).get(end))), (None, None))


def _sustainable(cik, capital_review, capital_checks):
    windows = (capital_review or {}).get("incremental_returns", {}).get("windows", {})
    width = next((key for key in ("5", "3") if windows.get(key, {}).get("status") == "ok"), None)
    if width is None:
        reason = ("没有可用的增量资本回报核查（只在财务和完整研究中计算）" if not windows
                  else "3 年和 5 年增量资本回报都不可比，可持续增长代理不计算")
        return _missing(cik, "sustainable_growth", "ratio", "incremental_return_unavailable", reason)
    window = windows[width]
    check = next(row for row in capital_checks if row.get("section") == "incremental_returns"
                 and row.get("window") == width)
    change_nopat, change_capital = Decimal(window["delta_nopat"]), Decimal(window["delta_invested_capital"])
    average = (Decimal(window["base"]["nopat"]) + Decimal(window["latest"]["nopat"])) / 2
    if average <= 0:
        return _record(cik, "sustainable_growth", "ratio", [check], value=None, status="noncomparable",
                       code="nonpositive_nopat", reason="两端税后经营利润的平均不为正，再投资率不适用")
    returns = change_nopat / change_capital
    reinvestment = change_capital / int(width) / average
    value = returns * reinvestment
    return _record(cik, "sustainable_growth", "ratio", [check], value=_ratio(value), status="ok", code="calculated",
                   window=int(width), fiscal_years=window["fiscal_years"],
                   incremental_return=_ratio(returns), reinvestment_rate=_ratio(reinvestment),
                   reason=f"{window['fiscal_years'][0]} 至 {window['fiscal_years'][-1]} 的增量资本回报 {returns * 100:.1f}%，"
                          f"再投资率 {reinvestment * 100:.1f}%，两者之积 {value * 100:.1f}%；只描述历史，不是预测")


def _peg(cik, classification, quote, annual, instant, latest):
    """PEG for fast growers and stalwarts; with a verified quote it is third-party evidence carrying the license."""
    growth = Decimal(classification["metrics"]["earnings_cagr"]) \
        if classification["metrics"].get("earnings_cagr") is not None else None
    sources = [classification]
    if quote is None:
        return _record(cik, "peg", "x", sources, value=None, status="price_unverified", code="price_unverified",
                       reason="没有已核实报价，未计算 PEG")
    income = annual.get(("us-gaap", NET_INCOME), {}).get(latest)
    shares = max((row for key in SHARE_TAGS for row in instant.get(key, {}).values()),
                 key=lambda row: (row["end"], row["taxonomy"] == "dei"), default=None)
    rows = [compact_fact(row) for row in (income, shares) if row]
    base = {"tier": 3, "license": quote["license"]}
    inputs = [*sources, quote, *rows]
    if growth is None or growth <= 0 or not income or Decimal(income["value"]) <= 0 or not shares:
        record = _record(cik, "peg", "x", inputs, value=None, status="noncomparable", code="peg_not_applicable",
                         reason="净利润复合增长或最近财年净利润不为正，或缺少流通股数，PEG 不适用", **base)
    else:
        earnings = Decimal(quote["value"]) * Decimal(shares["value"]) / Decimal(income["value"])
        value = earnings / (growth * 100)
        record = _record(cik, "peg", "x", inputs, value=_ratio(value), status="ok", code="calculated",
                         price_to_earnings=_ratio(earnings), earnings_growth=_ratio(growth), price=quote["value"],
                         reason=f"按报价 {quote['value']} 美元，市盈率 {earnings:.1f} 倍，净利润复合增长 "
                                f"{growth * 100:.1f}%，PEG {value:.2f}", **base)
    return record


def measures(connection, cik, cutoff, *, classification=None, quote=None, capital_review=None, capital_checks=()):
    """G- records. PEG joins for fast growers and stalwarts (K-); sustainable growth needs the R- incremental returns."""
    annual, instant = annual_rows(connection, cik, cutoff)
    revenue_tag, revenue = revenue_series(annual, MAX_YEARS)
    ends = list(reversed(consecutive(revenue, MAX_YEARS)))
    records = [_revenue_growth(cik, ends, revenue, revenue_tag)]
    if ends:
        def gross(end):
            if row := annual.get(("us-gaap", GROSS_PROFIT), {}).get(end):
                return Decimal(row["value"]), [row]
            _, cost = _first_flow(annual, COST_OF_REVENUE, end)
            return (Decimal(revenue[end]["value"]) - Decimal(cost["value"]), [cost]) if cost else None

        income_tag, income_label, income = margin_source(annual, ends, 1)

        def operating(end):
            return (Decimal(income[end]["value"]), [income[end]]) if end in income else None

        def ratio_of(tags):
            def parts(end):
                _, row = _first_flow(annual, tags, end)
                return (Decimal(row["value"]), [row]) if row else None
            return parts

        records += [
            _trend(cik, "gross_margin", ends, revenue, gross, "GrossProfit 或收入减营业成本"),
            _trend(cik, "operating_margin", ends, revenue, operating, income_tag,
                   income_label if income_label != LABELS["operating_margin"] else None),
            _trend(cik, "research_intensity", ends, revenue, ratio_of(RESEARCH), "/".join(RESEARCH)),
            _trend(cik, "selling_intensity", ends, revenue, ratio_of(SELLING), SELLING[0]),
        ]
    records.append(_sustainable(cik, capital_review, capital_checks))
    classes = set((classification or {}).get("value") or ())
    if classes & set(PEG_CLASSES) and ends:
        records.append(_peg(cik, classification, quote, annual, instant, ends[-1]))
    return records
