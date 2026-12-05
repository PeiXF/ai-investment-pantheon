"""Sort a company into Peter Lynch's six categories from point-in-time SEC annual data (K- evidence).

The categories guide which valuation method fits; they are not a judgment of the business. A company may belong to
several. Lynch gives growth ranges as rough guides (slow growers about 2–4% a year, stalwarts 10–12%, fast growers
20–25%); this module turns them into contiguous bands with the boundaries set in THRESHOLDS, and every result states
the thresholds it used so a later calibration on SEC cross-sections can replace them.
"""

from datetime import date
from decimal import Decimal, localcontext

from ..common import digest
from ..edgar.facts import compact_fact, facts_at
from .metrics import EQUITY, PRETAX_INCOME, REVENUE

NET_INCOME = "NetIncomeLoss"
OPERATING_INCOME = "OperatingIncomeLoss"
# Operating income, or pre-tax income for companies that do not report it, as the other measures do.
MARGIN_SOURCES = ((OPERATING_INCOME, "营业利润率"), *((tag, "税前利润率") for tag in PRETAX_INCOME))
SHARE_TAGS = (("dei", "EntityCommonStockSharesOutstanding"), ("us-gaap", "CommonStockSharesOutstanding"))
MAX_YEARS = 6
MIN_YEARS = 3
CLASSES = {
    "slow_grower": "缓慢增长", "stalwart": "稳定增长", "fast_grower": "快速增长",
    "cyclical": "周期型", "turnaround": "困境反转", "asset_play": "资产型",
}
# Book ranges for reference, and the boundaries this version uses between them.
BOOK_RANGES = {"slow_grower": ("0.02", "0.04"), "stalwart": ("0.10", "0.12"), "fast_grower": ("0.20", "0.25")}
THRESHOLDS = {
    "stalwart_min_growth": "0.07",
    "fast_min_growth": "0.16",
    "cyclical_min_margin_range": "0.10",
    "cyclical_min_revenue_decline": "0.10",
    "turnaround_loss_lookback_years": 2,
    "asset_play_min_book_to_market": "1.0",
}
METHOD = ("林奇六类：按净利润复合增长（首末年利润不全为正时按收入）分缓慢增长、稳定增长、快速增长，周期型不分增长档；营业利润率（未申报营业利润时用税前利润率）波幅和收入最大降幅判断周期型；"
          "最近一年由亏转盈判断困境反转；账面净资产不低于市值判断资产型，后者需要已核实报价")


def _ratio(value):
    return format(value.quantize(Decimal("0.000001")), "f")


def annual_rows(connection, cik, cutoff):
    """Latest unambiguous annual and instant facts by tag and fiscal end."""
    annual, instant = {}, {}
    for row in facts_at(connection, cik, cutoff):
        if row["ambiguous"] or row["unit"] not in ("USD", "shares"):
            continue
        key = (row["taxonomy"], row["tag"])
        if row["kind"] == "annual" and row["unit"] == "USD" and row["taxonomy"] == "us-gaap":
            days = (date.fromisoformat(row["end"]) - date.fromisoformat(row["start"])).days + 1
            if 350 <= days <= 380:
                annual.setdefault(key, {}).setdefault(row["end"], row)
        elif row["kind"] == "instant":
            instant.setdefault(key, {}).setdefault(row["end"], row)
    return annual, instant


def consecutive(ends, limit=MAX_YEARS):
    """Fiscal year ends, newest first, while each is about a year after the next, at most `limit`."""
    ordered = sorted(ends, reverse=True)
    chain = ordered[:1]
    for end in ordered[1:]:
        gap = (date.fromisoformat(chain[-1]) - date.fromisoformat(end)).days
        if not 350 <= gap <= 380:
            break
        chain.append(end)
        if len(chain) == limit:
            break
    return chain


def revenue_series(annual, limit=MAX_YEARS):
    """The revenue tag whose consecutive fiscal years end latest, then run longest; earlier tags in REVENUE win ties.

    Companies move between revenue tags, for example to RevenueFromContractWithCustomerExcludingAssessedTax after
    ASC 606, so the first tag present may hold only years long past.
    """
    best = None
    for tag in REVENUE:
        rows = annual.get(("us-gaap", tag))
        if not rows:
            continue
        chain = consecutive(rows, limit)
        rank = (chain[0], len(chain))
        if best is None or rank > best[0]:
            best = (rank, tag, rows)
    return (best[1], best[2]) if best else (None, {})


def margin_source(annual, ends, minimum=MIN_YEARS):
    """The income line for margins: the first of MARGIN_SOURCES reported for at least `minimum` of `ends`."""
    for tag, label in MARGIN_SOURCES:
        rows = annual.get(("us-gaap", tag), {})
        if sum(end in rows for end in ends) >= minimum:
            return tag, label, rows
    return None, None, {}


def _cagr(first, last, years):
    if first <= 0 or last <= 0 or years <= 0:
        return None
    with localcontext() as context:
        context.prec = 50
        return (last / first) ** (Decimal(1) / Decimal(years)) - 1


def _growth_class(growth):
    if growth >= Decimal(THRESHOLDS["fast_min_growth"]):
        return "fast_grower"
    if growth >= Decimal(THRESHOLDS["stalwart_min_growth"]):
        return "stalwart"
    return "slow_grower"


def classify(connection, cik, cutoff, *, quote=None):
    """One K- record. `quote` is a verified Q- record; without it the asset test reports the price as unverified."""
    annual, instant = annual_rows(connection, cik, cutoff)
    revenue_tag, revenue = revenue_series(annual)
    ends = list(reversed(consecutive(revenue)))
    net_income = annual.get(("us-gaap", NET_INCOME), {})
    inputs, metrics, basis, classes = [], {"fiscal_years": ends, "revenue_tag": revenue_tag}, {}, []
    record = {"label": "公司类别", "kind": "lynch_classification", "unit": "classes", "method": METHOD,
              "thresholds": dict(THRESHOLDS), "book_ranges": {key: list(value) for key, value in BOOK_RANGES.items()},
              "tier": 1}

    if len(ends) < MIN_YEARS:
        return {**record, "id": "K-" + digest({"cik": cik, "ends": ends, "thresholds": THRESHOLDS})[:16],
                "value": [], "labels": [], "status": "missing", "code": "insufficient_history",
                "reason": f"连续可比的全年收入不足 {MIN_YEARS} 年，无法归类", "metrics": metrics, "basis": {},
                "inputs": [], "available_at": None}

    years = len(ends) - 1
    sales = [Decimal(revenue[end]["value"]) for end in ends]
    inputs.extend(compact_fact(revenue[end]) for end in ends)
    revenue_cagr = _cagr(sales[0], sales[-1], years)
    profits = [Decimal(net_income[end]["value"]) if end in net_income else None for end in ends]
    inputs.extend(compact_fact(net_income[end]) for end in ends if end in net_income)
    earnings_cagr = _cagr(profits[0], profits[-1], years) if None not in (profits[0], profits[-1]) else None
    metrics.update(revenue_cagr=_ratio(revenue_cagr) if revenue_cagr is not None else None,
                   earnings_cagr=_ratio(earnings_cagr) if earnings_cagr is not None else None,
                   net_income=[None if value is None else str(value) for value in profits])

    margin_tag, margin_label, operating = margin_source(annual, ends)
    margins = [Decimal(operating[end]["value"]) / sales[index]
               for index, end in enumerate(ends) if end in operating and sales[index] > 0]
    inputs.extend(compact_fact(operating[end]) for end in ends if end in operating)
    declines = [sales[index] / sales[index - 1] - 1 for index in range(1, len(sales)) if sales[index - 1] > 0]
    worst = min(declines, default=None)
    margin_range = max(margins) - min(margins) if len(margins) >= MIN_YEARS else None
    metrics.update(margin_tag=margin_tag,
                   operating_margin_range=_ratio(margin_range) if margin_range is not None else None,
                   largest_revenue_change=_ratio(worst) if worst is not None else None)
    if (margin_range is not None and worst is not None
            and margin_range >= Decimal(THRESHOLDS["cyclical_min_margin_range"])
            and -worst >= Decimal(THRESHOLDS["cyclical_min_revenue_decline"])):
        classes.append("cyclical")
        basis["cyclical"] = (f"{margin_label}波幅 {margin_range * 100:.1f} 个百分点，收入最大同比降幅 {-worst * 100:.1f}%")

    growth, growth_basis = (earnings_cagr, "earnings") if earnings_cagr is not None else (revenue_cagr, "revenue")
    if growth is not None:
        source = "净利润" if growth_basis == "earnings" else "收入（首末年净利润不全为正）"
        measured = f"{ends[0]} 至 {ends[-1]} 的{source}复合增长 {growth * 100:.1f}%"
        if "cyclical" in classes:
            # A cyclical company's growth depends on where its endpoints sit in the cycle, so it gets no growth band.
            basis["cyclical"] += f"；周期型不按增长分档，{measured}只作参考"
        else:
            key = _growth_class(growth)
            classes.insert(0, key)
            basis = {key: measured, **basis}
    metrics["growth_basis"] = growth_basis if growth is not None else None

    lookback = THRESHOLDS["turnaround_loss_lookback_years"]
    losses = [ends[index] for index in range(len(ends) - 1 - lookback, len(ends) - 1)
              if index >= 0 and profits[index] is not None and profits[index] < 0]
    if profits[-1] is not None and profits[-1] > 0 and losses:
        classes.append("turnaround")
        basis["turnaround"] = f"{'、'.join(losses)} 财年亏损，{ends[-1]} 财年净利润转正"
    metrics["loss_years"] = [end for end, value in zip(ends, profits) if value is not None and value < 0]

    asset = _asset_check(instant, quote)
    metrics["asset_check"] = {key: value for key, value in asset.items() if key not in ("rows", "quote_id")}
    inputs.extend(compact_fact(row) for row in asset.get("rows", ()))
    if asset["status"] == "ok" and Decimal(asset["book_to_market"]) >= Decimal(THRESHOLDS["asset_play_min_book_to_market"]):
        classes.append("asset_play")
        basis["asset_play"] = f"账面净资产为市值的 {Decimal(asset['book_to_market']):.2f} 倍，隐藏资产与负债须另核"

    ids = [row["id"] for row in inputs] + ([asset["quote_id"]] if asset.get("quote_id") else [])
    available = max(row["available_at"] for row in inputs)
    if asset.get("quote_id"):
        available = max(available, quote["available_at"])
        record.update(tier=3, license=quote["license"])
    status = "ok" if growth is not None else "partial"
    return {
        **record, "id": "K-" + digest({"cik": cik, "inputs": ids, "thresholds": THRESHOLDS})[:16],
        "value": classes, "labels": [CLASSES[key] for key in classes], "status": status,
        "code": "classified" if status == "ok" else "growth_unavailable",
        "reason": "；".join(basis.values()) or "首末年收入不全为正，无法计算增长",
        "metrics": metrics, "basis": basis, "inputs": ids, "available_at": available,
    }


def _asset_check(instant, quote):
    equity = next((rows for tag in EQUITY if (rows := instant.get(("us-gaap", tag)))), None)
    shares = next((rows for key in SHARE_TAGS if (rows := instant.get(key))), None)
    if quote is None:
        return {"status": "price_unverified", "reason": "没有已核实报价，资产型无法判断"}
    if not equity or not shares:
        return {"status": "missing", "reason": "缺少可用的股东权益或流通股数"}
    equity_row = equity[max(equity)]
    share_row = shares[max(shares)]
    market_cap = Decimal(quote["value"]) * Decimal(share_row["value"])
    if market_cap <= 0:
        return {"status": "missing", "reason": "市值不为正"}
    ratio = Decimal(equity_row["value"]) / market_cap
    return {"status": "ok", "book_to_market": _ratio(ratio), "equity_end": equity_row["end"],
            "shares_end": share_row["end"], "market_cap": format(market_cap, "f"),
            "rows": [equity_row, share_row], "quote_id": quote["id"]}
