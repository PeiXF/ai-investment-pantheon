"""Where a company's margin and return sit in its own history (P- evidence).

Howard Marks asks where we stand in the cycle. This module answers for the company alone: the latest fiscal year's
margin and its return on average total assets, placed in the range of the company's own consecutive fiscal years.
Where the industry stands comes from the peer comparison (finance.peers, N- evidence), which places every peer the
same way in its own history.

The income line is operating income, or pre-tax income for companies that do not report it, as the Lynch classes use.
The return divides that same line by average total assets: the project's ROIC needs invested capital matched within
one annual filing and is missing in many years, while nearly every filer reports total assets.
"""

from datetime import date
from decimal import Decimal

from ..common import digest
from ..edgar.facts import CAPEX_FORMULAS, CFO, compact_fact
from .classification import annual_rows, consecutive, margin_source, revenue_series

MAX_YEARS = 10
MIN_YEARS = 5
TOTAL_ASSETS = "Assets"
# Where the latest year sits between the lowest (0) and highest (1) value of the company's own history.
THRESHOLDS = {"high_min_range_position": "0.667", "low_max_range_position": "0.333"}
POSITIONS = {"high": "高位", "middle": "中位", "low": "低位", "flat": "无波动"}
METHOD = (f"最近一个财年的利润率和资产回报率在公司自身最多 {MAX_YEARS} 个连续财年中的位置：区间位置 = (当年 − 最低) ÷ "
          "(最高 − 最低)，不低于 0.667 为高位，不高于 0.333 为低位，其余为中位。利润率为营业利润（未申报时用税前利润）÷ 收入，"
          "资产回报率为同一利润 ÷ 期初期末平均总资产。只比较公司自身历史，不含行业位置")


def _ratio(value):
    return format(value.quantize(Decimal("0.000001")), "f")


def _opening(assets, end):
    """Total assets at the close of the fiscal year before `end`: the instant 350–380 days earlier, nearest a year."""
    closing = date.fromisoformat(end)
    candidates = [day for day in assets if 350 <= (closing - date.fromisoformat(day)).days <= 380]
    return assets[min(candidates, key=lambda day: abs((closing - date.fromisoformat(day)).days - 365))] \
        if candidates else None


def positions(connection, cik, cutoff, rows=None):
    """Two P- records: the margin, then the return on average total assets. `rows` are annual_rows already read."""
    annual, instant = rows or annual_rows(connection, cik, cutoff)
    revenue_tag, revenue = revenue_series(annual, MAX_YEARS)
    ends = list(reversed(consecutive(revenue, MAX_YEARS)))
    income_tag, margin_label, income = margin_source(annual, ends, MIN_YEARS)
    income_name = margin_label[:-1] if margin_label else "营业利润"
    assets = instant.get(("us-gaap", TOTAL_ASSETS), {})
    margins, returns = [], []
    for end in ends:
        if end not in income:
            continue
        earned, sales = Decimal(income[end]["value"]), Decimal(revenue[end]["value"])
        if sales > 0:
            margins.append((end, earned / sales, [income[end], revenue[end]]))
        closing, opening = assets.get(end), _opening(assets, end)
        if closing and opening:
            average = (Decimal(closing["value"]) + Decimal(opening["value"])) / 2
            if average > 0:
                returns.append((end, earned / average, [income[end], opening, closing]))
    common = {"cik": cik, "ends": ends, "revenue_tag": revenue_tag, "income_tag": income_tag}
    return [
        _record(common, "operating_margin", f"周期位置·{margin_label or '营业利润率'}", margins),
        _record(common, "asset_return", f"周期位置·{income_name}÷平均总资产", returns),
    ]


def _record(common, metric, label, series):
    ends = common["ends"]
    record = {"label": label, "kind": "cycle_position", "metric": metric, "unit": "ratio", "method": METHOD,
              "thresholds": dict(THRESHOLDS), "fiscal_years": ends, "revenue_tag": common["revenue_tag"],
              "income_tag": common["income_tag"], "tier": 1}
    if len(series) < MIN_YEARS or series[-1][0] != ends[-1]:
        code, reason = (("insufficient_history", f"连续可比的全年数据不足 {MIN_YEARS} 年，无法判断周期位置")
                        if len(series) < MIN_YEARS else
                        ("latest_year_missing", f"最近一个财年（截至 {ends[-1]}）缺少计算所需的数据，无法判断周期位置"))
        return {**record, "id": "P-" + digest({**common, "metric": metric, "thresholds": THRESHOLDS})[:16],
                "value": None, "position": None, "position_label": None, "range_position": None, "status": "missing",
                "code": code, "reason": reason, "history": [], "inputs": [], "available_at": None}

    inputs = [compact_fact(row) for _, _, rows in series for row in rows]
    ids = list(dict.fromkeys(row["id"] for row in inputs))
    values = [value for _, value, _ in series]
    current = values[-1]
    low = min(series, key=lambda item: item[1])
    high = max(series, key=lambda item: item[1])
    ordered = sorted(values)
    middle = len(ordered) // 2
    median = ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2
    spread = high[1] - low[1]
    if spread == 0:
        position, place = "flat", None
    else:
        place = (current - low[1]) / spread
        position = ("high" if place >= Decimal(THRESHOLDS["high_min_range_position"])
                    else "low" if place <= Decimal(THRESHOLDS["low_max_range_position"]) else "middle")
    name = label.split("·", 1)[1]
    reason = (f"截至 {ends[-1]} 的财年{name} {current * 100:.1f}%，处于 {series[0][0]} 至 {ends[-1]} 共 {len(series)} 个"
              f"财年区间（{low[1] * 100:.1f}%–{high[1] * 100:.1f}%）的{POSITIONS[position]}")
    return {
        **record, "id": "P-" + digest({**common, "metric": metric, "inputs": ids, "thresholds": THRESHOLDS})[:16],
        "value": _ratio(current), "position": position, "position_label": POSITIONS[position],
        "range_position": _ratio(place) if place is not None else None,
        "low": {"end": low[0], "value": _ratio(low[1])}, "high": {"end": high[0], "value": _ratio(high[1])},
        "median": _ratio(median), "history": [{"end": end, "value": _ratio(value)} for end, value, _ in series],
        "status": "ok", "code": "placed", "reason": reason, "inputs": ids,
        "available_at": max(row["available_at"] for row in inputs),
    }


NORMALIZED_METHOD = (f"全周期正常化现金：公司自身最多 {MAX_YEARS} 个连续财年的（经营现金流 − 资本开支）÷ 收入取平均，乘以最近财年收入。"
                     "口径为经营现金流减资本开支，未扣除债务本金变化，与 FCFF、FCFE 都不完全相同")


def normalized_cash(connection, cik, cutoff):
    """A P- record: the latest revenue at the company's average free-cash margin over its own cycle."""
    annual, _ = annual_rows(connection, cik, cutoff)
    revenue_tag, revenue = revenue_series(annual, MAX_YEARS)
    ends = list(reversed(consecutive(revenue, MAX_YEARS)))
    operating = annual.get(("us-gaap", CFO), {})
    series = []
    for end in ends:
        capex = next((rows[end] for tag in CAPEX_FORMULAS if end in (rows := annual.get(("us-gaap", tag), {}))), None)
        sales = Decimal(revenue[end]["value"])
        if end not in operating or capex is None or Decimal(capex["value"]) < 0 or sales <= 0:
            continue
        cash = Decimal(operating[end]["value"]) - Decimal(capex["value"])
        series.append((end, cash, cash / sales, [operating[end], capex, revenue[end]]))
    record = {"label": "周期位置·全周期正常化现金", "kind": "cycle_normalized", "metric": "normalized_cash",
              "unit": "USD", "method": NORMALIZED_METHOD, "fiscal_years": ends, "revenue_tag": revenue_tag, "tier": 1}
    if len(series) < MIN_YEARS or series[-1][0] != ends[-1]:
        reason = (f"有经营现金流和资本开支的连续财年不足 {MIN_YEARS} 年" if len(series) < MIN_YEARS
                  else f"最近一个财年（截至 {ends[-1]}）缺少经营现金流或资本开支")
        return {**record, "id": "P-" + digest({"cik": cik, "ends": ends, "metric": "normalized_cash"})[:16],
                "value": None, "status": "missing", "code": "insufficient_history", "reason": reason + "，无法计算正常化现金",
                "history": [], "inputs": [], "available_at": None}
    inputs = [compact_fact(row) for *_, rows in series for row in rows]
    ids = list(dict.fromkeys(row["id"] for row in inputs))
    average = sum(margin for _, _, margin, _ in series) / len(series)
    latest_end, latest_cash, latest_margin, _ = series[-1]
    sales = Decimal(revenue[latest_end]["value"])
    value = average * sales
    million = Decimal(1_000_000)
    return {
        **record, "id": "P-" + digest({"cik": cik, "metric": "normalized_cash", "inputs": ids})[:16],
        "value": format(value.quantize(Decimal("0.01")), "f"), "status": "ok", "code": "normalized",
        "average_margin": _ratio(average), "latest_margin": _ratio(latest_margin),
        "latest_cash": format(latest_cash, "f"), "latest_revenue": format(sales, "f"),
        "history": [{"end": end, "cash": format(cash, "f"), "margin": _ratio(margin)} for end, cash, margin, _ in series],
        "reason": (f"{series[0][0]} 至 {latest_end} 共 {len(series)} 个财年的现金率平均 {average * 100:.1f}%，按最近财年收入折合"
                   f"正常化现金 {value / million:,.1f} 百万美元；最近财年实际 {latest_cash / million:,.1f} 百万美元"
                   f"（现金率 {latest_margin * 100:.1f}%）"),
        "inputs": ids, "available_at": max(row["available_at"] for row in inputs),
    }


def records(connection, cik, cutoff):
    """Every P- record: the two cycle positions, then the full-cycle normalized cash."""
    return [*positions(connection, cik, cutoff), normalized_cash(connection, cik, cutoff)]
