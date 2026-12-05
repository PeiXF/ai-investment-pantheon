"""Figures quoted from SEC prose are shown only when quote, number, unit and scale verify."""

import io
import json
import shutil
import sys
from pathlib import Path

import pytest

from pantheon.cli import main
from pantheon.research import text_figures
from pantheon.research.report import render


SOURCE = "https://www.sec.gov/Archives/edgar/data/9999999999/999999999924000001/sample2023.htm"
PROSE = ("Sales to direct Customer A accounted for 12% of total revenue in fiscal year 2024, compared with 9% "
         "in fiscal year 2023. Remaining performance obligations were $84.5 million as of December 31, 2023, "
         "and the Company’s workforce was approximately 1,200 employees across two plants.")
TABLE = "Revenue by end market | Factory automation | $ | 120.4 | $ | 98.1"


def passage(identifier, text, *, source=SOURCE):
    return {"id": identifier, "accession": "9999999999-24-000001", "form": "10-K", "label": "申报原文",
            "locator": "Item 7 · 段落 4", "source": source, "filed": "2024-02-20", "period_end": "2023-12-31",
            "available_at": "2024-02-20T21:00:00.000000+00:00", "text": text}


SNAPSHOT = {"passages": [passage("T-prose", PROSE), passage("T-table", TABLE)],
            "facts": [{"id": "O-revenue", "tag": "Revenues", "unit": "USD", "value": "120400000"}]}


def figure(**changes):
    item = {"evidence_id": "T-prose", "subject": "最大直接客户占总营收的比例",
            "quote": "Sales to direct Customer A accounted for 12% of total revenue in fiscal year 2024",
            "value": "12", "unit": "percent", "scale": ""}
    return {**item, **changes}


def test_verbatim_percent_amount_and_count_are_kept_with_their_source():
    figures = text_figures.validate([
        figure(),
        figure(subject="期末剩余履约义务", quote="Remaining performance obligations were $84.5 million as of December 31, 2023",
               value="84.5", unit="USD", scale="million"),
        figure(subject="员工人数", quote="the Company's workforce was approximately 1,200 employees",
               value="1200", unit="count"),
    ], SNAPSHOT)
    assert [item["normalized_value"] for item in figures] == ["12", "84500000", "1200"]
    assert figures[0]["locator"] == "Item 7 · 段落 4" and figures[0]["accession"] == "9999999999-24-000001"
    assert text_figures.render_figure(figures[1]).startswith("期末剩余履约义务：84,500,000 美元。原文：")


@pytest.mark.parametrize(("changes", "message"), [
    ({"value": "13"}, "与摘录不符"),
    ({"unit": "USD"}, "与摘录不符"),
    ({"quote": "Remaining performance obligations were $84.5 million as of December 31, 2023",
      "value": "84.5", "unit": "USD", "scale": "billion"}, "与摘录不符"),
    ({"quote": "Customer A represented 12% of revenue in fiscal year 2024"}, "逐字定位"),
    ({"evidence_id": "T-table", "quote": TABLE, "value": "120.4", "unit": "count"}, "表格"),
    ({"evidence_id": "O-revenue"}, "SEC 正文段落"),
    ({"subject": "客户占比 12%"}, "claims"),
    ({"quote": "compared with 9% in fiscal year 2023", "value": "2023", "unit": "count"}, "与摘录不符"),
    ({"value": "12%"}, "照抄原文数字"),
    ({"quote": "for 12% of total"}, "一句或半句"),
])
def test_unverifiable_figures_are_rejected(changes, message):
    with pytest.raises(ValueError, match=message):
        text_figures.validate([figure(**changes)], SNAPSHOT)


def test_sources_outside_sec_archives_duplicates_and_overflow_are_rejected():
    outside = {"passages": [passage("T-prose", PROSE, source="https://example.com/release.htm")]}
    with pytest.raises(ValueError, match="SEC 正文段落"):
        text_figures.validate([figure()], outside)
    with pytest.raises(ValueError, match="重复"):
        text_figures.validate([figure(), figure()], SNAPSHOT)
    with pytest.raises(ValueError, match="最多12项"):
        text_figures.validate([figure()] * 13, SNAPSHOT)


def test_number_tokens_ignore_form_names_years_and_unit_words():
    assert text_figures.tokens("our Form 10-K for fiscal year 2024 and Q4 results") == set()
    found = text_figures.tokens("a 3 percentage points rise, 1.2 billion shares and US$2.5 trillion")
    assert {(str(value), unit, scale) for value, unit, scale in found} == {
        ("3", "percentage_points", ""), ("1.2", "shares", "billion"), ("2.5", "USD", "trillion"),
    }


@pytest.mark.parametrize("amount", ["-$2 billion", "$−2 billion", "($2 billion)", "($2) billion", "negative $2 billion"])
def test_negative_financial_figures_retain_their_sign(amount):
    quote = f"Operating cash flow was {amount} in the reporting period."
    snapshot = {"passages": [passage("T-prose", quote)]}
    signed = figure(subject="经营现金流", quote=quote, value="-2", unit="USD", scale="billion")
    [verified] = text_figures.validate([signed], snapshot)
    assert verified["normalized_value"] == "-2000000000"
    assert text_figures.render_figure(verified).startswith("经营现金流：-2,000,000,000 美元。")
    with pytest.raises(ValueError, match="符号"):
        text_figures.validate([{**signed, "value": "2"}], snapshot)


def test_quote_cannot_cut_off_a_sign_or_borrow_amount_from_a_range():
    source = "Operating cash flow was -$2 billion in the reporting period, after a 10–12% decline in revenue."
    snapshot = {"passages": [passage("T-prose", source)]}
    shortened = figure(subject="经营现金流", quote="$2 billion in the reporting period", value="2", unit="USD",
                       scale="billion")
    with pytest.raises(ValueError, match="符号"):
        text_figures.validate([shortened], snapshot)
    assert not any(unit == "percent" for _, unit, _ in text_figures.tokens(source))
    assert not text_figures.tokens("Sales growth ranged from 10% to 12% in the period.")
    assert text_figures.tokens("Operating cash flow ($2 billion) increased in the period") == set()


def test_loss_magnitude_and_explicit_negative_percentage_keep_distinct_signs():
    quote = "The company reported a loss of $2 billion and an operating margin of −3.5%."
    snapshot = {"passages": [passage("T-prose", quote)]}
    figures = text_figures.validate([
        figure(subject="亏损规模", quote=quote, value="2", unit="USD", scale="billion"),
        figure(subject="营业利润率", quote=quote, value="-3.5", unit="percent"),
    ], snapshot)
    assert [item["normalized_value"] for item in figures] == ["2000000000", "-3.5"]
    assert text_figures.render_figure(figures[1]).startswith("营业利润率：-3.5%。")


def test_codex_memo_renders_figures_from_filing_prose(tmp_path, monkeypatch, capsys):
    fixtures = Path(__file__).parent / "fixtures" / "sec" / "initial"
    files = tmp_path / "sec"
    shutil.copytree(fixtures, files)
    archive = files / "archive" / "999999999924000001"
    archive.mkdir(parents=True)
    signed_quote = "Operating cash flow was −$2 billion in the reporting period."
    (archive / "sample2023.htm").write_text(f"""
        <h2 id="business">Item 1. Business Overview</h2>
        <p>Fictional Components sells embedded factory controllers to automation customers under support contracts.</p>
        <h2 id="concentration">Item 7. Management's Discussion and Analysis</h2>
        <p>{PROSE} {signed_quote}</p>
    """, encoding="utf-8")
    data = tmp_path / "data"

    def cli(*args, draft=None, error=None):
        if draft is not None:
            monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(draft, ensure_ascii=False)))
        code = main(["--data-dir", str(data), *map(str, args)])
        output = capsys.readouterr()
        if error:
            assert code == 1 and error in output.err
            return None
        assert code == 0, output.err
        return output.out if args[0] == "show" else json.loads(output.out)

    scope = ("9999999999", "--as-of", "2024-08-19", "--mode", "screen")
    cli("sync", "9999999999", "--fixture", files)
    cli("filing-text", *scope, "--fixture", files)
    prepared = cli("codex-prepare", *scope, "--cached-only")
    assert prepared["draft_version"] == 5 and "text_figures" in prepared["instructions"]
    concentration = next(row for row in prepared["research"]["evidence"]["passages"] if "Customer A" in row["text"])
    draft = {
        "status": "等待",
        "findings": [
            {"topic": "客户集中", "kind": "披露", "text": "年报披露单一直接客户贡献显著营收。",
             "citations": [concentration["id"]]},
            {"topic": "客户议价", "kind": "缺口", "text": "需要核查主要客户的合同期限与续约条款。", "citations": []},
        ],
        "next_evidence": ["核查主要客户合同的期限和终止条款。"],
        "judgment": {"summary": "客户集中度是首要风险，需要核查合同条款。", "confidence": "低", "thesis": None,
                     "counterevidence": None, "falsification": None,
                     "priority_gap": {"evidence": "主要客户合同条款", "reason": "决定营收集中是否会转为议价压力"},
                     "change": None},
        "claims": [], "business_check": None, "owner_earnings": None, "growth_runway": None,
        "text_figures": [figure(evidence_id=concentration["id"]),
                         figure(evidence_id=concentration["id"], subject="经营现金流", quote=signed_quote,
                                value="-2", unit="USD", scale="billion")],
    }
    save = ("codex-save", *scope, "--research-key", prepared["research_key"])
    paraphrased = {**draft, "text_figures": [figure(evidence_id=concentration["id"],
                                                    quote="Customer A represented 12% of revenue in fiscal year 2024")]}
    cli(*save, draft=paraphrased, error="逐字定位")
    saved = cli(*save, draft=draft)
    assert saved["status"] == "saved"
    report = cli("show", *scope, "--codex", "--format", "markdown")
    assert "## 原文披露的数字" in report and "最大直接客户占总营收的比例：12%" in report
    assert "经营现金流：-2,000,000,000 美元" in report
    assert "sample2023.htm#concentration" in report


def test_legacy_memo_shows_quote_but_withholds_wrong_signed_display():
    source = "Operating cash flow was -$2 billion in the reporting period."
    document = {"cik": "9999999999", "as_of": "2024-08-19", "memo": {"status": "等待", "findings": [],
                "next_evidence": []}, "evidence": {"passages": [passage("T-prose", source)]},
                "settings": {"mode": "screen"}, "verified_text_figures": [
                    {**figure(subject="经营现金流", quote="$2 billion in the reporting period", value="2", unit="USD",
                              scale="billion"), "normalized_value": "2000000000"}]}
    report = render(document)
    assert "经营现金流：原文数字待复核" in report
    assert "经营现金流：2,000,000,000 美元" not in report


def test_saved_documents_without_figures_still_render():
    document = {"cik": "9999999999", "as_of": "2024-08-19", "memo": {"status": "等待", "findings": [],
                "next_evidence": []}, "evidence": {}, "settings": {"mode": "screen"}}
    assert "原文披露的数字" not in render(document)
