"""Base rates (B- evidence): how often US companies of the same size grew revenue as fast as the price implies.

The table (finance.base_rate_table) is generated before each release by scripts/build_base_rates.py from the
whole-market sample (edgar.market, finance.market_sample). Research reads the version whose windows had all been
reported by its cutoff, finds the size bucket of the company's latest annual revenue, and counts the windows as long as
the reverse DCF's forecast that reached the growth the price implies, fell short, or ended with the company leaving
the sample. The reverse DCF solves for cash flow growth, comparable with revenue growth only while margins hold.
"""

from bisect import bisect_left
from datetime import date, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from heapq import merge

from ..common import digest
from ..edgar.sec import NEW_YORK
from .classification import CYCLE_YEARS, annual_rows, revenue_series
from .market_sample import BUCKET_EDGES, QUANTILES, quantile

# Version Y holds windows ending in calendar year Y. Fiscal years labelled Y end by May of Y+1 and their 10-Ks are due
# by September, so research with a cutoff from 1 October of Y+1 uses it.
VERSION_MONTH, VERSION_DAY = 10, 1
METHOD = ("基准概率：取研究截止时已全部申报的一版全市场表，按公司最近财年收入所在的规模档，统计与反向 DCF 预测年数相同的窗口中，"
          "收入名义复合增长达到价格隐含增速、未达到和期间退出的窗口数；比例同时给全部样本和只算存续公司两个口径。"
          "反向 DCF 解出的是现金增长，只有利润率不变时才与收入增长可比")
NOTES = (
    "反向 DCF 解出的是现金增长，只有利润率不变时才与收入增长可比",
    "样本只含提交 10-K 的美国非金融公司：frames 营业地址在美国（没有地址的不计入）、不在 SIC 6000–6799 名单内，起始年须按期交过 10-K，"
    "上市前的年份不计入",
    "收入只读研究所用的三个科目（Revenues、RevenueFromContractWithCustomerExcludingAssessedTax、SalesRevenueNet），"
    "只用其他科目申报收入的公司年份不在样本内",
    "frames 取各公司最后一次申报的数值，可能含之后的重述；营业地址和 SIC 是建表时的当前值",
    "样本按申报主体计：只因发行债券而申报的公司和单独申报的子公司也在内，后者与母公司重复计入",
    "同一公司的重叠窗口都计入；CIK 变更（如控股公司重组、破产重整后换新 CIK）记为期间退出，期间退出也包括被收购和私有化",
)


def _load():
    try:
        from .base_rate_table import TABLE
    except ImportError:
        return None
    return TABLE


def latest_version(day):
    """The newest version whose windows had all been reported by a New York date (YYYY-MM-DD)."""
    day = date.fromisoformat(day)
    return day.year - 1 if day >= date(day.year, VERSION_MONTH, VERSION_DAY) else day.year - 2


def version_for(cutoff):
    """The version for research with this cutoff, a stored UTC timestamp."""
    return latest_version(datetime.fromisoformat(cutoff.replace("Z", "+00:00")).astimezone(NEW_YORK).date().isoformat())


def _ratio(numerator, denominator):
    if not denominator:
        return None
    return format((Decimal(numerator) / Decimal(denominator)).quantize(Decimal("0.000001")), "f")


def _percent(value):
    return f"{Decimal(value) * 100:.1f}%"


def _scaled(value):
    """A bucket edge in 万 or 亿 US dollars."""
    value = Decimal(value)
    return f"{value / 100_000_000:g} 亿美元" if value >= 100_000_000 else f"{value / 10_000:g} 万美元"


def _revenue(value):
    value = Decimal(value)
    return f"{value / 100_000_000:,.1f} 亿美元" if value >= 100_000_000 else f"{value / 10_000:,.0f} 万美元"


def bucket_bounds(group):
    """Revenue bounds of a group of buckets, in dollars; the top bucket has no upper bound."""
    low = BUCKET_EDGES[group[0] - 1] if group[0] else Decimal(0)
    high = BUCKET_EDGES[group[-1]] if group[-1] < len(BUCKET_EDGES) else None
    return {"low": str(low), "high": None if high is None else str(high)}


def bucket_label(group):
    edges = [None, *BUCKET_EDGES, None]
    low, high = edges[group[0]], edges[group[-1] + 1]
    if low is None and high is None:
        return "不分规模"
    if low is None:
        return f"低于 {_scaled(high)}"
    if high is None:
        return f"{_scaled(low)}及以上"
    return f"{_scaled(low)}至 {_scaled(high)}"


def years_label(first, last):
    return f"{first} 年" if first == last else f"{first}–{last} 年"


def pooled(table, horizon, version, group):
    """Counts and sorted growth of every window in the group's buckets ending in or before the version's year."""
    cells = table["horizons"][str(horizon)]["cells"]
    years = [year for year in cells if int(year) <= version]
    counts = {key: sum(cells[year][index][key] for year in years for index in group)
              for key in ("exited", "unavailable", "spliced")}
    growth = list(merge(*(cells[year][index]["growth"] for year in years for index in group)))
    return counts, growth, years


def build(connection, cik, cutoff, expectation, *, table=None):
    """One B- record comparing the reverse DCF's implied growth with the windows of companies of the same size."""
    table = _load() if table is None else table
    record = {"label": "基准概率", "kind": "base_rate", "unit": "ratio", "method": METHOD, "notes": list(NOTES),
              "tier": expectation.get("tier", 1)}
    if expectation.get("license"):
        record["license"] = expectation["license"]
    sources = [expectation["id"]]
    horizon = expectation.get("forecast_years")
    record["horizon"] = horizon

    def missing(code, reason, **extra):
        return {**record, **extra, "id": "B-" + digest({"cik": cik, "inputs": sources, "code": code,
                                                        "table": table and table["digest"]})[:16],
                "value": None, "status": "missing", "code": code, "reason": reason, "inputs": sources,
                "available_at": expectation.get("available_at")}

    if table is None:
        return missing("table_unavailable", "本版本没有随附全市场基准表")
    record.update(table_built_on=table["built_on"], table_digest=table["digest"])
    if expectation["status"] != "ok":
        return missing("no_implied_growth", "反向 DCF 没有解出价格隐含的增速，无法比较基准概率")
    if str(horizon) not in table["horizons"]:
        available = "、".join(sorted(table["horizons"], key=int))
        return missing("horizon_unsupported", f"基准表只有 {available} 年期限，反向 DCF 的预测年数是 {horizon} 年")
    tag, revenue = revenue_series(annual_rows(connection, cik, cutoff)[0], CYCLE_YEARS)
    if not revenue:
        return missing("no_revenue", "截止时没有可用的全年收入，无法确定规模档")
    latest = revenue[max(revenue)]
    sources.append(latest["id"])
    versions = table["horizons"][str(horizon)]["versions"]
    ideal = version_for(cutoff)
    version = min(ideal, max(int(year) for year in versions))
    if str(version) not in versions:
        return missing("no_version", f"研究截止时还没有 {horizon} 年期限的完整窗口（最早一版是 "
                                     f"{min(int(year) for year in versions)} 版）", version_for_cutoff=ideal)
    position = sum(Decimal(latest["value"]) >= edge for edge in BUCKET_EDGES)
    group = next(item for item in versions[str(version)] if position in item["buckets"])
    counts, growth, years = pooled(table, horizon, version, group["buckets"])
    implied = Decimal(expectation["value"])
    threshold = int((implied * table["growth_scale"]).to_integral_value(rounding=ROUND_HALF_EVEN))
    achieved = len(growth) - bisect_left(growth, threshold)
    short = len(growth) - achieved
    windows = len(growth) + counts["exited"]
    scale = Decimal(table["growth_scale"])
    distribution = {key: format((Decimal(quantile(growth, key)) / scale).quantize(Decimal("0.0001")), "f")
                    for key in QUANTILES} if growth else {}
    notes = list(NOTES)
    if counts["spliced"]:
        notes.append(f"{counts['spliced']} 个窗口首末年用了不同的收入科目")
    if version < ideal:
        notes.append(f"截止日已可用 {ideal} 版，随附的表最新只到 {version} 版")
    label = bucket_label(group["buckets"])
    reason = (f"最近财年收入 {_revenue(latest['value'])}（{label}档）：{years_label(years[0], years[-1])}结束的 "
              f"{windows} 个 {horizon} 年窗口（{group['companies']} 家公司）中，收入复合增长达到隐含增速 "
              f"{_percent(implied)} 的占 {_percent(_ratio(achieved, windows))}，未达到 {_percent(_ratio(short, windows))}，"
              f"期间退出 {_percent(_ratio(counts['exited'], windows))}；只算存续公司时达到的占 "
              f"{_percent(_ratio(achieved, len(growth))) if growth else '—'}")
    available = max(value for value in (expectation.get("available_at"), latest["available_at"]) if value)
    return {
        **record, "notes": notes,
        "id": "B-" + digest({"cik": cik, "inputs": sources, "threshold": expectation["value"], "version": version,
                             "table": table["digest"]})[:16],
        "value": _ratio(achieved, windows), "status": "ok", "code": "base_rate", "reason": reason,
        "threshold": format(implied, "f"), "threshold_source": expectation["id"],
        "company_revenue": latest["value"], "revenue_end": latest["end"], "revenue_tag": tag,
        "version": version, "version_for_cutoff": ideal, "end_years": [int(years[0]), int(years[-1])],
        "bucket": {"label": label, "buckets": group["buckets"], **bucket_bounds(group["buckets"])},
        "windows": windows, "companies": group["companies"], "achieved": achieved, "not_achieved": short,
        "exited": counts["exited"], "revenue_unavailable": counts["unavailable"], "spliced": counts["spliced"],
        "share_achieved": _ratio(achieved, windows), "share_not_achieved": _ratio(short, windows),
        "share_exited": _ratio(counts["exited"], windows),
        "survivor_share_achieved": _ratio(achieved, len(growth)),
        "survivor_percentile": _ratio(short, len(growth)),
        "distribution": distribution,
        "inputs": sources, "available_at": available,
    }
