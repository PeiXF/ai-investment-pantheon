"""Assess the evidence carried by a research judgment and render a saved memo."""

import html
import re
import shlex
from decimal import Decimal
from urllib.parse import urlsplit

from ..edgar.sec import cutoff_argument, cutoff_display
from .business_check import render_lines as business_lines
from .claims import render_claim
from .draft import DraftValidationError, evidence_ids
from .text_figures import render_figure


JUDGMENT_FIELDS = {"summary", "confidence", "thesis", "counterevidence", "falsification", "priority_gap", "change"}
QUALITY_LABELS = {"ready": "已形成有据判断", "partial": "证据有限", "legacy": "旧版底稿"}
MODE_LABELS = {"screen": "初筛", "moat": "护城河", "financial": "财务核查", "full": "完整研究"}
SUBSTANTIVE_COLLECTIONS = ("facts", "calculations", "passages", "capital_checks", "segment_facts")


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
    eligible = substantive | {row["id"] for row in snapshot.get("filings", ())}
    thesis = _references(judgment["thesis"], ("text",), eligible, substantive, "核心论点", "thesis")
    counter = _references(judgment["counterevidence"], ("text",), eligible, substantive, "最强反证", "counterevidence")
    change = _references(judgment["change"], ("prior", "impact"), eligible, substantive, "新披露的影响", "change")
    if judgment["change"] is not None and baseline_id is None:
        raise DraftValidationError.at("change.prior", "新披露影响需要对应的旧底稿")

    issues = []
    if not thesis:
        issues.append("缺少有据的核心论点")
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
        if parts.scheme == "https" and parts.hostname in {"www.sec.gov", "data.sec.gov", "sec.gov"} and not parts.username:
            return f"[{_text(label)}](<{url}>)"
    if identifier.startswith("R-") and row:
        return f"{_text(label)}（`{_text(identifier)}`）"
    return f"`{_text(identifier)}`"


def _cited(text, citations, evidence):
    return " ".join([_text(text), *(_citation(identifier, evidence) for identifier in dict.fromkeys(citations))])


def _section(lines, heading, *content):
    lines.extend(("", f"## {heading}", "", *content))


def _cash_lines(cash, evidence):
    lines = [_text(cash["status"]), "",
             "本底稿以报告净利润加折旧摊销，经有据调整后扣除维护投入和增量营运资金。"
             f" [伯克希尔 1986 年致股东信](<{cash['method_source']}>)"]
    if bridge := cash.get("historical_cash_bridge"):
        value = (f"{bridge['start']} 至 {bridge['end']}，历史经营现金流减披露购置支出"
                 f"为 {Decimal(bridge['value']):,f} USD。")
        lines.extend(("", _cited(value, [bridge["evidence_id"]], evidence)))
    lines.append("")
    labels = {"net_income": "报告净利润", "depreciation": "报告折旧摊销"}
    for title, basis in (("正常基期", cash["basis"]), ("历史低盈利基期", cash["low_basis"])):
        for field, label in labels.items():
            if item := basis and basis.get(field):
                text = f"{title} {item['start']} 至 {item['end']} {label} {Decimal(item['value']):,f} USD"
                lines.append("- " + _cited(text, [item["evidence_id"]], evidence))
        for item in basis["adjustments"] if basis else ():
            text = f"{title}税后调整 {Decimal(item['signed_adjustment']):+,f} USD。{item['reason']}"
            lines.append("- " + _cited(text, [item["evidence_id"], *item["citations"]], evidence))
    if shares := cash["shares"]:
        share_label = {"weighted_average_diluted": "加权平均稀释股数", "weighted_average_basic": "加权平均基本股数",
                       "fiscal_year_end_common_shares": "财年末普通股数"}[shares["basis_kind"]]
        share_period = f"{shares['start']} 至 {shares['end']}" if shares["start"] else shares["end"]
        label = f"{share_period} {share_label} {Decimal(shares['value']):,f} 股"
        lines.append("- " + _cited(label, [shares["evidence_id"]], evidence))
    for key, title in (("maintenance_capex", "维护投入"), ("working_capital", "增量营运资金")):
        if assumption := cash["assumptions"].get(key):
            text = (f"正常 {Decimal(assumption['normal']):,f} USD，压力 {Decimal(assumption['low']):,f} USD。"
                    f"{assumption['rationale']}")
            lines.append(f"- **{title}假设** {_cited(text, assumption['citations'], evidence)}")
    if cash["missing"]:
        return [*lines, "", *(f"- 待核查 {_text(item)}" for item in cash["missing"])]
    lines.extend(("", "两种情景使用同一股数分母。",
                  "", "| 情景 | 盈利基期 | 扣减前现金 | 维护投入 | 增量营运资金 | 股东盈余 | 每股 |",
                  "| --- | --- | ---: | ---: | ---: | ---: | ---: |"))
    for case in ("normal", "low"):
        scenario = cash["scenarios"][case]
        label = "正常假设" if case == "normal" else (
            "历史低盈利基期" if scenario["basis_kind"] == "historical_low_annual_anchor" else "同一盈利基期的投入压力"
        )
        period = f"{scenario['earnings_period_start']} 至 {scenario['earnings_period_end']}"
        amounts = [f"{Decimal(scenario[key]):,.2f}" for key in ("before_required_reinvestment", "maintenance_capex",
                                                               "working_capital", "owner_earnings", "per_share")]
        lines.append("| " + " | ".join([label, period, *amounts]) + " |")
    lines.extend(("", *(_text(item) for item in cash["limitations"])))
    return lines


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


def _next_commands(document):
    """Commands that continue this memo, so readers need not reconstruct the CLI scope from JSON."""
    settings = document.get("settings", {})
    mode, backend = settings.get("mode") or "full", settings.get("backend")
    cik = document["cik"]
    scope = f"{cik} --as-of {cutoff_argument(document['as_of'])} --mode {mode}"
    later = f'{cik} --as-of "$(date +%F)" --mode {mode}'
    update = f"pantheon codex-prepare {later} --output prepared/{cik}-{mode}.json"
    revise = f"pantheon codex-prepare {scope} --revise --output prepared/{cik}-{mode}.json"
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
    quality = document.get("quality") or {"status": "legacy", "issues": []}
    evidence = {
        row["id"]: row for collection in (*SUBSTANTIVE_COLLECTIONS, "filings") for row in snapshot.get(collection, ())
    }

    lines = [f"# {subject} 研究底稿", ""]
    details = [f"**研究截至** {_text(cutoff_display(document['as_of']))}",f"**完成度** {QUALITY_LABELS[quality['status']]}"]
    if mode:
        details.insert(1, f"**范围** {_text(MODE_LABELS.get(mode, mode))}")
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
    if cash := document.get("owner_earnings"):
        _section(lines, "股东盈余", *_cash_lines(cash, evidence))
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
    if gaps := memo.get("next_evidence"):
        _section(lines, "下一步证据", *(f"- {_text(gap)}" for gap in gaps))
    if quality["issues"]:
        _section(lines, "完成度依据", *(f"- {_text(issue)}" for issue in quality["issues"]))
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
