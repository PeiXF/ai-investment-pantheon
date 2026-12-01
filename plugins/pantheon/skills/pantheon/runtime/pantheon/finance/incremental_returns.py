"""Reconstruct historical incremental operating return from comparable annual evidence."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, localcontext


METHOD = "change_in_annual_effective_tax_nopat_over_change_in_closing_funded_capital"
MINIMUM_CAPITAL_SHARE = Decimal("0.02")
MINIMUM_CHANGE_SHARE = Decimal("0.10")
ACQUISITION_TOTAL_TAGS = ("PaymentsToAcquireBusinessesNetOfCashAcquired", "PaymentsToAcquireBusinessesGross")
SEPARATE_ACQUISITION = "PaymentsToAcquireBusinessTwoNetOfCashAcquired"
ACQUISITION_TAGS = {*ACQUISITION_TOTAL_TAGS, SEPARATE_ACQUISITION}
SCOPE_CONFLICTS = {"conflicting_facts", "conflicting_versions", "conflicting_periods", "equity_scope_conflict",
                   "debt_scope_conflict", "cash_scope_conflict"}
LIMITATIONS = (
    "按全年营业利润乘以（1−当年报告有效税率）近似税后经营利润。年末投入资本代理值为权益加有息债务减现金及现金等价物。",
    "端点差额受利润率、周期、营运资金、并购会计、费用化投入和投资兑现时滞影响。比例只描述历史总量变化。",
)


def _two_decimals(value):
    return format(value, ".2f")


def _rows(*sets):
    return list({row["id"]: row for rows in sets for row in rows}.values())


def _period_point(year):
    measure = year["capital_earnings"]
    details = measure["details"]
    end, start = year["end"], year["start"]
    sources = measure["sources"]
    duration = {row["tag"]: row for row in sources if row["start"] == start and row["end"] == end}
    operating_tags = details["operating_income_method"].split("_less_")
    operating_income = Decimal(duration[operating_tags[0]]["value"])
    if len(operating_tags) == 2:
        operating_income -= Decimal(duration[operating_tags[1]]["value"])
    pretax_row = duration[details["pretax_income_tag"]]
    tax_row = duration["IncomeTaxExpenseBenefit"]
    pretax, tax = (Decimal(row["value"]) for row in (pretax_row, tax_row))
    effective_tax = tax / pretax
    nopat = operating_income * (pretax - tax) / pretax
    capital = Decimal(details["closing"])
    funding = details["closing_net_debt_details"]
    debt, cash = (Decimal(funding[key]) for key in ("funded_debt", "cash_equivalents"))
    revenue = year["revenue"]
    sales_source = next((row for row in revenue["sources"] if row["accession"] == pretax_row["accession"]
                         and row["start"] == start and row["end"] == end), None) if revenue["status"] == "ok" else None
    sales = Decimal(revenue["value"]) if sales_source else None
    return {
        "start": start, "end": end, "accession": pretax_row["accession"], "days": year["days"],
        "nopat": nopat, "operating_income": operating_income, "pretax_income": pretax, "tax_expense": tax,
        "effective_tax": effective_tax, "invested_capital": capital,
        "funded_debt": debt, "cash_equivalents": cash, "equity": capital - debt + cash,
        "scope": {
            "equity_tag": details["equity_tag"], "pretax_tag": details["pretax_income_tag"],
            "operating_income_method": details["operating_income_method"],
            "debt_method": funding["debt_method"], "cash_method": funding["cash_method"],
        },
        "revenue": sales, "operating_margin": operating_income / sales if sales else None,
        "tax_sources": [pretax_row, tax_row], "sales_source": sales_source, "sources": sources,
    }


def _serialize_point(point):
    amounts = ("nopat", "operating_income", "pretax_income", "tax_expense", "invested_capital", "funded_debt",
               "cash_equivalents", "equity")
    return {
        **{key: point[key] for key in ("start", "end", "accession", "scope")},
        **{key: _two_decimals(point[key]) for key in amounts},
        "effective_tax_rate_pct": _two_decimals(100 * point["effective_tax"]),
        "revenue": _two_decimals(point["revenue"]) if point["revenue"] is not None else None,
        "evidence_ids": [row["id"] for row in _rows(point["sources"], (point["sales_source"],)
                                                 if point["sales_source"] else ())],
    }


def _flag(code, message, rows=()):
    return {"code": code, "message": message, "evidence_ids": [row["id"] for row in _rows(rows)]}


def _point_flags(points, capital_change):
    base, latest = points[0], points[-1]
    flags = []
    if (max(point["effective_tax"] for point in points) - min(point["effective_tax"] for point in points)
            >= Decimal("0.10")):
        flags.append(_flag("tax_rate_shift", "区间有效税率相差至少十个百分点，核对税项或地区利润组合变化。",
                           (row for point in points for row in point["tax_sources"])))
    margins = [point for point in points if point["operating_margin"] is not None]
    if (margins and max(point["operating_margin"] for point in margins)
            - min(point["operating_margin"] for point in margins) >= Decimal("0.10")):
        flags.append(_flag("operating_margin_shift", "区间营业利润率相差至少十个百分点，核对周期、价格和成本因素。",
                           (row for point in margins for row in (*point["sources"], point["sales_source"]))))
    if (capital_change > 0 and max(abs(latest[key] - base[key]) for key in ("funded_debt", "cash_equivalents"))
            >= capital_change / 2):
        flags.append(_flag("financing_or_cash_shift", "债务或现金余额变化至少相当于投入资本增幅的一半，核对融资与经营投入。",
                           (*base["sources"], *latest["sources"])))
    if len({(point["scope"]["debt_method"], point["scope"]["cash_method"]) for point in points}) > 1:
        flags.append(_flag("funding_source_method_shift", "债务或现金在不同年报中的报表复算方法变化，核对融资范围一致性。",
                           (row for point in points for row in point["sources"])))
    if any(point["revenue"] is None or point["revenue"] <= 0 for point in (base, latest)):
        flags.append(_flag("capital_to_revenue_coverage_gap", "有端点缺少同份年报可比收入，无法检查该年的投入资本与收入比例。"))
    if max(point["days"] for point in points) - min(point["days"] for point in points) >= 7:
        flags.append(_flag("fiscal_year_length_shift", "区间财年长度至少相差一周，收入和利润包含报告周数差异。"))
    return flags


def _latest_cash_row(candidates):
    newest = max(row["available_at"] for row in candidates)
    tied = [row for row in candidates if row["available_at"] == newest]
    if not any(row.get("ambiguous") for row in tied) and len({row["value"] for row in tied}) == 1:
        if Decimal(tied[0]["value"]) >= 0:
            return tied[0]
    return None


def _acquisition_flags(years, rows, capital_change):
    grouped = defaultdict(lambda: defaultdict(list))
    for row in rows:
        grouped[row["start"], row["end"]][row["tag"]].append(row)
    selections, missing = [], []
    for year in years[1:]:
        choices = grouped[year["start"], year["end"]]
        for tag in ACQUISITION_TOTAL_TAGS:
            candidates = choices[tag]
            if candidates:
                if preferred := _latest_cash_row(candidates):
                    selections.append(preferred)
                else:
                    # A conflict in the preferred measure requires review even if a different tag exists.
                    missing.append(year["end"])
                break
        else:
            missing.append(year["end"])
        if choices[SEPARATE_ACQUISITION] and (separate := _latest_cash_row(choices[SEPARATE_ACQUISITION])):
            selections.append(separate)
    flags = []
    positive = [row for row in selections if Decimal(row["value"]) > 0]
    if positive:
        material = capital_change > 0 and any(Decimal(row["value"]) >= capital_change / 5 for row in positive)
        code = "material_acquisition_cash" if material else "acquisition_cash_observed"
        message = ("至少一年的披露并购付款达到投入资本增幅的五分之一，核对收购范围、商誉和利润贡献。"
                   if material else "区间存在披露并购付款，核对收购贡献和有机增长。")
        flags.append(_flag(code, message, positive))
    if missing:
        flags.append(_flag("acquisition_coverage_gap", "需查并购付款附注的财年末为 " + "、".join(missing) + "。"))
    return flags


def _window(metrics, width, acquisition_rows):
    years = list(reversed(metrics["fiscal_years"][:width + 1]))
    result = {"status": "missing", "value": None, "unit": "%", "code": None, "reason": None,
              "fiscal_years": [year["end"] for year in years], "base": None, "latest": None,
              "delta_nopat": None, "delta_invested_capital": None, "flags": [], "sources": []}
    if (len(years) != width + 1 or any(not year["start"] or not year["end"] or not year["consecutive"] for year in years)
            or any(date.fromisoformat(previous["end"]) + timedelta(days=1) != date.fromisoformat(current["start"])
                   for previous, current in zip(years, years[1:]))):
        return {**result, "code": "incomplete_fiscal_history", "reason": f"缺少相隔 {width} 年的连续全年报告。"}
    result["sources"] = _rows(*(year["capital_earnings"]["sources"] for year in years))
    if any(year["cik"] != metrics["cik"] for year in years):
        return {**result, "status": "noncomparable", "code": "issuer_scope_changed",
                "reason": "比较期间涉及不同申报主体，需核对合并口径。"}
    failures = [(index, year) for index, year in enumerate(years) if year["capital_earnings"]["status"] != "ok"]
    blockers = [year for index, year in failures if index in {0, width}
                or year["capital_earnings"]["code"] in SCOPE_CONFLICTS]
    if blockers:
        status = "noncomparable" if any(year["capital_earnings"]["status"] == "noncomparable" for year in blockers) else "missing"
        reasons = (" ".join((year["end"], year["capital_earnings"]["reason"])) for _, year in failures)
        return {**result, "status": status, "code": "insufficient_annual_inputs", "reason": "。".join(reasons)}
    points = [_period_point(year) for year in years if year["capital_earnings"]["status"] == "ok"]
    scope = ("equity_tag", "pretax_tag", "operating_income_method")
    if len({tuple(point["scope"][key] for key in scope) for point in points}) != 1:
        return {**result, "status": "noncomparable", "code": "annual_measurement_scope_changed",
                "reason": "权益、税前收益或营业利润口径跨期变化，需核对可比性。"}

    base, latest = points[0], points[-1]
    nopat_change, capital_change = (latest[key] - base[key] for key in ("nopat", "invested_capital"))
    endpoint_capital = [point["invested_capital"] for point in (base, latest)]
    result.update(base=_serialize_point(base), latest=_serialize_point(latest),
                  delta_nopat=_two_decimals(nopat_change), delta_invested_capital=_two_decimals(capital_change),
                  sources=_rows(result["sources"], (point["sales_source"] for point in points if point["sales_source"])))
    path_flags = [_flag("intermediate_capital_earnings_gap",
                        f"{year['end']} 的中间财年资本或盈利依据有限。{year['capital_earnings']['reason'].rstrip('。')}。",
                        year["capital_earnings"]["sources"]) for _, year in failures]
    flags = path_flags + _point_flags(points, capital_change) + _acquisition_flags(years, acquisition_rows, capital_change)
    flag_ids = {identifier for flag in flags for identifier in flag["evidence_ids"]}
    result.update(flags=flags, sources=_rows(result["sources"], (row for row in acquisition_rows if row["id"] in flag_ids)))
    if any(point["invested_capital"] <= 0 or (point["revenue"] and
           point["invested_capital"] < MINIMUM_CAPITAL_SHARE * point["revenue"]) for point in (base, latest)):
        return {**result, "status": "noncomparable", "code": "capital_base_too_low",
                "reason": "端点投入资本非正或不到同期营业收入的 2%，增量百分比不适用。"}
    if capital_change <= 0:
        return {**result, "status": "noncomparable", "code": "nonpositive_capital_change",
                "reason": "区间投入资本减少或持平，保留利润和资本变动供核查。"}
    if capital_change < MINIMUM_CHANGE_SHARE * max(endpoint_capital):
        return {**result, "status": "noncomparable", "code": "capital_change_too_small",
                "reason": "净增资本不到两端较大投入资本的 10%，比例对小额变动过于敏感。"}
    return {**result, "status": "ok", "value": _two_decimals(100 * nopat_change / capital_change)}


def calculate(metrics, *, acquisition_rows=()):
    """Compare the latest fiscal year with the full fiscal year three and five years earlier."""
    acquisition_rows = tuple(row for row in acquisition_rows if row["tag"] in ACQUISITION_TAGS
                             and row["unit"] == "USD" and row["taxonomy"] == "us-gaap"
                             and row["cik"] == metrics["cik"] and row["available_at"] <= metrics["as_of"])
    with localcontext() as context:
        context.prec = 220
        windows = {str(width): _window(metrics, width, acquisition_rows) for width in (3, 5)}
    completed = sum(window["status"] == "ok" for window in windows.values())
    return {
        "status": ("unavailable", "partial", "ready")[completed], "method": METHOD,
        "limitations": list(LIMITATIONS), "windows": windows,
    }
