"""Assess the evidence carried by a research judgment and render a saved memo."""

import html
import re
import shlex
from decimal import Decimal
from urllib.parse import urlsplit

from .. import masters
from ..edgar.sec import cutoff_argument, cutoff_display
from ..finance.base_rates import years_label
from ..finance.classification import CLASSES as CLASS_LABELS
from ..masters import DEFAULT_MASTER
from .business_check import render_lines as business_lines
from .claims import render_claim
from .draft import DraftValidationError, evidence_ids
from .evidence import TIER_LABELS, records, tier
from .market import render_lines as market_report
from .runway import CASES as GROWTH_CASES
from .text_figures import render_figure


JUDGMENT_FIELDS = {"summary", "confidence", "thesis", "counterevidence", "falsification", "priority_gap", "change"}
QUALITY_LABELS = {"ready": "已形成有据判断", "partial": "证据有限", "legacy": "旧版底稿"}
DISCOUNT_BASIS_LABELS = {"sourced": "已核对：10 年期国债收益率加写明来源的风险溢价", "unsourced": "没有出处",
                         "risk_free_unavailable": "缺少可用的国债收益率，出处无法核对"}
MODE_LABELS = {"screen": "初筛", "moat": "护城河", "financial": "财务核查", "full": "完整研究"}
SUBSTANTIVE_COLLECTIONS = ("facts", "calculations", "passages", "capital_checks", "segment_facts")
# Collections a report can cite. Quotes, yields, the company class, the reverse DCF, the cycle position, the financial
# safety measures, the growth history, the peer comparison and the base rates are citable but never substantive support
# on their own.
DERIVED_COLLECTIONS = ("classification", "expectations", "cycle", "safety", "growth", "peers", "base_rates")
CITED_COLLECTIONS = (*SUBSTANTIVE_COLLECTIONS, "filings", "market", *DERIVED_COLLECTIONS)
LINKED_HOSTS = {"www.sec.gov", "data.sec.gov", "sec.gov", "home.treasury.gov"}


def _fields(value, fields, label, path):
    if not isinstance(value, dict) or value.keys() != fields:
        raise DraftValidationError.at(path, f"{label}字段不完整或存在未知字段")


def _nonblank(value, label, path):
    if not isinstance(value, str) or not value.strip():
        raise DraftValidationError.at(path, f"{label}需要填写具体内容")


def _pair(value, fields, label, path):
    if value is not None:
        _fields(value, set(fields), label, path)
        for field in fields:
            _nonblank(value[field], label, f"{path}.{field}")


def _references(value, fields, source_ids, substantive_ids, label, path):
    if value is None:
        return set()
    _fields(value, set(fields) | {"citations"}, label, path)
    for field in fields:
        _nonblank(value[field], label, f"{path}.{field}")
    citations = value["citations"]
    if not isinstance(citations, list) or not citations or any(
        not isinstance(citation, str) or citation not in source_ids for citation in citations
    ):
        raise DraftValidationError.at(f"{path}.citations", f"{label}需要引用本次可用证据",
                                      evidence_ids(value, "citations"))
    if not (support := set(citations) & substantive_ids):
        raise DraftValidationError.at(f"{path}.citations",
                                      f"{label}需要财务观察、已复算数据或申报原文，申报索引不足以支持判断",
                                      evidence_ids(value, "citations"))
    return support


def assess(draft, snapshot, mode, *, baseline_id=None, changed_ids=(), verified_claims=()):
    """Assess structured support separately from the model's investment status."""
    if "judgment" not in draft:
        return {"status": "legacy", "issues": []}

    judgment = draft["judgment"]
    _fields(judgment, JUDGMENT_FIELDS, "研究判断", "")
    _nonblank(judgment["summary"], "研究结论", "summary")
    if judgment["confidence"] not in ("高", "中", "低"):
        raise DraftValidationError.at("confidence", "证据把握只接受高、中、低")
    _pair(judgment["falsification"], ("condition", "review"), "证伪与复查", "falsification")
    _pair(judgment["priority_gap"], ("evidence", "reason"), "首要证据缺口", "priority_gap")

    quantitative = {
        row["id"] for collection in ("facts", "calculations", "segment_facts") for row in snapshot.get(collection, ())
        if "value" in row and not row.get("ambiguous")
    }
    passages = {row["id"] for row in snapshot.get("passages", ()) if row.get("text")}
    capital = {row["id"] for row in snapshot.get("capital_checks", ()) if not row.get("ambiguous")}
    substantive = quantitative | passages | capital
    market = {row["id"] for row in snapshot.get("market", ()) if not row.get("ambiguous")}
    eligible = substantive | market | derived_ids(snapshot) | {row["id"] for row in snapshot.get("filings", ())}
    thesis = _references(judgment["thesis"], ("text",), eligible, substantive, "核心论点", "thesis")
    counter = _references(judgment["counterevidence"], ("text",), eligible, substantive, "最强反证", "counterevidence")
    change = _references(judgment["change"], ("prior", "impact"), eligible, substantive, "新披露的影响", "change")
    if judgment["change"] is not None and baseline_id is None:
        raise DraftValidationError.at("change.prior", "新披露影响需要对应的旧底稿")

    issues = []
    index = records(snapshot)
    if not thesis:
        issues.append("缺少有据的核心论点")
    elif all(tier(index[key]) > 1 for key in thesis if key in index):
        issues.append("核心论点只有公司自行发布的材料支持，需用 SEC 申报核实")
    if not counter:
        issues.append("缺少有据的反证")
    if thesis and counter and judgment["thesis"]["text"].strip() == judgment["counterevidence"]["text"].strip():
        issues.append("反证需要指出不同的事实或解释")
    if not judgment["falsification"]:
        issues.append("缺少改变判断的条件和复查时点")
    if mode in {"full", "moat"} and not (thesis | counter) & passages:
        issues.append("核心论点与反证缺少申报原文支持")

    checked_ids = {claim[key] for claim in verified_claims for key in ("evidence_id", "comparison_id")} - {None}
    if mode in {"full", "financial"} and (not quantitative or not checked_ids & quantitative):
        issues.append("缺少已核对的定量结论")
    current_changes = set(changed_ids) & substantive
    if baseline_id is not None and changed_ids:
        if not change & current_changes:
            issues.append("未结合本次新证据说明对旧论点的影响")
        elif change & quantitative & current_changes and not change & current_changes & checked_ids:
            issues.append("新披露涉及的财务变化缺少已核对的定量结论")
    if issues and not judgment["priority_gap"]:
        issues.append("未说明最应优先补查的证据和原因")
    return {"status": "partial" if issues else "ready", "issues": issues}


def derived_ids(snapshot):
    """A company class that could be formed, and the reverse DCF, cycle, safety, growth, peer and base-rate records that
    were calculated."""
    return ({row["id"] for row in snapshot.get("classification", ()) if row["status"] != "missing"}
            | {row["id"] for kind in ("expectations", "cycle", "safety", "growth", "peers", "base_rates")
               for row in snapshot.get(kind, ()) if row["status"] == "ok"})


def _percent(value, digits=1):
    return f"{Decimal(value) * 100:.{digits}f}%"


def classification_lines(record, evidence):
    """The company's Lynch classes, the basis of each and the thresholds used."""
    if record["status"] == "missing":
        return [_cited(f"{record['reason']}。", [record["id"]], evidence)]
    thresholds = record["thresholds"]
    lines = [_cited(f"类别：{'、'.join(record['labels']) or '未归入任何类别'}。类别只用于选择估值方法，不评价企业好坏。",
                    [record["id"]], evidence)]
    lines.extend(f"- **{_text(CLASS_LABELS[key])}** {_text(text)}" for key, text in record["basis"].items())
    lines.extend(f"- **周期性未确认** {_text(text)}" for text in (record.get("notices") or {}).values())
    asset = record["metrics"].get("asset_check") or {}
    if asset.get("status") not in (None, "ok"):
        lines.append(f"- **资产型** {_text(asset['reason'])}")
    lines.append(_text(f"增长分档：稳定增长不低于 {_percent(thresholds['stalwart_min_growth'], 0)}，快速增长不低于 "
                       f"{_percent(thresholds['fast_min_growth'], 0)}；分档门槛待用 SEC 横截面校准。"))
    return lines


def cycle_lines(records, evidence, peers=()):
    """Where the latest margin and return sit in the company's own history, and the industry's from the peers."""
    lines = [_cited(f"{record['reason']}。", [record["id"]], evidence) for record in records]
    summary = next((record for record in peers if record["kind"] == "peer_comparison"), None)
    if summary and summary["status"] == "ok" and (industry := summary.get("industry_position")):
        lines.append(_cited(f"行业位置：{industry['peers']} 家同行的利润率在各自历史区间的位置中位数 "
                            f"{Decimal(industry['range_position']):.2f}，处于{industry['position_label']}。",
                            [summary["id"]], evidence))
    else:
        lines.append(_text("以上只与公司自身历史比较，行业位置待补：没有可用的同行对比。"))
    return lines


def _ratio_cell(value):
    return "—" if value is None else f"{Decimal(value) * 100:.1f}%"


def peer_lines(records, evidence):
    """The peer comparison: the summary, a table of every listed peer, and the passages that named competitors."""
    summary, peers = records[0], records[1:]
    lines = [_cited(f"{summary['reason']}。", [summary["id"]], evidence)]
    if comparisons := summary.get("comparisons"):
        lines += ["", "| 指标 | 公司 | 同行中位数 | 同行区间 | 排名 |", "| --- | --- | --- | --- | --- |"]
        for item in comparisons.values():
            rank = f"{item['rank']}/{item['of']}" if "rank" in item else "—"
            spread = (f"{_ratio_cell(item['low'])}–{_ratio_cell(item['high'])}" if item.get("low") is not None else "—")
            lines.append(f"| {_text(item['label'])} | {_ratio_cell(item['target'])} | {_ratio_cell(item.get('median'))} | "
                         f"{spread} | {rank} |")
    if peers:
        lines += ["", "| 同行 | 来源 | 财年期末 | 收入（百万美元） | 利润率 | 资产回报率 | 证据 |",
                  "| --- | --- | --- | --- | --- | --- | --- |"]
        for peer in peers:
            name = _text(peer.get("name") or peer.get("name_in_filing") or peer.get("peer_cik") or "")
            if peer["status"] != "ok":
                lines.append(f"| {name} | {_text(peer['source_label'])} | — | — | — | — | "
                             f"{_text(peer['reason'])} {_citation(peer['id'], evidence)} |")
                continue
            metrics = peer["metrics"]
            end = peer["fiscal_year_end"] + ("（期末相差超过 3 个月）" if peer["period_flag"] else "")
            lines.append(f"| {name} | {_text(peer['source_label'])} | {_text(end)} | "
                         f"{Decimal(metrics['revenue']) / 1_000_000:,.1f} | {_ratio_cell(metrics['margin'])} | "
                         f"{_ratio_cell(metrics['asset_return'])} | {_citation(peer['id'], evidence)} |")
    lines.append("")
    lines.append(_text("同行数值按研究截止时点从各家申报读取；收入份额只是名单内的份额，名单不等于行业。"))
    return lines


def _measure_lines(records, evidence):
    return [f"- **{_text(record['label'].split('·', 1)[-1])}** " + _cited(f"{record['reason']}。", [record["id"]], evidence)
            for record in records]


def safety_lines(records, evidence):
    """Graham's measures of financial safety; his figures, with the investor each was meant for, are only references."""
    lines = []
    for line, record in zip(_measure_lines(records, evidence), records):
        reference = record.get("reference")
        if record["status"] == "ok" and reference and "meets_reference" in record:
            verdict = {True: "达到", False: "未达到"}.get(record["meets_reference"], "已入库的年报不足以对照")
            line += " " + _text(f"参照（{reference['investor']}）：{reference['text']}，{verdict}。")
        lines.append(line)
    if sources := sorted({record["reference"]["source"] for record in records if record.get("reference")}):
        lines.append(_text(f"参照取自 {'；'.join(sources)}，只作对照，不作结论。"))
    return lines


def growth_lines(records, evidence):
    """The company's own growth history; it is a record of the past, not a forecast."""
    return [*_measure_lines(records, evidence), _text("以上是历史，不是预测；预测期增长取自增长区间。")]


def growth_basis_line(basis):
    """Where a valuation scenario's forecast growth comes from."""
    if basis.get("status") != "sourced":
        return _text("增长出处：没有取自 growth-runway 的增长区间")
    span = basis["range"]
    line = (f"增长出处：底稿 #{basis['memo_id']} 的增长区间 {_percent(span['low'])}–{_percent(span['high'])}，"
            f"选{GROWTH_CASES[basis['case']]} {_percent(basis['case_rate'])}；现金路径隐含年增速 "
            f"{_percent(basis['implied_growth'], 2)}（{basis['forecast_years']} 年）")
    if basis.get("boom"):
        line += f"。基期现金高于全周期正常化现金（{basis['normalized_id']}），属景气假设"
    return _text(line)


def expectation_lines(record, evidence):
    """What the verified price implies under the named scenario's discount and terminal growth."""
    if record["status"] == "price_unverified":
        return [_cited(f"价格未核实：{record['reason']}。", [record["id"]], evidence)]
    if record["status"] != "ok":
        return [_cited(f"{record['reason']}。", [record["id"]], evidence)]
    basis = DISCOUNT_BASIS_LABELS.get(record["discount_rate_basis"], "没有出处")
    lines = [
        _cited(f"价格 {Decimal(record['price']):.2f} 美元隐含情景「{record['scenario']}」预测期内现金年增长 "
               f"{_percent(record['value'])}。", [record["id"]], evidence),
        _text(f"- 设定：{record['cash_flow_type']} · 预测 {record['forecast_years']} 年 · 折现率 "
              f"{_percent(record['discount_rate'])}（{basis}）· 终值增速 {_percent(record['terminal_growth'])} · "
              f"基期现金 {Decimal(record['base_cash_flow']):,.0f} 美元"),
        f"- 基期现金的来源：{_text(record['rationale'])}",
    ]
    if record["historical_growth"] is not None:
        gap = f"，价格隐含的增速比它{'高' if Decimal(record['growth_gap']) >= 0 else '低'} " \
              f"{abs(Decimal(record['growth_gap'])) * 100:.1f} 个百分点" if record["growth_gap"] is not None else ""
        lines.append(_text(f"- 历史增长 {_percent(record['historical_growth'])}（{record['historical_basis']}）{gap}"))
    if span := record.get("growth_range"):
        position = f"，价格隐含的增速{record['range_position_label']}" if record.get("range_position_label") else ""
        lines.append(_text(f"- 增长区间：底稿 #{span['memo_id']} 低档 {_percent(span['low'])}、中档 {_percent(span['mid'])}、"
                           f"高档 {_percent(span['high'])}{position}"))
    lines.append(_text(f"- 持续期：{record['implied_years_note']}"))
    offered = record["implied_return_at_historical_growth"]
    if offered in ("below", "above"):
        lines.append(_text(f"- 按历史增速，价格隐含的回报{'低于' if offered == 'below' else '高于'}求解区间"))
    elif offered is not None:
        lines.append(_text(f"- 按历史增速走完预测期，价格隐含的年回报 {_percent(offered)}，对照情景折现率 "
                           f"{_percent(record['hurdle_rate'])}"))
    growths = record["sensitivity"]["terminal_growth"]
    lines.extend(("", "价格隐含增速的敏感性：", "",
                  "| 折现率 | " + " | ".join(f"终值增速 {_percent(value)}" for value in growths) + " |",
                  "| --- |" + " ---: |" * len(growths)))
    for row in record["sensitivity"]["rows"]:
        cells = ["—" if cell is None else {"below": "低于区间", "above": "高于区间"}.get(cell) or _percent(cell)
                 for cell in row["implied_growth"]]
        lines.append(f"| {_percent(row['discount_rate'])} | " + " | ".join(cells) + " |")
    lines.extend(("", "本节只是反向算术；预期偏高还是偏低，由研究正文结合证据判断。"))
    return lines


def base_rate_lines(record, evidence):
    """How often companies of the same size reached the growth the price implies, with the sample's limits."""
    if record["status"] != "ok":
        return [_cited(f"基准概率：{record['reason']}。", [record["id"]], evidence)]
    lines = [_cited(f"{record['reason']}。", [record["id"]], evidence)]
    if spread := record.get("distribution"):
        lines.append(_text("- 存续公司的收入复合增长：" + "、".join(
            f"P{int(Decimal(key) * 100)} {_percent(value)}" for key, value in spread.items())))
    lines.append(_text(f"- 样本：{record['version']} 版（{record['table_built_on']} 生成），"
                       f"{years_label(*record['end_years'])}结束的 {record['horizon']} 年窗口；仍在申报但读不到收入的 "
                       f"{record['revenue_unavailable']} 个窗口不计入比例"))
    lines.extend(f"- {_text(note)}" for note in record["notes"])
    return lines


def effective_status(document):
    """Preserve historical states and avoid presenting unsupported new decisions as settled."""
    draft = document["memo"]
    judgment = draft.get("judgment")
    quality = document.get("quality", {}).get("status", "legacy")
    status = draft["status"]
    if judgment and quality == "partial" and status != "无法判断":
        if status != "等待" or not (judgment["thesis"] and judgment["falsification"]):
            return "无法判断"
    return status


def _text(value):
    plain = html.escape(" ".join(str(value).split()), quote=False)
    return re.sub(r"([\\`*_\[\]#|])", r"\\\1", plain)


def _citation(identifier, evidence):
    row = evidence.get(identifier, {})
    label = row.get("label") or row.get("form") or row.get("tag") or identifier
    locator = row.get("locator")
    if locator:
        label = f"{label} · {locator}"
    url = row.get("filing_source") or row.get("source")
    if url and not re.search(r"[\s<>]", url):
        parts = urlsplit(url)
        if parts.scheme == "https" and parts.hostname in LINKED_HOSTS and not parts.username:
            return f"[{_text(label)}](<{url}>)"
    if identifier.startswith("R-") and row:
        return f"{_text(label)}（`{_text(identifier)}`）"
    return f"`{_text(identifier)}`"


def _tiers(citations, evidence):
    levels = sorted({tier(evidence[key]) for key in citations if key in evidence})
    return f"〔{'、'.join(TIER_LABELS[level] for level in levels)}〕" if levels else ""


def _cited(text, citations, evidence):
    cited = dict.fromkeys(citations)
    parts = [_text(text), *(_citation(identifier, evidence) for identifier in cited)]
    return " ".join(filter(None, (*parts, _tiers(cited, evidence))))


def _section(lines, heading, *content):
    lines.extend(("", f"## {heading}", "", *content))


def _financial_cell(value, scale=1):
    return "—" if value is None else f"{Decimal(value) / scale:,.2f}"


def _filing_links(sources):
    by_filing = {row["accession"]: row for row in sources}
    return " ".join(_citation(key, {key: {**row, "label": key}}) for key, row in by_filing.items())


def _incremental_lines(returns):
    lines = ["比较相隔三年和五年的财年端点，以税后经营利润变化除以年末投入资本变化。金额单位为亿美元。",
             "", "| 窗口 | 财年末区间 | 税后经营利润变化 | 投入资本变化 | 增量回报代理值 |",
             "| --- | --- | ---: | ---: | ---: |"]
    for years, item in returns["windows"].items():
        ends = item["fiscal_years"]
        interval = f"{ends[0]} 至 {ends[-1]}" if ends and ends[0] and ends[-1] else "待补"
        value = "待核查" if item["value"] is None else f"{Decimal(item['value']):.2f}%"
        changes = [_financial_cell(item[key], 10**8) for key in ("delta_nopat", "delta_invested_capital")]
        lines.append("| " + " | ".join([f"{years} 年", interval, *changes, value]) + " |")
    for years, item in returns["windows"].items():
        notes = [_text(flag["message"]) for flag in item["flags"]]
        if item["reason"]:
            notes.insert(0, _text(item["reason"]))
        base, latest = item["base"], item["latest"]
        if base and latest:
            prior_profit, current_profit = (_financial_cell(point["nopat"], 10**8) for point in (base, latest))
            prior_capital, current_capital = (_financial_cell(point["invested_capital"], 10**8) for point in (base, latest))
            notes.insert(0, f"税后经营利润从 {prior_profit} 变为 {current_profit} 亿美元，"
                         f"投入资本从 {prior_capital} 变为 {current_capital} 亿美元。")
        if links := _filing_links(item["sources"]):
            notes.append(links)
        if notes:
            lines.extend(("", f"**{years} 年窗口**", "", *(f"- {note}" for note in notes)))
    lines.extend(("", *(_text(item) for item in returns["limitations"])))
    return lines


ALLOCATION_COLUMNS = {
    "operating_cash_flow": "经营现金流", "productive_asset_purchases": "资产购置",
    "acquisition_cash": "收购现金", "repurchases": "回购", "dividends": "分红",
}
OTHER_ALLOCATION_METRICS = {
    "separately_tagged_business_cash": "另列业务交易款", "equity_investment_purchases": "股权投资购置",
    "stock_issuance_proceeds": "发行股份所得", "employee_stock_plan_proceeds": "员工股份计划所得",
    "debt_proceeds": "举债所得", "debt_repayments": "偿债支出",
}


def _allocation_lines(allocation, sources):
    lines = ["金额单位为亿美元。横线表示缺少可用披露。"]
    if not allocation["years"]:
        return ["截至研究日，缺少可核查的完整财年现金流。"]
    if any(year["metrics"]["productive_asset_purchases"]["value"] is not None for year in allocation["years"]):
        lines.append("资产购置按该财年的披露口径列示，涵盖维持和扩张用途。")
    lines.extend(("", "| 财年末 | " + " | ".join(ALLOCATION_COLUMNS.values()) + " |",
                  "| --- | ---: | ---: | ---: | ---: | ---: |"))
    unavailable = {"conflicting": "披露冲突", "invalid": "口径待核"}
    for year in allocation["years"]:
        items = [year["metrics"][key] for key in ALLOCATION_COLUMNS]
        values = [unavailable.get(item["status"], _financial_cell(item["value"], 10**8)) for item in items]
        lines.append("| " + " | ".join([_text(year["end"]), *values]) + " |")
    comparisons = {item["end"]: item for item in allocation["comparisons"]}
    lines.append("")
    for year in allocation["years"]:
        metrics = year["metrics"]
        source_ids = dict.fromkeys(key for item in metrics.values() for key in item["evidence_ids"])
        details = [f"{label} {_financial_cell(metrics[key]['value'], 10**8)} 亿美元"
                   for key, label in OTHER_ALLOCATION_METRICS.items() if metrics[key]["value"] is not None]
        if (shares := comparisons.get(year["end"])) and shares["change_pct"] is not None:
            details.append(f"加权平均稀释股数较 {shares['reference_end']} 财年 {Decimal(shares['change_pct']):+.2f}%")
            source_ids.update(dict.fromkeys(shares["evidence_ids"]))
        elif metrics["diluted_shares"]["value"] is not None:
            details.append(f"该年披露加权平均稀释股数 {_financial_cell(metrics['diluted_shares']['value'], 10**8)} 亿股，跨年比较待核查")
        if metrics["productive_asset_purchases"]["method"] == "PaymentsToAcquirePropertyPlantAndEquipment":
            details.append("资产购置采用固定资产现金购置口径")
        issues = [_text(item) for item in year["issues"]]
        links = _filing_links(sources[key] for key in source_ids)
        if details or issues or links:
            lines.append(f"- **{year['end']}** " + " · ".join([*details, *issues, *([links] if links else [])]))
    lines.extend(("", *(_text(item) for item in allocation["limitations"])))
    return lines


def _price_lines(assessment):
    lines = [_text(assessment["reason"])]
    if quote := assessment["quote"]:
        price = _text(f"{quote['ticker']} · {quote['price']} USD/股 · {quote['as_of']}")
        lines.append(f"- **操作方提供的报价** {price} [报价来源](<{quote['source']}>)")
    values = (("conservative_value_per_share", "保守情景"), ("downside_value_per_share", "下行情景"),
              ("stress_floor_per_share", "完整压力底线"))
    for key, label in values:
        if (value := assessment[key]) is not None:
            lines.append(f"- **{label}** {Decimal(value):.2f} USD/股")
    for key, label in (("safety_margin_pct", "保守情景安全边际"), ("stress_safety_margin_pct", "压力安全边际")):
        if (value := assessment[key]) is not None:
            lines.append(f"- **{label}** {Decimal(value):.2f}%")
    return lines


def committee_commands(cik, as_of, mode, members, *, member=None):
    """Commands that continue a committee; a member memo also gets the command that shows its raw JSON."""
    default = [key for key, master in masters.MASTERS.items() if mode in master.modes]
    chosen = "" if list(members) == default else f" --members {','.join(members)}"
    scope = f"{cik} --as-of {cutoff_argument(as_of)} --mode {mode}"
    commands = [
        ("用新披露更新委员会", f'pantheon committee-prepare {cik} --as-of "$(date +%F)" --mode {mode}{chosen}'),
        ("同一证据上重开委员会", f"pantheon committee-prepare {scope}{chosen} --revise"),
        ("查看委员会汇总", f"pantheon committee-show {scope}{chosen} --format markdown"),
    ]
    if member is not None:
        commands.append(("查看本委员底稿的原始 JSON", f"pantheon show {scope} --master {shlex.quote(member)} --backend committee"))
    if mode != "full":
        commands.append(("扩展为完整研究的委员会", commands[0][1].replace(f"--mode {mode}", "--mode full")))
    return [f"- {label}：`{command}`" for label, command in commands]


def _next_commands(document):
    """Commands that continue this memo, so readers need not reconstruct the CLI scope from JSON."""
    settings = document.get("settings", {})
    mode, backend = settings.get("mode") or "full", settings.get("backend")
    master = settings.get("master", DEFAULT_MASTER)
    if members := settings.get("committee"):
        return committee_commands(document["cik"], document["as_of"], mode, members, member=master)
    chosen = "" if master == DEFAULT_MASTER else f" --master {shlex.quote(master)}"
    cik = document["cik"]
    stem = cik if master == DEFAULT_MASTER else f"{cik}-{master}"
    scope = f"{cik} --as-of {cutoff_argument(document['as_of'])} --mode {mode}{chosen}"
    later = f'{cik} --as-of "$(date +%F)" --mode {mode}{chosen}'
    update = f"pantheon codex-prepare {later} --output prepared/{stem}-{mode}.json"
    revise = f"pantheon codex-prepare {scope} --revise --output prepared/{stem}-{mode}.json"
    flag = f" --backend {shlex.quote(backend)}" if backend and backend != "codex" else " --codex"
    commands = [("用新披露更新底稿", update), ("同一证据上修订判断", revise),
                ("查看原始 JSON 与审计数据", f"pantheon show {scope}{flag}")]
    if not document.get("valuation"):
        commands.append(("生成估值情景模板", f"pantheon scenario-template {cik} --as-of "
                                          f"{cutoff_argument(document['as_of'])} --output scenarios-{cik}.json"))
    if mode != "full":
        commands.append(("扩展为完整研究", update
                         .replace(f"--mode {mode}", "--mode full").replace(f"-{mode}.json", "-full.json")))
    return [f"- {label}：`{command}`" for label, command in commands]


def render(document):
    """Render a Markdown decision memo from current or historical SQLite documents."""
    memo = document["memo"]
    snapshot = document.get("evidence", {})
    company = snapshot.get("company", {})
    ticker = "/".join(company.get("tickers", ()))
    name = company.get("name") or f"CIK {document['cik']}"
    subject = _text(f"{name}（{ticker}）" if ticker else name)
    settings = document.get("settings", {})
    mode = settings.get("analysis_mode") or settings.get("mode")
    master = masters.of_document(document)
    quality = document.get("quality") or {"status": "legacy", "issues": []}
    evidence = {
        row["id"]: row for collection in CITED_COLLECTIONS for row in snapshot.get(collection, ())
    }

    lines = [f"# {subject} 研究底稿", ""]
    details = [f"**研究截至** {_text(cutoff_display(document['as_of']))}",f"**完成度** {QUALITY_LABELS[quality['status']]}"]
    if mode:
        details.insert(1, f"**范围** {_text(MODE_LABELS.get(mode, mode))}")
    details.insert(1, f"**大师** {_text(master.name if master else settings['master'])}")
    if members := settings.get("committee"):
        names = [masters.MASTERS[key].name if key in masters.MASTERS else key for key in members]
        details.insert(2, f"**投资委员会** {_text('、'.join(names))}")
    if monitor_job := document.get("monitor_job"):
        details.append(f"**监测待办** #{monitor_job['job_id']}")
    lines.append(" · ".join(details))
    status = f"**研究状态** {_text(effective_status(document))}"
    judgment = memo.get("judgment")
    if judgment:
        confidence = judgment["confidence"] if quality["status"] == "ready" else "低"
        status += f" · **证据把握** {_text(confidence)}"
    lines.extend(("", status))
    if judgment:
        _section(lines, "结论", _text(judgment["summary"]))
        if business := memo.get("business_check"):
            assessment = document.get("business_check_quality", {})
            ready = assessment.get("status") == "ready"
            heading = "商业快筛" if ready else "商业快筛 · 待补证"
            _section(lines, heading, *business_lines(business, cited=lambda text, ids: _cited(text, ids, evidence),
                                                    escape=_text, include_quotes=ready))
        for field, title in (("thesis", "核心论点"), ("counterevidence", "最强反证")):
            if item := judgment[field]:
                _section(lines, title, _cited(item["text"], item["citations"], evidence))
        if item := judgment["falsification"]:
            _section(lines, "证伪与复查", f"- **改变判断的条件** {_text(item['condition'])}",
                     f"- **复查时间或事件** {_text(item['review'])}")
        if item := judgment["change"]:
            _section(lines, "新披露的影响", f"- **底稿 #{document['baseline_id']} 的论点** {_text(item['prior'])}",
                     f"- **本次影响** {_cited(item['impact'], item['citations'], evidence)}")
        if item := judgment["priority_gap"]:
            _section(lines, "首要证据缺口", f"- **补查事项** {_text(item['evidence'])}",
                     f"- **为何优先** {_text(item['reason'])}")

    findings = [
        f"- **{_text(item['topic'])} · {_text(item['kind'])}** {_cited(item['text'], item['citations'], evidence)}"
        for item in memo.get("findings", ())
    ]
    if findings:
        _section(lines, "研究发现", *findings)
    claims = [
        "- " + _cited(render_claim(item), [item[key] for key in ("evidence_id", "comparison_id") if item.get(key)],
                      evidence)
        for item in document.get("verified_claims", ())
    ]
    if claims:
        _section(lines, "已核对的定量结论", *claims)
    figures = ["- " + _cited(render_figure(item, evidence.get(item["evidence_id"])), [item["evidence_id"]], evidence)
               for item in document.get("verified_text_figures", ())]
    if figures:
        _section(lines, "原文披露的数字", "以下数字逐字取自所引 SEC 正文。程序核对了摘录和数字，没有与标准化财务数据复算。",
                 "", *figures)
    for section in master.sections if master else ():
        if result := document.get(section.name):
            _section(lines, section.title, *section.render(
                result, cited=lambda text, ids: _cited(text, ids, evidence), escape=_text))
    if capital := document.get("capital_review"):
        _section(lines, "新增投入资本回报", *_incremental_lines(capital["incremental_returns"]))
        _section(lines, "资本配置", *_allocation_lines(capital["capital_allocation"], capital["allocation_sources"]))
    cited_passages = {}
    for identifier in document.get("business_check_quality", {}).get("passage_ids", ()):
        if identifier in evidence:
            cited_passages[identifier] = evidence[identifier]
    if judgment:
        for field in ("change", "thesis", "counterevidence"):
            if item := judgment[field]:
                for identifier in item["citations"]:
                    if identifier.startswith("T-") and identifier in evidence:
                        cited_passages.setdefault(identifier, evidence[identifier])
    if cited_passages:
        excerpts = [f"- {_citation(identifier, evidence)}\n\n  > {_text(row['text'])}"
                    for identifier, row in list(cited_passages.items())[:4]]
        _section(lines, "支持判断的原文摘录", *excerpts)
    if audit := document.get("evidence_audit"):
        counts = "，".join(f"{TIER_LABELS[int(level)]} {count} 条" for level, count in audit["cited"].items() if count)
        content = ["一级为 SEC 申报和政府官方数据，二级为公司自行发布的材料，三级为第三方来源。各条结论后的方括号标明所引证据的等级。",
                   "", f"本底稿引用的证据：{counts or '无'}。"]
        if audit["without_tier_one"]:
            content.append(f"缺少一级证据支持的结论：{'、'.join(audit['without_tier_one'])}。")
        _section(lines, "证据分级", *map(_text, content))
    if "evidence_review" in document:
        from .review import render_lines as review_lines

        _section(lines, "证据复核", *review_lines(document["evidence_review"], escape=_text))
    if gaps := memo.get("next_evidence"):
        _section(lines, "下一步证据", *(f"- {_text(gap)}" for gap in gaps))
    if quality["issues"]:
        _section(lines, "完成度依据", *(f"- {_text(issue)}" for issue in quality["issues"]))
    if market_lines := market_report(snapshot, escape=_text):
        _section(lines, "市场数据", *market_lines)
    for record in snapshot.get("classification", ()):
        _section(lines, "公司类别", *classification_lines(record, evidence))
    for record in snapshot.get("expectations", ()):
        _section(lines, "市场隐含预期", *expectation_lines(record, evidence))
    for record in snapshot.get("base_rates", ()):
        _section(lines, "基准概率", *base_rate_lines(record, evidence))
    if records := snapshot.get("cycle"):
        _section(lines, "公司自身的周期位置", *cycle_lines(records, evidence, snapshot.get("peers", ())))
    if records := snapshot.get("peers"):
        _section(lines, "同行对比", *peer_lines(records, evidence))
    if records := snapshot.get("safety"):
        _section(lines, "财务安全", *safety_lines(records, evidence))
    if records := snapshot.get("growth"):
        _section(lines, "增长历史", *growth_lines(records, evidence))
    if valuation_status := document.get("valuation_status"):
        valuation = document.get("valuation") or {}
        if price_assessment := valuation.get("price_assessment"):
            _section(lines, "指定情景的价格比较", *_price_lines(price_assessment))
        scenarios = []
        for item in valuation.get("scenarios", ()):
            result, currency = item["result"], _text(valuation["currency"])
            per_share = result.get("value_per_share")
            if per_share is not None:
                value = f"每股 {Decimal(per_share):.2f} {currency}"
            elif result.get("equity_value") is not None and Decimal(result["equity_value"]) <= 0:
                value = "本情景普通股权益非正"
            else:
                value = "每股价值待补"
            terminal = result.get("terminal_pv_fraction")
            if terminal is not None:
                value += f" · 终值占现值 {Decimal(terminal):.1%}"
            scenarios.append(f"- {_text(item['name'])} · {value}")
            if "growth_basis" in item:
                scenarios.append(f"  - {growth_basis_line(item['growth_basis'])}")
            if "comparison_price" in item.get("inputs", {}):
                price = Decimal(str(item["inputs"]["comparison_price"]))
                scenarios.append(f"  - 比较价 {price:.2f} {currency} · {_text(item.get('comparison_price_as_of') or '')}")
            for stress in item.get("price_stress", ()):
                stressed = stress["value_per_share"]
                text = f"每股 {Decimal(stressed):.2f} {currency}" if stressed is not None else "无法形成正的每股价值"
                if stress["price_advantage_lost"]:
                    text += "，指定情景的价格优势消失"
                scenarios.append(f"  - {_text(stress['change'])} · {text}")
        _section(lines, "估值", _text(valuation_status), *scenarios)
    _section(lines, "下一步可用命令", *_next_commands(document))
    return "\n".join(lines)
