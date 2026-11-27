"""Deterministic eligibility, ranking, and research slots for a fixed issuer universe."""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from statistics import median


STATUSES = ("eligible", "deferred", "insufficient", "not_comparable", "out_of_scope")
FCF_FIELDS = ("fcf_y1", "fcf_y2", "fcf_y3")
ROIC_FIELDS = tuple(f"roic_y{year}_pct" for year in range(1, 6))
METADATA = ("ticker", "company", "cik", "industry", "scope", "data_as_of", "fiscal_year_end", "source")
LEVERAGE = "net_debt_to_ebitda"
ZERO = Decimal("0")


def number(value):
    if value is None or str(value).strip() == "":
        return None
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        return None
    return result if result.is_finite() and abs(result.adjusted()) <= 100 else None


def decimal_text(value):
    return None if value is None else ("0" if not value else format(value.normalize(), "f"))


@dataclass(frozen=True)
class Rules:
    as_of: date
    limit: int = 30
    review_limit: int = 3
    roic_years: int = 3
    min_positive_fcf_years: int = 2
    min_roic_pct: Decimal = Decimal("10")
    max_leverage: Decimal = Decimal("3")
    max_fiscal_age_days: int = 550
    near_roic_pct: Decimal = Decimal("2")
    near_leverage: Decimal = Decimal("0.5")
    cycle_spread_pct: Decimal = Decimal("15")
    peak_premium_pct: Decimal = Decimal("10")
    minimum_capital_to_sales_pct: Decimal = Decimal("2")
    capital_shift_multiple: Decimal = Decimal("2")
    review_window: int = 2

    def __post_init__(self):
        if (not isinstance(self.as_of, date) or self.roic_years not in (3, 5)
                or self.min_positive_fcf_years not in (1, 2, 3)
                or any(not isinstance(value, int) or value < 0 for value in (
                    self.limit, self.review_limit, self.max_fiscal_age_days, self.review_window,
                ))):
            raise ValueError("研究日期、候选预算或筛选历史期数无效")
        for key in ("min_roic_pct", "max_leverage", "near_roic_pct", "near_leverage", "cycle_spread_pct",
                    "peak_premium_pct", "minimum_capital_to_sales_pct", "capital_shift_multiple"):
            value = number(getattr(self, key))
            if value is None or (key != "min_roic_pct" and value < 0):
                raise ValueError(f"{key} 筛选门槛无效")
            object.__setattr__(self, key, value)
        if self.capital_shift_multiple <= 1:
            raise ValueError("投入资本变动标记的倍数须大于一")

    def describe(self):
        return {
            "limit": self.limit, "review_limit": self.review_limit, "roic_years": self.roic_years,
            "min_positive_fcf_years": self.min_positive_fcf_years, "min_roic_pct": decimal_text(self.min_roic_pct),
            "max_leverage": decimal_text(self.max_leverage), "max_fiscal_age_days": self.max_fiscal_age_days,
            "near_roic_pct": decimal_text(self.near_roic_pct), "near_leverage": decimal_text(self.near_leverage),
            "cycle_spread_pct": decimal_text(self.cycle_spread_pct),
            "peak_premium_pct": decimal_text(self.peak_premium_pct),
            "minimum_capital_to_sales_pct": decimal_text(self.minimum_capital_to_sales_pct),
            "capital_shift_multiple": decimal_text(self.capital_shift_multiple),
            "review_window": self.review_window,
            "data_review_min_verified_fcf_years": 3,
            "data_review_min_covered_roic_years": self.roic_years - 1,
            "data_review_common_blocker_exception": "三年 FCF 均为正且受同一具名证据缺口阻断",
            "ranking": ["FCF 正年数降序", "ROIC 下四分位降序", "ROIC 中位数降序", "保守杠杆升序", "代码升序"],
            "legacy_ranking": ["FCF 正年数降序", "最近财年 ROIC 降序", "当期净债务/EBITDA 升序", "代码升序"],
        }


def dated_input(row, rules):
    missing = [key for key in ("scope", "data_as_of", "fiscal_year_end", "source") if not row.get(key)]
    if missing:
        return missing, ["缺少财务快照、出处或范围信息"]
    if row["scope"] != "us_non_financial":
        return ["scope"], ["未明确美国非金融公司口径"]
    try:
        fiscal, available = (date.fromisoformat(row[field]) for field in ("fiscal_year_end", "data_as_of"))
    except (TypeError, ValueError):
        return [], ["财务快照日期格式无效"]
    if (fiscal.isoformat(), available.isoformat()) != (row["fiscal_year_end"], row["data_as_of"]):
        return [], ["财务快照日期须为 YYYY-MM-DD"]
    if not fiscal <= available <= rules.as_of:
        return [], ["财年末、资料可用日与研究日顺序不符"]
    if (rules.as_of - fiscal).days > rules.max_fiscal_age_days:
        return [], [f"最近财年距研究日超过 {rules.max_fiscal_age_days} 天"]
    return [], []


def comparison_issues(row, fields, rules):
    reported = row.get("noncomparable") or {}
    issues = {field: reported[field] for field in fields if field in reported}
    for year, field in enumerate(fields, 1):
        capital = number(row.get(f"invested_capital_y{year}"))
        sales = number(row.get(f"revenue_y{year}"))
        if capital is not None and capital <= 0:
            issues.setdefault(field, "投入资本分母为零或负数")
        if capital is not None and sales is not None and 0 < capital and 0 < sales:
            if capital * 100 < sales * rules.minimum_capital_to_sales_pct:
                issues.setdefault(field, "投入资本相对营收太小，需核查是否适合跨公司比较")
    additional = () if LEVERAGE in row else ("net_debt", "ebitda", "ebitda_y1")
    for field in (*FCF_FIELDS, *additional):
        if field in reported:
            issues[field] = reported[field]
    return issues


def leverage_inputs(source, values):
    if LEVERAGE in source:
        observed = (source.get("metrics") or {}).get(LEVERAGE) or {}
        current_ebitda = number((observed.get("details") or {}).get("ebitda"))
        reason = (source.get("noncomparable") or {}).get(LEVERAGE)
        if ((current_ebitda is not None and current_ebitda <= 0)
                or observed.get("code") == "nonpositive_ebitda"):
            return None, current_ebitda, "EBITDA 非正，常规杠杆倍数不适用", True
        if reason or observed.get("status") == "noncomparable":
            return None, current_ebitda, reason or observed.get("reason") or "同一申报的杠杆口径不可比", False
        return number(source[LEVERAGE]), current_ebitda, None, False

    current_ebitda = values["ebitda"]
    debt = values["net_debt"]
    if current_ebitda is not None and current_ebitda <= 0:
        return None, current_ebitda, "EBITDA 非正，常规杠杆倍数不适用", True
    ratio = debt / current_ebitda if debt is not None and current_ebitda is not None else None
    return ratio, current_ebitda, None, False


def legacy_gate(values, row, source, ratio, nonpositive_ebitda, rules):
    latest = number(source.get("roic_pct"))
    if latest is None:
        latest = values[ROIC_FIELDS[0]]
    positive = row["positive_fcf_years"]
    row["roic_latest_pct"] = decimal_text(latest)
    if None in (latest, positive) or (ratio is None and not nonpositive_ebitda):
        return "insufficient"
    if (positive < rules.min_positive_fcf_years or latest < rules.min_roic_pct or nonpositive_ebitda
            or ratio > rules.max_leverage):
        return "deferred"
    return "eligible"


def historical_returns(result, returns, rules):
    ordered = sorted(returns)
    middle = median(returns)
    lower = ordered[(len(returns) - 1) // 4]
    spread = ordered[-1] - ordered[0]
    result.update(roic_median_pct=decimal_text(middle), roic_lower_quartile_pct=decimal_text(lower),
                  roic_min_pct=decimal_text(ordered[0]), roic_spread_pct=decimal_text(spread))
    if spread >= rules.cycle_spread_pct:
        result["flags"].append("wide_roic_spread")
    if returns[0] - middle >= rules.peak_premium_pct:
        result["flags"].append("latest_roic_peak")
    if ordered[0] < 0:
        result["flags"].append("negative_roic_trough")
    return middle


def flag_capital_shift(result, source, rules):
    capital = [number(source.get(f"invested_capital_y{year}")) for year in range(1, rules.roic_years + 1)]
    if any(value is None or value <= 0 for value in capital):
        return
    middle = median(capital)
    latest = capital[0]
    if latest >= middle * rules.capital_shift_multiple or latest * rules.capital_shift_multiple <= middle:
        result["flags"].append("latest_capital_far_from_median")


def conservative_leverage(result, source, ratio, current):
    history = [number(source.get(field)) for field in ("ebitda_y2", "ebitda_y3")]
    unusable = source.get("noncomparable") or {}
    if current is None or None in history or any(field in unusable for field in ("ebitda_y2", "ebitda_y3")):
        result["flags"].append("leverage_history_unavailable")
        return max(ratio, ZERO)
    typical = median([current, *history])
    if typical <= 0:
        result["noncomparable_fields"]["ebitda_history"] = "三年 EBITDA 中位数非正，杠杆缺少可用的跨周期分母"
        return None
    if typical < current:
        result["flags"].append("ebitda_above_median")
        return max(ratio, ZERO) * current / typical
    return max(ratio, ZERO)


def verified_fcf_years(source):
    years = (source.get("fiscal_years") or [])[:3]
    checked = 0
    expected_end = date.fromisoformat(source["fiscal_year_end"])
    for field, year in zip(FCF_FIELDS, years):
        try:
            start, end = (date.fromisoformat(year[key]) for key in ("start", "end"))
        except (KeyError, TypeError, ValueError):
            break
        days = (end - start).days + 1
        if end != expected_end or year.get("consecutive") is not True or not 350 <= days <= 385:
            break
        expected_end = start - timedelta(days=1)
        fcf = year.get("fcf") or {}
        amount = number(fcf.get("value"))
        citations = fcf.get("sources") or ()
        if (fcf.get("status") == "ok" and amount is not None and amount == number(source.get(field))
                and len({row.get("id") for row in citations if row.get("id")}) >= 2
                and len({row.get("accession") for row in citations}) == 1
                and all(row.get("accession") and row.get("start") == year["start"] and row.get("end") == year["end"]
                        for row in citations)):
            checked += 1
    return checked


def data_blockers(source, roic_fields, result):
    history = source.get("fiscal_years") or []
    issues = result["noncomparable_fields"]
    reasons = []
    periods = []
    for field in roic_fields:
        year = ROIC_FIELDS.index(field)
        if year < len(history):
            details = history[year]
            metric = details.get("roic_pct") or {}
            periods.append(details.get("end") or f"第 {year + 1} 个最近财年")
            reasons.append(issues.get(field) or metric.get("reason"))
        else:
            periods.append(f"第 {year + 1} 个最近财年")
            reasons.append(issues.get(field))
    return periods, reasons


def shared_debt_blocker(reasons):
    debt_terms = ("债务", "短债", "借款", "商业票据", "融资租赁", "DebtCurrent", "Borrowings", "CommercialPaper")
    return bool(reasons) and all(reason and any(term in reason for term in debt_terms) for reason in reasons)


def coverage_review(result, source, available_roic, bad_years, leverage, rules):
    positive = result["positive_fcf_years"]
    if (result["verified_fcf_years"] != 3 or positive is None or positive < rules.min_positive_fcf_years
            or any(field in result["noncomparable_fields"] for field in FCF_FIELDS)
            or leverage is not None and leverage > rules.max_leverage + rules.near_leverage
            or available_roic and median(available_roic) < rules.min_roic_pct - rules.near_roic_pct):
        return None

    periods, blockers = data_blockers(source, bad_years, result)
    if leverage is None:
        observed = (source.get("metrics") or {}).get(LEVERAGE) or {}
        issues = result["noncomparable_fields"]
        blockers.append(issues.get(LEVERAGE) or issues.get("ebitda_history") or observed.get("reason"))
    common_debt = positive == 3 and shared_debt_blocker(blockers)
    if len(available_roic) < rules.roic_years - 1 and not common_debt:
        return None

    if common_debt:
        blocker = "、".join(dict.fromkeys(blockers))
        return f"查历年 10-K 债务附注并对平短期借款、商业票据及融资租赁（{blocker}）"
    checks = []
    if periods:
        checks.append(f"核对{'、'.join(periods)}的税后经营利润及期初、期末投入资本")
    if leverage is None:
        if "ebitda_history" in result["noncomparable_fields"]:
            checks.append("复核三年营业利润及折旧摊销，确认是否存在可用于下行检验的 EBITDA 分母")
        else:
            checks.append("在同一份年报核对债务、现金、营业利润及折旧摊销，重算净债务 / EBITDA")
    return "。".join(checks) or None


def assess(source, rules):
    result = {key: source.get(key) for key in METADATA}
    result.update(status="insufficient", legacy_status="insufficient", reasons=[], failure_codes=[], flags=[],
                  rank=None, legacy_rank=None, rank_change=None, assignment="excluded", review_check=None,
                  positive_fcf_years=None, roic_latest_pct=None, roic_median_pct=None, roic_lower_quartile_pct=None,
                  roic_min_pct=None, roic_spread_pct=None, roic_years=rules.roic_years, net_debt_to_ebitda=None,
                  conservative_leverage=None, leverage_source=None, fiscal_age_days=None, missing_fields=[],
                  noncomparable_fields={}, verified_fcf_years=0, roic_available_years=0, data_review_check=None,
                  basis_sensitivity=[])
    if source.get("scope") in ("specialized", "outside_scope"):
        result.update(status="out_of_scope", legacy_status="out_of_scope",
                      reasons=["需适配专门行业口径" if source["scope"] == "specialized" else "超出本次研究范围"])
        return result

    missing, errors = dated_input(source, rules)
    if missing or errors:
        result.update(missing_fields=missing, reasons=errors)
        return result
    result["fiscal_age_days"] = (rules.as_of - date.fromisoformat(source["fiscal_year_end"])).days
    return_fields = ROIC_FIELDS[:rules.roic_years]
    base_fields = (*FCF_FIELDS, "net_debt", "ebitda")
    values = {key: number(source.get(key)) for key in (*base_fields, *return_fields)}
    if values["ebitda"] is None:
        values["ebitda"] = number(source.get("ebitda_y1"))
    cash_flows = [values[key] for key in FCF_FIELDS]
    if None not in cash_flows:
        result["positive_fcf_years"] = sum(value > 0 for value in cash_flows)
    ratio, ebitda, invalid_ratio, nonpositive = leverage_inputs(source, values)
    joint = LEVERAGE in source
    result["leverage_source"] = "same_filing" if joint else "provided_comparable_values"
    result[LEVERAGE] = decimal_text(ratio)
    result["legacy_status"] = legacy_gate(values, result, source, ratio, nonpositive, rules)
    incomparable = comparison_issues(source, return_fields, rules)
    if invalid_ratio:
        incomparable.setdefault(LEVERAGE if joint else "ebitda", invalid_ratio)
    required = {key: values[key] for key in (*FCF_FIELDS, *return_fields)}
    required.update({LEVERAGE: ratio} if joint else {key: values[key] for key in ("net_debt", "ebitda")})
    result["missing_fields"] = [key for key, value in required.items() if value is None and key not in incomparable]
    result["noncomparable_fields"] = incomparable
    result["verified_fcf_years"] = verified_fcf_years(source)
    bad_years = [field for field in return_fields if field in incomparable or values[field] is None]
    returns = [values[field] for field in return_fields if field not in bad_years]
    result["roic_available_years"] = len(returns)
    middle = None
    if not bad_years:
        middle = historical_returns(result, returns, rules)
        flag_capital_shift(result, source, rules)
    leverage = None
    if ratio is not None and not incomparable.keys() & {LEVERAGE, "ebitda", "ebitda_y1", "net_debt"}:
        leverage = conservative_leverage(result, source, ratio, ebitda)
        result["conservative_leverage"] = decimal_text(leverage)
    if incomparable or result["missing_fields"]:
        if incomparable:
            result.update(status="not_comparable", reasons=list(dict.fromkeys(incomparable.values())))
        if result["missing_fields"]:
            result["reasons"].append("缺少可用指标 " + "、".join(result["missing_fields"]))
        result["data_review_check"] = coverage_review(result, source, returns, bad_years, leverage, rules)
        return result

    failures = []
    if result["positive_fcf_years"] < rules.min_positive_fcf_years:
        failures.append(("cash", "最近三个可比财年中 FCF 为正的年数不足"))
    if middle < rules.min_roic_pct:
        failures.append(("roic", "跨期 ROIC 中位数低于门槛"))
    if leverage > rules.max_leverage:
        failures.append(("leverage", "保守净债务 / EBITDA 超过门槛"))
    reasons = [reason for _, reason in failures] or [
        f"最近三个可比财年有 {result['positive_fcf_years']} 年 FCF 为正",
        f"{rules.roic_years} 年 ROIC 中位数为 {result['roic_median_pct']}%",
        f"保守净债务 / EBITDA 为 {result['conservative_leverage']} 倍",
    ]
    result.update(status="deferred" if failures else "eligible", failure_codes=[code for code, _ in failures],
                  reasons=reasons, basis_sensitivity=basis_sensitivity(result, source, rules, ebitda))
    return result


def supplementary_value(source, key):
    item = (source.get("supplementary") or {}).get(key) or {}
    return number(item.get("value")) if item.get("status") == "ok" else None


def basis_sensitivity(result, source, rules, ebitda):
    """Note where a supplementary basis would flip a gate the conservative basis decided."""
    notes = []
    leverage = number(result["conservative_leverage"])
    for key, label in (("net_debt_with_leases", "含租赁的净债务"), ("net_debt_less_investments", "扣除短期投资的净债务")):
        net = supplementary_value(source, key)
        if net is None or leverage is None or ebitda is None or ebitda <= 0:
            continue
        # Scale the alternative exactly as the gate scales the conservative ratio.
        alternative = conservative_leverage({"flags": [], "noncomparable_fields": {}}, source, net / ebitda, ebitda)
        if alternative is not None and (alternative > rules.max_leverage) != (leverage > rules.max_leverage):
            side = "超过" if alternative > rules.max_leverage else "不超过"
            notes.append({"gate": "leverage", "basis": key, "value": decimal_text(alternative),
                          "conservative": decimal_text(leverage),
                          "message": f"{label} / EBITDA 为 {decimal_text(alternative)} 倍，{side} "
                                     f"{decimal_text(rules.max_leverage)} 倍门槛，与保守口径结论相反"})
    after_sbc = [supplementary_value(source, f"fcf_after_sbc_y{year}") for year in range(1, 4)]
    if None not in after_sbc:
        positive = sum(value > 0 for value in after_sbc)
        if (positive < rules.min_positive_fcf_years) != (result["positive_fcf_years"] < rules.min_positive_fcf_years):
            notes.append({"gate": "cash", "basis": "fcf_after_sbc", "value": str(positive),
                          "conservative": str(result["positive_fcf_years"]),
                          "message": f"扣除股权激励后三个财年中 {positive} 年 FCF 为正，与保守口径结论相反"})
    returns = [supplementary_value(source, f"roic_y{year}_pct_less_investments") for year in range(1, rules.roic_years + 1)]
    if None not in returns and result["roic_median_pct"] is not None:
        alternative = median(returns)
        if (alternative < rules.min_roic_pct) != (Decimal(result["roic_median_pct"]) < rules.min_roic_pct):
            notes.append({"gate": "roic", "basis": "roic_pct_less_investments", "value": decimal_text(alternative),
                          "conservative": result["roic_median_pct"],
                          "message": f"扣除短期投资后 ROIC 中位数为 {decimal_text(alternative)}%，与保守口径结论相反"})
    return notes


def legacy_key(row):
    return (-row["positive_fcf_years"], -Decimal(row["roic_latest_pct"]),
            Decimal(row["net_debt_to_ebitda"]), row["ticker"])


def ranking_key(row):
    return (-row["positive_fcf_years"], -Decimal(row["roic_lower_quartile_pct"]),
            -Decimal(row["roic_median_pct"]), Decimal(row["conservative_leverage"]), row["ticker"])


def review_candidate(row, rules, ranked_count):
    """Return a check only when better evidence could change a near-boundary decision."""
    if row["status"] in {"insufficient", "not_comparable"}:
        return row["data_review_check"]
    failures = row["failure_codes"]
    if row["status"] == "deferred":
        if failures == ["roic"] and rules.min_roic_pct - Decimal(row["roic_median_pct"]) <= rules.near_roic_pct:
            return "复算高低景气期的税后经营利润和投入资本，核查回报率是否跨过门槛"
        if (failures == ["leverage"]
                and Decimal(row["conservative_leverage"]) - rules.max_leverage <= rules.near_leverage):
            return "对平净债务、租赁和正常化 EBITDA，核查下行杠杆是否跨过门槛"
        return None
    if row["status"] != "eligible" or abs(row["rank"] - min(rules.limit, ranked_count)) > rules.review_window:
        return None
    flags = set(row["flags"])
    if "latest_capital_far_from_median" in flags:
        return "对平回购、资产处置及融资变动前后的投入资本，核查回报率变动来自经营改善还是分母变化"
    if flags & {"latest_roic_peak", "wide_roic_spread", "negative_roic_trough"}:
        return "核对景气高低点的现金转化与投入资本，判断跨期回报是否可以维持"
    if "ebitda_above_median" in flags:
        return "复核非经常性利润与较弱年份的 EBITDA，检验当前杠杆判断"
    if (row["rank"] <= rules.limit) != bool(row["legacy_rank"] and row["legacy_rank"] <= rules.limit):
        return "复核新旧筛选结论分歧的财年回报与现金流证据"
    return None


def research_slots(rows, ranked, rules):
    review_limit = min(rules.review_limit, max(0, rules.limit - bool(ranked)))
    core = {row["ticker"] for row in ranked[:rules.limit - review_limit]}
    reviews = []
    deferred = sorted((row for row in rows if row["status"] == "deferred"), key=ranking_key)
    repair = sorted((row for row in rows if row["data_review_check"]),
                    key=lambda row: (-row["roic_available_years"], -row["positive_fcf_years"], row["ticker"]))
    for row in (*ranked, *deferred, *repair):
        if len(reviews) == review_limit:
            break
        if row["ticker"] not in core and (check := review_candidate(row, rules, len(ranked))):
            row.update(assignment="review", review_check=check)
            reviews.append(row)
    research = [row for row in ranked if row["assignment"] != "review"][:rules.limit - len(reviews)]
    for row in research:
        row["assignment"] = "research"
    return [{"ticker": row["ticker"], "rank": row["rank"], "assignment": row["assignment"],
             "check": row["review_check"]} for row in (*research, *reviews)]


def rank_universe(sources, rules):
    rows = [assess(source, rules) for source in sources]
    tickers = [row["ticker"] for row in rows]
    if any(not ticker for ticker in tickers) or len(set(tickers)) != len(tickers):
        raise ValueError("排名需要已去重且含有证券代码的固定名单")
    legacy = sorted((row for row in rows if row["legacy_status"] == "eligible"), key=legacy_key)
    ranked = sorted((row for row in rows if row["status"] == "eligible"), key=ranking_key)
    for rank, row in enumerate(legacy, 1):
        row["legacy_rank"] = rank
    for rank, row in enumerate(ranked, 1):
        row.update(rank=rank, assignment="reserve")
        if row["legacy_rank"] is not None:
            row["rank_change"] = row["legacy_rank"] - rank
    slots = research_slots(rows, ranked, rules)
    old_top = [row["ticker"] for row in legacy[:rules.limit]]
    new_top = [row["ticker"] for row in ranked[:rules.limit]]
    counts = {status: sum(row["status"] == status for row in rows) for status in STATUSES}
    return {
        "as_of": rules.as_of.isoformat(), "rules": rules.describe(), "counts": counts,
        "coverage": {"universe_count": len(rows), "eligible_count": counts["eligible"],
                     "comparable_count": counts["eligible"] + counts["deferred"],
                     "legacy_eligible_count": len(legacy)},
        "rows": ranked + [row for row in rows if row["status"] != "eligible"],
        "research_slots": slots,
        "stability": {"old_top": old_top, "new_top": new_top,
                      "retained": [symbol for symbol in new_top if symbol in old_top],
                      "added": [symbol for symbol in new_top if symbol not in old_top],
                      "removed": [symbol for symbol in old_top if symbol not in new_top]},
    }
