"""Offline acceptance of sourced, decision-oriented Codex reports on synthetic filings."""

import io
import json
import shutil
import sys
from copy import deepcopy
from pathlib import Path

from pantheon.cli import main


CIK = "9999999999"
SEC_FIXTURES = Path(__file__).parent / "fixtures" / "sec"
ANNUAL = "9999999999-24-000001"
QUARTER = "9999999999-24-000002"
AMENDED_QUARTER = "9999999999-24-000003"
EARNINGS = "9999999999-24-000005"
INITIAL = "2024-08-19"
NEW = "2024-10-31"


def write_archive(directory, accession, documents):
    target = directory / "archive" / accession.replace("-", "")
    target.mkdir(parents=True)
    for name, content in documents.items():
        (target / name).write_text(content, encoding="utf-8")


def seed_archives(tmp_path):
    initial = tmp_path / "initial-sec"
    revised = tmp_path / "revised-sec"
    shutil.copytree(SEC_FIXTURES / "initial", initial)
    shutil.copytree(SEC_FIXTURES / "revised", revised)
    for directory in (initial, revised):
        company_facts = directory / "companyfacts" / f"CIK{CIK}.json"
        raw = json.loads(company_facts.read_text())
        us_gaap = raw["facts"]["us-gaap"]
        annual = next(row for row in us_gaap["NetIncomeLoss"]["units"]["USD"] if row["accn"] == ANNUAL)
        for tag, unit, value in (("DepreciationDepletionAndAmortization", "USD", 14_000_000),
                                 ("WeightedAverageNumberOfDilutedSharesOutstanding", "shares", 10_000_000),
                                 ("IncreaseDecreaseInOperatingCapital", "USD", 2_000_000)):
            us_gaap[tag] = {"units": {unit: [{**annual, "val": value}]}}
        company_facts.write_text(json.dumps(raw), encoding="utf-8")
    write_archive(initial, ANNUAL, {"sample2023.htm": """
        <h2 id="business-overview">Item 1. Business Overview</h2>
        <p>Fictional Components sells embedded factory controllers and associated support contracts.
        Customers renew support because switching vendors requires requalifying existing lines.</p>
        <h2 id="competition">Item 1A. Risk Factors</h2>
        <p>Customers with new factory lines can qualify competing controllers without switching a current
        line. Competition for new installations can reduce growth despite renewals on existing equipment.</p>
    """})
    write_archive(initial, QUARTER, {"sampleq2.htm": """
        <h2 id="cash-flow">Management's Discussion and Analysis</h2>
        <p>Working capital for controller production increased as inventory was built ahead of customer launches.</p>
    """})
    write_archive(revised, EARNINGS, {
        f"{EARNINGS}-index.htm": """
            <table><tr><td>1</td><td>Primary</td><td><a href="sampleearnings.htm">Form</a></td><td>8-K</td></tr>
            <tr><td>2</td><td>Release</td><td><a href="synthetic-release.htm">Release</a></td><td>EX-99.1</td></tr></table>
        """,
        "sampleearnings.htm": "<p>Item 2.02. Results of Operations are discussed in the attached release.</p>",
        "synthetic-release.htm": """
            <h2 id="outlook">Financial Highlights</h2>
            <p>In this synthetic release the company reports lower third-quarter revenue following a loss of new
            factory projects to a competing controller supplier. Existing support renewals were stable.</p>
        """,
    })
    return initial, revised


# The fixture files a single 10-K, so there are too few years for a growth history and the full memo stays partial.
NO_GROWTH_HISTORY = {"status": "partial", "issues": ["缺少增长历史计算（G-），无法给出增长区间"]}


def value_claim(observation):
    return {
        "operation": "value", "evidence_id": observation["id"], "metric": observation["tag"],
        **{key: observation[key] for key in ("unit", "start", "end", "value")}, "comparison_id": None,
    }


def quarter_revenue(evidence, accession):
    return next(row for row in evidence["facts"] if row["kind"] == "quarter" and row["end"] == "2024-06-30"
                and row["accession"] == accession and row["tag"] in {
                    "Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet",
                })


def test_codex_cli_research_quality_through_disclosure_update(tmp_path, monkeypatch, capsys):
    initial_files, revised_files = seed_archives(tmp_path)
    data = tmp_path / "app-data"

    def cli(*args, draft=None, markdown=False, error_message=None):
        if draft is not None:
            monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(draft, ensure_ascii=False)))
        code = main(["--data-dir", str(data), *map(str, args)])
        output = capsys.readouterr()
        if error_message:
            assert code == 1 and error_message in output.err and not output.out
            return None
        assert code == 0, output.err
        return output.out if markdown else json.loads(output.out)

    initial_scope = (CIK, "--as-of", INITIAL)
    cli("sync", CIK, "--fixture", initial_files)
    assert not cli("filing-text", *initial_scope, "--fixture", initial_files)["unavailable"]
    prepared = cli("codex-prepare", *initial_scope, "--cached-only")
    assert prepared["status"] == "ready" and prepared["draft_version"] == 5
    evidence = prepared["research"]["evidence"]
    screen = cli("codex-prepare", *initial_scope, "--mode", "screen", "--cached-only")
    assert {row["id"] for row in evidence["passages"]} > {
        row["id"] for row in screen["research"]["evidence"]["passages"]
    }
    assert "capital_checks" not in screen["research"]["evidence"]
    allocation_check = next(row for row in evidence["capital_checks"]
                            if row["section"] == "capital_allocation" and row["end"] == "2023-12-31")
    assert not allocation_check["ambiguous"]
    assert allocation_check["metrics"]["acquisition_cash"]["value"] is None

    annual = next(row for row in evidence["passages"] if "requalifying existing lines" in row["text"])
    competitive = next(row for row in evidence["passages"] if "competing controllers" in row["text"])
    def anchor(row, text):
        return {"citations": [row["id"]], "anchor": {"evidence_id": row["id"], "quote": text}}

    def latest_annual(tag):
        return next(row["id"] for row in evidence["facts"] if row["tag"] == tag and row["accession"] == ANNUAL
                    and row["kind"] == "annual" and row["end"] == "2023-12-31")

    thesis = "现有产线需要重新认证，支持服务续订有成本优势。"
    draft = {
        "status": "等待",
        "findings": [
            {"topic": "现有产线", "kind": "披露", "text": "原文列出重新认证要求。", "citations": [annual["id"]]},
            {"topic": "新增产线", "kind": "推断", "text": "新线的项目竞争会拖慢装机增长。", "citations": [competitive["id"]]},
            {"topic": "资产投资", "kind": "推断", "text": "长期扩张需要对照固定资产购置及新线订单。",
             "citations": [allocation_check["id"]]},
        ],
        "claims": [value_claim(quarter_revenue(evidence, QUARTER))],
        "business_check": {
            "earning": {"payer": "自动化生产企业", "mechanism": "工厂购买嵌入式控制器及配套支持合同。",
                        **anchor(annual, "Fictional Components sells embedded factory controllers and associated support contracts.")},
            "repeat": {"mechanism": thesis, **anchor(annual, "Customers renew support because switching vendors requires requalifying existing lines.")},
            "failure": {"mechanism": "竞争者可赢下新增厂线，减少未来服务的可续订装机。", "signal": "新工厂设备招标连续丢单",
                        **anchor(competitive, competitive["text"])},
            "open_question": {"question": "现有客户新建产线是否沿用原供应商", "evidence_needed": "新建产线按供应商统计的招标结果",
                              "decision_impact": "判断续订优势能否延伸到新装机"},
        },
        "owner_earnings": {
            "net_income_id": latest_annual("NetIncomeLoss"), "depreciation_id": latest_annual("DepreciationDepletionAndAmortization"),
            "shares_id": latest_annual("WeightedAverageNumberOfDilutedSharesOutstanding"), "adjustments": [], "low_basis": None,
            "maintenance_capex": {"normal": "10000000", "low": "16000000", "rationale": "以披露购置额为情景参照，假设部分用于维护设备。",
                                  "citations": [latest_annual("PaymentsToAcquirePropertyPlantAndEquipment")]},
            "working_capital": {"normal": "1000000", "low": "3000000", "rationale": "围绕披露的营运资金变动设定两档情景。",
                                "citations": [latest_annual("IncreaseDecreaseInOperatingCapital")]},
        },
        "growth_runway": None,
        "next_evidence": ["补查新增项目中标率与现有支持续订。"],
        "judgment": {
            "summary": "现有装机支撑服务续订，新项目增长更受竞争影响。",
            "confidence": "中",
            "thesis": {"text": thesis, "citations": [annual["id"]]},
            "counterevidence": {"text": "新项目无需切换原有设备，可被其他厂商赢得。", "citations": [competitive["id"]]},
            "falsification": {"condition": "老客户可在不重新认证的情况下换供应商。", "review": "下一份年度风险因素披露。"},
            "priority_gap": {"evidence": "新增产线分供应商中标率", "reason": "区分增量竞争和存量替换"},
            "change": None,
        },
    }
    mismatched = deepcopy(draft)
    mismatched["claims"][0]["metric"] = "OperatingIncomeLoss"
    save_initial = ("codex-save", *initial_scope, "--research-key", prepared["research_key"])
    cli(*save_initial, draft=mismatched, error_message="指标、单位、期间或数值与证据不符")
    mislabeled = deepcopy(draft)
    mislabeled["findings"][-1]["kind"] = "披露"
    cli(*save_initial, draft=mislabeled, error_message="无效证据引用")
    assert cli("memos", "--codex") == []
    first = cli(*save_initial, draft=draft)
    assert first["quality"] == NO_GROWTH_HISTORY
    opened = cli("show", *initial_scope, "--codex")
    assert opened["business_check_quality"]["status"] == "ready"
    cases = opened["owner_earnings"]["scenarios"]
    assert cases["normal"]["owner_earnings"] == "96000000" and cases["low"]["per_share"] == "8.800000"
    capital = opened["capital_review"]
    assert capital["incremental_returns"]["windows"]["3"]["value"] is None
    amount = capital["capital_allocation"]["years"][0]["metrics"]["productive_asset_purchases"]
    assert amount["value"] is not None and set(amount["evidence_ids"]) <= set(capital["allocation_sources"])

    revised_scope = (CIK, "--as-of", NEW)
    cli("sync", CIK, "--fixture", revised_files)
    fetched = cli("filing-text", *revised_scope, "--fixture", revised_files)
    assert {item["accession"] for item in fetched["unavailable"]} == {AMENDED_QUARTER}
    assert any(item["role"] == "exhibit" and item["accession"] == EARNINGS for item in fetched["sources"])
    before = cli("codex-prepare", CIK, "--as-of", "2024-10-30T20:14:59Z", "--cached-only")
    assert all(row["accession"] != EARNINGS for row in before["research"]["evidence"]["passages"])
    prepared = cli("codex-prepare", *revised_scope, "--cached-only")
    assert prepared["baseline"]["memo_id"] == first["memo_id"]
    evidence = prepared["research"]["evidence"]
    release = next(row for row in evidence["passages"] if "renewals were stable" in row["text"])
    assert release["label"] == "业绩附件" and release["id"] in prepared["research"]["changes"]["added_passages"]

    revised = deepcopy(draft)
    revised["findings"][-1]["citations"] = [next(row["id"] for row in evidence["capital_checks"]
                                                if row["section"] == "capital_allocation" and row["end"] == "2023-12-31")]
    revised["claims"] = [value_claim(quarter_revenue(evidence, AMENDED_QUARTER))]
    revised["judgment"]["change"] = {
        "prior": thesis, "impact": "公告称新增项目丢单，降低扩张预期；现有服务续订保持稳定。",
        "citations": [release["id"], revised["claims"][0]["evidence_id"]],
    }
    revised["judgment"]["counterevidence"] = {
        "text": "报告期内项目丢单，实际竞争超出原先只看续订数据的判断。", "citations": [release["id"]],
    }
    save_revision = ("codex-save", *revised_scope, "--research-key", prepared["research_key"])
    invented_prior = deepcopy(revised)
    invented_prior["judgment"]["change"]["prior"] = "此前认为该公司的竞争地位毫无风险。"
    cli(*save_revision, draft=invented_prior, error_message="旧底稿中的实际论点")
    updated = cli(*save_revision, draft=revised)
    assert updated["quality"] == NO_GROWTH_HISTORY
    reopened = cli("show", *revised_scope, "--codex")
    assert reopened["baseline_id"] == first["memo_id"] and reopened["verified_claims"][0]["value"] == "195000000"
    report = cli("show", *revised_scope, "--codex", "--format", "markdown", markdown=True)
    assert "## 新披露的影响" in report and "降低扩张预期" in report
    assert "synthetic-release.htm#outlook" in report and "营收为 195,000,000 美元" in report
    assert "## 新增投入资本回报" in report and "## 资本配置" in report
    assert report.index("## 核心论点") < report.index("## 研究发现")
    assert cli("codex-prepare", *revised_scope, "--cached-only")["memo_id"] == updated["memo_id"]
    refinement = deepcopy(revised)
    refinement["judgment"].update(change=None, summary="存量续订与新增项目使用不同的竞争机制。")
    plan = cli("codex-prepare", *revised_scope, "--cached-only", "--revise")
    save_refinement = ("codex-save", *revised_scope, "--revise", "--research-key", plan["research_key"])
    refined = cli(*save_refinement, draft=refinement)
    assert refined["memo_id"] != updated["memo_id"]
    cli(*save_refinement, draft=refinement, error_message="重新准备")

    partial_scope = (*revised_scope, "--mode", "financial")
    incomplete = deepcopy(draft)
    incomplete["findings"] = [
        {"topic": "附注", "kind": "缺口", "text": "需取得义务期限表。", "citations": []},
        {"topic": "欠款", "kind": "缺口", "text": "需要了解回款条款。", "citations": []},
    ]
    incomplete["claims"] = []
    incomplete["business_check"] = None
    incomplete["owner_earnings"]["maintenance_capex"] = None
    incomplete["judgment"].update(thesis=None, counterevidence=None, falsification=None, confidence="低",
                                 summary="现有材料不足以判断资金义务。")
    prepared = cli("codex-prepare", *partial_scope, "--cached-only")
    partial = cli("codex-save", *partial_scope, "--research-key", prepared["research_key"], draft=incomplete)
    assert partial["status"] == "saved" and partial["quality"]["status"] == "partial"
    report = cli("show", *partial_scope, "--codex", "--format", "markdown", markdown=True)
    assert "**完成度** 证据有限" in report and "**研究状态** 无法判断" in report
    assert "维持性资本支出的有据区间" in report

    # A structured quote is bound to both cases from prepare through the saved report.
    spec = json.loads((SEC_FIXTURES.parent / "scenarios.json").read_text())
    conservative = spec["scenarios"][0]
    downside = deepcopy(conservative)
    downside.update(name="下行情景", assumptions=["虚构案例，销量走弱使可持续现金下降。"])
    downside["calc"]["annual_cash_flows"] = [80_000_000] * 3
    downside["calc"]["terminal"]["base_cash_flow"] = 80_000_000
    spec["scenarios"] = [conservative, downside]
    spec["priority"] = {"conservative_scenario": conservative["name"], "downside_scenario": downside["name"], "quote": {
        "cik": CIK, "ticker": "FCTN", "currency": "USD", "price": 20, "kind": "close", "as_of": "2024-08-16",
        "source": "https://example.invalid/test-quote",
    }}
    scenario_file = tmp_path / "pricing.json"
    scenario_file.write_text(json.dumps(spec), encoding="utf-8")
    pricing_scope = (*initial_scope, "--mode", "screen", "--scenarios", scenario_file)
    price_study = cli("codex-prepare", *pricing_scope, "--cached-only")
    assessment = price_study["research"]["valuation"]["price_assessment"]
    assert assessment["status"] == "robust_margin" and assessment["quote"]["as_of"] == "2024-08-16"
    quick_draft = {**draft, "owner_earnings": None, "findings": draft["findings"][:2]}
    cli("codex-save", *pricing_scope, "--research-key", price_study["research_key"], draft=quick_draft)
    shown = cli("show", *initial_scope, "--mode", "screen", "--codex", "--format", "markdown", markdown=True)
    assert "完整压力底线" in shown and "https://example.invalid/test-quote" in shown
    downside["calc"]["share_count"] = 24_000_000
    scenario_file.write_text(json.dumps(spec), encoding="utf-8")
    cli("codex-prepare", *pricing_scope, "--cached-only", error_message="股数都需要对应已核对的时点普通股数")


def test_passages_fill_the_codex_budget_instead_of_failing(tmp_path, monkeypatch, capsys):
    import pytest

    from pantheon.common import canonical
    from pantheon.edgar.filing_text import excerpt_bytes
    from pantheon.research import workflow
    from pantheon.skills import Skills
    from pantheon.storage.db import database

    initial_files, _ = seed_archives(tmp_path)
    data = tmp_path / "app-data"
    for args in (("sync", CIK, "--fixture", initial_files), ("filing-text", CIK, "--as-of", INITIAL, "--fixture", initial_files)):
        assert main(["--data-dir", str(data), *map(str, args)]) == 0
    capsys.readouterr()
    with database(data / "research.sqlite3") as connection:
        full = workflow.build_input(connection, Skills(), CIK, INITIAL, "full")
        passages = full.evidence["passages"]
        assert len(passages) >= 2
        others = {key: value for key, value in full.evidence.items() if key != "passages"}
        fixed = len(full.instructions.encode()) + len(
            canonical({"evidence": workflow.payload_evidence(others), "valuation": None}).encode())
        monkeypatch.setattr(workflow, "MAX_RESEARCH_INPUT_BYTES", fixed + workflow.PASSAGE_MARGIN + excerpt_bytes(passages[0]))
        trimmed = workflow.build_input(connection, Skills(), CIK, INITIAL, "full")
        assert trimmed.evidence["passages"] == passages[:1] and trimmed.fingerprint != full.fingerprint
        _, payload = workflow.research_payload(trimmed, None)
        assert len((trimmed.instructions + payload).encode()) <= workflow.MAX_RESEARCH_INPUT_BYTES

        monkeypatch.setattr(workflow, "MAX_RESEARCH_INPUT_BYTES", len(full.instructions.encode()))
        starved = workflow.build_input(connection, Skills(), CIK, INITIAL, "full")
        assert starved.evidence["passages"] == []
        with pytest.raises(ValueError, match="输入上限"):
            workflow.research_payload(starved, None)


def test_dimensional_facts_yield_to_a_passage_floor_in_priority_order(monkeypatch):
    from pantheon.research import workflow

    def fact(index, category, form):
        return {"id": f"D-{index}", "accession": "0000000001-25-000001", "tag": "Revenues", "unit": "USD",
                "start": "2024-01-01", "end": "2024-12-31", "kind": "annual", "value": "1" * 12,
                "members": {"StatementBusinessSegmentsAxis": f"x:Member{index}" + "x" * 80}, "category": category,
                "ambiguous": False, "form": form, "label": "long label " * 10, "source": "https://www.sec.gov/" + "a" * 90}

    rows = ([fact(index, "products", "10-Q") for index in range(20)] + [fact(20 + index, "segments", "10-K") for index in range(20)]
            + [fact(40 + index, "concentration", "10-K") for index in range(5)])
    evidence = {"facts": [], "filings": [], "calculations": [], "segment_facts": rows}
    with monkeypatch.context() as patch:
        patch.setattr(workflow, "MAX_RESEARCH_INPUT_BYTES", workflow.PASSAGE_MARGIN + workflow.PASSAGE_FLOOR + 6_000)
        workflow.fit_segment_facts("说明", evidence, None)
        kept = {row["category"] for row in evidence["segment_facts"]}
        assert workflow.passage_budget("说明", evidence, None) >= workflow.PASSAGE_FLOOR
        assert "concentration" in kept and "products" not in kept and len(evidence["segment_facts"]) < len(rows)
        assert [row["id"] for row in evidence["segment_facts"]] == sorted(
            (row["id"] for row in evidence["segment_facts"]), key=lambda key: int(key[2:]))
    roomy = {**evidence, "segment_facts": list(rows)}
    workflow.fit_segment_facts("说明", roomy, None)
    assert roomy["segment_facts"] == rows
