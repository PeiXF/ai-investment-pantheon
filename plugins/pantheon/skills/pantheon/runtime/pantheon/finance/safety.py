"""Financial safety in the manner of Benjamin Graham, from point-in-time SEC annual data (S- evidence).

Graham asked whether a company could come through bad years: a strong current position, long-term debt no larger
than working capital, earnings and dividends without interruption, and, for bargains, a price below what the current
assets alone would return after every liability. This module computes those measures; it does not decide whether
the company is safe. Graham's thresholds are kept as references beside each value, never as rules, each with the
investor it was meant for: the first four are his tests for the defensive investor, the two-thirds of net current asset
value is his bargain test for the enterprising investor. XBRL data reach back only to about 2009, so every record
states the years it covers.

The chapters were checked against public secondary sources, not the book's text: references name the book, edition
and chapter, never quote it, and say where the chapter or page is still to be checked.
"""

from decimal import Decimal

from ..common import digest
from ..edgar.facts import compact_fact
from .classification import NET_INCOME, OPERATING_INCOME, SHARE_TAGS, annual_rows, consecutive
from .metrics import EQUITY, PRETAX_INCOME

MAX_YEARS = 20
MIN_YEARS = 5
COVERAGE_YEARS = 10
XBRL_FIRST_YEAR = 2009
CURRENT_ASSETS, CURRENT_LIABILITIES = "AssetsCurrent", "LiabilitiesCurrent"
LIABILITIES, LIABILITIES_AND_EQUITY = "Liabilities", "LiabilitiesAndStockholdersEquity"
PARENT_EQUITY, MINORITY_INTEREST, PREFERRED = "StockholdersEquity", "MinorityInterest", "PreferredStockValue"
LONG_TERM_DEBT = ("LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations")
LONG_TERM_DEBT_TOTAL, LONG_TERM_DEBT_CURRENT = "LongTermDebt", "LongTermDebtCurrent"
INTEREST = ("InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt", "InterestAndDebtExpense")
DIVIDENDS = ("PaymentsOfDividendsCommonStock", "PaymentsOfDividends", "DividendsCommonStockCash",
             "DividendsCommonStock")
BOOK = "Benjamin Graham，The Intelligent Investor，第四版修订本（1973）"
DEFENSIVE = "防御型投资者"
ENTERPRISING = "积极型投资者"
DEFENSIVE_SOURCE = f"{BOOK}，第 14 章「防御型投资者的选股」，工业企业的标准；页码待补"
BARGAIN_SOURCE = ("Benjamin Graham，The Intelligent Investor，积极型投资者的廉价股（以净流动资产价值衡量）；三分之二的比例见于 "
                  "1949 年初版，第四版修订本（1973）中的章节待核对，页码待补")
# Graham's figures, shown beside each value for reference only, with the investor each was meant for.
REFERENCES = {
    "current_ratio": {"value": "2", "text": "流动资产不低于流动负债的两倍", "investor": DEFENSIVE,
                      "source": DEFENSIVE_SOURCE},
    "working_capital_to_long_term_debt": {"value": "1", "text": "长期债务不超过营运资金", "investor": DEFENSIVE,
                                          "source": DEFENSIVE_SOURCE},
    "earnings_stability": {"value": "10", "text": "过去十年每年都有盈利", "investor": DEFENSIVE,
                           "source": DEFENSIVE_SOURCE},
    "dividend_record": {"value": "20", "text": "至少连续二十年不间断派息", "investor": DEFENSIVE,
                        "source": DEFENSIVE_SOURCE},
    "price_to_ncav": {"value": "0.667", "text": "价格不高于净流动资产价值的三分之二", "investor": ENTERPRISING,
                      "source": BARGAIN_SOURCE},
}
LABELS = {
    "current_ratio": "流动比率", "working_capital_to_long_term_debt": "营运资金÷长期债务",
    "interest_coverage": "利息保障倍数", "earnings_stability": "盈利稳定性", "dividend_record": "股息记录",
    "ncav": "净流动资产价值", "price_to_ncav": "市值÷净流动资产价值",
}
METHODS = {
    "current_ratio": "最近财年末流动资产 ÷ 流动负债",
    "working_capital_to_long_term_debt": "最近财年末（流动资产 − 流动负债）÷ 非流动部分的长期债务",
    "interest_coverage": f"息税前利润 ÷ 利息费用，息税前利润取营业利润，未申报时用税前利润加利息费用；列出最多 {COVERAGE_YEARS} "
                         "个连续财年的倍数和其中最低值",
    "earnings_stability": f"最多 {MAX_YEARS} 个连续财年的归属母公司净利润：为正的年数、亏损年份，以及上一年为正时的最大同比降幅",
    "dividend_record": "同一组财年中申报了普通股股息支付且金额为正的年数，以及截至最近财年连续派息的年数",
    "ncav": "最近财年末流动资产 − 全部负债 − 优先股，再除以最近可见的流通股数",
    "price_to_ncav": "已核实报价 × 最近可见的流通股数 ÷ 净流动资产价值",
}


def _ratio(value):
    return format(value.quantize(Decimal("0.000001")), "f")


def _amount(value):
    return format(value.quantize(Decimal("0.01")), "f")


def _record(cik, metric, unit, rows, end, **fields):
    inputs = [compact_fact(row) for row in rows]
    ids = list(dict.fromkeys(row["id"] for row in inputs))
    status = fields.pop("status", "ok")
    return {
        "id": "S-" + digest({"cik": cik, "metric": metric, "end": end, "inputs": ids,
                             "reference": REFERENCES.get(metric)})[:16],
        "label": f"财务安全·{LABELS[metric]}", "kind": "financial_safety", "metric": metric, "unit": unit,
        "method": METHODS[metric], "reference": REFERENCES.get(metric), "fiscal_year_end": end, "status": status,
        **fields, "inputs": ids,
        "available_at": max((row["available_at"] for row in inputs), default=None), "tier": 1,
    }


def _short_history(first, years, period):
    """Why a record that shows no failure still cannot be held against Graham's period."""
    reason = f"已入库的年报只连续覆盖 {years} 年，不足以对照 {period} 年的参照"
    if int(first[:4]) <= XBRL_FIRST_YEAR:
        return reason + f"；已到 XBRL 财务数据的起点（约 {XBRL_FIRST_YEAR} 年的年报），更早的年份须查年报原文"
    return reason + f"；用 sync 的 --archive-since 补入更早的申报，XBRL 财务数据约从 {XBRL_FIRST_YEAR} 年的年报开始，更早的年份须查年报原文"


def _missing(cik, metric, unit, end, code, reason, rows=()):
    return _record(cik, metric, unit, rows, end, status="missing", value=None, code=code, reason=reason)


class _Year:
    """The latest annual and instant facts of one company, read by fiscal year end."""

    def __init__(self, connection, cik, cutoff):
        self.annual, self.instant = annual_rows(connection, cik, cutoff)

    def flow(self, tag, end):
        return self.annual.get(("us-gaap", tag), {}).get(end)

    def point(self, tag, end):
        return self.instant.get(("us-gaap", tag), {}).get(end)

    def first_point(self, tags, end):
        return next(((tag, row) for tag in tags if (row := self.point(tag, end))), (None, None))

    def first_flow(self, tags, end):
        return next(((tag, row) for tag in tags if (row := self.flow(tag, end))), (None, None))


def _value(row):
    return Decimal(row["value"])


def _long_term_debt(year, end):
    """Long-term debt outside current maturities, or None when the balance sheet reports none of its lines."""
    tag, row = year.first_point(LONG_TERM_DEBT, end)
    if row:
        return _value(row), tag, [row]
    total, current = year.point(LONG_TERM_DEBT_TOTAL, end), year.point(LONG_TERM_DEBT_CURRENT, end)
    if total and current:
        return _value(total) - _value(current), "LongTermDebt_minus_LongTermDebtCurrent", [total, current]
    if total:
        return _value(total), LONG_TERM_DEBT_TOTAL, [total]
    return None, None, []


def _current_position(cik, year, end):
    assets, liabilities = year.point(CURRENT_ASSETS, end), year.point(CURRENT_LIABILITIES, end)
    if not assets or not liabilities:
        missing = [name for name, row in (("流动资产", assets), ("流动负债", liabilities)) if not row]
        reason = f"截至 {end} 的年报缺少{'和'.join(missing)}，无法计算流动性指标"
        rows = [row for row in (assets, liabilities) if row]
        return [_missing(cik, "current_ratio", "x", end, "missing_inputs", reason, rows),
                _missing(cik, "working_capital_to_long_term_debt", "x", end, "missing_inputs", reason, rows)]
    current, owed = _value(assets), _value(liabilities)
    records = []
    if owed > 0:
        ratio = current / owed
        reference = Decimal(REFERENCES["current_ratio"]["value"])
        records.append(_record(cik, "current_ratio", "x", [assets, liabilities], end, value=_ratio(ratio),
                               code="calculated", meets_reference=ratio >= reference,
                               reason=f"截至 {end} 流动资产为流动负债的 {ratio:.2f} 倍"))
    else:
        records.append(_record(cik, "current_ratio", "x", [assets, liabilities], end, status="noncomparable",
                               value=None, code="nonpositive_current_liabilities", reason="流动负债不为正，流动比率不适用"))
    working = current - owed
    debt, debt_tag, debt_rows = _long_term_debt(year, end)
    rows = [assets, liabilities, *debt_rows]
    details = {"working_capital": _amount(working), "long_term_debt": _amount(debt) if debt is not None else None,
               "long_term_debt_tag": debt_tag}
    if debt is None:
        records.append(_record(cik, "working_capital_to_long_term_debt", "x", rows, end, status="missing", value=None,
                               code="debt_not_reported", **details,
                               reason="年报没有申报长期债务科目，可能没有长期债务，须查资产负债表确认"))
    elif debt <= 0:
        records.append(_record(cik, "working_capital_to_long_term_debt", "x", rows, end, status="noncomparable",
                               value=None, code="no_long_term_debt", **details,
                               reason=f"截至 {end} 长期债务为零，比值不适用；营运资金见 working_capital"))
    else:
        ratio = working / debt
        records.append(_record(cik, "working_capital_to_long_term_debt", "x", rows, end, value=_ratio(ratio),
                               code="calculated", meets_reference=ratio >= 1, **details,
                               reason=f"截至 {end} 营运资金为长期债务的 {ratio:.2f} 倍"))
    return records


def _coverage(cik, year, ends):
    history, rows = [], []
    for end in ends[-COVERAGE_YEARS:]:
        interest_tag, interest = year.first_flow(INTEREST, end)
        if not interest:
            continue
        operating = year.flow(OPERATING_INCOME, end)
        if operating:
            earnings, used = _value(operating), [operating]
        else:
            _, pretax = year.first_flow(PRETAX_INCOME, end)
            if not pretax:
                continue
            earnings, used = _value(pretax) + _value(interest), [pretax]
        expense = _value(interest)
        if expense <= 0:
            continue
        history.append({"end": end, "value": _ratio(earnings / expense), "interest_tag": interest_tag,
                        "income": "operating_income" if operating else "pretax_plus_interest"})
        rows.extend([*used, interest])
    latest = ends[-1]
    if not history or history[-1]["end"] != latest:
        reason = (f"截至 {latest} 的财年缺少利息费用或息税前利润，利息保障倍数无法计算；未申报利息费用时须查附注确认是否没有有息债务"
                  if history else "所覆盖财年都没有可用的利息费用和息税前利润")
        return _missing(cik, "interest_coverage", "x", latest, "missing_inputs", reason, rows)
    lowest = min(history, key=lambda item: Decimal(item["value"]))
    current = Decimal(history[-1]["value"])
    return _record(cik, "interest_coverage", "x", rows, latest, value=history[-1]["value"], code="calculated",
                   lowest=lowest, history=history,
                   reason=f"截至 {latest} 的财年息税前利润为利息费用的 {current:.2f} 倍，{history[0]['end']} 以来最低 "
                          f"{Decimal(lowest['value']):.2f} 倍（{lowest['end']}）")


def _stability(cik, ends, income):
    values = [(end, _value(income[end])) for end in ends]
    rows = [income[end] for end in ends]
    latest = ends[-1]
    if len(values) < MIN_YEARS:
        return _missing(cik, "earnings_stability", "years", latest, "insufficient_history",
                        f"连续可比的全年净利润不足 {MIN_YEARS} 年，无法判断盈利稳定性", rows)
    losses = [end for end, value in values if value <= 0]
    declines = [(previous[0], current[0], (previous[1] - current[1]) / previous[1])
                for previous, current in zip(values, values[1:]) if previous[1] > 0]
    worst = max(declines, key=lambda item: item[2], default=None)
    positive = len(values) - len(losses)
    period = int(REFERENCES["earnings_stability"]["value"])
    reason = f"{ends[0]} 至 {latest} 共 {len(values)} 个财年中 {positive} 年盈利"
    reason += f"，亏损或持平年份：{'、'.join(losses)}" if losses else "，没有亏损年份"
    if worst and worst[2] > 0:
        reason += f"；最大同比降幅 {worst[2] * 100:.1f}%（{worst[0]} 至 {worst[1]}）"
    if any(value <= 0 for _, value in values[-period:]):
        meets = False
    elif len(values) >= period:
        meets = True
    else:
        meets = None
        reason += f"。{_short_history(ends[0], len(values), period)}"
    return _record(cik, "earnings_stability", "years", rows, latest, value=str(positive), code="calculated",
                   years_covered=len(values), fiscal_years=[ends[0], latest], loss_years=losses,
                   largest_decline={"from": worst[0], "to": worst[1], "value": _ratio(worst[2])}
                   if worst and worst[2] > 0 else None,
                   meets_reference=meets,
                   history=[{"end": end, "value": str(value)} for end, value in values],
                   reason=reason)


def _dividends(cik, year, ends):
    years, rows = [], []
    for end in ends:
        tag, row = year.first_flow(DIVIDENDS, end)
        if row:
            rows.append(row)
        years.append({"end": end, "paid": None if row is None else _value(row) > 0, "tag": tag})
    latest = ends[-1]
    paid = [item["end"] for item in years if item["paid"]]
    unreported = [item["end"] for item in years if item["paid"] is None]
    streak = 0
    for item in reversed(years):
        if not item["paid"]:
            break
        streak += 1
    details = {"years_covered": len(ends), "fiscal_years": [ends[0], latest], "paid_years": len(paid),
               "consecutive_years": streak, "unreported_years": unreported, "history": years}
    if not rows:
        return _record(cik, "dividend_record", "years", rows, latest, status="partial", value="0",
                       code="no_dividend_reported", **details,
                       reason=f"{ends[0]} 至 {latest} 的年报都没有申报普通股股息支付科目，是否确未派息须查现金流量表")
    period = int(REFERENCES["dividend_record"]["value"])
    reason = f"{ends[0]} 至 {latest} 共 {len(ends)} 个财年中 {len(paid)} 年申报了普通股股息支付，截至最近财年连续 {streak} 年"
    if unreported:
        reason += f"；{'、'.join(unreported)} 未申报股息科目"
    if streak >= period:
        meets = True
    elif streak < len(years) and years[-1 - streak]["paid"] is False:
        meets = False
        reason += f"；{years[-1 - streak]['end']} 申报的股息支付不为正，连续记录在此中断"
    elif streak < len(years):
        meets = None
        reason += f"。连续记录止于未申报股息科目的 {years[-1 - streak]['end']}，是否中断派息须查当年现金流量表"
    else:
        meets = None
        reason += f"。{_short_history(ends[0], len(ends), period)}"
    return _record(cik, "dividend_record", "years", rows, latest, value=str(len(paid)), code="calculated",
                   meets_reference=meets, **details, reason=reason)


def _shares(year):
    rows = [row for key in SHARE_TAGS for row in year.instant.get(key, {}).values()]
    return max(rows, key=lambda row: (row["end"], row["taxonomy"] == "dei"), default=None)


def _ncav(cik, year, end):
    assets = year.point(CURRENT_ASSETS, end)
    rows, assumptions = [assets] if assets else [], []
    liabilities = year.point(LIABILITIES, end)
    method = LIABILITIES
    if liabilities:
        owed = _value(liabilities)
        rows.append(liabilities)
    else:
        total = year.point(LIABILITIES_AND_EQUITY, end)
        equity = year.point(EQUITY[0], end)
        parent, minority = year.point(PARENT_EQUITY, end), year.point(MINORITY_INTEREST, end)
        if total and equity:
            owed, method = _value(total) - _value(equity), "liabilities_and_equity_minus_total_equity"
            rows.extend([total, equity])
        elif total and parent:
            owed, method = _value(total) - _value(parent), "liabilities_and_equity_minus_parent_equity"
            rows.extend([total, parent])
            if minority:
                owed -= _value(minority)
                rows.append(minority)
            else:
                assumptions.append("未单列非控股权益；若存在，负债被高估，净流动资产价值偏保守")
        else:
            owed = None
    if not assets or owed is None:
        missing = "流动资产" if not assets else "负债总额（或负债与权益合计及股东权益）"
        return _missing(cik, "ncav", "USD", end, "missing_inputs", f"截至 {end} 的年报缺少{missing}，无法计算净流动资产价值",
                        rows)
    preferred = year.point(PREFERRED, end)
    if preferred:
        rows.append(preferred)
    else:
        assumptions.append("未申报优先股科目，按没有优先股计算")
    value = _value(assets) - owed - (_value(preferred) if preferred else 0)
    shares = _shares(year)
    per_share = value / _value(shares) if shares and _value(shares) > 0 else None
    if shares:
        rows.append(shares)
    reason = f"截至 {end} 流动资产减全部负债{'和优先股' if preferred else ''}后为 {value / 1_000_000:,.1f} 百万美元"
    if per_share is not None:
        reason += f"，按 {shares['end']} 的流通股数折合每股 {per_share:.2f} 美元"
    return _record(cik, "ncav", "USD", rows, end, status="ok" if per_share is not None else "partial",
                   value=_amount(value), code="calculated" if per_share is not None else "shares_missing",
                   per_share=_ratio(per_share) if per_share is not None else None,
                   liabilities_method=method, shares_end=shares["end"] if shares else None,
                   assumptions=assumptions, reason=reason if per_share is not None else reason + "；缺少流通股数")


def _price_to_ncav(cik, ncav, quote, year):
    """Market value over NCAV when a verified quote exists; third-party evidence, so it carries the quote's license."""
    shares = _shares(year)
    end = ncav["fiscal_year_end"]
    base = {"tier": 3, "license": quote["license"]}
    if ncav["status"] != "ok" or not shares:
        record = _missing(cik, "price_to_ncav", "x", end, "ncav_unavailable", "净流动资产价值或流通股数不可用")
    elif Decimal(ncav["value"]) <= 0:
        record = _record(cik, "price_to_ncav", "x", [shares], end, status="noncomparable", value=None,
                         code="nonpositive_ncav", reason="净流动资产价值不为正，流动资产不足以覆盖全部负债")
    else:
        market_cap = Decimal(quote["value"]) * _value(shares)
        ratio = market_cap / Decimal(ncav["value"])
        record = _record(cik, "price_to_ncav", "x", [shares], end, value=_ratio(ratio), code="calculated",
                         market_cap=_amount(market_cap), price=quote["value"],
                         meets_reference=ratio <= Decimal(REFERENCES["price_to_ncav"]["value"]),
                         reason=f"按报价 {quote['value']} 美元，市值为净流动资产价值的 {ratio:.2f} 倍")
    record["inputs"] = [ncav["id"], quote["id"], *record["inputs"]]
    record["id"] = "S-" + digest({"cik": cik, "metric": "price_to_ncav", "inputs": record["inputs"],
                                  "price": quote["value"]})[:16]
    record["available_at"] = max(filter(None, (record["available_at"], ncav["available_at"], quote["available_at"])))
    return {**record, **base}


def measures(connection, cik, cutoff, *, quote=None):
    """S- records for the latest fiscal year; `quote` is a verified Q- record that adds price to NCAV."""
    year = _Year(connection, cik, cutoff)
    annual_ends = {end for rows in year.annual.values() for end in rows}
    if not annual_ends:
        reason = "截至研究时点没有全年申报数据"
        return [_missing(cik, metric, unit, None, "no_annual_data", reason) for metric, unit in (
            ("current_ratio", "x"), ("working_capital_to_long_term_debt", "x"), ("interest_coverage", "x"),
            ("earnings_stability", "years"), ("dividend_record", "years"), ("ncav", "USD"))]
    fiscal = list(reversed(consecutive(annual_ends, MAX_YEARS)))
    latest = fiscal[-1]
    income = year.annual.get(("us-gaap", NET_INCOME), {})
    earnings = list(reversed(consecutive(income, MAX_YEARS)))
    records = _current_position(cik, year, latest)
    records.append(_coverage(cik, year, fiscal))
    if earnings and earnings[-1] == latest:
        records.append(_stability(cik, earnings, income))
    else:
        records.append(_missing(cik, "earnings_stability", "years", latest, "latest_year_missing",
                                f"截至 {latest} 的财年缺少净利润，无法判断盈利稳定性"))
    records.append(_dividends(cik, year, fiscal))
    ncav = _ncav(cik, year, latest)
    records.append(ncav)
    if quote is not None:
        records.append(_price_to_ncav(cik, ncav, quote, year))
    return records
