"""Evaluate declared prices and comparable downside cases for research priority."""

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation, localcontext
from urllib.parse import urlsplit

from ..edgar.sec import NEW_YORK, cik_number, cutoff_time


MAX_QUOTE_AGE_DAYS = 7
ROBUST_MARGIN_PCT = Decimal("20")
PRIORITY_FIELDS = {"conservative_scenario", "downside_scenario", "quote"}
QUOTE_FIELDS = {"cik", "ticker", "currency", "price", "as_of", "source", "kind"}
# A third-party quote records the data license that permits its use; only then is it evidence (Q-).
OPTIONAL_QUOTE_FIELDS = {"license"}
TICKER = re.compile(r"[A-Z][A-Z0-9.-]{0,19}")
DATE_ONLY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
RANK = {"robust_margin": 0, "thin_margin": 1, "price_unverified": 2, "stress_failed": 3, "no_margin": 4}
REQUIRED_STRESS = {
    "finite": ("discount_rate_up",),
    "perpetuity": ("discount_rate_up", "terminal_growth_down", "discount_rate_and_terminal_growth"),
}


def rules():
    return {"max_quote_age_calendar_days": MAX_QUOTE_AGE_DAYS,
            "robust_minimum_stress_margin_pct": str(ROBUST_MARGIN_PCT),
            "requires_positive_margin_in_each_stress": True,
            "required_stress_by_terminal_type": {key: list(cases) for key, cases in REQUIRED_STRESS.items()},
            "priority_order": list(RANK)}


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)) or len(str(value)) > 128:
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() and abs(number.adjusted()) <= 100 else None


def _decimal_text(value):
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _ticker_key(value):
    return value.upper().replace(".", "-")


def normalize_quote(quote, *, cik, tickers, cutoff):
    """Canonicalize a USD quote tied to the researched issuer and common-share symbol.

    `license` is optional: a third-party quote that records its data license also enters the evidence as Q-.
    """
    if not isinstance(quote, dict) or quote.keys() - OPTIONAL_QUOTE_FIELDS != QUOTE_FIELDS:
        raise ValueError("报价需要 CIK、证券代码、币种、正价格、时点、来源及类型，可另附数据授权 license")
    terms = quote.get("license")
    if terms is not None and (not isinstance(terms, str) or not terms.strip() or len(terms) > 300):
        raise ValueError("报价的数据授权 license 应为 1–300 字符的说明，未取得授权时留空")
    symbol = quote["ticker"]
    if (not isinstance(symbol, str) or not TICKER.fullmatch(symbol.upper())
            or _ticker_key(symbol) not in {_ticker_key(item) for item in tickers}
            or cik_number(quote["cik"]) != cik_number(cik)):
        raise ValueError("报价证券代码或发行人 CIK 与研究标的不一致")
    price = _number(quote["price"])
    if quote["currency"] != "USD" or price is None or price <= 0:
        raise ValueError("报价需要美元计价的正每股价格")
    source = quote["source"]
    if not isinstance(source, str) or len(source) > 300 or re.search(r"[\s<>\\]", source):
        raise ValueError("报价需要有效的 HTTPS 来源链接")
    try:
        url = urlsplit(source)
        valid_url = url.scheme == "https" and url.hostname and url.username is None and url.password is None
        _ = url.port
    except ValueError:
        valid_url = False
    if not valid_url:
        raise ValueError("报价需要有效的 HTTPS 来源链接")
    as_of, kind = quote["as_of"], quote["kind"]
    if (kind not in ("close", "intraday") or not isinstance(as_of, str) or len(as_of) > 64
            or (kind == "intraday" and DATE_ONLY.fullmatch(as_of))):
        raise ValueError("报价类型须为收盘或盘中，盘中报价需要带时区的准确时间")
    try:
        when = cutoff_time(as_of)
    except (ValueError, OverflowError) as error:
        raise ValueError("报价时点应为日期或带时区的 ISO 时间") from error
    if when > cutoff_time(cutoff):
        raise ValueError("报价时点晚于研究截止")
    normalized = {**quote, "cik": cik_number(cik), "ticker": _ticker_key(symbol), "price": _decimal_text(price),
                  "as_of": as_of if DATE_ONLY.fullmatch(as_of) else when}
    if terms is None:
        normalized.pop("license", None)
    return normalized


def quote_age_days(quote, cutoff):
    """Calendar days in New York between a normalized quote and the research cutoff."""
    return (_local_date(cutoff_time(cutoff)) - _local_date(cutoff_time(quote["as_of"]))).days


def normalize_priority(value, *, cik, tickers, cutoff):
    """Canonicalize the two designated scenarios and their shared quote."""
    if not isinstance(value, dict) or value.keys() != PRIORITY_FIELDS:
        raise ValueError("价格排序需要保守情景名、下行情景名及结构化报价")
    names = [value[field] for field in ("conservative_scenario", "downside_scenario")]
    if any(not isinstance(name, str) or not name.strip() or len(name) > 80 for name in names) or names[0] == names[1]:
        raise ValueError("价格排序需要两项不同的保守与下行情景")
    return {**value, "quote": normalize_quote(value["quote"], cik=cik, tickers=tickers, cutoff=cutoff)}


def _profile(entry, price):
    inputs = entry.get("inputs")
    if not isinstance(inputs, dict) or _number(inputs.get("comparison_price")) != price:
        return None
    scope = inputs.get("cash_flow_type")
    shares = _number(inputs.get("share_count"))
    terminal = inputs.get("terminal")
    annual = inputs.get("annual_cash_flows")
    if (scope not in ("FCFF", "FCFE") or shares is None or shares <= 0
            or not isinstance(terminal, dict) or not isinstance(annual, list) or not annual):
        return None
    terminal_type = terminal.get("type")
    if terminal_type not in ("finite", "perpetuity"):
        return None
    if terminal_type == "finite":
        path = [*annual, terminal.get("net_proceeds")]
    else:
        path = [*annual, terminal.get("base_cash_flow"), terminal.get("growth_rate")]
    numbers = tuple(_number(amount) for amount in path)
    if any(amount is None for amount in numbers):
        return None
    return (scope, shares, len(annual), terminal_type), numbers


def _value(entry):
    result = entry.get("result")
    if not isinstance(result, dict) or "value_per_share" not in result:
        return None
    value = _number(result["value_per_share"])
    if value is not None:
        return value if value >= 0 else None
    equity = _number(result.get("equity_value"))
    return Decimal(0) if result["value_per_share"] is None and equity is not None and equity <= 0 else None


def _stress(entry, terminal_type):
    required = REQUIRED_STRESS[terminal_type]
    rows = entry.get("price_stress", ())
    if not isinstance(rows, (list, tuple)):
        return {}, list(required)
    selected = {}
    for case in required:
        matches = [item for item in rows if isinstance(item, dict) and item.get("case") == case]
        if len(matches) != 1:
            continue
        [item] = matches
        value = _number(item.get("value_per_share"))
        if item.get("status") == "nonpositive_equity" and "value_per_share" in item and item["value_per_share"] is None:
            selected[case] = Decimal(0)
        elif item.get("status") == "ok" and value is not None and value >= 0:
            selected[case] = value
    return selected, [case for case in required if case not in selected]


def _margin(value, price):
    return (value - price) / value * 100 if value > 0 else None


def _margin_text(value):
    return format(value, ".8f") if value is not None else None


def _local_date(stamp):
    return datetime.fromisoformat(stamp).astimezone(NEW_YORK).date()


def assess(valuation, *, cik, ticker, cutoff):
    """Use price evidence only for ordering already eligible research candidates."""
    result = {"status": "price_unverified", "quote_status": "missing", "quote": None, "quote_age_days": None,
              "reason": "需要带来源的报价、保守情景和下行情景。", "code": "missing_priority",
              "conservative_scenario": None, "downside_scenario": None, "conservative_value_per_share": None,
              "downside_value_per_share": None, "stress_floor_per_share": None, "safety_margin_pct": None,
              "incomplete_stress_floor_per_share": None, "stress_safety_margin_pct": None,
              "stress_values_per_share": {}, "missing_stresses": {}}
    if not isinstance(valuation, dict) or valuation.get("priority") is None:
        return result
    try:
        normalized = normalize_priority(valuation["priority"], cik=cik, tickers=[ticker], cutoff=cutoff)
    except ValueError as error:
        return {**result, "quote_status": "invalid", "reason": str(error), "code": "invalid_priority"}
    quote = normalized["quote"]
    age = quote_age_days(quote, cutoff)
    result.update(quote=quote, quote_age_days=age,
                  conservative_scenario=normalized["conservative_scenario"], downside_scenario=normalized["downside_scenario"])
    if age > MAX_QUOTE_AGE_DAYS:
        return {**result, "quote_status": "stale", "reason": f"报价早于研究截止超过 {MAX_QUOTE_AGE_DAYS} 个日历日。",
                "code": "stale_quote"}
    result["quote_status"] = "usable"
    if valuation.get("currency") != quote["currency"]:
        return {**result, "reason": "估值与报价币种不一致。", "code": "currency_mismatch"}

    scenarios = valuation.get("scenarios", ())
    if not isinstance(scenarios, (list, tuple)):
        scenarios = ()
    named = [[entry for entry in scenarios if isinstance(entry, dict) and entry.get("name") == normalized[key]]
             for key in ("conservative_scenario", "downside_scenario")]
    if any(len(matches) != 1 for matches in named):
        return {**result, "reason": "保守或下行情景缺少唯一复算结果。", "code": "scenario_missing"}
    [conservative], [downside] = named
    price = Decimal(quote["price"])
    base_profile, low_profile = (_profile(entry, price) for entry in (conservative, downside))
    if base_profile is None or low_profile is None or base_profile[0] != low_profile[0]:
        return {**result, "reason": "保守与下行情景需要同口径现金流、期间、股数、终值类型和报价。",
                "code": "incomparable_scenarios"}
    paths = list(zip(base_profile[1], low_profile[1]))
    if any(lower > base for base, lower in paths) or all(lower == base for base, lower in paths):
        return {**result, "reason": "下行情景须体现较弱的经营现金路径或处置回收。", "code": "downside_not_adverse"}
    base_value, low_value = (_value(entry) for entry in (conservative, downside))
    if base_value is None or low_value is None or low_value > base_value:
        return {**result, "reason": "缺少可核对的普通股价值，或下行价值高于保守价值。", "code": "invalid_scenario_values"}

    terminal_type = base_profile[0][-1]
    stresses = {label: _stress(entry, terminal_type) for label, entry in (("conservative", conservative), ("downside", downside))}
    missing_stresses = {key: missing for key, (_, missing) in stresses.items() if missing}
    raw_stresses = {key: values for key, (values, _) in stresses.items()}
    available_floor = min(base_value, low_value, *(value for values in raw_stresses.values() for value in values.values()))
    with localcontext() as context:
        context.prec = 230
        base_margin = _margin(base_value, price)
        floor_margin = _margin(available_floor, price) if not missing_stresses else None
        result.update(conservative_value_per_share=_decimal_text(base_value), downside_value_per_share=_decimal_text(low_value),
                      safety_margin_pct=_margin_text(base_margin), stress_safety_margin_pct=_margin_text(floor_margin),
                      stress_floor_per_share=_decimal_text(available_floor) if not missing_stresses else None,
                      incomplete_stress_floor_per_share=_decimal_text(available_floor) if missing_stresses else None,
                      stress_values_per_share={key: {case: _decimal_text(value) for case, value in values.items()}
                                               for key, values in raw_stresses.items()}, missing_stresses=missing_stresses)
    if price >= base_value:
        return {**result, "status": "no_margin", "code": "no_margin", "reason": "报价已达到或超过保守情景价值。"}
    if price >= available_floor:
        return {**result, "status": "stress_failed", "code": "price_advantage_lost",
                "reason": "报价达到或超过下行情景或已复算压力情景的价值。"}
    if missing_stresses:
        return {**result, "code": "stress_incomplete", "reason": "保守与下行情景的压力结果不完整，价格比较待核查。"}
    if floor_margin < ROBUST_MARGIN_PCT:
        return {**result, "status": "thin_margin", "code": "thin_margin",
                "reason": f"全部情景尚有价格空间，最低情景安全边际低于 {ROBUST_MARGIN_PCT}%。"}
    return {**result, "status": "robust_margin", "code": "robust_margin",
            "reason": f"包括下行和压力在内的最低情景安全边际达到 {ROBUST_MARGIN_PCT}%。"}


def sort_key(result):
    if result is None:
        return RANK["price_unverified"], Decimal(0)
    tier = RANK[result["status"]]
    margin = _number(result.get("stress_safety_margin_pct")) if tier < RANK["price_unverified"] else None
    return tier, -(margin or Decimal(0))
