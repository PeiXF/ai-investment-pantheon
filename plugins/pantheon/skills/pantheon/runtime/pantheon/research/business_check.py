"""Check whether a company quick screen makes its business reasoning traceable."""

import re
from unicodedata import normalize
from urllib.parse import urlsplit

from .claims import validate_qualitative_text
from .draft import DraftValidationError, evidence_ids


SECTIONS = {
    "earning": ("盈利机制", ("payer", "mechanism")),
    "repeat": ("复购或竞争优势", ("mechanism",)),
    "failure": ("现实失效路径", ("mechanism", "signal")),
}
OPEN_FIELDS = ("question", "evidence_needed", "decision_impact")
TEXT_LABELS = {"payer": "付款方", "mechanism": "因果机制", "signal": "可观察信号",
               "question": "首要待证问题", "evidence_needed": "待核对的证据", "decision_impact": "对判断的影响"}
GENERIC_TEXT = {
    "客户", "消费者", "用户", "企业客户", "市场", "投资者", "公司", "各类客户", "所有客户",
    "客户付钱", "客户购买产品", "客户付费购买产品", "公司销售商品获得收入", "销售产品和服务",
    "具有护城河", "公司有竞争优势", "客户喜欢产品", "品牌强所以客户复购", "凭借品牌优势获得复购",
    "市场竞争可能加剧", "竞争加剧影响利润", "竞争加剧影响公司经营", "市场竞争导致销售下降",
    "风险可能影响公司业绩", "宏观不佳或竞争加剧", "需要进一步核实", "有待观察", "继续观察",
    "补查公司财报和公告", "核实公司的竞争优势", "观察未来经营表现", "可能改变投资判断",
    "customer", "customers", "consumer", "consumers", "user", "users", "businesses", "companies",
    "the company has a strong brand", "competition may adversely affect business", "need more research",
}
BOILERPLATE = re.compile(
    r"\b(?:forward[- ]looking statements?|actual results (?:may|could) differ materially|"
    r"no assurance can be given|see (?:the )?risk factors|risk factors described (?:above|below))\b"
    r"|前瞻性陈述|实际结果可能存在重大差异|请参阅风险因素", re.IGNORECASE,
)
GENERIC_CLAUSES = re.compile(
    r"\b(?:face intense competition|highly competitive markets?|"
    r"competitors with (?:substantially )?greater resources|failure to compete effectively|"
    r"financial condition (?:and|or) results of operations|materially adverse effects?)\b",
    re.IGNORECASE,
)
SOURCE_CUES = {
    "earning": re.compile(
        r"\b(?:buyers?|clients?|customers?|consumers?|patients?|members?|payers?|fees?|subscriptions?|"
        r"purchas\w*|sell\w*|sold|sales|revenues?|bill\w*|charge\w*|moneti[sz]\w*|licen[cs]\w*|"
        r"lease\w*|pay\w*|reimburse\w*|contract\w*|orders?|commissions?)\b"
        r"|客户|采购|收费|订阅|销售|签约|订单|付费|支付|租金|营收|收入|佣金", re.IGNORECASE,
    ),
    "repeat": re.compile(
        r"\b(?:renew\w*|retain\w*|retention|repeat\w*|switch\w*|recurr\w*|qualif\w*|ecosystems?|"
        r"subscri\w*|installed|proprietary|patent\w*|memberships?|licen[cs]\w*|lifetime|loyalty|"
        r"integrat\w*|distribution|brands?|reputation|prefer\w*|exclusive|networks?|scale|rights?|repair\w*|"
        r"compatib\w*|cost[- ]sav\w*|low[- ]cost|lower prices?|delivery|convenien\w*)\b"
        r"|续订|续约|复购|留存|准入|认证|转换|切换|迁移|分销|品牌|规模|专利|互联|维护|使用习惯|低价|低成本|配送", re.IGNORECASE,
    ),
    "failure": re.compile(
        r"\b(?:risk\w*|compet\w*|disrupt\w*|substi\w*|alternative\w*|switch\w*|declin\w*|loss\w*|"
        r"lost|fail\w*|depend\w*|los\w*|terminat\w*|reduc\w*|fewer|concentrat\w*|restrict\w*|"
        r"pressure\w*|cancell?\w*|unable|migrat\w*|denied|advers\w*|limit\w*|replace\w*|expir\w*|discontin\w*)\b"
        r"|替代|降价|依赖|竞争|集中|终止|拒付|成本上升|下降|中断|切换|无法|缺货|冲击|流失|迁移|到期", re.IGNORECASE,
    ),
}
GENERIC_TERMS = set("a about adversely affect all also an and any are as at be been both business businesses by can "
                    "competition competitive company companies condition could factors financial for from has have if in "
                    "increase industry is it its may might materially of on operations or other our results risks "
                    "subject that the their these they this to various we were which will with would you".split())
WORDS = re.compile(r"[a-z]+(?:[-'][a-z]+)*", re.IGNORECASE)
HAN = re.compile(r"[\u3400-\u9fff]")


def _normalized(text):
    return " ".join(normalize("NFKC", text).split()).casefold()


def _plain(text):
    return re.sub(r"[^\w]+", " ", _normalized(text)).strip()


def _shape(value, fields, label, path="", ids=()):
    if not isinstance(value, dict) or value.keys() != set(fields):
        raise DraftValidationError.at(path, f"{label}字段不完整或存在未知字段", ids)


def _text(value, label, path, ids=(), *, maximum=600):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise DraftValidationError.at(path, f"{label}需要填写具体文字或将整项留空", ids)
    return value.strip()


def _qualitative(value, label, path, ids=()):
    value = _text(value, label, path, ids)
    try:
        validate_qualitative_text(value)
    except ValueError as error:
        raise DraftValidationError.at(path, str(error), ids) from None
    return value


def _specific(value, field):
    if _plain(value) in GENERIC_TEXT:
        return False
    minimum = 2 if field == "payer" else 7
    if len(HAN.findall(value)) >= minimum:
        return True
    words = set(WORDS.findall(value.lower())) - GENERIC_TERMS
    return bool(words) if field == "payer" else len(words) >= 3


def _informative(quote, section):
    if BOILERPLATE.search(quote):
        return False
    body = GENERIC_CLAUSES.sub("", quote)
    words = set(WORDS.findall(body.lower())) - GENERIC_TERMS
    return (len(HAN.findall(body)) >= 10 or len(words) >= 4) and bool(SOURCE_CUES[section].search(body))


def _sec_passage(row):
    parts = urlsplit(row.get("source", ""))
    return (parts.scheme == "https" and parts.netloc == "www.sec.gov"
            and parts.path.startswith("/Archives/edgar/data/") and not parts.query and bool(row.get("text")))


def _index(snapshot, collection, prefix):
    return {row["id"]: row for row in snapshot.get(collection, ())
            if row["id"].startswith(prefix) and not row.get("ambiguous")}


def _anchor(entry, section, label, passages, issues):
    anchor = entry["anchor"]
    if anchor is None:
        issues.append(f"{label}缺少支持本项的 SEC 正文摘录")
        return None
    path = f"{section}.anchor"
    ids = evidence_ids(anchor, "evidence_id")
    _shape(anchor, ("evidence_id", "quote"), f"{label}原文锚点", path, ids)
    identifier = anchor["evidence_id"]
    if not isinstance(identifier, str) or identifier not in passages or identifier not in entry["citations"]:
        raise DraftValidationError.at(f"{path}.evidence_id", f"{label}原文锚点须对应本项引用的本次 SEC 正文", ids)
    quote = _text(anchor["quote"], f"{label}原文摘录", f"{path}.quote", ids, maximum=400)
    passage = passages[identifier]
    if not _sec_passage(passage) or _normalized(quote) not in _normalized(passage["text"]):
        issues.append(f"{label}的摘录无法在所引 SEC 正文定位")
    elif not _informative(quote, section):
        issues.append(f"{label}的原文摘录过于笼统，需引用与机制对应的披露")
    else:
        return identifier, _normalized(quote)
    return None


def assess(check, snapshot):
    """Validate the document and report gaps that must keep it out of deep research."""
    if check is None:
        return {"status": "legacy", "issues": [], "passage_ids": []}

    _shape(check, (*SECTIONS, "open_question"), "经营快筛")
    passages = _index(snapshot, "passages", "T-")
    eligible = (passages.keys() | _index(snapshot, "facts", "O-").keys()
                | _index(snapshot, "calculations", "C-").keys())
    issues, anchors, mechanisms = [], {}, {}
    for key, (label, fields) in SECTIONS.items():
        entry = check[key]
        if entry is None:
            issues.append(f"缺少{label}")
            continue
        ids = evidence_ids(entry, "citations")
        _shape(entry, (*fields, "citations", "anchor"), label, key, ids)
        for field in fields:
            name = TEXT_LABELS[field]
            value = _qualitative(entry[field], f"{label}的{name}", f"{key}.{field}", ids)
            if not _specific(value, field):
                issues.append(f"{label}的{name}过于笼统")
        citations = entry["citations"]
        if (not isinstance(citations, list) or len(citations) > 8
                or any(not isinstance(identifier, str) or identifier not in eligible for identifier in citations)):
            raise DraftValidationError.at(f"{key}.citations", f"{label}须使用本次无冲突的原文、财务观察或可复算证据", ids)
        if support := _anchor(entry, key, label, passages, issues):
            anchors[key] = support
        mechanisms[key] = _plain(entry["mechanism"])

    if "failure" in anchors:
        _, failure_quote = anchors["failure"]
        if any(failure_quote in quote or quote in failure_quote for key, (_, quote) in anchors.items() if key != "failure"):
            issues.append("失效路径需要独立于正面机制的原文线索")
    if len(set(mechanisms.values())) != len(mechanisms):
        issues.append("盈利、复购与失效路径需要解释各自的机制")

    question = check["open_question"]
    if question is None:
        issues.append("缺少会改变研究取舍的首要待证问题")
    else:
        _shape(question, OPEN_FIELDS, "首要待证问题", "open_question")
        for key in OPEN_FIELDS:
            label = TEXT_LABELS[key]
            value = _qualitative(question[key], label, f"open_question.{key}")
            if not _specific(value, key):
                issues.append(f"{label}过于笼统")

    return {"status": "partial" if issues else "ready", "issues": issues,
            "passage_ids": list(dict.fromkeys(identifier for identifier, _ in anchors.values()))}


def render_lines(check, *, cited, escape, include_quotes=False):
    """Return compact Markdown lines using the report's own citation and escaping helpers."""
    if check is None:
        return []
    lines = []
    labels = {"earning": "谁付钱、公司怎样赚钱", "repeat": "为什么复购或选择它", "failure": "什么会使生意失效"}
    for key, title in labels.items():
        item = check[key]
        if item is None:
            continue
        payer = f"{escape(item['payer'])}。" if key == "earning" else ""
        lines.append(f"- **{title}** {payer}{cited(item['mechanism'], item['citations'])}")
        if include_quotes and (anchor := item["anchor"]):
            lines.append(f"  - **SEC 原文** {cited(anchor['quote'], [anchor['evidence_id']])}")
        if key == "failure":
            lines.append(f"  - **观察信号** {escape(item['signal'])}")
    if item := check["open_question"]:
        lines.append(f"- **首要待证问题** {escape(item['question'])}")
        lines.append(f"  - **查什么** {escape(item['evidence_needed'])}")
        lines.append(f"  - **将如何改变判断** {escape(item['decision_impact'])}")
    return lines
