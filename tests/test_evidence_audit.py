"""Evidence tiers mark company-issued material, and the audit shows which conclusions lack SEC support."""

import json

import pytest

from pantheon.cli import main
from pantheon.edgar.filing_text import fetch_filing_text
from pantheon.edgar.sec import SecFixture, sync
from pantheon.research import audit, codex, report
from pantheon.research.evidence import tier
from pantheon.research.workflow import show
from pantheon.skills import Skills
from pantheon.storage.db import database
from run_offline import sample_draft
from test_research_quality import CIK, NEW, seed_archives

TIER_ONE_ONLY = "核心论点只有公司自行发布的材料支持，需用 SEC 申报核实"


def test_tiers_follow_the_source_and_third_parties_need_a_license():
    assert tier({"id": "O-1"}) == tier({"id": "R-1"}) == tier({"id": "F-1"}) == 1
    assert tier({"id": "T-1", "label": "申报原文"}) == tier({"id": "T-1", "label": "代理声明"}) == 1
    assert tier({"id": "T-1", "label": "业绩附件"}) == tier({"id": "T-1", "tier": 2}) == 2
    assert tier({"id": "X-1", "tier": 3, "license": "专利数据库商业授权"}) == 3
    with pytest.raises(ValueError, match="数据授权"):
        tier({"id": "X-1", "tier": 3})


def test_conclusions_resting_on_company_releases_are_marked(tmp_path, capsys):
    initial, revised = seed_archives(tmp_path)
    skills = Skills()
    database_path = tmp_path / "research.sqlite3"
    with database(database_path) as connection:
        sync(connection, SecFixture(initial), CIK)
        sync(connection, SecFixture(revised), CIK)
        fetch_filing_text(connection, SecFixture(revised), CIK, NEW, "financial")
        prepared = codex.prepare(connection, skills, CIK, NEW, "financial")
        evidence = prepared["research"]["evidence"]
        release = next(row for row in evidence["passages"] if row["label"] == "业绩附件")
        assert release["tier"] == 2
        assert {row["tier"] for row in evidence["passages"] if row["label"] != "业绩附件"} <= {1}
        assert "证据分三级" in prepared["instructions"]

        fact = evidence["facts"][0]["id"]
        thesis = {"text": "新项目流失给竞争对手，季度收入承压。", "citations": [release["id"]]}
        draft = sample_draft(prepared)
        draft["judgment"] = {**draft["judgment"], "thesis": thesis}
        key = prepared["research_key"]
        weak = codex.validate(connection, skills, CIK, NEW, "financial", key, draft)
        assert weak["status"] == "valid" and TIER_ONE_ONLY in weak["quality"]["issues"]
        supported = {**draft, "judgment": {**draft["judgment"], "thesis": {**thesis, "citations": [release["id"], fact]}}}
        assert TIER_ONE_ONLY not in codex.validate(connection, skills, CIK, NEW, "financial", key, supported)[
            "quality"]["issues"]

        codex.save(connection, skills, CIK, NEW, "financial", key, draft)
        document = show(connection, CIK, NEW, "financial")
        result = document["evidence_audit"]
        assert "核心论点" in result["without_tier_one"] and result["cited"]["2"] == 1
        assert {"path": "judgment.thesis", "label": "核心论点", "tiers": [2]} in result["conclusions"]
        text = report.render(document)
        assert "〔二级〕" in text and "〔一级〕" in text and "## 证据分级" in text
        assert "缺少一级证据支持的结论：核心论点" in text

        summary = audit.summarize(connection)
        buffett = summary["masters"]["buffett"]
        assert (buffett["memos"], buffett["audited"], buffett["cited"]["2"]) == (1, 1, 1)
        assert buffett["conclusions_without_tier_one"] >= 1 and 0 < buffett["tier_one_share"] < 1

    assert main(["--db", str(database_path), "audit", "--format", "text"]) == 0
    output = capsys.readouterr().out
    assert "沃伦·巴菲特 · 底稿 1 份" in output and "核心论点" in output
    assert main(["--db", str(database_path), "audit", "--master", "munger"]) == 0
    assert json.loads(capsys.readouterr().out) == {"masters": {}, "memos": []}
