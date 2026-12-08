"""How a company compares with its peers in about the same fiscal year (N- evidence).

The peers are the competitors the company names in its latest annual report, as an agent listed them and Python
verified (research.peers), then SIC peers nearest its revenue (edgar.industry). The saved peer set only names them:
every value here is read for each peer at the research cutoff, from filings made before it, so a later restatement
never enters a comparison.

Each peer contributes the fiscal year whose end is nearest the company's latest fiscal year end, the later one on a tie;
ends more than PERIOD_FLAG_DAYS apart are flagged. A peer whose nearest year ends more than STALE_DAYS away (one that
stopped filing, or files very late) covers another period and is listed without being compared, as is a peer with no
10-K by the cutoff (mostly foreign issuers filing 20-F under IFRS, whose figures are not in us-gaap). The income line is operating income, or pre-tax income where it is
not reported, as the Lynch classes use. Where the industry stands in its cycle is the median of the peers' own
positions: each peer's latest margin placed in its own history as the cycle records (P-) place the company's.
Revenue shares are shares of the list, which is not the industry.
"""

import json
from datetime import date
from decimal import Decimal, localcontext

from ..common import digest
from ..edgar.facts import ANNUAL_FORMS, compact_fact, filings_at
from ..edgar.filing_text import annual_text_filings
from ..edgar.sec import cutoff_time
from . import cycle
from .classification import CYCLE_YEARS, MARGIN_SOURCES, annual_rows, consecutive, revenue_series
from .growth import COST_OF_REVENUE, GROSS_PROFIT

MIN_PEERS = 3
PERIOD_FLAG_DAYS = 92
# Over a year and a month: 52/53-week years and an annual report not yet due still fall within it.
STALE_DAYS = 400
GROWTH_YEARS = 3
METRICS = {"revenue_growth": "收入 3 年复合增长", "margin": "利润率", "gross_margin": "毛利率", "asset_return": "资产回报率"}
SOURCES = {"named": "年报点名", "sic": "同 SIC"}
METHOD = (f"同行取年报点名的竞争对手和同 SIC 收入最接近的公司，数值按研究截止时点逐家读取：取期末日与公司最近财年期末最接近的一年"
          f"（相同时取较新的），相差超过 {PERIOD_FLAG_DAYS} 天的标出，超过 {STALE_DAYS} 天的（多为已停止申报）只列名单、不参与比较；"
          "截止前没有提交过 10-K 的（多为按 20-F 申报的境外发行人）也只列名单。收入 3 年复合增长；利润率为营业利润（未申报时用税前利润）÷ 收入；"
          "毛利率为毛利 ÷ 收入，未申报毛利时用收入减营业成本；资产回报率为同一利润 ÷ 期初期末平均总资产。"
          f"至少 {MIN_PEERS} 家同行有数据才比较。行业位置是各同行最近财年利润率在其自身最多 {cycle.MAX_YEARS} 个财年区间位置的中位数，"
          "按周期位置的门槛分高位、中位、低位。收入份额只是名单内的份额，名单不等于行业")


def _ratio(value):
    return None if value is None else format(value.quantize(Decimal("0.000001")), "f")


def _days(first, second):
    return (date.fromisoformat(first) - date.fromisoformat(second)).days


def _median(values):
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def _place(value):
    thresholds = cycle.THRESHOLDS
    return ("high" if value >= Decimal(thresholds["high_min_range_position"])
            else "low" if value <= Decimal(thresholds["low_max_range_position"]) else "middle")


def _first(annual, tags, end):
    return next(((tag, rows[end]) for tag in tags if end in (rows := annual.get(("us-gaap", tag), {}))), (None, None))


def company_year(connection, cik, cutoff, target_end=None):
    """One company's measures for a fiscal year: its latest, or the one whose end is nearest `target_end`."""
    rows = annual_rows(connection, cik, cutoff)
    annual, instant = rows
    revenue_tag, revenue = revenue_series(annual, CYCLE_YEARS)
    revenue = {end: row for end, row in revenue.items() if Decimal(row["value"]) > 0}
    if not revenue:
        return None
    end = max(revenue) if target_end is None else min(
        revenue, key=lambda day: (abs(_days(day, target_end)), -date.fromisoformat(day).toordinal()))
    sales = Decimal(revenue[end]["value"])
    used = [revenue[end]]
    income_tag, income = _first(annual, [tag for tag, _ in MARGIN_SOURCES], end)
    label = dict(MARGIN_SOURCES).get(income_tag)
    margin = asset_return = gross_margin = growth = None
    if income:
        used.append(income)
        margin = Decimal(income["value"]) / sales
        assets = instant.get(("us-gaap", cycle.TOTAL_ASSETS), {})
        closing, opening = assets.get(end), cycle._opening(assets, end)
        if closing and opening and (average := (Decimal(closing["value"]) + Decimal(opening["value"])) / 2) > 0:
            used += [opening, closing]
            asset_return = Decimal(income["value"]) / average
    if gross := annual.get(("us-gaap", GROSS_PROFIT), {}).get(end):
        used.append(gross)
        gross_margin = Decimal(gross["value"]) / sales
    elif (cost := _first(annual, COST_OF_REVENUE, end)[1]) is not None:
        used.append(cost)
        gross_margin = (sales - Decimal(cost["value"])) / sales
    chain = consecutive([day for day in revenue if day <= end], GROWTH_YEARS + 1)
    if len(chain) == GROWTH_YEARS + 1:
        first = revenue[chain[-1]]
        used.append(first)
        with localcontext() as context:
            context.prec = 28
            growth = (sales / Decimal(first["value"])) ** (Decimal(1) / GROWTH_YEARS) - 1
    position = cycle.positions(connection, cik, cutoff, rows)[0]
    inputs = [compact_fact(row) for row in used]
    return {
        "fiscal_year_start": revenue[end]["start"], "fiscal_year_end": end, "revenue_tag": revenue_tag, "income_tag": income_tag, "margin_label": label,
        "metrics": {"revenue": format(sales, "f"), "revenue_growth": _ratio(growth), "margin": _ratio(margin),
                    "gross_margin": _ratio(gross_margin), "asset_return": _ratio(asset_return)},
        "own_position": ({"end": position["history"][-1]["end"], "range_position": position["range_position"],
                          "position_label": position["position_label"]}
                         if position["status"] == "ok" and position["range_position"] is not None else None),
        "source": revenue[end]["filing_source"], "inputs": list(dict.fromkeys(row["id"] for row in inputs)),
        "available_at": max(row["available_at"] for row in inputs),
    }


def saved_set(connection, cik, cutoff, accession):
    """The newest peer set saved for the company by the cutoff from the annual report still latest at the cutoff."""
    for row in connection.execute("SELECT id, as_of, document FROM peer_set WHERE cik = ? AND as_of <= ? "
                                  "ORDER BY as_of DESC, id DESC", (cik, cutoff)):
        document = json.loads(row["document"])
        if document["annual"]["accession"] == accession:
            return row["id"], document
    return None, None


def _missing(cik, code, reason, **scope):
    return {"id": "N-" + digest({"cik": cik, "code": code, **scope})[:16], "label": "同行对比", "kind": "peer_comparison",
            "tier": 1, "method": METHOD, "status": "missing", "code": code, "reason": reason, "inputs": [],
            "available_at": None, **scope}


def _peer_record(cik, entry, year, target_end, *, filed_annual=True):
    record = {"label": f"同行·{entry.get('name') or entry.get('name_in_filing') or entry.get('cik')}", "kind": "peer",
              "tier": 1, "method": METHOD, "peer_cik": entry.get("cik"), "name": entry.get("name"),
              "source_kind": entry["source"], "source_label": SOURCES[entry["source"]],
              **{key: entry[key] for key in ("name_in_filing", "passage", "resolution", "sic") if entry.get(key)}}
    scope = {"cik": cik, "peer": entry.get("cik") or entry.get("name_in_filing"), "target_end": target_end}
    if entry["status"] != "synced":
        return {**record, "id": "N-" + digest({**scope, "status": entry["status"]})[:16], "status": "no_sec_data",
                "reason": entry["reason"], "inputs": [], "available_at": None}
    if year is None:
        code, reason = (("no_annual_revenue", "截止时点的 10-K 里没有可用的年度收入，或年报在截止后才申报") if filed_annual else
                        ("no_10k", "截止前没有提交过 10-K：可能是按 20-F 或 40-F 申报的境外发行人，本项目只读 10-K 的 us-gaap 数据"))
        return {**record, "id": "N-" + digest({**scope, "status": "missing", "code": code})[:16], "status": "missing",
                "code": code, "reason": reason, "inputs": [], "available_at": None}
    gap = _days(year["fiscal_year_end"], target_end)
    if abs(gap) > STALE_DAYS:
        return {**record, "id": "N-" + digest({**scope, "status": "missing", "code": "stale_period",
                                                "end": year["fiscal_year_end"]})[:16],
                "status": "missing", "code": "stale_period", "fiscal_year_end": year["fiscal_year_end"],
                "period_gap_days": gap, "inputs": [], "available_at": None,
                "reason": f"最近财年截至 {year['fiscal_year_end']}，与公司相差 {abs(gap)} 天，超过 {STALE_DAYS} 天，"
                          "不在同一时期（可能已停止申报），只列名单、不参与比较"}
    flagged = abs(gap) > PERIOD_FLAG_DAYS
    metrics = year["metrics"]
    parts = [f"截至 {year['fiscal_year_end']} 的财年收入 {Decimal(metrics['revenue']) / 1_000_000:,.1f} 百万美元"]
    parts += [f"{year['margin_label'] if key == 'margin' else METRICS[key]} {Decimal(value) * 100:.1f}%"
              for key, value in metrics.items() if key != "revenue" and value is not None]
    reason = "，".join(parts)
    if flagged:
        reason += f"；期末日与公司相差 {abs(gap)} 天，超过 {PERIOD_FLAG_DAYS} 天"
    if year["own_position"]:
        reason += f"；利润率处于自身历史的{year['own_position']['position_label']}"
    return {**record, **year, "id": "N-" + digest({**scope, "inputs": year["inputs"]})[:16], "status": "ok",
            "period_gap_days": gap, "period_flag": flagged, "reason": reason}


def _compare(metric, target, peers):
    values = [Decimal(peer["metrics"][metric]) for peer in peers if peer["metrics"].get(metric) is not None]
    result = {"metric": metric, "label": METRICS[metric], "peers": len(values), "target": target}
    if not values:
        return result
    median = _median(values)
    result.update(median=_ratio(median), low=_ratio(min(values)), high=_ratio(max(values)))
    if target is not None:
        result.update(rank=1 + sum(value > Decimal(target) for value in values), of=len(values) + 1,
                      difference=_ratio(Decimal(target) - median))
    return result


def comparison(cik, target, peers, document, peer_set_id):
    """The N- summary: the company against the peers with data, and where the industry stands in its cycle."""
    usable = [peer for peer in peers if peer["status"] == "ok"]
    counts = {kind: sum(peer["source_kind"] == kind for peer in usable) for kind in SOURCES}
    labels = sorted({peer["margin_label"] for peer in (*usable, target) if peer.get("margin_label")})
    passages = {entry["passage"] for entry in document["peers"] if entry.get("passage")}
    record = {
        "label": "同行对比", "kind": "peer_comparison", "tier": 1, "method": METHOD, "peer_set": peer_set_id,
        "fiscal_year_end": target["fiscal_year_end"], "margin_labels": labels, "peers_with_data": len(usable),
        "peers_listed": len(peers), "by_source": counts, "sic_selection": document.get("sic_selection_summary"),
        "period_flags": [peer["peer_cik"] for peer in usable if peer["period_flag"]],
        "stale_peers": [peer["peer_cik"] for peer in peers if peer.get("code") == "stale_period"],
        "passages": [passage for passage in document.get("passages", ()) if passage["id"] in passages],
        "target": {key: target[key] for key in ("metrics", "own_position", "margin_label", "income_tag")},
    }
    ids = list(dict.fromkeys([*target["inputs"], *(key for peer in usable for key in peer["inputs"])]))
    identifier = "N-" + digest({"cik": cik, "peer_set": peer_set_id, "inputs": ids})[:16]
    if len(usable) < MIN_PEERS:
        return {**record, "id": identifier, "status": "missing", "code": "insufficient_peers", "inputs": target["inputs"],
                "available_at": target["available_at"],
                "reason": f"有数据的同行只有 {len(usable)} 家，少于 {MIN_PEERS} 家，不作同行比较"}
    comparisons = {metric: _compare(metric, target["metrics"][metric], usable) for metric in METRICS}
    placed = [Decimal(peer["own_position"]["range_position"]) for peer in usable if peer["own_position"]]
    industry = None
    if len(placed) >= MIN_PEERS:
        median = _median(placed)
        industry = {"range_position": _ratio(median), "position": _place(median),
                    "position_label": cycle.POSITIONS[_place(median)], "peers": len(placed)}
    total = Decimal(target["metrics"]["revenue"]) + sum(Decimal(peer["metrics"]["revenue"]) for peer in usable)
    share = Decimal(target["metrics"]["revenue"]) / total
    margin = comparisons["margin"]
    sentences = [f"截至 {target['fiscal_year_end']} 的财年，{len(usable)} 家同行有数据（年报点名 {counts['named']} 家、"
                 f"同 SIC {counts['sic']} 家）"]
    if margin.get("median") is not None and margin["target"] is not None:
        sentences.append(f"利润率中位数 {Decimal(margin['median']) * 100:.1f}%，公司 {Decimal(margin['target']) * 100:.1f}%，"
                         f"排第 {margin['rank']}/{margin['of']}")
    if industry:
        sentences.append(f"同行利润率在各自历史区间的位置中位数 {Decimal(industry['range_position']):.2f}，"
                         f"行业处于{industry['position_label']}")
    sentences.append(f"名单内收入份额 {share * 100:.1f}%（名单不等于行业）")
    if len(labels) > 1:
        sentences.append("各家利润口径不一（" + "、".join(labels) + "）")
    if record["period_flags"]:
        sentences.append(f"{len(record['period_flags'])} 家同行的期末日与公司相差超过 {PERIOD_FLAG_DAYS} 天")
    if record["stale_peers"]:
        sentences.append(f"{len(record['stale_peers'])} 家同行最近财年与公司相差超过 {STALE_DAYS} 天，未参与比较")
    return {**record, "id": identifier, "status": "ok", "code": "compared", "comparisons": comparisons,
            "industry_position": industry, "list_revenue_share": _ratio(share), "reason": "；".join(sentences),
            "inputs": ids, "available_at": max([target["available_at"], *(peer["available_at"] for peer in usable)])}


def records(connection, cik, cutoff):
    """The N- summary first, then one record per listed peer: named competitors, then SIC peers."""
    cutoff = cutoff_time(cutoff)
    annual = annual_text_filings(filings_at(connection, cik, cutoff))
    if not annual:
        return [_missing(cik, "no_annual_report", "截止时点没有年报，无法确定同行名单")]
    accession = annual[0]["accession"]
    peer_set_id, document = saved_set(connection, cik, cutoff, accession)
    if document is None:
        return [_missing(cik, "no_peer_set", f"截止时点的最新年报（{accession}）还没有保存同行名单：先运行 peers-prepare 和 "
                                              "peers-save", annual=accession)]
    target = company_year(connection, cik, cutoff)
    if target is None:
        return [_missing(cik, "target_missing", "公司截止时点没有可用的年度收入", annual=accession)]
    peers = []
    for entry in document["peers"]:
        year = (company_year(connection, entry["cik"], cutoff, target["fiscal_year_end"])
                if entry["status"] == "synced" else None)
        filed_annual = year is not None or entry["status"] != "synced" or any(
            filing["form"] in ANNUAL_FORMS for filing in filings_at(connection, entry["cik"], cutoff))
        peers.append(_peer_record(cik, entry, year, target["fiscal_year_end"], filed_annual=filed_annual))
    return [comparison(cik, target, peers, document, peer_set_id), *peers]
