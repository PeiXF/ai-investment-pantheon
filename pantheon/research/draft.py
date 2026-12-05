"""Codex research draft instructions and supported draft values."""

RESEARCH_STATUSES = ("研究候选", "等待", "排除", "无法判断")
FINDING_KINDS = ("披露", "推断", "缺口")
DRAFT_VERSION = 5
# Fields every master's draft carries. A master adds its own sections after these.
CORE_FIELDS = ("status", "findings", "next_evidence", "judgment", "claims", "business_check")
OPTIONAL_FIELDS = ("text_figures",)


def evidence_ids(value, *fields):
    """Extract the cited IDs from these fields without treating arbitrary text as evidence."""
    if not isinstance(value, dict):
        return []
    ids = []
    for field in fields:
        references = value.get(field)
        if isinstance(references, str):
            ids.append(references)
        elif isinstance(references, list):
            ids.extend(reference for reference in references if isinstance(reference, str))
    return list(dict.fromkeys(ids))


def draft_issue(path, message, ids=()):
    return {"path": path, "message": message, "evidence_ids": list(ids)}


class DraftValidationError(ValueError):
    def __init__(self, issues):
        self.issues = issues
        super().__init__("\n".join(item["message"] for item in issues))

    @classmethod
    def at(cls, path, message, ids=()):
        return cls([draft_issue(path, message, ids)])


def issues_at(error, path, ids=()):
    """Prefix relative validation paths when checking a field or an array entry."""
    if not isinstance(error, DraftValidationError):
        return [draft_issue(path, str(error), ids)]
    issues = []
    for issue in error.issues:
        relative = issue["path"]
        separator = "." if path and relative and not relative.startswith("[") else ""
        issues.append(draft_issue(path + separator + relative, issue["message"], issue["evidence_ids"] or ids))
    return issues

JUDGMENT_INSTRUCTIONS = """
最终提交一个 JSON 对象，含 status、judgment、claims、findings、next_evidence 以及下文说明的核查字段。
status 是研究判断，取研究候选、等待、排除、无法判断。证据不足写无法判断。研究候选只说明企业值得继续研究。
judgment 包含 summary（先回答研究问题）、confidence（高／中／低）、thesis、counterevidence、falsification、priority_gap、change。
thesis 和 counterevidence 各用 {"text": "理由或反证及其影响", "citations": ["实际证据 ID"]}，不齐则填 null。引用竞争、资本配置或事件经过时应有 SEC 正文段落，不用申报索引代替正文。
falsification 为 {"condition": "足以改变判断的具体披露、指标或事件", "review": "复查事件或时间"} 或 null。
priority_gap 为 {"evidence": "先找的具体资料", "reason": "这项证据会改变哪个判断"} 或 null。
增量 change 为 {"prior": "从旧底稿逐字摘录的具体论点或发现", "impact": "新证据如何改变它，或为何保持", "citations": ["与变化有关的当前证据 ID"]}，无基线、无变化或无法核实时填 null。
claims 是财务定量主张数组。每项字段为 operation、evidence_id、metric、unit、start、end、value、comparison_id。
metric 用观察 tag 或计算 formula，start、end、unit、value 原样复制 evidence_id 那条证据的字符串。点时 start 为空串。单值 operation=value 且 comparison_id=null。
value 和 unit 永远是所引证据的原值，例如营业利润率主张填营业利润的美元金额和 USD，不要填比率、百分比或差值。
同比、同口径差值、营业利润率、净利率分别用 yoy、change、operating_margin、net_margin，并给 comparison_id（同比期、对比期或同一期间营收）。结果由程序计算。缺少可比证据时用空数组或仅提交可验证的主张。
findings 为两到七条 {"topic": "含义明确的主题", "kind": "披露／推断／缺口", "text": "基于证据的陈述", "citations": ["实际证据 ID"]}，next_evidence 为一到八条具体补证事项。
把标准化财务事实中的金额、收益率、百分比或股数放进 claims。自由文本用来解释主张和机制，可保留普通日期、SEC 表单名以及明确标记为复查条件的阈值。
不要用文件编号堆砌判断，也不要编造证据来绕过缺口。先交付能支持的局部判断，再说明最重要的未知项。
"""
BUSINESS_CHECKS = """\
screen、moat、full 的 business_check 回答谁付钱及如何赚钱、为什么继续付、什么会打破这套机制。
business_check 的 earning={payer,mechanism,citations,anchor}，repeat={mechanism,citations,anchor}，failure={mechanism,signal,citations,anchor}。
每个 anchor={evidence_id,quote}，引用本轮 SEC 正文的 T- 编号和实际原文短句。把证据 ID 放入对应 citations。每段可置 null；证据只够初步推断时可把 anchor 置 null。
open_question={question,evidence_needed,decision_impact} 指出一个可改变深研决定的具体问题和资料，可以置 null。优先用公司披露中具有因果关系的业务与风险段落，保留最强反证。
"""
COUNTS = {2: "两", 3: "三", 4: "四", 5: "五", 6: "六"}


def research_checks(sections=()):
    """Ask for business_check, which every master submits, and then each section of the chosen master."""
    names = ["business_check", *(name for name, _ in sections)]
    listed = names[0] if len(names) == 1 else "、".join(names[:-1]) + " 和 " + names[-1]
    fields = "字段" if len(names) == 1 else f"{COUNTS[len(names)]}个字段"
    header = f"第三版起，在上述字段外必须提交 {listed} {fields}。未研究的部分或完全没有可核查输入时用 null。"
    return "\n" + header + "\n" + BUSINESS_CHECKS + "".join(text for _, text in sections)


TIER_CHECKS = """
证据分三级。一级是 SEC 申报和政府官方数据，包括 F-、O-、C-、D-、R- 条目，由它们算出的 K-、P-、S-、G- 条目，Y- 国债收益率和 tier 为 1 的 T- 段落。二级是公司自行发布的材料，即 tier 为 2 的 T- 段落，例如 8-K 附件中的新闻稿和演示材料。三级是第三方来源，须先记录数据授权，目前有记录了授权的 Q- 报价，以及用报价算出、tier 为 3 的条目。
核心论点至少引用一条一级证据。只有二级证据支持的发现，正文要写明这是公司自述。程序会在报告中为每条结论标明所引证据的等级。
"""
FIGURE_CHECKS = """
第四版另须提交 text_figures 数组，没有可用数字时用空数组。claims 只核对标准化财务事实。客户集中度、分部或地区收入的文字说明、在手订单、员工人数等只出现在 SEC 正文的数字放进 text_figures，正文仍不写数字。
每项为 {evidence_id, quote, subject, value, unit, scale}。evidence_id 是本轮读到的 T- 段落。quote 从该段逐字摘取含该数字的一句或半句，长度二十至三百字符，不改写、不翻译，不取带竖线分隔的表格行。
value 写成去掉千分位的十进制字符串。原文明确标负号、写 negative 或用会计括号括住完整数额时，value 保留前导负号 -，摘录须包含完整的带符号数额。仅凭 loss 或 decline 等词不推断正负，符号或范围不明确的数值留作待核。unit 取 percent、percentage_points、basis_points、USD、shares、count 之一，带美元符号的金额用 USD。scale 按原文写 thousand、million、billion 或 trillion，原文没有量级词时填空串。
subject 用不含数字的中文写明这个数字衡量什么，例如「最大直接客户占总营收的比例」。最多十二项，只放会影响判断的数字。程序会核对摘录和数字，再在报告中单独列出。
"""
SEGMENT_CHECKS = """
evidence.segment_facts 是从申报 XBRL 实例读取的分部、地区、产品和客户集中度数据，编号以 D- 开头，members 写明维度与成员，members 为空表示合并数。
这些数字也放进 claims，metric 用 tag，unit、start、end、value 原样复制。yoy、change、operating_margin 只能在维度和成员完全相同的 D- 条目之间比较。
分部、地区或产品营收占合并营收的比例用 operation=share：evidence_id 是该营收的 D- 条目，comparison_id 是同一申报、同一期间的合并营收（members 为空的 D- 条目或同申报同期间的 O- 营收）。unit 为 pure 的集中度原样复制小数，报告显示为百分比。
"""
