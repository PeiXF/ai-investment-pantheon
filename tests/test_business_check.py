from copy import deepcopy
from html import escape

import pytest

from pantheon.research.business_check import assess, render_lines


EARNING = "Manufacturers purchase embedded factory controllers and pay annual service fees to monitor production lines."
REPEAT = "Existing customers renew their support contracts because switching suppliers requires requalifying installed production lines."
FAILURE = "Competing controller suppliers can win new factory lines without the customer having to replace installed equipment."
SOURCE = "https://www.sec.gov/Archives/edgar/data/123/000000012326000001/report.htm"


def anchor(identifier, quote):
    return {"evidence_id": identifier, "quote": quote}


def evidence():
    return {
        "passages": [
            {"id": "T-earn", "text": EARNING, "source": SOURCE},
            {"id": "T-other", "text": f"{REPEAT} {FAILURE}", "source": f"{SOURCE}#risk"},
        ],
        "facts": [{"id": "O-sales", "value": "18000000", "tag": "Revenues"}],
        "calculations": [{"id": "C-cash", "value": "10000", "formula": "reported_cfo_minus_total_capex"}],
        "filings": [{"id": "F-index", "source": SOURCE}],
    }


def check():
    return {
        "earning": {"payer": "有自动化产线的制造厂", "mechanism": "制造厂购买控制器并按年付费监控生产线。",
                    "citations": ["T-earn", "O-sales"], "anchor": anchor("T-earn", EARNING)},
        "repeat": {"mechanism": "换供应商会让现有产线重新认证，制造厂倾向续订原厂支持。",
                   "citations": ["T-other"], "anchor": anchor("T-other", REPEAT)},
        "failure": {"mechanism": "竞争对手可从空白产线抢走新项目，削弱接下来可续订的装机池。",
                    "signal": "新建产线的订单份额持续下降", "citations": ["T-other", "C-cash"],
                    "anchor": anchor("T-other", FAILURE)},
        "open_question": {"question": "现有客户转建新线时是否仍购买原厂控制器",
                          "evidence_needed": "现有客户转建新线的供应商招标结果",
                          "decision_impact": "结果会决定续订优势是否能延伸为新装机增长"},
    }


def test_current_sec_evidence_supports_each_business_question():
    draft = check()
    draft["earning"]["anchor"]["quote"] = EARNING.replace("purchase embedded", "purchase\n  embedded")
    assert assess(draft, evidence()) == {"status": "ready", "issues": [], "passage_ids": ["T-earn", "T-other"]}


def test_complete_legacy_and_partial_drafts_have_distinct_statuses():
    assert assess(None, evidence()) == {"status": "legacy", "issues": [], "passage_ids": []}
    draft = check()
    draft["earning"] = None
    draft["repeat"].update(citations=["O-sales"], anchor=None)
    draft["open_question"] = None
    result = assess(draft, evidence())
    assert result["status"] == "partial" and result["passage_ids"] == ["T-other"]
    assert any("盈利机制" in issue for issue in result["issues"])
    assert any("复购或竞争优势缺少" in issue for issue in result["issues"])
    assert any("首要待证问题" in issue for issue in result["issues"])


@pytest.mark.parametrize("quote", (
    "We face intense competition in highly competitive markets, and this may adversely affect our financial condition and results of operations.",
    "The Company records pension assets and accumulated benefit obligations using their fair value at year end.",
))
def test_boilerplate_and_unrelated_sec_text_do_not_clear_failure_gate(quote):
    snapshot = evidence()
    snapshot["passages"][1]["text"] += f" {quote}"
    draft = check()
    draft["failure"]["anchor"]["quote"] = quote
    draft["earning"]["payer"] = "客户"
    result = assess(draft, snapshot)
    assert result["status"] == "partial"
    assert any("失效路径的原文摘录过于笼统" in issue for issue in result["issues"])
    assert any("付款方过于笼统" in issue for issue in result["issues"])


def test_quote_must_appear_in_the_snapshot_passage_and_support_distinct_failure():
    draft = check()
    draft["failure"]["anchor"] = anchor("T-other", "Available competitors acquired all existing customer contracts.")
    result = assess(draft, evidence())
    assert result["status"] == "partial"
    assert any("无法在所引 SEC 正文定位" in issue for issue in result["issues"])
    draft["failure"]["anchor"] = anchor("T-other", REPEAT)
    reused = assess(draft, evidence())
    assert reused["status"] == "partial"
    assert any("独立于正面机制" in issue for issue in reused["issues"])


@pytest.mark.parametrize("identifier", ["F-index", "T-not-current", "O-conflict"])
def test_unavailable_or_nonsubstantive_evidence_id_is_rejected(identifier):
    snapshot = evidence()
    snapshot["facts"].append({"id": "O-conflict", "value": "0", "ambiguous": True})
    draft = check()
    draft["earning"]["citations"].append(identifier)
    with pytest.raises(ValueError, match="本次无冲突"):
        assess(draft, snapshot)


def test_quantitative_prose_requires_a_structured_claim():
    draft = check()
    draft["earning"]["mechanism"] = "公司每年从制造商取得营收 30 亿美元。"
    with pytest.raises(ValueError, match="结构化 claims"):
        assess(draft, evidence())


def test_render_lines_escapes_text_and_shows_each_citations():
    draft = deepcopy(check())
    draft["earning"]["payer"] = "采购 <工控设备> 的制造厂"
    lines = render_lines(draft, cited=lambda text, identifiers: f"{escape(text)} [{', '.join(identifiers)}]", escape=escape)
    assert "&lt;工控设备&gt;" in lines[0]
    assert "[T-earn, O-sales]" in lines[0]
    assert "观察信号" in lines[3] and "查什么" in lines[5]
    assert render_lines(None, cited=None, escape=None) == []
