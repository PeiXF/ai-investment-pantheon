"""The growth range that growth-runway hands to valuation, saved as the growth_runway section of a memo.

The section gives a low, middle and high annual growth rate with the basis of each, where growth comes from and the
condition that would fail first. Python checks the shape, that the rates are ordered and bounded, and that the range
cites the G- growth history and substantive evidence. A later scenario file binds each valuation scenario to a saved
range through growth_basis, and the valuation checks that the scenario's cash grows within it.
"""

from decimal import Decimal, InvalidOperation

from .claims import validate_qualitative_text
from .draft import DraftValidationError, evidence_ids

CASES = {"low": "低档", "mid": "中档", "high": "高档"}
FIELDS = (*CASES, "drivers", "first_failure", "citations")
TEXTS = {"drivers": "增长来源", "first_failure": "最先失效的条件"}
LIMITS = (Decimal("-0.5"), Decimal("1"))
SUBSTANTIVE = ("O-", "C-", "D-", "T-", "R-")
TITLE = "增长区间"

INSTRUCTIONS = """growth_runway 回答：增长还能持续多久、靠什么再投资、再投资回报如何，并交给估值低、中、高三档预测期年增速。格式为 {"low": {"rate": "十进制年增速字符串，0.05 表示 5%", "basis": "该档成立的依据"}, "mid": {...}, "high": {...}, "drivers": "增长主要来自量、价、新市场还是并购", "first_failure": "最先失效的条件及信号", "citations": ["实际证据 ID"]}。rate 在 -0.5 至 1 之间，low 不高于 mid，mid 不高于 high。citations 须含 evidence.growth 中 status 为 ok 的 G- 条目，并至少引用一条财务观察、计算或正文证据。basis、drivers、first_failure 只写依据和机制，增速以外的数字放进 claims。没有 status 为 ok 的 G- 时填 null。以后的估值情景在情景文件的 growth_basis 引用本区间，程序核对各情景的预测期现金增速落在区间内。
"""


def _usable(evidence_by_id):
    return {key for key, row in evidence_by_id.items()
            if key.startswith("G-") and row.get("status") == "ok" and not row.get("ambiguous")}


def _rate(value, path, ids):
    try:
        rate = Decimal(value) if isinstance(value, str) else None
    except InvalidOperation:
        rate = None
    if rate is None or not rate.is_finite() or not LIMITS[0] <= rate <= LIMITS[1]:
        raise DraftValidationError.at(path, "rate 须为 -0.5 至 1 之间的十进制字符串，0.05 表示 5%", ids)
    return rate


def _text(value, path, title, ids):
    if not isinstance(value, str) or not value.strip():
        raise DraftValidationError.at(path, f"{title}需要填写具体内容", ids)
    try:
        validate_qualitative_text(value)
    except ValueError as error:
        raise DraftValidationError.at(path, str(error), ids) from None


def check(value, evidence_by_id):
    usable = _usable(evidence_by_id)
    if value is None:
        return {"status": "missing" if usable else "unavailable"}
    ids = evidence_ids(value, "citations")
    if not usable:
        raise DraftValidationError.at("", "没有可用的增长历史计算（G-），growth_runway 填 null", ids)
    if not isinstance(value, dict) or value.keys() != set(FIELDS):
        raise DraftValidationError.at("", f"{TITLE}需要 {'、'.join(FIELDS)} 字段", ids)
    cases = {}
    for case, label in CASES.items():
        item = value[case]
        if not isinstance(item, dict) or item.keys() != {"rate", "basis"}:
            raise DraftValidationError.at(case, f"{label}需要 rate 和 basis", ids)
        rate = _rate(item["rate"], f"{case}.rate", ids)
        _text(item["basis"], f"{case}.basis", f"{label}依据", ids)
        cases[case] = {"rate": format(rate, "f"), "basis": item["basis"]}
    if not Decimal(cases["low"]["rate"]) <= Decimal(cases["mid"]["rate"]) <= Decimal(cases["high"]["rate"]):
        raise DraftValidationError.at("mid.rate", "三档增速须满足 low ≤ mid ≤ high", ids)
    for field, title in TEXTS.items():
        _text(value[field], field, title, ids)
    citations = value["citations"]
    if (not isinstance(citations, list) or not citations
            or not all(isinstance(key, str) and key in evidence_by_id and not evidence_by_id[key].get("ambiguous")
                       for key in citations)):
        raise DraftValidationError.at("citations", f"{TITLE}需要引用本次可用的证据", ids)
    if not set(citations) & usable:
        raise DraftValidationError.at("citations", f"{TITLE}需要引用 status 为 ok 的 G- 增长历史", ids)
    if not any(key.startswith(SUBSTANTIVE) for key in citations):
        raise DraftValidationError.at("citations", f"{TITLE}需要财务观察、计算或正文证据，派生结果不足以支持判断", ids)
    return {"status": "ready", **cases, **{field: value[field] for field in TEXTS}, "citations": citations}


GAPS = {"missing": "缺少有据的增长区间：估值情景的增长无从取自 growth-runway",
        "unavailable": "缺少增长历史计算（G-），无法给出增长区间"}


def gaps(result):
    return [GAPS[result["status"]]] if result["status"] in GAPS else []


def _percent(rate):
    return f"{Decimal(rate) * 100:.1f}%"


def render(result, *, cited, escape):
    if result["status"] != "ready":
        return [escape("缺少增长历史计算" if result["status"] == "unavailable" else "待补证")]
    lines = [escape(f"{label} {_percent(result[case]['rate'])}：{result[case]['basis']}") for case, label in CASES.items()]
    lines.append(cited(f"增长来源：{result['drivers']} 最先失效：{result['first_failure']}", result["citations"]))
    return [f"- {line}" for line in lines]


def statements(value):
    """The whole range is one conclusion: its rates and reasons, checked against the evidence it cites."""
    if not isinstance(value, dict) or not value.get("citations"):
        return []
    parts = []
    for case, label in CASES.items():
        item = value.get(case)
        if not isinstance(item, dict) or not isinstance(item.get("rate"), str) or not isinstance(item.get("basis"), str):
            return []
        parts.append(f"{label}年增速 {item['rate']}：{item['basis']}")
    if not all(isinstance(value.get(field), str) for field in TEXTS):
        return []
    parts += [f"{title}：{value[field]}" for field, title in TEXTS.items()]
    return [("", "", "；".join(parts), value["citations"])]


def ranges(document):
    """The checked range of a saved memo, or None: {"low": "0.03", "mid": ..., "high": ...}."""
    result = (document or {}).get("growth_runway") or {}
    if result.get("status") != "ready":
        return None
    return {case: result[case]["rate"] for case in CASES}
