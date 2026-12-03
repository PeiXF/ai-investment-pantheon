"""Market evidence for research with a scenario file: a licensed quote (Q-) and the 10-year Treasury yield (Y-)."""

from ..edgar import treasury
from ..edgar.sec import cutoff_time
from ..finance.price_priority import MAX_QUOTE_AGE_DAYS, quote_age_days

COLLECTION = "market"
QUOTE_STATES = {"verified": "已核实", "stale": "已过期", "unlicensed": "缺少数据授权", "missing": "未提供"}
RATE_STATES = {"ok": "可用", "stale": "已过期", "missing": "未同步"}
INSTRUCTIONS = f"""
evidence.market 是市场数据，evidence.market_status 说明它们是否可用。Q- 是操作方提供、记录了数据授权的第三方报价，属三级证据，单位是美元每股。Y- 是美国财政部公布的 10 年期国债平价收益率，属一级证据，单位是百分比。
报价早于研究截止超过 {MAX_QUOTE_AGE_DAYS} 天、缺少数据授权或未提供时，凡涉及价格的结论写“价格未核实”，不判断价格是否有吸引力；企业质量部分照常判断。ambiguous=true 的 Q-、Y- 条目已过期，不能引用。
报价和国债收益率只说明价格和机会成本，核心论点和反证仍须引用财务观察、复算数据或申报原文。
"""


def quote_record(quote, cutoff):
    """A normalized quote that records its license, as tier-3 evidence that expires after the age limit."""
    age = quote_age_days(quote, cutoff)
    stale = age > MAX_QUOTE_AGE_DAYS
    return {
        "id": f"Q-{quote['ticker']}-{quote['as_of'][:10]}", "label": "报价", "kind": "quote",
        "cik": quote["cik"], "ticker": quote["ticker"], "currency": quote["currency"], "value": quote["price"],
        "unit": "USD/shares", "quote_kind": quote["kind"], "as_of": quote["as_of"],
        "method": "操作方提供并记录数据授权的第三方行情", "status": "stale" if stale else "ok",
        "code": "stale_quote" if stale else "verified_quote",
        "reason": (f"报价早于研究截止 {age} 天，超过 {MAX_QUOTE_AGE_DAYS} 天上限，价格相关结论写价格未核实"
                   if stale else f"报价早于研究截止 {age} 天，在 {MAX_QUOTE_AGE_DAYS} 天上限内"),
        "age_days": age, "max_age_days": MAX_QUOTE_AGE_DAYS, "ambiguous": stale,
        "available_at": cutoff_time(quote["as_of"]), "source": quote["source"], "license": quote["license"],
        "tier": 3,
    }


def evidence(connection, valuation, cutoff):
    """Market records and their status; the quote comes from the scenario file, the yield from the database."""
    records = []
    quote = (valuation or {}).get("quote")
    if quote is None:
        quote_state = "missing"
    elif not quote.get("license"):
        quote_state = "unlicensed"
    else:
        record = quote_record(quote, cutoff)
        records.append(record)
        quote_state = "verified" if record["status"] == "ok" else "stale"
    rate = treasury.ten_year(connection, cutoff)
    if rate is not None:
        records.append(rate)
    return records, {"quote": quote_state, "treasury_10y": rate["status"] if rate else "missing"}


def verified_quote(evidence_package):
    """The quote that later skills may rely on: licensed and within the age limit."""
    return next((row for row in evidence_package.get(COLLECTION, ())
                 if row["id"].startswith("Q-") and row["status"] == "ok"), None)


def usable_rate(evidence_package):
    """The 10-year yield that may source a discount rate: published by the cutoff and within the age limit."""
    return next((row for row in evidence_package.get(COLLECTION, ())
                 if row["id"].startswith("Y-") and row["status"] == "ok"), None)


def render_lines(evidence_package, *, escape):
    """Market data and its usability, for the memo report."""
    status = evidence_package.get("market_status")
    if status is None:
        return []
    lines = [escape(f"报价：{QUOTE_STATES[status['quote']]}；10 年期国债收益率：{RATE_STATES[status['treasury_10y']]}。")]
    for row in evidence_package.get(COLLECTION, ()):
        if row["id"].startswith("Q-"):
            text = f"{row['ticker']} · {row['value']} USD/股 · {row['as_of']} · {row['reason']} · 数据授权：{row['license']}"
        else:
            text = f"{row['date']} · {row['value']}% · {row['reason']}"
        lines.append(f"- **{escape(row['label'])}** {escape(text)} `{escape(row['id'])}`")
    if status["quote"] != "verified":
        lines.append(escape("价格未核实：涉及价格的结论不据此判断。"))
    return lines
