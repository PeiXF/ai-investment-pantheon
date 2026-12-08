"""The draft sections Howard Marks's method adds: what the price has priced in, the asymmetry of outcomes and where
the company stands in its cycle.

Python checks what each section may rest on. The asymmetry cites the S- financial safety measures whenever they are
available, because whether a company survives the bad case is the first half of the downside. A judgment of the price needs a reverse DCF solved from a verified quote
(X-); without one, priced_in is null, the report says the price is unverified, and the asymmetry stays undecided. The
cycle position cites a placed P- record and must agree with the position of one it cites. Every section also cites
financial observations, calculations or filing text, because the derived records only summarize them. When a peer
comparison (N-) places the industry in its cycle, the cycle position cites it as well.
"""

from .claims import validate_qualitative_text
from .draft import DraftValidationError, evidence_ids

SUBSTANTIVE = ("O-", "C-", "D-", "T-", "R-")
PRICED_IN = ("过度乐观", "大致合理", "过度悲观", "无法判断")
ASYMMETRY = ("有利", "大致对称", "不利", "无法判断")
POSITIONS = ("高位", "中位", "低位", "无波动", "无法判断")
UNDECIDED = "无法判断"

PRICED_IN_INSTRUCTIONS = """priced_in 回答：价格已经反映了什么预期，与证据相比偏乐观还是偏悲观。格式为 {"text": "价格隐含的预期与证据的对照", "verdict": "过度乐观、大致合理、过度悲观或无法判断", "citations": ["实际证据 ID"]}。citations 须含 evidence.expectations 中 status 为 ok 的 X- 反向 DCF，并至少引用一条财务观察、计算或正文证据作对照。没有已核实报价或反向 DCF 时填 null，报告写价格未核实，底稿完成度为证据有限。
"""
ASYMMETRY_INSTRUCTIONS = """asymmetry 回答：最可能的下行路径和损失来源是什么，上行来自哪里，两边是否不对称。格式为 {"downside": "最可能的永久损失路径及来源", "upside": "上行来源", "verdict": "有利、大致对称、不利或无法判断", "citations": ["实际证据 ID"]}。有利指下行有限而上行可观。evidence.safety 有 status 为 ok 的 S- 财务安全指标时，citations 须至少引用一条，作为企业能否撑过坏情况的依据；另至少引用一条财务观察、计算或正文证据，例如风险因素、债务到期和现金流。没有已核实报价时无法判断上下行相对价格是否不对称，verdict 填无法判断。证据不足时填 null，并在首要缺口说明需要补查的资料。
"""
CYCLE_INSTRUCTIONS = """cycle_position 回答：公司的利润率和回报率处在自身历史区间的什么位置，这对判断意味着什么。格式为 {"text": "所处位置及其含义", "position": "高位、中位、低位、无波动或无法判断", "citations": ["实际证据 ID"]}。citations 须含 evidence.cycle 中 kind 为 cycle_position、status 为 ok 的 P- 条目，并至少引用一条财务观察、计算或正文证据说明原因；position 须与所引某条周期位置的 position_label 一致，两条位置不同时写明取哪条及理由。全周期正常化现金（kind 为 cycle_normalized）可一并引用，它不带位置。evidence.peers 有 status 为 ok 且带 industry_position 的同行对比（N-）时，citations 须含这条，text 写明行业处在什么位置、公司与行业是否同步；没有时 text 写“行业位置待补”。没有 status 为 ok 的 P- 时填 null。
"""


def _usable(evidence_by_id, prefix, kind=None):
    return {key for key, row in evidence_by_id.items()
            if key.startswith(prefix) and row.get("status") == "ok" and not row.get("ambiguous")
            and (kind is None or row.get("kind") == kind)}


def _verified_quote(evidence_by_id):
    return bool(_usable(evidence_by_id, "Q-"))


def _text(path, value, title, ids):
    if not isinstance(value, str) or not value.strip():
        raise DraftValidationError.at(path, f"{title}需要填写具体内容", ids)
    try:
        validate_qualitative_text(value)
    except ValueError as error:
        raise DraftValidationError.at(path, str(error), ids) from None


def _shape(value, fields, title):
    ids = evidence_ids(value, "citations")
    if not isinstance(value, dict) or value.keys() != set(fields):
        raise DraftValidationError.at("", f"{title}需要 {'、'.join(fields)} 字段", ids)
    return ids


def _citations(value, evidence_by_id, title, ids, *, required=None, label=None):
    """Cited IDs that exist and are unambiguous, including substantive support and, if given, one of `required`."""
    citations = value["citations"]
    if (not isinstance(citations, list) or not citations
            or not all(isinstance(key, str) and key in evidence_by_id and not evidence_by_id[key].get("ambiguous")
                       for key in citations)):
        raise DraftValidationError.at("citations", f"{title}需要引用本次可用的证据", ids)
    if required is not None and not set(citations) & required:
        raise DraftValidationError.at("citations", f"{title}需要引用{label}", ids)
    if not any(key.startswith(SUBSTANTIVE) for key in citations):
        raise DraftValidationError.at("citations", f"{title}需要财务观察、计算或正文证据，派生结果和申报索引不足以支持判断",
                                      ids)
    return citations


def check_priced_in(value, evidence_by_id):
    solved = _usable(evidence_by_id, "X-")
    if value is None:
        return {"status": "missing" if solved else "price_unverified"}
    if not solved:
        raise DraftValidationError.at("", "没有已核实报价和反向 DCF，priced_in 填 null，报告写价格未核实",
                                      evidence_ids(value, "citations"))
    ids = _shape(value, ("text", "verdict", "citations"), "价格已反映的预期")
    _text("text", value["text"], "价格已反映的预期", ids)
    if value["verdict"] not in PRICED_IN:
        raise DraftValidationError.at("verdict", f"verdict 只接受{'、'.join(PRICED_IN)}", ids)
    citations = _citations(value, evidence_by_id, "价格已反映的预期", ids, required=solved,
                           label="status 为 ok 的 X- 反向 DCF")
    return {"status": "ready", "text": value["text"], "verdict": value["verdict"], "citations": citations}


def check_asymmetry(value, evidence_by_id):
    if value is None:
        return {"status": "missing"}
    ids = _shape(value, ("downside", "upside", "verdict", "citations"), "上下行不对称")
    _text("downside", value["downside"], "下行路径", ids)
    _text("upside", value["upside"], "上行来源", ids)
    if value["verdict"] not in ASYMMETRY:
        raise DraftValidationError.at("verdict", f"verdict 只接受{'、'.join(ASYMMETRY)}", ids)
    if value["verdict"] != UNDECIDED and not _verified_quote(evidence_by_id):
        raise DraftValidationError.at("verdict", "没有已核实报价时无法判断上下行相对价格是否不对称，verdict 填无法判断", ids)
    safety = _usable(evidence_by_id, "S-")
    citations = _citations(value, evidence_by_id, "上下行不对称", ids, required=safety or None,
                           label="status 为 ok 的 S- 财务安全指标")
    return {"status": "ready", "downside": value["downside"], "upside": value["upside"], "verdict": value["verdict"],
            "citations": citations}


def check_cycle_position(value, evidence_by_id):
    placed = _usable(evidence_by_id, "P-", "cycle_position")
    if value is None:
        return {"status": "missing" if placed else "unavailable"}
    if not placed:
        raise DraftValidationError.at("", "没有可用的周期位置计算，cycle_position 填 null", evidence_ids(value, "citations"))
    ids = _shape(value, ("text", "position", "citations"), "周期位置")
    _text("text", value["text"], "周期位置", ids)
    if value["position"] not in POSITIONS:
        raise DraftValidationError.at("position", f"position 只接受{'、'.join(POSITIONS)}", ids)
    citations = _citations(value, evidence_by_id, "周期位置", ids, required=placed, label="status 为 ok 的 P- 周期位置")
    industry = {key for key in _usable(evidence_by_id, "N-", "peer_comparison")
                if evidence_by_id[key].get("industry_position")}
    if industry and not set(citations) & industry:
        raise DraftValidationError.at("citations", "有同行对比给出的行业位置，周期位置需要引用这条 N- 同行对比", ids)
    stated = {evidence_by_id[key]["position_label"] for key in citations if key in placed}
    if value["position"] != UNDECIDED and value["position"] not in stated:
        raise DraftValidationError.at("position", f"position 须与所引 P- 的位置一致：{'、'.join(sorted(stated))}", ids)
    return {"status": "ready", "text": value["text"], "position": value["position"], "citations": citations}


GAPS = {
    "priced_in": {"price_unverified": "价格未核实：无法判断价格已反映的预期", "missing": "缺少有据的价格隐含预期判断"},
    "asymmetry": {"missing": "缺少有据的上下行不对称判断"},
    "cycle_position": {"unavailable": "缺少周期位置计算：连续可比的年度数据不足", "missing": "缺少有据的周期位置判断"},
}


def gaps(name):
    return lambda result: [GAPS[name][result["status"]]] if result["status"] in GAPS[name] else []


def render_priced_in(result, *, cited, escape):
    if result["status"] == "ready":
        return [cited(f"{result['verdict']}。{result['text']}", result["citations"])]
    return [escape("价格未核实：没有已核实报价和反向 DCF，不判断价格已反映的预期。"
                   if result["status"] == "price_unverified" else "待补证")]


def render_asymmetry(result, *, cited, escape):
    if result["status"] != "ready":
        return [escape("待补证")]
    return [cited(f"{result['verdict']}。下行：{result['downside']} 上行：{result['upside']}", result["citations"])]


def render_cycle_position(result, *, cited, escape):
    if result["status"] == "ready":
        return [cited(f"{result['position']}。{result['text']}", result["citations"])]
    return [escape("缺少周期位置计算" if result["status"] == "unavailable" else "待补证")]


def _statement(text):
    def statements(value):
        if isinstance(value, dict) and value.get("citations") and all(
                isinstance(value.get(field), str) for field in text):
            return [("", "", "；".join(f"{label}：{value[field]}" for field, label in text.items()), value["citations"])]
        return []
    return statements


priced_in_statements = _statement({"verdict": "判断", "text": "依据"})
asymmetry_statements = _statement({"downside": "下行", "upside": "上行", "verdict": "判断"})
cycle_position_statements = _statement({"position": "位置", "text": "依据"})
