"""Compare selected uses of cash and diluted shares in annual SEC disclosures."""

from collections import defaultdict
from datetime import date
from decimal import Decimal, localcontext

from ..edgar.facts import CAPEX_FORMULAS, CFO

ANNUAL_FORMS = {"10-K", "10-K/A"}
DILUTED_SHARES = "WeightedAverageNumberOfDilutedSharesOutstanding"
METRICS = {
    "operating_cash_flow": (CFO,),
    "productive_asset_purchases": tuple(CAPEX_FORMULAS),
    "acquisition_cash": ("PaymentsToAcquireBusinessesNetOfCashAcquired",),
    "separately_tagged_business_cash": ("PaymentsToAcquireBusinessTwoNetOfCashAcquired",),
    "equity_investment_purchases": ("PaymentsToAcquireEquitySecuritiesFvNi",),
    "repurchases": ("PaymentsForRepurchaseOfCommonStock",),
    "dividends": ("PaymentsOfDividends", "PaymentsOfDividendsCommonStock"),
    "stock_issuance_proceeds": ("ProceedsFromIssuanceOfCommonStock",),
    "employee_stock_plan_proceeds": ("ProceedsFromStockPlans",),
    "debt_proceeds": ("ProceedsFromIssuanceOfDebt", "ProceedsFromDebtNetOfIssuanceCosts",
                      "ProceedsFromIssuanceOfLongTermDebt"),
    "debt_repayments": ("RepaymentsOfDebt", "RepaymentsOfLongTermDebt", "RepaymentsOfConvertibleDebt"),
    "diluted_shares": (DILUTED_SHARES,),
}
CAPITAL_ALLOCATION_TAGS = frozenset(tag for tags in METRICS.values() for tag in tags)
CORE_METRICS = {"operating_cash_flow", "productive_asset_purchases", "acquisition_cash", "repurchases", "diluted_shares"}


def _full_year(start, end):
    return bool(start) and 350 <= (date.fromisoformat(end) - date.fromisoformat(start)).days + 1 <= 380


def _ids(rows):
    return sorted({row["id"] for row in rows})


def _format(value):
    text = format(value, "f") if value else "0"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _tied(first, second):
    return bool(first["available_at"] == second["available_at"] or (
        first.get("filed") and first["filed"] == second.get("filed")
        and (not first.get("accepted_at") or not second.get("accepted_at"))
    ))


def _metric(tags, own_rows, newer_rows=(), *, share=False):
    unit = "shares" if share else "USD"
    for tag in tags:
        selected = own_rows.get(tag, ())
        if not selected:
            continue
        result = {"value": None, "unit": unit, "method": tag, "status": "conflicting", "evidence_ids": _ids(selected)}
        amounts = {Decimal(row["value"]) for row in selected}
        if len(amounts) != 1 or any(row.get("ambiguous") for row in selected):
            return result
        amount, = amounts
        conflicting = [row for period in newer_rows for row in period.get(tag, ()) if Decimal(row["value"]) != amount]
        if conflicting:
            return {**result, "evidence_ids": _ids((*selected, *conflicting))}
        if (share and amount <= 0) or (tag != CFO and amount < 0):
            return {**result, "status": "invalid"}
        return {**result, "value": _format(amount), "status": "ok"}
    return {"value": None, "unit": unit, "method": None, "status": "missing", "evidence_ids": []}


def _cash_bridge(metrics):
    cfo, purchases = (metrics[name] for name in ("operating_cash_flow", "productive_asset_purchases"))
    if cfo["status"] != "ok" or purchases["status"] != "ok":
        return {"value": None, "unit": "USD", "method": None, "status": "missing", "evidence_ids": []}
    with localcontext() as context:
        context.prec = 220
        amount = Decimal(cfo["value"]) - Decimal(purchases["value"])
    return {"value": _format(amount), "unit": "USD", "method": "operating_cash_flow_minus_disclosed_asset_purchases",
            "status": "ok", "evidence_ids": [*cfo["evidence_ids"], *purchases["evidence_ids"]]}


def _year(end, periods, filings):
    # A 10-K/A without a cash-flow statement may add conflicting data, but cannot supply the rest of the statement.
    candidates = sorted(periods, key=lambda key: (filings[key[0]]["available_at"], key), reverse=True)
    selected = next((key for key in candidates if CFO in periods[key]), candidates[0] if candidates else None)
    if selected is None:
        metrics = {name: _metric(tags, {}, share=name == "diluted_shares") for name, tags in METRICS.items()}
        metrics["cash_after_asset_purchases"] = _cash_bridge(metrics)
        return {"start": None, "end": end, "accession": None, "metrics": metrics, "issues": ["缺少可核对的完整财年现金流量表。"]}
    accession, start = selected
    filing = filings[accession]
    newer = [(key, periods[key]) for key in candidates if key != selected and (
        filings[key[0]]["available_at"] > filing["available_at"] or _tied(filings[key[0]], filing)
    )]
    cash_starts_conflict = _ids(row for key, rows in newer if key[1] != start for row in rows.get(CFO, ()))
    aligned = [rows for key, rows in newer if key[1] == start]
    metrics = {name: _metric(tags, periods[selected], aligned, share=name == "diluted_shares")
               for name, tags in METRICS.items()}
    issues = []
    if cash_starts_conflict:
        issues.append("同期年报存在不同的全年起点，暂不对比。")
        for metric in metrics.values():
            if metric["status"] == "ok":
                metric.update(value=None, status="conflicting")
        metrics["operating_cash_flow"]["evidence_ids"].extend(cash_starts_conflict)
    if metrics["operating_cash_flow"]["status"] == "missing":
        issues.append("缺少同份年报经营现金流，已保留可核对的单项。")
    metrics["cash_after_asset_purchases"] = _cash_bridge(metrics)
    return {"start": start, "end": end, "accession": accession, "metrics": metrics, "issues": issues}


def _share_change(current, previous, periods, filings):
    origin = current["metrics"]["diluted_shares"]
    result = {"start": current["start"], "end": current["end"], "reference_start": None,
              "reference_end": previous["end"], "accession": current["accession"], "unit": "shares", "prior": None,
              "current": origin["value"], "change_pct": None, "status": "missing", "evidence_ids": origin["evidence_ids"],
              "reason": "缺少同一份年报中的相邻可比财年加权平均稀释股数。"}
    if origin["status"] != "ok":
        return {**result, "status": origin["status"]}
    if (date.fromisoformat(current["start"]) - date.fromisoformat(previous["end"])).days != 1:
        return result
    current_periods, previous_periods = periods[current["end"]], periods[previous["end"]]
    comparable = defaultdict(list)
    for (accession, start), rows in previous_periods.items():
        if DILUTED_SHARES in rows:
            comparable[accession].append((start, rows))
    matching_reports = [(filings[accession]["available_at"], accession, rows) for (accession, start), rows in current_periods.items()
                        if start == current["start"] and accession in comparable and DILUTED_SHARES in rows]
    for _, accession, rows in sorted(matching_reports, reverse=True):
        observed = _metric((DILUTED_SHARES,), rows, share=True)
        if observed["status"] != "ok" or observed["value"] != origin["value"]:
            continue
        return _compare_shares({**result, "accession": accession, "evidence_ids": observed["evidence_ids"]},
                               comparable[accession], observed)
    return result


def _compare_shares(result, comparative, origin):
    if len(comparative) > 1:
        return {**result, "status": "conflicting", "reason": "前期股数的全年起点不唯一。",
                "evidence_ids": [*result["evidence_ids"], *_ids(row for _, rows in comparative for row in rows[DILUTED_SHARES])]}
    (start, rows), = comparative
    baseline = _metric((DILUTED_SHARES,), rows, share=True)
    evidence_ids = [*baseline["evidence_ids"], *origin["evidence_ids"]]
    if baseline["status"] != "ok":
        return {**result, "reference_start": start, "status": baseline["status"], "evidence_ids": evidence_ids}
    with localcontext() as context:
        context.prec = 220
        change = round((Decimal(origin["value"]) / Decimal(baseline["value"]) - 1) * 100, 6)
    return {**result, "reference_start": start, "prior": baseline["value"], "change_pct": _format(change),
            "status": "ok", "reason": None, "evidence_ids": evidence_ids}


def calculate(facts, filings):
    """Choose coherent annual observations from one issuer's point-in-time evidence."""
    annual_filings = {row["accession"]: row for row in filings if row["form"] in ANNUAL_FORMS and row["period_end"]}
    ends = sorted({row["period_end"] for row in annual_filings.values()}, reverse=True)[:5]
    periods = {end: defaultdict(lambda: defaultdict(list)) for end in ends}
    for row in facts:
        tag, accession, start, end = (row[key] for key in ("tag", "accession", "start", "end"))
        filing = annual_filings.get(accession)
        if (end in periods and filing and end <= filing["period_end"] and row["kind"] == "annual"
                and row["taxonomy"] == "us-gaap" and tag in CAPITAL_ALLOCATION_TAGS and _full_year(start, end)
                and row["unit"] == ("shares" if tag == DILUTED_SHARES else "USD")):
            periods[end][(accession, start)][tag].append(row)
    years = [_year(end, periods[end], annual_filings) for end in ends]
    comparisons = [_share_change(current, previous, periods, annual_filings) for current, previous in zip(years, years[1:])]
    evidence_ids = sorted({item for year in years for metric in year["metrics"].values() for item in metric["evidence_ids"]}
                          | {item for comparison in comparisons for item in comparison["evidence_ids"]})
    status = "insufficient"
    if any(metric["status"] == "ok" for year in years for metric in year["metrics"].values()):
        covered = len(years) >= 3 and all(year["metrics"][name]["status"] == "ok" for year in years for name in CORE_METRICS)
        status = "ready" if covered else "mixed"
    return {"status": status, "years": years, "comparisons": comparisons, "evidence_ids": evidence_ids, "limitations": [
        "购置支出是披露的资产投入总额，维护与增长用途仍需核查。",
        "单列的业务付款、权益证券、发行和债务口径可能不同或重叠，各行分别核对。",
        "回购现金与股数变动同时查看。股数还受发行、股权激励以及稀释口径影响。",
        "回购价格与内在价值、并购整合回报及未纳入现金流的义务仍需单独核查。",
    ]}
