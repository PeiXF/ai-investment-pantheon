"""Investment masters who lead research on the shared evidence platform.

Every master shares the SEC evidence pipeline, the core draft fields, storage and the specialist skills. A master
adds its own skill under skill_resources/masters/<key>/, the research modes it supports with the resources each mode
loads, and optional draft sections that Python checks, counts toward completeness and renders in the memo. A master
may also require evidence before joining the default committee, named after research.conditions.CONDITIONS, and
research adds specialist methods and evidence on those conditions: ADDITIONS for every master, Master.additions for
one. Company classes dispatch this way, e.g. a cyclical company brings the forensic method to a quick screen.
"""

from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable

from .finance import owner_earnings
from .research import marks, runway
from .research.claims import validate_qualitative_text
from .research.draft import DraftValidationError, evidence_ids

RESEARCH_MODES = ("screen", "moat", "financial", "full")
# Evidence beyond what every research mode collects. "proxy" adds the newest definitive proxy statement (DEF 14A):
# executive pay design, performance metrics and related-person transactions. "cycle" adds where the latest margin and
# return sit in the company's own history and the full-cycle normalized cash (P-); cyclical companies get it too.
# "growth" adds the growth history (G-) that growth-runway reads. "peers" adds the peer comparison (N-) over the peer
# set saved with peers-save: competitors named in the annual report, then SIC peers. Only moat and full research
# collect it, so a quick screen stays light.
EVIDENCE_SOURCES = ("proxy", "cycle", "growth", "peers")
# market-expectations joins research only when a verified quote and an expectations block give it a reverse DCF.
MOAT, FINANCE, VALUATION, EXPECTATIONS, GROWTH, INDUSTRY = SPECIALISTS = (
    "business-moat", "financial-forensics", "intrinsic-valuation", "market-expectations", "growth-runway",
    "industry-research")
EXPECTATION_RESOURCES = ("references/reverse-dcf.md", "assets/expectations-handoff.md")
INDUSTRY_RESOURCES = ("references/peer-comparison.md",)


@dataclass(frozen=True)
class Addition:
    """Methods and evidence a research adds when the evidence meets any of the conditions in `when`.

    In the listed research modes, skills maps a specialist skill to the resources merged into the master's plan, and
    sources names extra evidence (EVIDENCE_SOURCES) the research collects. Conditions are named after
    research.conditions.CONDITIONS; company classes are class:<key>.
    """

    when: tuple
    modes: tuple
    skills: MappingProxyType = MappingProxyType({})
    sources: tuple = ()


def addition(when, modes=RESEARCH_MODES, *, skills=None, sources=()):
    return Addition(tuple(when), tuple(modes), MappingProxyType({skill: tuple(resources)
                                                                 for skill, resources in (skills or {}).items()}),
                    tuple(sources))


# Additions for every master. A reverse DCF brings market-expectations. Asset plays, turnarounds and cyclicals rest on
# financial safety, net current asset value and normalized cash, so a screen or moat research adds the forensic
# method and its review table (not the valuation handoff). Cyclicals get the cycle records and fast growers and
# stalwarts the growth history in every mode; growth-runway itself stays with the masters that save a growth range.
# A margin swing too wide to ignore, without the revenue decline that confirms a cycle, brings the cycle records too.
ADDITIONS = (
    addition(("reverse_dcf",), skills={EXPECTATIONS: EXPECTATION_RESOURCES}),
    addition(("class:asset_play", "class:turnaround", "class:cyclical"), ("screen", "moat"),
             skills={FINANCE: ("references/financial-review.md",)}),
    addition(("class:cyclical", "cycle_unconfirmed"), sources=("cycle",)),
    addition(("class:fast_grower", "class:stalwart"), sources=("growth",)),
)


def _no_gaps(result):
    return []


def _no_lines(result, *, cited, escape):
    return []


def _prose_statements(value):
    """A section answered in prose is one conclusion: its text and the evidence it cites."""
    if isinstance(value, dict) and isinstance(value.get("text"), str) and value.get("citations"):
        return [("", "", value["text"], value["citations"])]
    return []


@dataclass(frozen=True)
class Section:
    """A draft field that one master adds to the core draft.

    check(value, evidence_by_id) returns the result saved in the memo document under the same name, or raises a
    validation error. A null value is checked only in the listed modes. gaps(result) lists what keeps the memo from
    being complete, and render(result, cited=..., escape=...) returns its Markdown lines. statements(value) lists
    the conclusions of the draft value that the evidence review checks, as (path suffix, label suffix, text,
    citations).
    """

    name: str
    title: str
    instructions: str
    check: Callable
    modes: frozenset = frozenset()
    gaps: Callable = _no_gaps
    render: Callable = _no_lines
    statements: Callable = _prose_statements


@dataclass(frozen=True)
class Master:
    """An investment master: the skill that leads the research and what the master adds to the draft.

    evidence pairs an extra evidence source with the research modes that collect it, e.g. ("proxy", ("full",)).
    requires names the conditions the evidence must meet before the master joins the default committee; a user who
    names the master still gets the master, whose sections then say what the missing evidence leaves undecided.
    additions lists this master's own Additions, applied after the shared ADDITIONS.
    """

    key: str
    name: str
    skill: str
    modes: MappingProxyType
    sections: tuple = ()
    evidence: tuple = ()
    requires: tuple = ()
    additions: tuple = ()

    def sources(self, mode):
        """The extra evidence sources this master collects in a research mode."""
        return tuple(source for source, modes in self.evidence if mode in modes)

    def plan(self, mode):
        """The skills and resources this master loads for a research mode."""
        if mode not in self.modes:
            raise ValueError(f"{self.name}不支持 {mode} 研究模式，可选：{'、'.join(self.modes)}")
        return self.modes[mode]

    def _dispatched(self, mode, met):
        """The plan for a research mode with the additions whose conditions `met` holds, the extra sources they
        bring, and a record of each addition that changed something: the conditions it met, the resources it added
        and the sources it brought."""
        plan = {skill: list(resources) for skill, resources in self.plan(mode).items()}
        sources, records = list(self.sources(mode)), []
        for item in (*ADDITIONS, *self.additions):
            reasons = [name for name in item.when if name in met]
            if mode not in item.modes or not reasons:
                continue
            record = {"conditions": reasons}
            for skill, resources in item.skills.items():
                if added := [resource for resource in resources if resource not in plan.setdefault(skill, [])]:
                    plan[skill].extend(added)
                    record.setdefault("skills", {})[skill] = added
            if fresh := [source for source in item.sources if source not in sources]:
                sources.extend(fresh)
                record["sources"] = fresh
            if len(record) > 1:
                records.append(record)
        added = tuple(source for source in sources if source not in self.sources(mode))
        return {skill: tuple(resources) for skill, resources in plan.items()}, added, records

    def plan_for(self, mode, met=frozenset()):
        """The plan for a research mode with the additions whose conditions the evidence meets."""
        return self._dispatched(mode, met)[0]

    def added_sources(self, mode, met=frozenset()):
        """Extra evidence sources the additions bring beyond this master's own."""
        return self._dispatched(mode, met)[1]

    def dispatch(self, mode, met=frozenset()):
        """What the additions changed, for the materials and the memo settings."""
        return self._dispatched(mode, met)[2]


def research_plan(plan):
    return MappingProxyType({mode: MappingProxyType({skill: tuple(resources) for skill, resources in skills.items()})
                             for mode, skills in plan.items()})


def qualitative_section(name, title, question, *, modes=()):
    """A section answered in evidence-backed prose: {"text": ..., "citations": [...]} or null."""
    required = [mode for mode in RESEARCH_MODES if mode in modes]
    instructions = (f'{name} 回答：{question}。格式为 {{"text": "基于证据的分析", "citations": ["实际证据 ID"]}}。'
                    + (f"{'、'.join(required)} 模式须作答；" if required else "")
                    + "证据不足时填 null，并在首要缺口说明需要补查的资料。\n")

    def check(value, evidence_by_id):
        if value is None:
            return {"status": "missing"}
        ids = evidence_ids(value, "citations")
        if not isinstance(value, dict) or value.keys() != {"text", "citations"}:
            raise DraftValidationError.at("", f"{title}需要 text 和 citations 两个字段", ids)
        if not isinstance(value["text"], str) or not value["text"].strip():
            raise DraftValidationError.at("text", f"{title}需要填写具体内容", ids)
        try:
            validate_qualitative_text(value["text"])
        except ValueError as error:
            raise DraftValidationError.at("text", str(error), ids) from None
        citations = value["citations"]
        if (not isinstance(citations, list) or not citations
                or not all(isinstance(key, str) and key in evidence_by_id and not evidence_by_id[key].get("ambiguous")
                           for key in citations)
                or all(key.startswith("F-") for key in citations)):
            raise DraftValidationError.at("citations", f"{title}需要引用本次可用的财务、计算或正文证据，申报索引不足以支持判断",
                                          ids)
        return {"status": "ready", "text": value["text"], "citations": citations}

    def gaps(result):
        return [f"缺少有据的{title}"] if result["status"] == "missing" else []

    def render(result, *, cited, escape):
        return [cited(result["text"], result["citations"])] if result["status"] == "ready" else [escape("待补证")]

    return Section(name, title, instructions, check, frozenset(modes), gaps, render)


OWNER_EARNINGS_INSTRUCTIONS = """\
financial、full 的 owner_earnings 在有证据时提供净利润起点和维护投入的指定情景。字段为 net_income_id、depreciation_id、shares_id、adjustments、low_basis、maintenance_capex、working_capital。保留已核对的字段，缺少的来源编号或估算填 null。
净利润和折旧摊销取同一全年申报。股数取同份申报同期间的股数证据。adjustments 可为空数组；单项为 {evidence_id,direction,reason,citations}，只处理经证据确认的税后终止经营，direction 取 add 或 subtract。
low_basis 为较早的可比全年 {net_income_id,depreciation_id,adjustments} 或 null。null 表示同盈利基础的支出压力情景，不能称为真实低谷。
maintenance_capex 和 working_capital 分别为 {normal,low,rationale,citations}。normal、low 是十进制 USD 字符串，用证据说明估算，不能把披露的总资本开支直接当作维护投入。working_capital 是为维持经营仍需的增量投入，避免重复扣减。缺少可靠依据的子项填 null，并在首要缺口说明需核查的附注、经营指标或合理范围。
"""


def _owner_earnings_gaps(cash):
    if cash["status"] == "仅限指定情景":
        return []
    return [f"股东盈余待核查{item}" for item in cash["missing"]]


def _owner_earnings_statements(value):
    """The amounts are recomputed by Python; the review checks the reasons given for each assumption."""
    if not isinstance(value, dict):
        return []
    return [(f".{key}", f"·{title}", item["rationale"], item["citations"])
            for key, title in (("maintenance_capex", "维护投入"), ("working_capital", "增量营运资金"))
            if isinstance(item := value.get(key), dict) and isinstance(item.get("rationale"), str)
            and item.get("citations")]


BUFFETT = Master(
    key="buffett",
    name="沃伦·巴菲特",
    skill="buffett-investing",
    modes=research_plan({
        "screen": {"buffett-investing": ()},
        "moat": {"buffett-investing": (), MOAT: ("references/moat-evidence.md", "assets/moat-handoff.md")},
        "financial": {
            "buffett-investing": ("references/financial-review.md",),
            FINANCE: ("references/financial-review.md", "assets/valuation-handoff.md"),
        },
        "full": {
            "buffett-investing": ("references/decision-framework.md", "references/evidence-and-handoff.md",
                                  "references/financial-review.md", "references/update-workflow.md",
                                  "assets/investment-memo.md", "assets/research-baseline.md"),
            MOAT: ("references/moat-evidence.md", "assets/moat-handoff.md"),
            FINANCE: ("references/financial-review.md", "assets/valuation-handoff.md"),
            GROWTH: ("references/runway.md", "assets/growth-handoff.md"),
        },
    }),
    sections=(
        Section("owner_earnings", "股东盈余", OWNER_EARNINGS_INSTRUCTIONS, owner_earnings.calculate,
                modes=frozenset({"financial", "full"}), gaps=_owner_earnings_gaps, render=owner_earnings.render_lines,
                statements=_owner_earnings_statements),
        Section("growth_runway", runway.TITLE, runway.INSTRUCTIONS, runway.check, modes=frozenset({"full"}),
                gaps=runway.gaps, render=runway.render, statements=runway.statements),
    ),
    # Buffett reads the peer comparison through business-moat: does the advantage earn more than the peers?
    evidence=(("growth", ("full",)), ("peers", ("moat", "full"))),
)

MUNGER = Master(
    key="munger",
    name="查理·芒格",
    skill="munger-investing",
    modes=research_plan({
        "screen": {"munger-investing": ("references/inversion.md",)},
        "moat": {
            "munger-investing": ("references/inversion.md",),
            MOAT: ("references/moat-evidence.md", "assets/moat-handoff.md"),
        },
        "financial": {
            "munger-investing": ("references/incentives.md",),
            FINANCE: ("references/financial-review.md", "assets/valuation-handoff.md"),
        },
        "full": {
            "munger-investing": ("references/decision-framework.md", "references/inversion.md",
                                 "references/incentives.md", "references/misjudgment-checklist.md",
                                 "assets/investment-memo.md"),
            MOAT: ("references/moat-evidence.md", "assets/moat-handoff.md"),
            FINANCE: ("references/financial-review.md", "assets/valuation-handoff.md"),
            INDUSTRY: INDUSTRY_RESOURCES,
        },
    }),
    sections=(
        qualitative_section("inversion", "反向检验",
                            "反过来想，什么情况最可能让这家公司或这笔投资造成永久性损失，最早会出现什么信号",
                            modes=("screen", "moat", "full")),
        qualitative_section("incentives", "激励检验",
                            "管理层和关键参与者被什么激励驱动，这些激励会把行为推向有利还是有损长期股东的方向",
                            modes=("financial", "full")),
    ),
    evidence=(("proxy", ("financial", "full")), ("peers", ("moat", "full"))),
)

MARKS = Master(
    key="marks",
    name="霍华德·马克斯",
    skill="marks-investing",
    modes=research_plan({
        "screen": {"marks-investing": ("references/second-level.md", "references/cycles.md")},
        "full": {
            "marks-investing": ("references/decision-framework.md", "references/second-level.md",
                                "references/risk-and-asymmetry.md", "references/cycles.md",
                                "assets/investment-memo.md"),
            FINANCE: ("references/financial-review.md", "assets/valuation-handoff.md"),
            INDUSTRY: INDUSTRY_RESOURCES,
        },
    }),
    sections=(
        Section("priced_in", "价格已反映的预期", marks.PRICED_IN_INSTRUCTIONS, marks.check_priced_in,
                modes=frozenset({"screen", "full"}), gaps=marks.gaps("priced_in"), render=marks.render_priced_in,
                statements=marks.priced_in_statements),
        Section("asymmetry", "上下行不对称", marks.ASYMMETRY_INSTRUCTIONS, marks.check_asymmetry,
                modes=frozenset({"screen", "full"}), gaps=marks.gaps("asymmetry"), render=marks.render_asymmetry,
                statements=marks.asymmetry_statements),
        Section("cycle_position", "周期位置", marks.CYCLE_INSTRUCTIONS, marks.check_cycle_position,
                modes=frozenset({"screen", "full"}), gaps=marks.gaps("cycle_position"),
                render=marks.render_cycle_position, statements=marks.cycle_position_statements),
    ),
    # Whatever the company class, a full research places the industry in its cycle from the peer comparison.
    evidence=(("cycle", ("screen", "full")), ("peers", ("full",))),
    requires=("verified_quote",),
)

DEFAULT_MASTER = BUFFETT.key
MASTERS = MappingProxyType({master.key: master for master in (BUFFETT, MUNGER, MARKS)})


def get(key):
    if key not in MASTERS:
        raise ValueError(f"未知大师 {key!r}，可选：{'、'.join(MASTERS)}")
    return MASTERS[key]


def panel_sources(keys, mode, met=frozenset()):
    """Extra evidence a group of masters reads together: every source any of them collects in this mode, with the
    sources the additions bring once the evidence is known to meet their conditions."""
    wanted = {source for key in keys for source in (*get(key).sources(mode), *get(key).added_sources(mode, met))}
    return tuple(source for source in EVIDENCE_SOURCES if source in wanted)


def of_document(document):
    """The master of a saved memo. Memos saved before masters were recorded belong to Buffett."""
    return MASTERS.get((document.get("settings") or {}).get("master", DEFAULT_MASTER))


def describe():
    return [{"key": master.key, "name": master.name, "skill": master.skill, "modes": list(master.modes),
             "sections": [section.name for section in master.sections],
             "evidence": {source: list(modes) for source, modes in master.evidence},
             "requires": list(master.requires),
             "additions": [{"when": list(item.when), "modes": list(item.modes),
                            "skills": {skill: list(resources) for skill, resources in item.skills.items()},
                            "sources": list(item.sources)} for item in (*ADDITIONS, *master.additions)],
             "default": master.key == DEFAULT_MASTER}
            for master in MASTERS.values()]
