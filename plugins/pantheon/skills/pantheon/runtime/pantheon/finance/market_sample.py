"""Base-rate windows and the measurement of Lynch's thresholds, from the whole-market sample (edgar.market).

A company-year belongs to the sample when the company's frames location is in the US, it is not listed under an SIC
code from 6000 to 6799, and it filed a 10-K for that fiscal year: an original 10-K or 10-KT filed within REPORT_DAYS
after the year ended, per the XBRL filing index. The last rule leaves out the years before a company went public,
which frames hold because registration statements and later 10-Ks report them.

A window runs from a start year to `horizon` years later. Revenue comes from the first tag in REVENUE the company
reported at both ends; when no tag covers both, from the first at each end, and the window counts as spliced (as across
the 2018 move to RevenueFromContractWithCustomerExcludingAssessedTax). At the end a window either has revenue, and its
nominal compound growth is recorded; or the company filed no 10-K after its fiscal year would have ended, and it exited
during the period; or it still filed but no revenue tag could be read, and the window is left out of the shares.

Every function here is pure: the build script passes in what edgar.market collected.
"""

import hashlib
from bisect import bisect_left, bisect_right
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_EVEN, Decimal, localcontext

from ..common import canonical
from .classification import CYCLE_YEARS, GROWTH_YEARS, MARGIN_SOURCES, MIN_YEARS, NET_INCOME, THRESHOLDS
from .metrics import REVENUE

HORIZONS = (5, 10)
# An original 10-K or 10-KT filed this many days after a fiscal year ends at the latest still reports that year.
REPORT_DAYS = 270
ORIGINAL_REPORTS = ("10-K", "10-KT")
# Start-year revenue buckets in nominal US dollars; a bucket with fewer windows than MIN_WINDOWS joins a neighbour.
BUCKET_EDGES = (Decimal(50_000_000), Decimal(250_000_000), Decimal(1_000_000_000), Decimal(5_000_000_000),
                Decimal(25_000_000_000))
MIN_WINDOWS = 100
# Frames give this location when they hold no address for a fact (NVIDIA's net income from 2022, for one).
UNKNOWN_LOCATION = "-"
# Growth is kept in basis points.
GROWTH_SCALE = 10_000
QUANTILES = ("0.10", "0.25", "0.50", "0.75", "0.90")
METHOD = ("全市场基准概率：样本为 frames 营业地址在美国、不在 SIC 6000–6799 名单内、且按期提交 10-K 的公司"
          f"（财年结束后 {REPORT_DAYS} 天内交了原始 10-K 或 10-KT，上市前的年份因此不计入）；窗口从起始年到 5 或 10 年后，"
          "收入取首末年都申报的第一个收入科目，没有共同科目时各取第一个并记为拼接；末年有收入的记名义复合增长，"
          "此后没有再交 10-K 的记为期间退出，仍在申报但读不到收入的不计入比例；按起始年收入分档，"
          f"窗口少于 {MIN_WINDOWS} 个的档并入相邻档；frames 取各公司最后一次申报的数值，可能含之后的重述")


def _add_years(day, years):
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # 29 February
        return day.replace(year=day.year + years, day=28)


def companies(collected):
    """Every company in the frames: location, values by tag and calendar year, annual reports, financial or not.

    The location is the latest known one, so a company that moved is placed where it is now; a company whose frames give
    no address at all is not treated as American."""
    result = {}
    for (tag, year), rows in collected["frames"].items():
        for row in rows:
            company = result.setdefault(row["cik"], {"cik": row["cik"], "located": (0, None), "values": {}})
            company["values"].setdefault(tag, {})[year] = row
            if row.get("location") not in (None, "", UNKNOWN_LOCATION) and year >= company["located"][0]:
                company["located"] = (year, row["location"])
    for company in result.values():
        company["location"] = company.pop("located")[1]
        company["us"] = bool(company["location"]) and company["location"].startswith("US-")
        company["financial"] = company["cik"] in collected["financial"]
        company["reports"] = [(filed, form) for filed, form in collected["filings"].get(company["cik"], ())
                              if form in ORIGINAL_REPORTS]
    return result


def filed_report(company, end):
    """Whether an original 10-K or 10-KT for the fiscal year ending `end` was filed within REPORT_DAYS."""
    if not end:
        return False
    last = date.fromisoformat(end)
    latest = (last + timedelta(days=REPORT_DAYS)).isoformat()
    return any(end < filed <= latest for filed, _ in company["reports"])


def filed_after(company, day):
    return any(filed > day for filed, _ in company["reports"])


def _positive(row):
    return row is not None and Decimal(row["value"]) > 0


def revenue_pair(values, start, end):
    """Start and end revenue rows, from one tag when any covers both years, and whether the two tags differ."""
    for tag in REVENUE:
        series = values.get(tag, {})
        if _positive(series.get(start)) and end in series:
            return series[start], series[end], False
    first = next((values[tag][start] for tag in REVENUE if _positive(values.get(tag, {}).get(start))), None)
    last = next((values[tag][end] for tag in REVENUE if end in values.get(tag, {})), None)
    return first, last, last is not None


def growth_points(first, last, years):
    """Nominal compound growth in basis points; revenue that fell to zero or below counts as -100%."""
    first, last = Decimal(first), Decimal(last)
    if last <= 0:
        return -GROWTH_SCALE
    with localcontext() as context:
        context.prec = 40
        growth = (last / first) ** (Decimal(1) / Decimal(years)) - 1
        return int((growth * GROWTH_SCALE).to_integral_value(rounding=ROUND_HALF_EVEN))


def bucket(revenue):
    return bisect_right(BUCKET_EDGES, Decimal(revenue))


def window(company, start, horizon):
    """One window's outcome, or None when the company is not in the sample in the start year."""
    if not company["us"] or company["financial"]:
        return None
    first, last, spliced = revenue_pair(company["values"], start, start + horizon)
    if first is None or not filed_report(company, first["end"]):
        return None
    outcome = {"cik": company["cik"], "bucket": bucket(first["value"]), "spliced": spliced}
    if last is not None:
        return {**outcome, "outcome": "grew", "growth": growth_points(first["value"], last["value"], horizon)}
    expected = _add_years(date.fromisoformat(first["end"]), horizon).isoformat()
    return {**outcome, "outcome": "unavailable" if filed_after(company, expected) else "exited"}


def layout(sizes, minimum=MIN_WINDOWS):
    """Groups of adjacent buckets: the smallest bucket under `minimum` joins its smaller neighbour until none is."""
    groups, sizes = [[index] for index in range(len(sizes))], list(sizes)
    while len(groups) > 1:
        small = [index for index, size in enumerate(sizes) if size < minimum]
        if not small:
            break
        index = min(small, key=lambda item: (sizes[item], item))
        neighbours = [item for item in (index - 1, index + 1) if 0 <= item < len(groups)]
        other = min(neighbours, key=lambda item: (sizes[item], item))
        low, high = sorted((index, other))
        groups[low:high + 1] = [groups[low] + groups[high]]
        sizes[low:high + 1] = [sizes[low] + sizes[high]]
    return groups


def horizon_table(company_map, horizon, *, first_year, last_year, minimum=MIN_WINDOWS):
    """Cells by window end year and bucket, and the bucket layout of every version (all windows ending by its year)."""
    buckets = len(BUCKET_EDGES) + 1
    cells, members = {}, {}
    for start in range(first_year, last_year - horizon + 1):
        end_year = start + horizon
        row = [{"exited": 0, "unavailable": 0, "spliced": 0, "growth": []} for _ in range(buckets)]
        owners = [set() for _ in range(buckets)]
        for company in company_map.values():
            outcome = window(company, start, horizon)
            if outcome is None:
                continue
            cell = row[outcome["bucket"]]
            cell["spliced"] += outcome["spliced"]
            if outcome["outcome"] == "grew":
                cell["growth"].append(outcome["growth"])
            else:
                cell[outcome["outcome"]] += 1
            # Companies are counted with the windows: those whose revenue cannot be read are in neither.
            if outcome["outcome"] != "unavailable":
                owners[outcome["bucket"]].add(company["cik"])
        for cell in row:
            cell["growth"].sort()
        cells[str(end_year)], members[end_year] = row, owners
    versions = {}
    for version in range(first_year + horizon, last_year + 1):
        years = [str(year) for year in range(first_year + horizon, version + 1)]
        sizes = [sum(len(cells[year][index]["growth"]) + cells[year][index]["exited"] for year in years)
                 for index in range(buckets)]
        versions[str(version)] = [
            {"buckets": group, "windows": sum(sizes[index] for index in group),
             "companies": len(set().union(*(members[int(year)][index] for year in years for index in group)))}
            for group in layout(sizes, minimum)]
    return {"cells": cells, "versions": versions}


def sample_summary(company_map, *, first_year, last_year):
    """Company-years in the revenue frames and why those outside the sample were left out."""
    counts = {"company_years": 0, "non_us": 0, "financial": 0, "no_10k": 0, "eligible": 0}
    eligible = set()
    for company in company_map.values():
        for year in range(first_year, last_year + 1):
            row = next((company["values"][tag][year] for tag in REVENUE
                        if _positive(company["values"].get(tag, {}).get(year))), None)
            if row is None:
                continue
            counts["company_years"] += 1
            key = ("non_us" if not company["us"] else "financial" if company["financial"]
                   else "eligible" if filed_report(company, row["end"]) else "no_10k")
            counts[key] += 1
            if key == "eligible":
                eligible.add(company["cik"])
    return {**counts, "companies": len(eligible)}


def table(company_map, *, first_year, last_year, built_on, minimum=MIN_WINDOWS):
    """The base-rate table the research reads, with a digest of its content."""
    document = {
        "method": METHOD, "built_on": built_on, "first_year": first_year, "last_year": last_year,
        "growth_scale": GROWTH_SCALE, "min_windows": minimum, "report_days": REPORT_DAYS,
        "bucket_edges": [str(edge) for edge in BUCKET_EDGES],
        "sample": sample_summary(company_map, first_year=first_year, last_year=last_year),
        "horizons": {str(horizon): horizon_table(company_map, horizon, first_year=first_year, last_year=last_year,
                                                 minimum=minimum)
                     for horizon in HORIZONS if first_year + horizon <= last_year},
    }
    return {**document, "digest": hashlib.sha256(canonical(document).encode()).hexdigest()}


# Lynch's thresholds, measured on the same sample as research applies them (finance.classification).

def _chain(series, end_year, limit):
    """Consecutive years with a value, newest first, ending at `end_year`, at most `limit`."""
    years = []
    year = end_year
    while year in series and len(years) < limit:
        years.append(year)
        year -= 1
    return years


def revenue_chain(values, end_year, limit=CYCLE_YEARS):
    """The revenue tag whose consecutive years ending at `end_year` run longest; earlier tags in REVENUE win ties."""
    best = None
    for tag in REVENUE:
        years = _chain(values.get(tag, {}), end_year, limit)
        if years and (best is None or len(years) > len(best[1])):
            best = (tag, years)
    return best


def _cagr(first, last, years):
    if first <= 0 or last <= 0 or years <= 0:
        return None
    with localcontext() as context:
        context.prec = 40
        return (last / first) ** (Decimal(1) / Decimal(years)) - 1


def observation(company, end_year):
    """What finance.classification would measure for a company at the end of `end_year`, or None outside the sample."""
    if not company["us"] or company["financial"]:
        return None
    found = revenue_chain(company["values"], end_year)
    if found is None:
        return None
    tag, chain = found
    rows = company["values"][tag]
    if len(chain) < MIN_YEARS or not filed_report(company, rows[end_year]["end"]):
        return None
    cycle_years = list(reversed(chain))
    years = cycle_years[-GROWTH_YEARS:]
    sales = [Decimal(rows[year]["value"]) for year in cycle_years]
    span = len(years) - 1
    income = company["values"].get(NET_INCOME, {})
    first, last = income.get(years[0]), income.get(years[-1])
    earnings = (_cagr(Decimal(first["value"]), Decimal(last["value"]), span)
                if first is not None and last is not None else None)
    growth, basis = (earnings, "earnings") if earnings is not None else (
        _cagr(sales[-len(years)], sales[-1], span), "revenue")
    margins = []
    for margin_tag, _ in MARGIN_SOURCES:
        source = company["values"].get(margin_tag, {})
        if sum(year in source for year in cycle_years) >= MIN_YEARS:
            margins = [Decimal(source[year]["value"]) / sales[index]
                       for index, year in enumerate(cycle_years) if year in source and sales[index] > 0]
            break
    changes = [sales[index] / sales[index - 1] - 1 for index in range(1, len(sales)) if sales[index - 1] > 0]
    return {"cik": company["cik"], "bucket": bucket(sales[-1]), "years": len(cycle_years),
            "growth": growth, "basis": basis if growth is not None else None,
            "margin_range": max(margins) - min(margins) if len(margins) >= MIN_YEARS else None,
            "worst_change": min(changes) if changes else None}


def _share_below(values, threshold):
    return format((Decimal(bisect_left(values, threshold)) / len(values)).quantize(Decimal("0.0001")), "f") \
        if values else None


def quantile(values, level):
    """Nearest-rank quantile of sorted values: the smallest value with at least `level` of them at or below it."""
    rank = int((Decimal(level) * len(values)).to_integral_value(rounding=ROUND_CEILING))
    return values[min(len(values), max(rank, 1)) - 1]


def _quantiles(values):
    return {key: format(Decimal(quantile(values, key)).quantize(Decimal("0.0001")), "f") for key in QUANTILES} \
        if values else {}


def _measure(observations):
    growth = sorted(item["growth"] for item in observations if item["growth"] is not None)
    ranges = sorted(item["margin_range"] for item in observations if item["margin_range"] is not None)
    declines = sorted(max(Decimal(0), -item["worst_change"]) for item in observations
                      if item["worst_change"] is not None)
    stalwart, fast = Decimal(THRESHOLDS["stalwart_min_growth"]), Decimal(THRESHOLDS["fast_min_growth"])
    margin_floor = Decimal(THRESHOLDS["cyclical_min_margin_range"])
    decline_floor = Decimal(THRESHOLDS["cyclical_min_revenue_decline"])
    notice_floor = Decimal(THRESHOLDS["cycle_notice_min_margin_range"])
    tested = [item for item in observations if item["margin_range"] is not None]
    cyclical = {index for index, item in enumerate(observations)
                if item["margin_range"] is not None and item["margin_range"] >= margin_floor
                and item["worst_change"] is not None and -item["worst_change"] >= decline_floor}
    noticed = [item for index, item in enumerate(observations) if index not in cyclical
               and item["margin_range"] is not None and item["margin_range"] >= notice_floor]
    banded = sorted(item["growth"] for index, item in enumerate(observations)
                    if item["growth"] is not None and index not in cyclical)

    def share(count, total):
        return format((Decimal(count) / total).quantize(Decimal("0.0001")), "f") if total else None

    return {
        "observations": len(observations),
        "growth": {"observations": len(growth),
                   "below": {THRESHOLDS["stalwart_min_growth"]: _share_below(growth, stalwart),
                             THRESHOLDS["fast_min_growth"]: _share_below(growth, fast)},
                   "quantiles": _quantiles(growth),
                   "earnings_basis": sum(item["basis"] == "earnings" for item in observations)},
        "growth_bands": {"observations": len(banded),
                         "slow_grower": share(bisect_left(banded, stalwart), len(banded)),
                         "stalwart": share(bisect_left(banded, fast) - bisect_left(banded, stalwart), len(banded)),
                         "fast_grower": share(len(banded) - bisect_left(banded, fast), len(banded))},
        "margin_range": {"observations": len(ranges),
                         "below": {THRESHOLDS["cyclical_min_margin_range"]: _share_below(ranges, margin_floor),
                                   THRESHOLDS["cycle_notice_min_margin_range"]: _share_below(ranges, notice_floor)},
                         "quantiles": _quantiles(ranges)},
        "revenue_decline": {"observations": len(declines),
                            "below": {THRESHOLDS["cyclical_min_revenue_decline"]:
                                      _share_below(declines, decline_floor)},
                            "quantiles": _quantiles(declines)},
        "classes": {"tested": len(tested), "cyclical": share(len(cyclical), len(tested)),
                    "cycle_unconfirmed": share(len(noticed), len(tested))},
    }


def calibration(company_map, *, first_year, last_year):
    """Where the growth bounds and the cyclical thresholds fall in the pooled sample of the latest windows.

    Pools every company-year whose ten-year cycle window could start at or after `first_year`, so the cycle test sees
    the same span research does; shares are of observations below each threshold, i.e. the threshold's percentile.
    """
    first_end = first_year + CYCLE_YEARS - 1
    observations = [item for company in company_map.values() for year in range(first_end, last_year + 1)
                    if (item := observation(company, year)) is not None]
    by_size = {}
    for item in observations:
        by_size.setdefault(item["bucket"], []).append(item)
    return {"end_years": [first_end, last_year], "companies": len({item["cik"] for item in observations}),
            "thresholds": {key: str(value) for key, value in THRESHOLDS.items()},
            **_measure(observations),
            "by_size": {str(index): _measure(items) for index, items in sorted(by_size.items())}}
