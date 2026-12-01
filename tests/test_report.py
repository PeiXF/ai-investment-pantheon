import pytest

from pantheon.research.claims import validate_claims
from pantheon.research.report import assess, effective_status, render


@pytest.fixture
def sources():
    return {
        "company": {"name": "Example Corporation", "tickers": ["EXCO"]},
        "filings": [{"id": "F-001", "form": "10-K"}],
        "facts": [{"id": "O-001", "value": "210000000", "tag": "Revenues", "unit": "USD",
                   "start": "2026-01-01", "end": "2026-09-30"}, {"id": "O-002", "value": "190000000"},
                  {"id": "O-003", "value": "180000000", "ambiguous": True}],
        "calculations": [],
        "passages": [{"id": "T-001", "text": "Customers renew for support and integrations.",
                      "label": "10-K · Business", "locator": "Item 1, paragraph 4",
                      "source": "https://www.sec.gov/Archives/edgar/data/1/example.htm"}],
    }


@pytest.fixture
def draft():
    return {
        "status": "等待",
        "findings": [{"topic": "原文披露", "kind": "披露", "text": "服务集成支持续约。", "citations": ["T-001"]}],
        "next_evidence": ["核查企业客户续订。"],
        "judgment": {
            "summary": "集成支持客户续约，但单看收入无法区分提价和净留存。",
            "confidence": "中",
            "thesis": {"text": "集成和持续支持减少客户更换系统的意愿。", "citations": ["T-001"]},
            "counterevidence": {"text": "可比期间增长有限，可能无法持续提价。", "citations": ["O-001", "O-002"]},
            "falsification": {"condition": "企业客户续订走低且迁移到可替代方案。", "review": "下一份年报的订阅续订披露。"},
            "priority_gap": {"evidence": "企业续订按客户规模拆分", "reason": "检验大客户是否真的依赖集成"},
            "change": None,
        },
    }


def checked(identifier):
    return {"evidence_id": identifier, "comparison_id": None}


def test_full_memo_requires_a_checked_financial_claim_and_passage(draft, sources):
    assert assess(draft, sources, "full")["issues"] == ["缺少已核对的定量结论"]
    quality = assess(draft, sources, "full", verified_claims=[checked("O-001")])
    assert quality == {"status": "ready", "issues": []}

    draft["judgment"]["thesis"]["citations"] = ["O-001"]
    quality = assess(draft, sources, "full", verified_claims=[checked("O-001")])
    assert quality["status"] == "partial"
    assert quality["issues"] == ["核心论点与反证缺少申报原文支持"]


@pytest.mark.parametrize(("identifier", "message"), [
    ("F-001", "申报索引不足"), ("O-003", "需要引用本次可用证据"), ("T-missing", "需要引用本次可用证据"),
])
def test_rejects_presentation_of_unsupported_judgment(draft, sources, identifier, message):
    draft["judgment"]["thesis"]["citations"] = [identifier]
    with pytest.raises(ValueError, match=message):
        assess(draft, sources, "screen")


def test_increment_requires_relevant_new_evidence_and_reproducible_amounts(draft, sources):
    change = {"prior": "客户容易续订。", "impact": "新财报显示续订需要再核实。", "citations": ["T-001"]}
    draft["judgment"]["change"] = change
    with pytest.raises(ValueError, match="旧底稿"):
        assess(draft, sources, "financial")

    quality = assess(draft, sources, "financial", baseline_id=4, changed_ids=["O-002"],
                     verified_claims=[checked("O-001")])
    assert quality["issues"] == ["未结合本次新证据说明对旧论点的影响"]
    change["citations"] = ["O-002"]
    quality = assess(draft, sources, "financial", baseline_id=4, changed_ids=["O-002"],
                     verified_claims=[checked("O-001")])
    assert quality["issues"] == ["新披露涉及的财务变化缺少已核对的定量结论"]
    quality = assess(draft, sources, "financial", baseline_id=4, changed_ids=["O-002"],
                     verified_claims=[checked("O-002")])
    assert quality == {"status": "ready", "issues": []}


def test_partial_report_marks_unsupported_decision_and_legacy_retains_status(draft, sources):
    draft["status"] = "排除"
    draft["judgment"].update(thesis=None, counterevidence=None, falsification=None)
    document = {"memo": draft, "evidence": sources, "as_of": "2026-10-15", "cik": "1",
                "valuation_status": "关键输入待补", "quality": assess(draft, sources, "full")}

    assert document["quality"]["status"] == "partial"
    assert effective_status(document) == "无法判断"
    text = render(document)
    assert "**完成度** 证据有限" in text and "**研究状态** 无法判断" in text
    assert "## 首要证据缺口" in text and "## 完成度依据" in text

    del draft["judgment"], document["quality"]
    assert assess(draft, sources, "full")["status"] == "legacy"
    assert effective_status(document) == "排除"
    assert "旧版底稿" in render(document)


def test_report_leads_with_thesis_and_counterevidence_with_clickable_sources(draft, sources):
    draft["judgment"]["change"] = {"prior": "集成保护续约。", "impact": "本次申报补充集成证据。", "citations": ["T-001"]}
    draft["findings"][0]["text"] = "[模型给的链接](https://example.com/)"
    quality = assess(draft, sources, "moat", baseline_id=4, changed_ids=["T-001"])
    claims = validate_claims([
        {"evidence_id": "O-001", "value": "210000000", "metric": "Revenues", "unit": "USD", "operation": "value",
         "start": "2026-01-01", "end": "2026-09-30", "comparison_id": None},
    ], {row["id"]: row for row in sources["facts"]})
    document = {"memo": draft, "evidence": sources, "as_of": "2026-10-15", "cik": "1",
                "baseline_id": 4, "settings": {"mode": "full", "analysis_mode": "moat"}, "quality": quality,
                "verified_claims": claims}

    text = render(document)
    assert text.startswith("# Example Corporation（EXCO） 研究底稿")
    assert "**范围** 护城河" in text and "**完成度** 已形成有据判断" in text
    assert text.index("## 核心论点") < text.index("## 最强反证") < text.index("## 研究发现")
    assert "[10-K · Business · Item 1, paragraph 4](<https://www.sec.gov/Archives/edgar/data/1/example.htm>)" in text
    assert "底稿 #4 的论点" in text and "**本次影响**" in text
    assert "\\[模型给的链接\\]" in text
    assert "营收为 210,000,000 美元。 `O-001`" in text


@pytest.mark.parametrize(("stored", "shown"), [
    ("2025-01-01T04:59:59.999999+00:00", "2024-12-31（美东时间日终）"),
    ("2024-07-01T03:59:59.999999+00:00", "2024-06-30（美东时间日终）"),
    ("2024-12-31T15:30:00.000000+00:00", "2024-12-31 10:30（美东时间）"),
    ("2026-10-15", "2026-10-15（美东时间日终）"),
])
def test_cutoff_is_shown_in_new_york_time(stored, shown):
    from pantheon.edgar.sec import cutoff_display

    assert cutoff_display(stored) == shown


def test_memo_cutoff_renders_eastern_date_not_utc_rollover(draft, sources):
    from pantheon.edgar.sec import cutoff_time

    document = {"memo": draft, "evidence": sources, "as_of": cutoff_time("2024-12-31"), "cik": "1",
                "quality": assess(draft, sources, "screen")}
    text = render(document)
    assert "**研究截至** 2024-12-31（美东时间日终）" in text
    assert "2025-01-01" not in text


def test_report_ends_with_commands_that_continue_the_memo(draft, sources):
    from pantheon.edgar.sec import cutoff_time

    base = {"memo": draft, "evidence": sources, "as_of": cutoff_time("2026-10-15"), "cik": "0000000001",
            "quality": assess(draft, sources, "screen")}
    codex = render({**base, "settings": {"mode": "full", "backend": "codex"}})
    commands = codex[codex.index("## 下一步可用命令"):]
    assert "`pantheon codex-prepare 0000000001 --as-of 2026-10-15 --mode full --revise --output prepared/0000000001-full.json`" in commands
    assert "`pantheon show 0000000001 --as-of 2026-10-15 --mode full --codex`" in commands
    assert "`pantheon scenario-template 0000000001 --as-of 2026-10-15 --output scenarios-0000000001.json`" in commands
    assert "扩展为完整研究" not in commands
    screen = render({**base, "settings": {"mode": "screen", "backend": "openai"}, "valuation": {"scenarios": []}})
    commands = screen[screen.index("## 下一步可用命令"):]
    assert '`pantheon codex-prepare 0000000001 --as-of "$(date +%F)" --mode full --output prepared/0000000001-full.json`' in commands
    assert "`pantheon show 0000000001 --as-of 2026-10-15 --mode screen --backend openai`" in commands
    assert "scenario-template" not in commands and "--codex" not in commands
