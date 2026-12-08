"""growth-runway: the growth_runway section, the growth_basis binding of valuation scenarios and what reads them."""

from copy import deepcopy
from decimal import Decimal

import pytest

from pantheon.common import canonical
from pantheon.edgar.sec import cutoff_time
from pantheon.finance import scenario_template
from pantheon.finance.valuation import attach_cycle, valuation_gaps
from pantheon.research import codex, marks, report, runway
from pantheon.research.draft import DraftValidationError
from pantheon.research.workflow import build_input, show
from pantheon.skills import Skills
from pantheon.storage.db import database
from test_committee import AS_OF, CIK, member_draft
from test_expectations import db, sourced_spec  # noqa: F401  (db is a fixture)
from test_marks import history  # noqa: F401  (a fixture: six comparable years, classed as cyclical)

EVIDENCE = {"G-1": {"status": "ok"}, "G-2": {"status": "missing"}, "O-1": {"value": "1"}, "T-1": {"text": "x"}}
RANGE = {
    "low": {"rate": "0.00", "basis": "主要客户收缩时只剩现有合同续约。"},
    "mid": {"rate": "0.02", "basis": "现有客户续约并按合同调价。"},
    "high": {"rate": "0.04", "basis": "新产线订单延续。"},
    "drivers": "现有客户的续约和调价。", "first_failure": "新厂线招标连续丢单。", "citations": ["G-1", "O-1"],
}


def edited(**changes):
    value = deepcopy(RANGE)
    for key, change in changes.items():
        value[key] = {**value[key], **change} if isinstance(change, dict) and key in runway.CASES else change
    return value


# The section ---------------------------------------------------------------------------------------------------
def test_a_growth_range_is_ordered_bounded_and_cites_the_growth_history():
    ready = runway.check(RANGE, EVIDENCE)
    assert ready["status"] == "ready" and ready["low"] == {"rate": "0.00", "basis": RANGE["low"]["basis"]}
    assert runway.ranges({"growth_runway": ready}) == {"low": "0.00", "mid": "0.02", "high": "0.04"}
    assert runway.gaps(ready) == []
    lines = runway.render(ready, cited=lambda text, ids: f"{text} {' '.join(ids)}", escape=lambda text: text)
    assert lines[0] == f"- 低档 0.0%：{RANGE['low']['basis']}" and lines[-1].endswith("G-1 O-1")
    [(_, _, statement, citations)] = runway.statements(RANGE)
    assert "中档年增速 0.02" in statement and citations == ["G-1", "O-1"]


def test_without_a_range_the_memo_names_the_gap():
    assert runway.check(None, EVIDENCE) == {"status": "missing"}
    assert runway.gaps({"status": "missing"}) == ["缺少有据的增长区间：估值情景的增长无从取自 growth-runway"]
    unavailable = runway.check(None, {"G-2": {"status": "missing"}})
    assert runway.gaps(unavailable) == ["缺少增长历史计算（G-），无法给出增长区间"]
    assert runway.ranges({"growth_runway": unavailable}) is None and runway.ranges(None) is None
    with pytest.raises(DraftValidationError, match="growth_runway 填 null"):
        runway.check(RANGE, {"G-2": {"status": "missing"}, "O-1": {}})


@pytest.mark.parametrize(("value", "message"), [
    (edited(low={"rate": "0.03"}), "low ≤ mid ≤ high"),
    (edited(mid={"rate": "5%"}), "十进制字符串"),
    (edited(high={"rate": "2"}), "-0.5 至 1"),
    (edited(high={"rate": 0.04}), "十进制字符串"),
    (edited(low={"rate": "0.00"}, mid={"basis": " "}), "中档依据需要填写具体内容"),
    (edited(drivers="收入每年增长 5%。"), "结构化 claims"),
    (edited(citations=["O-1"]), "status 为 ok 的 G-"),
    (edited(citations=["G-2", "O-1"]), "status 为 ok 的 G-"),
    (edited(citations=["G-1"]), "派生结果不足以支持判断"),
    (edited(citations=["G-1", "forged"]), "本次可用的证据"),
    ({key: value for key, value in RANGE.items() if key != "drivers"}, "需要 low、mid、high"),
    (edited(low={"rate": "0", "extra": 1}), "低档需要 rate 和 basis"),
])
def test_a_malformed_range_is_rejected(value, message):
    with pytest.raises(DraftValidationError, match=message):
        runway.check(value, EVIDENCE)


def test_marks_cites_the_safety_measures_when_they_were_calculated():
    asymmetry = {"downside": "需求回落时固定成本放大亏损。", "upside": "需求延续时产能摊薄成本。", "verdict": "无法判断",
                 "citations": ["O-1"]}
    assert marks.check_asymmetry(asymmetry, {"O-1": {}, "S-2": {"status": "missing"}})["status"] == "ready"
    with pytest.raises(DraftValidationError, match="status 为 ok 的 S- 财务安全指标"):
        marks.check_asymmetry(asymmetry, {"O-1": {}, "S-1": {"status": "ok"}})
    cited = marks.check_asymmetry({**asymmetry, "citations": ["S-1", "O-1"]}, {"O-1": {}, "S-1": {"status": "ok"}})
    assert cited["citations"] == ["S-1", "O-1"]
    with pytest.raises(DraftValidationError, match="财务观察、计算或正文证据"):
        marks.check_asymmetry({**asymmetry, "citations": ["S-1"]}, {"S-1": {"status": "ok"}})


# What a valuation must show for its category ---------------------------------------------------------------------
def scenario(base=None, status="declared"):
    return {"name": "基准情景", "discount_rate_basis": {"status": "sourced"},
            "growth_basis": {"status": status, **({} if status == "unsourced" else {"base_cash_flow": base})}}


def test_valuation_gaps_follow_the_company_class():
    sourced = {"scenarios": [scenario("90")]}
    assert valuation_gaps(sourced, {"value": ["stalwart"]}) == []
    [unsourced] = valuation_gaps({"scenarios": [scenario(status="unsourced")]}, {"value": ["stalwart"]})
    assert "预测期增长没有取自 growth-runway" in unsourced
    assert valuation_gaps(None, {"value": ["cyclical"]}) == []

    cyclical = {"value": ["cyclical"]}
    [missing] = valuation_gaps(sourced, cyclical, {"cycle": [{"kind": "cycle_normalized", "status": "missing"}]})
    assert "缺少正常化现金计算（P-）" in missing
    normalized = {"cycle": [{"id": "P-1", "kind": "cycle_normalized", "status": "ok", "value": "100.00"}]}
    assert valuation_gaps(sourced, cyclical, normalized) == []
    # A base above normalized cash was refused or marked as a boom before the memo, so it is no gap here.
    assert valuation_gaps({"scenarios": [scenario("120")]}, cyclical, normalized) == []
    gaps = valuation_gaps({"scenarios": [scenario(status="unsourced")]}, cyclical, normalized)
    assert len(gaps) == 2 and "须在 growth_basis 写明基期现金" in gaps[1]

    asset = {"value": ["asset_play"]}
    assert "缺少净流动资产价值（S-）" in valuation_gaps(sourced, asset)[0]
    unpriced = {"safety": [{"metric": "ncav", "status": "missing", "reason": "截至最近财年缺少流动负债"}]}
    assert valuation_gaps(sourced, asset, unpriced) == ["资产型公司须加做资产价值估值，净流动资产价值无法计算：截至最近财年缺少流动负债"]
    assert valuation_gaps(sourced, asset, {"safety": [{"metric": "ncav", "status": "ok"}]}) == []


NORMALIZED = [{"id": "P-1", "kind": "cycle_normalized", "status": "ok", "value": "100.00"}]


def bound_scenario(name, case, base):
    return {"name": name, "growth_basis": {"status": "sourced", "case": case, "base_cash_flow": base}}


@pytest.mark.parametrize(("case", "name"), [("low", "审慎情景"), ("mid", "基准情景")])
def test_a_cyclical_cautious_or_base_scenario_may_not_start_above_normalized_cash(case, name):
    valuation = {"scenarios": [bound_scenario(name, case, "100.01")]}
    with pytest.raises(ValueError, match=f"情景「{name}」取增长区间的{runway.CASES[case]}.*高于全周期正常化现金 100.00（P-1）"):
        attach_cycle(valuation, {"value": ["cyclical"]}, NORMALIZED)


def test_a_cyclical_optimistic_scenario_above_normalized_cash_is_a_stated_boom():
    valuation = {"scenarios": [bound_scenario("审慎情景", "low", "100.00"), bound_scenario("乐观情景", "high", "150"),
                               {"name": "未绑定", "growth_basis": {"status": "unsourced"}}]}
    attach_cycle(valuation, {"value": ["cyclical", "fast_grower"]}, NORMALIZED)
    cautious, optimistic, unbound = (item["growth_basis"] for item in valuation["scenarios"])
    assert cautious["boom"] is False and cautious["normalized_id"] == "P-1"
    assert optimistic["boom"] is True and optimistic["normalized_cash"] == "100.00"
    assert unbound == {"status": "unsourced"}
    line = report.growth_basis_line({**optimistic, "memo_id": 1, "range": {"low": "0", "mid": "0.02", "high": "0.04"},
                                     "case_rate": "0.04", "implied_growth": "0.03", "forecast_years": 5})
    assert line.endswith("基期现金高于全周期正常化现金（P-1），属景气假设")
    # Other classes, a missing normalized cash and an absent valuation leave the scenarios alone.
    high = {"scenarios": [bound_scenario("基准情景", "mid", "150")]}
    attach_cycle(high, {"value": ["stalwart"]}, NORMALIZED)
    attach_cycle(high, {"value": ["cyclical"]}, [{**NORMALIZED[0], "status": "missing", "value": None}])
    attach_cycle(None, {"value": ["cyclical"]}, NORMALIZED)
    assert "boom" not in high["scenarios"][0]["growth_basis"]


def test_preparing_a_cyclical_company_refuses_a_base_scenario_above_normalized_cash(history, monkeypatch):
    from pantheon.research import workflow
    records = workflow.cycle.records

    def capped(connection, cik, cutoff):
        *positions, normalized = records(connection, cik, cutoff)
        return [*positions, {**normalized, "id": "P-cap", "status": "ok", "value": "95000000.00"}]

    monkeypatch.setattr(workflow.cycle, "records", capped)
    with database(history) as connection:
        saved_range(connection, 1, cutoff_time("2024-08-01"))
    spec = bound(sourced_spec(quote=False, outlook=False))
    with pytest.raises(ValueError, match="「基准情景」取增长区间的中档，基期现金 100000000 高于全周期正常化现金 95000000.00（P-cap）"):
        prepare(history, spec)
    optimistic = bound(sourced_spec(quote=False, outlook=False),
                       基准情景={"memo_id": 1, "case": "high", "base_cash_flow": "100000000"})
    cautious, base = (item["growth_basis"] for item in prepare(history, optimistic)["research"]["valuation"]["scenarios"])
    assert cautious["boom"] is False and base["boom"] is True and base["normalized_id"] == "P-cap"


# Binding scenarios to a saved range ------------------------------------------------------------------------------
def saved_range(connection, memo_id, as_of, *, cik=CIK, growth_runway=None):
    """A saved memo holding a checked growth range of 0%, 2% and 4%."""
    document = {"settings": {"master": "buffett"}, "growth_runway": growth_runway or runway.check(RANGE, EVIDENCE)}
    connection.execute("INSERT OR IGNORE INTO company VALUES (?, 'Other Co', '[]', '[]', '3500', 'fixture', ?)",
                       (cik, as_of))
    connection.execute(
        """INSERT INTO research_attempt (id, cik, mode, backend, as_of, fingerprint, model, started_at, status)
           VALUES (?, ?, 'full', 'codex', ?, 'f', 'm', ?, 'succeeded')""", (memo_id, cik, as_of, as_of))
    connection.execute(
        """INSERT INTO memo (id, cik, mode, backend, as_of, fingerprint, created_at, document)
           VALUES (?, ?, 'full', 'codex', ?, 'f', ?, ?)""", (memo_id, cik, as_of, as_of, canonical(document)))
    connection.commit()


def bound(spec, **cases):
    """Bind the cautious scenario (flat 90m) and the base scenario (100m to 106m) to memo 1, overriding by name."""
    defaults = {"审慎情景": {"memo_id": 1, "case": "low", "base_cash_flow": "90000000"},
                "基准情景": {"memo_id": 1, "case": "mid", "base_cash_flow": "100000000"}}
    for item in spec["scenarios"]:
        item["growth_basis"] = cases.get(item["name"], defaults[item["name"]])
    return spec


def prepare(db, spec):
    with database(db) as connection:
        return codex.prepare(connection, Skills(), CIK, AS_OF, "screen", spec=spec, master="buffett")


def test_scenarios_grow_within_the_saved_range_and_the_reverse_dcf_reads_it(db):
    with database(db) as connection:
        saved_range(connection, 1, cutoff_time("2024-08-01"))
    spec = bound(sourced_spec())
    prepared = prepare(db, spec)
    cautious, base = (item["growth_basis"] for item in prepared["research"]["valuation"]["scenarios"])
    assert cautious["status"] == "sourced" and cautious["implied_growth"] == "0.000000" and cautious["case_rate"] == "0.00"
    # 100m grows to 106m over three years: about 1.96% a year, inside the 0%–4% range.
    assert Decimal(base["implied_growth"]) == pytest.approx(Decimal("0.0196"), abs=Decimal("0.0001"))
    assert base["range"] == {"low": "0.00", "mid": "0.02", "high": "0.04"} and base["memo_master"] == "buffett"
    [x] = prepared["research"]["evidence"]["expectations"]
    # The price implies shrinking cash, below the low case of the range.
    assert x["growth_range"]["memo_id"] == 1 and x["range_position"] == "below"
    assert x["range_position_label"] == "低于增长区间" and "低于增长区间（底稿 1）" in x["reason"]
    assert "growth_basis 说明预测期增长的出处" in prepared["instructions"]

    with database(db) as connection:
        saved = codex.save(connection, Skills(), CIK, AS_OF, "screen", prepared["research_key"],
                           member_draft(prepared), spec=spec, master="buffett")
        document = show(connection, CIK, AS_OF, "screen", master="buffett")
    assert not any("预测期增长" in gap for gap in saved["quality"]["issues"])
    text = report.render(document)
    assert "增长出处：底稿 \\#1 的增长区间 0.0%–4.0%，选中档 2.0%；现金路径隐含年增速 1.96%（3 年）" in text
    assert "增长区间：底稿 \\#1 低档 0.0%、中档 2.0%、高档 4.0%，价格隐含的增速低于增长区间" in text


def test_unbound_scenarios_are_valued_but_limit_the_memo(db):
    spec = sourced_spec(quote=False, outlook=False)
    prepared = prepare(db, spec)
    assert {item["growth_basis"]["status"] for item in prepared["research"]["valuation"]["scenarios"]} == {"unsourced"}
    with database(db) as connection:
        saved = codex.save(connection, Skills(), CIK, AS_OF, "screen", prepared["research_key"],
                           member_draft(prepared), spec=spec, master="buffett")
        text = report.render(show(connection, CIK, AS_OF, "screen", master="buffett"))
    assert saved["quality"]["status"] == "partial"
    assert any("「审慎情景」的预测期增长没有取自 growth-runway" in gap for gap in saved["quality"]["issues"])
    assert "增长出处：没有取自 growth-runway 的增长区间" in text


@pytest.mark.parametrize(("setup", "case", "message"), [
    (None, {"memo_id": 1, "case": "mid", "base_cash_flow": "80000000"}, "9.83% 不在底稿 1 的增长区间 0.00%–4.00% 内"),
    ("future", None, "研究截止晚于本次研究"),
    ("other", None, "不是这家公司已保存的底稿"),
    ("unchecked", None, "没有通过校验的增长区间"),
    (None, {"memo_id": 9, "case": "mid", "base_cash_flow": "100000000"}, "不是这家公司已保存的底稿"),
    (None, {"memo_id": 1, "case": "best", "base_cash_flow": "100000000"}, "只接受 low、mid、high"),
    (None, {"memo_id": 1, "case": "mid", "base_cash_flow": "-1"}, "须为正的十进制金额"),
    (None, {"memo_id": True, "case": "mid", "base_cash_flow": "100000000"}, "已保存底稿的编号"),
    (None, {"memo_id": 1, "case": "mid", "base_cash_flow": "1", "extra": 1}, "需要 memo_id、case 和 base_cash_flow"),
    (None, {"memo_id": 1, "case": "mid"}, "「基准情景」growth_basis.base_cash_flow（基期现金）"),
])
def test_a_scenario_outside_its_range_or_bound_to_an_unusable_memo_fails(db, setup, case, message):
    with database(db) as connection:
        if setup == "future":
            saved_range(connection, 1, cutoff_time("2024-09-01"))
        elif setup == "other":
            saved_range(connection, 1, cutoff_time("2024-08-01"), cik="0000000001")
        elif setup == "unchecked":
            saved_range(connection, 1, cutoff_time("2024-08-01"), growth_runway={"status": "missing"})
        else:
            saved_range(connection, 1, cutoff_time("2024-08-01"))
    spec = bound(sourced_spec(quote=False, outlook=False), **({"基准情景": case} if case else {}))
    with pytest.raises(ValueError, match=message):
        prepare(db, spec)


def test_the_scenario_template_prefills_the_latest_saved_range(db):
    with database(db) as connection:
        empty = scenario_template.build(connection, CIK, AS_OF)
        saved_range(connection, 1, cutoff_time("2024-07-01"))
        saved_range(connection, 2, cutoff_time("2024-08-01"))
        saved_range(connection, 3, cutoff_time("2024-09-01"))
        template = scenario_template.build(connection, CIK, AS_OF)
    assert [item["growth_basis"] for item in empty["scenarios"]] == [None, None]
    assert empty["template"]["growth_range"] is None and any("growth_basis 留空" in gap for gap in empty["template"]["gaps"])
    assert [item["growth_basis"] for item in template["scenarios"]] == [
        {"memo_id": 2, "case": "low", "base_cash_flow": None}, {"memo_id": 2, "case": "mid", "base_cash_flow": None}]
    assert template["template"]["growth_range"]["range"] == {"low": "0.00", "mid": "0.02", "high": "0.04"}
    assert any("growth_basis" in note for note in template["template"]["notes"])
    gaps = scenario_template.missing_fields(template)
    assert all("growth_basis.base_cash_flow（基期现金）" in gap for gap in gaps)


# Materials --------------------------------------------------------------------------------------------------------
def test_materials_carry_safety_always_growth_for_buffett_s_full_research_and_the_cycle_for_cyclicals(history):
    skills = Skills()
    with database(history) as connection:
        full = codex.prepare(connection, skills, CIK, AS_OF, "full")
        task = build_input(connection, skills, CIK, AS_OF, "full")
        screen = codex.prepare(connection, skills, CIK, AS_OF, "screen")
        munger = codex.prepare(connection, skills, CIK, AS_OF, "full", master="munger")
    assert full["skills"] == ["buffett-investing", "business-moat", "financial-forensics", "growth-runway"]
    # The fixture is cyclical, so the cycle records join as a class addition and are listed with the growth history.
    assert task.settings["evidence_sources"] == ["cycle", "growth", "peers"]
    assert "## growth-runway/references/runway.md" in full["instructions"]
    assert "growth_runway 回答" in full["instructions"]
    for prepared in (full, screen, munger):
        evidence = prepared["research"]["evidence"]
        assert [row["id"][:2] for row in evidence["safety"]] == ["S-"] * 6
        # The fixture is cyclical, so its cycle records reach every master for valuation.
        assert [row["kind"] for row in evidence["cycle"]] == ["cycle_position", "cycle_position", "cycle_normalized"]
    growth = {row["metric"]: row for row in full["research"]["evidence"]["growth"]}
    assert growth["revenue_growth"]["status"] == "ok" and growth["revenue_growth"]["id"].startswith("G-")
    assert "growth" not in screen["research"]["evidence"] and "growth" not in munger["research"]["evidence"]


def test_a_full_buffett_memo_saves_its_range_for_later_scenarios(history):
    skills = Skills()
    with database(history) as connection:
        prepared = codex.prepare(connection, skills, CIK, AS_OF, "full")
        evidence = prepared["research"]["evidence"]
        revenue = next(row["id"] for row in evidence["growth"] if row["metric"] == "revenue_growth")
        fact = evidence["facts"][0]["id"]
        growth = {**RANGE, "citations": [revenue, fact]}
        draft = {**member_draft(prepared), "growth_runway": growth}
        result = codex.validate(connection, skills, CIK, AS_OF, "full", prepared["research_key"],
                                {**draft, "growth_runway": {**growth, "citations": [fact]}})
        assert result["status"] == "invalid"
        assert {item["path"] for item in result["issues"]} == {"growth_runway.citations"}
        codex.save(connection, skills, CIK, AS_OF, "full", prepared["research_key"], draft)
        document = show(connection, CIK, AS_OF, "full")
        template = scenario_template.build(connection, CIK, AS_OF)
    assert document["growth_runway"]["status"] == "ready" and document["growth_runway"]["mid"]["rate"] == "0.02"
    assert not any("增长区间" in issue for issue in document["quality"]["issues"])
    text = report.render(document)
    for heading in ("## 增长区间", "## 增长历史", "## 财务安全", "## 公司自身的周期位置"):
        assert heading in text
    assert "- 中档 2.0%：现有客户续约并按合同调价。" in text and "只作对照，不作结论" in text
    assert template["template"]["growth_range"]["memo_id"] == document["id"]
