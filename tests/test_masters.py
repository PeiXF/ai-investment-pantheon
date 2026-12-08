"""Masters share the evidence platform but keep their own skills, draft sections and memo chains."""

import json
import re
import sqlite3
from pathlib import Path
from types import MappingProxyType

import pytest

from pantheon import masters
from pantheon.cli import main
from pantheon.edgar.sec import SecFixture, sync
from pantheon.masters import (BUFFETT, DEFAULT_MASTER, EVIDENCE_SOURCES, MASTERS, MOAT, RESEARCH_MODES, SPECIALISTS,
                              Master, qualitative_section, research_plan)
from pantheon.monitoring import scheduler as monitor
from pantheon.finance.classification import CLASSES
from pantheon.research import codex, conditions, report, workflow
from pantheon.research.draft import CORE_FIELDS, OPTIONAL_FIELDS, research_checks
from pantheon.research.workflow import build_input, show
from pantheon.skills import DEFAULT_ROOT, SOURCES, VERSIONS, Skills
from pantheon.storage import ledger
from pantheon.storage.db import SCHEMA_VERSION, database
from run_offline import sample_draft
from test_committee import AS_OF as HISTORY_AS_OF
from test_committee import CIK as HISTORY_CIK
from test_marks import history  # noqa: F401  (a fixture: six comparable years, classed as cyclical)

ROOT = Path(__file__).resolve().parents[1]
CIK = "9999999999"
BEFORE = "2024-08-19"
INITIAL = SecFixture(ROOT / "tests/fixtures/sec/initial")
# Keys a saved memo document already uses; a section result is stored beside them under its own name.
DOCUMENT_KEYS = {"cik", "as_of", "fingerprint", "settings", "baseline_id", "evidence", "changes", "snapshot_hash",
                 "valuation", "valuation_status", "memo", "quality", "verified_claims", "verified_text_figures",
                 "capital_review", "business_check_quality", "research_status", "monitor_job", "id", "created_at"}


@pytest.fixture
def second_master(monkeypatch):
    """A synthetic master that reuses Buffett's method files, so the platform can be tested with two masters."""
    tester = Master(
        key="tester", name="测试大师", skill=BUFFETT.skill,
        modes=research_plan({"screen": {BUFFETT.skill: ()},
                             "full": {BUFFETT.skill: (), MOAT: ("references/moat-evidence.md",)}}),
        sections=(qualitative_section("inversion", "反向检验", "什么情况会让这项投资失败", modes=("full",)),),
    )
    monkeypatch.setattr(masters, "MASTERS", MappingProxyType({**MASTERS, tester.key: tester}))
    return tester


def test_registry_matches_skills_and_draft_contract():
    assert DEFAULT_MASTER in MASTERS and BUFFETT.skill == "buffett-investing"
    assert list(SOURCES) == list(VERSIONS)
    assert {name for name, source in SOURCES.items() if source.startswith("specialists/")} == set(SPECIALISTS)
    reserved = set(CORE_FIELDS) | set(OPTIONAL_FIELDS) | DOCUMENT_KEYS
    for master in MASTERS.values():
        assert SOURCES[master.skill] == f"masters/{master.key}"
        assert (DEFAULT_ROOT / SOURCES[master.skill] / "SKILL.md").is_file()
        assert "full" in master.modes and set(master.modes) <= set(RESEARCH_MODES)
        for plan in master.modes.values():
            assert master.skill in plan and set(plan) <= set(VERSIONS)
        names = [section.name for section in master.sections]
        assert len(names) == len(set(names)) and not set(names) & reserved
        assert all(section.instructions.endswith("\n") for section in master.sections)
        for source, modes in master.evidence:
            assert source in EVIDENCE_SOURCES and modes and set(modes) <= set(master.modes)


def test_buffett_keeps_the_draft_contract_it_had_before_masters():
    checks = research_checks([(section.name, section.instructions) for section in BUFFETT.sections])
    assert "必须提交 business_check、owner_earnings 和 growth_runway 三个字段。" in checks
    assert checks.index("business_check 回答谁付钱") < checks.index("owner_earnings 在有证据时") \
        < checks.index("growth_runway 回答")
    assert "必须提交 business_check 字段。" in research_checks()
    assert [master["key"] for master in masters.describe()] == list(MASTERS)


def test_masters_keep_separate_memo_chains_and_their_own_sections(tmp_path, second_master):
    skills = Skills()
    with database(tmp_path / "research.sqlite3") as connection:
        sync(connection, INITIAL, CIK)
        prepared = codex.prepare(connection, skills, CIK, BEFORE, "full")
        buffett = codex.save(connection, skills, CIK, BEFORE, "full", prepared["research_key"], sample_draft(prepared))
        assert buffett["master"] == DEFAULT_MASTER

        mine = codex.prepare(connection, skills, CIK, BEFORE, "full", master="tester")
        assert mine["status"] == "ready" and mine["master"] == "tester" and mine["baseline"] is None
        assert mine["research_key"] != prepared["research_key"]
        assert "必须提交 business_check 和 inversion 两个字段" in mine["instructions"]
        assert "inversion 回答：什么情况会让这项投资失败" in mine["instructions"]
        assert "owner_earnings 在有证据时" not in mine["instructions"]
        with pytest.raises(ValueError, match="测试大师不支持 moat"):
            codex.prepare(connection, skills, CIK, BEFORE, "moat", master="tester")

        draft = {key: value for key, value in sample_draft(mine).items() if key not in ("owner_earnings", "growth_runway")}
        key = mine["research_key"]
        assert codex.validate(connection, skills, CIK, BEFORE, "full", prepared["research_key"], {**draft, "inversion": None},
                              master="tester")["status"] == "stale"
        unknown = codex.validate(connection, skills, CIK, BEFORE, "full", key, {**sample_draft(mine), "inversion": None},
                                 master="tester")
        assert unknown["status"] == "invalid" and [issue["path"] for issue in unknown["issues"]] == ["growth_runway", "owner_earnings"]
        missing = codex.validate(connection, skills, CIK, BEFORE, "full", key, {**draft, "inversion": None},
                                 master="tester")
        assert missing["status"] == "valid" and "缺少有据的反向检验" in missing["quality"]["issues"]
        fact = mine["research"]["evidence"]["facts"][0]["id"]
        numbers = codex.validate(connection, skills, CIK, BEFORE, "full", key,
                                 {**draft, "inversion": {"text": "毛利率跌到 12% 就会失败。", "citations": [fact]}},
                                 master="tester")
        assert numbers["status"] == "invalid" and numbers["issues"][0]["path"] == "inversion.text"

        argued = {"text": "主要客户改用自建方案会削弱续约。", "citations": [fact]}
        saved = codex.save(connection, skills, CIK, BEFORE, "full", key, {**draft, "inversion": argued}, master="tester")
        assert saved["master"] == "tester" and saved["memo_id"] != buffett["memo_id"]

        assert codex.prepare(connection, skills, CIK, BEFORE, "full")["status"] == "unchanged"
        assert codex.prepare(connection, skills, CIK, BEFORE, "full", master="tester")["memo_id"] == saved["memo_id"]
        assert show(connection, CIK, BEFORE, "full")["id"] == buffett["memo_id"]
        document = show(connection, CIK, BEFORE, "full", master="tester")
        assert document["settings"]["master"] == "tester" and "owner_earnings" not in document
        assert document["inversion"] == {"status": "ready", **argued}
        text = report.render(document)
        assert "**大师** 测试大师" in text and "## 反向检验" in text and "--master tester" in text
        assert "**大师** 沃伦·巴菲特" in report.render(show(connection, CIK, BEFORE, "full"))
        assert {row["master"] for row in ledger.memo_index(connection)} == {"buffett", "tester"}
        assert [row["id"] for row in ledger.memo_index(connection, master="tester")] == [saved["memo_id"]]


def test_monitoring_queues_each_master_separately(tmp_path, second_master):
    with database(tmp_path / "monitor.sqlite3") as connection:
        sync(connection, INITIAL, CIK)
        run_id = monitor.begin_run(connection)
        cutoff = "2024-11-05T04:59:59.999999+00:00"
        events = [{"type": "material_agreement", "mode": "moat", "accession": "9999999999-24-000001", "item": "1.01"}]
        [buffett_job] = monitor.enqueue(connection, CIK, cutoff, "snapshot", events, run_id)
        [tester_job] = monitor.enqueue(connection, CIK, cutoff, "snapshot", events, run_id, master="tester")
        assert monitor.enqueue(connection, CIK, cutoff, "snapshot", events, run_id, master="tester") == []
        assert {key: monitor.job_scope(connection, buffett_job)[key] for key in ("master", "mode")} == {
            "master": "buffett", "mode": "moat"}
        scope = monitor.job_scope(connection, tester_job)
        # The synthetic master has no moat mode, so its job asks for full research instead.
        assert (scope["master"], scope["mode"]) == ("tester", "full")
        with pytest.raises(codex.StaleResearchError):
            codex.prepare(connection, Skills(), CIK, scope["as_of"], "full", accessions=scope["accessions"],
                          job_id=tester_job)
        assert "测试大师" in monitor.status_text(monitor.status(connection, 10))


def test_research_saved_before_masters_becomes_buffetts(tmp_path):
    path = tmp_path / "before-masters.sqlite3"
    with database(path) as connection:
        sync(connection, INITIAL, CIK)
        prepared = codex.prepare(connection, Skills(), CIK, BEFORE, "full")
        memo_id = codex.save(connection, Skills(), CIK, BEFORE, "full", prepared["research_key"],
                             sample_draft(prepared))["memo_id"]
    raw = sqlite3.connect(path)
    raw.executescript("DROP INDEX research_scope; DROP INDEX memo_scope; "
                      "ALTER TABLE research_attempt DROP COLUMN master; ALTER TABLE memo DROP COLUMN master; "
                      "ALTER TABLE research_job DROP COLUMN master; "
                      "CREATE INDEX research_scope ON research_attempt (cik, mode, backend, status); "
                      "CREATE INDEX memo_scope ON memo (cik, mode, backend, as_of DESC, id DESC); "
                      "PRAGMA user_version = 6;")
    raw.close()
    with pytest.raises(ValueError, match="数据库需要升级"):
        with database(path, read_only=True):
            pass
    with database(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert [row["master"] for row in connection.execute("SELECT master FROM memo")] == ["buffett"]
        assert [row["name"] for row in connection.execute("PRAGMA index_info(memo_scope)")][:3] == ["cik", "master", "mode"]
        assert show(connection, CIK, BEFORE, "full")["id"] == memo_id
        assert codex.prepare(connection, Skills(), CIK, BEFORE, "full")["status"] == "unchanged"


def test_cli_records_the_master_and_resumes_older_materials_with_buffett(tmp_path, capsys):
    data = ["--data-dir", str(tmp_path)]
    assert main(["masters"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [item["key"] for item in listed] == list(MASTERS) and listed[0]["default"]
    assert main([*data, "sync", CIK, "--fixture", str(INITIAL.directory)]) == 0
    capsys.readouterr()
    output = tmp_path / "prepared.json"
    assert main([*data, "codex-prepare", CIK, "--as-of", BEFORE, "--mode", "screen", "--cached-only",
                 "--output", str(output)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["master"] == "buffett" and summary["dispatch"] == []
    assert summary["classification"] == {"labels": [], "status": "missing"}
    assert main(["masters"]) == 0
    listed = {item["key"]: item for item in json.loads(capsys.readouterr().out)}
    assert {"when": ["class:cyclical"], "modes": list(RESEARCH_MODES), "skills": {}, "sources": ["cycle"]} in \
        listed["munger"]["additions"]
    prepared = json.loads(output.read_text(encoding="utf-8"))
    assert prepared["request"]["master"] == "buffett"
    del prepared["request"]["master"]
    output.write_text(json.dumps(prepared, ensure_ascii=False), encoding="utf-8")
    draft = tmp_path / "draft.json"
    draft.write_text(json.dumps(sample_draft(prepared), ensure_ascii=False), encoding="utf-8")
    assert main([*data, "codex-validate", "--prepared", str(output), "--draft", str(draft)]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "valid"
    assert main([*data, "codex-validate", "--prepared", str(output), "--master", "buffett", "--draft", str(draft)]) == 1
    assert "--prepared 已记录研究范围" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main([*data, "show", CIK, "--as-of", BEFORE, "--master", "nobody"])


def test_munger_researches_with_inversion_and_incentives(tmp_path):
    skills = Skills()
    with database(tmp_path / "munger.sqlite3") as connection:
        sync(connection, INITIAL, CIK)
        prepared = codex.prepare(connection, skills, CIK, BEFORE, "full", master="munger")
        assert prepared["skills"] == ["munger-investing", "business-moat", "financial-forensics"]
        instructions = prepared["instructions"]
        assert "芒格多元思维研究" in instructions and "## munger-investing/references/inversion.md" in instructions
        assert "必须提交 business_check、inversion 和 incentives 三个字段" in instructions
        assert "owner_earnings 在有证据时" not in instructions

        draft = {key: value for key, value in sample_draft(prepared).items() if key not in ("owner_earnings", "growth_runway")}
        key = prepared["research_key"]
        missing = codex.validate(connection, skills, CIK, BEFORE, "full", key,
                                 {**draft, "inversion": None, "incentives": None}, master="munger")
        assert missing["status"] == "valid"
        assert {"缺少有据的反向检验", "缺少有据的激励检验"} <= set(missing["quality"]["issues"])
        fact = prepared["research"]["evidence"]["facts"][0]["id"]
        inversion = {"text": "最大客户若转向自建方案，续约和定价会同时承压。", "citations": [fact]}
        incentives = {"text": "管理层考核偏重收入增长，可能推动扩张而非提高资本回报。", "citations": [fact]}
        saved = codex.save(connection, skills, CIK, BEFORE, "full", key,
                           {**draft, "inversion": inversion, "incentives": incentives}, master="munger")
        document = show(connection, CIK, BEFORE, "full", master="munger")
        assert document["id"] == saved["memo_id"] and document["incentives"] == {"status": "ready", **incentives}
        text = report.render(document)
        assert "**大师** 查理·芒格" in text and "## 反向检验" in text and "## 激励检验" in text
        assert "## 股东盈余" not in text and "--master munger" in text

        screen = codex.prepare(connection, skills, CIK, BEFORE, "screen", master="munger")
        quick = {key: value for key, value in sample_draft(screen).items() if key not in ("owner_earnings", "growth_runway")}
        checked = codex.validate(connection, skills, CIK, BEFORE, "screen", screen["research_key"],
                                 {**quick, "inversion": None, "incentives": None}, master="munger")
        assert "缺少有据的反向检验" in checked["quality"]["issues"]
        assert "缺少有据的激励检验" not in checked["quality"]["issues"]


def test_master_skills_do_not_overlap():
    """Each master loads only its own skill and the shared specialists, and answers to its own trigger phrases."""
    triggers = {}
    for master in MASTERS.values():
        for plan in master.modes.values():
            assert set(plan) <= {master.skill, *SPECIALISTS}
        text = (DEFAULT_ROOT / SOURCES[master.skill] / "SKILL.md").read_text(encoding="utf-8")
        description = next(line for line in text.splitlines() if line.startswith("description:"))
        others = [other.name.split("·")[-1] for other in MASTERS.values() if other is not master]
        assert not any(name in description for name in others)
        # A master's skill answers only when the user names that master; unnamed requests go to the research entry.
        assert "仅在用户点名" in description and master.name.split("·")[-1] in description
        entry = next(line for line in text.splitlines() if "视为进入" in line)
        triggers[master.key] = set(re.findall(r"「([^」]+)」", entry))
        assert triggers[master.key]
    keys = list(triggers)
    for index, key in enumerate(keys):
        for other in keys[index + 1:]:
            assert not triggers[key] & triggers[other]
    research_entry = (ROOT / ".agents/skills/pantheon-local/SKILL.md").read_text(encoding="utf-8")
    routing = next(line for line in research_entry.splitlines() if line.startswith("description:"))
    assert "没有点名大师" in routing and "投资委员会" in routing


# Dispatch by company class ----------------------------------------------------------------------------------------
BASE_PLANS = {
    ("buffett", "screen"): {"buffett-investing"},
    ("buffett", "moat"): {"buffett-investing", "business-moat"},
    ("buffett", "financial"): {"buffett-investing", "financial-forensics"},
    ("buffett", "full"): {"buffett-investing", "business-moat", "financial-forensics", "growth-runway"},
    ("munger", "screen"): {"munger-investing"},
    ("munger", "moat"): {"munger-investing", "business-moat"},
    ("munger", "financial"): {"munger-investing", "financial-forensics"},
    ("munger", "full"): {"munger-investing", "business-moat", "financial-forensics"},
    ("marks", "screen"): {"marks-investing"},
    ("marks", "full"): {"marks-investing", "financial-forensics"},
}
OWN_SOURCES = {("buffett", "full"): {"growth"}, ("munger", "financial"): {"proxy"}, ("munger", "full"): {"proxy"},
               ("marks", "screen"): {"cycle"}, ("marks", "full"): {"cycle"}}
# What each class adds for every master: skills by research mode, and evidence in every mode.
BY_CLASS = {
    "slow_grower": ({}, set()),
    "stalwart": ({}, {"growth"}),
    "fast_grower": ({}, {"growth"}),
    "cyclical": ({"screen": {"financial-forensics"}, "moat": {"financial-forensics"}}, {"cycle"}),
    "turnaround": ({"screen": {"financial-forensics"}, "moat": {"financial-forensics"}}, set()),
    "asset_play": ({"screen": {"financial-forensics"}, "moat": {"financial-forensics"}}, set()),
}


def classed(*kinds, status="ok"):
    return {"classification": [{"id": "K-0000000000000001", "value": list(kinds), "status": status}]}


def loaded(key, mode, evidence):
    met = conditions.met(evidence)
    methods = Skills().for_research(mode, master=key, conditions=met)
    return {path.split("/", 1)[0] for path in methods}, set(masters.panel_sources((key,), mode, met)), methods


def test_every_company_class_has_its_load_combination_for_each_master():
    assert set(BY_CLASS) == set(CLASSES) and set(BASE_PLANS) == {(key, mode) for key, master in MASTERS.items()
                                                                   for mode in master.modes}
    for kind, (skills_by_mode, sources) in BY_CLASS.items():
        for (key, mode), base in BASE_PLANS.items():
            skills, collected, methods = loaded(key, mode, classed(kind))
            assert skills == base | skills_by_mode.get(mode, set()), (kind, key, mode)
            assert collected == OWN_SOURCES.get((key, mode), set()) | sources, (kind, key, mode)
            if "financial-forensics" in skills_by_mode.get(mode, ()):
                # The class adds the method and its review table, not the valuation handoff.
                assert "financial-forensics/references/financial-review.md" in methods
                assert "financial-forensics/assets/valuation-handoff.md" not in methods


def test_classes_combine_and_an_unknown_class_adds_nothing():
    skills, collected, _ = loaded("munger", "screen", classed("turnaround", "asset_play", "stalwart"))
    assert skills == {"munger-investing", "financial-forensics"} and collected == {"growth"}
    for evidence in ({}, classed(status="missing")):
        for (key, mode), base in BASE_PLANS.items():
            skills, collected, _ = loaded(key, mode, evidence)
            assert skills == base and collected == OWN_SOURCES.get((key, mode), set())


def test_a_reverse_dcf_adds_market_expectations_through_the_same_table():
    evidence = {**classed("stalwart"), "expectations": [{"status": "ok"}]}
    for (key, mode), base in BASE_PLANS.items():
        skills, _, methods = loaded(key, mode, evidence)
        assert skills == base | {"market-expectations"}
        assert "market-expectations/references/reverse-dcf.md" in methods
    records = masters.get("marks").dispatch("screen", conditions.met(evidence))
    assert records == [
        {"conditions": ["reverse_dcf"], "skills": {"market-expectations": ["references/reverse-dcf.md",
                                                                          "assets/expectations-handoff.md"]}},
        {"conditions": ["class:stalwart"], "sources": ["growth"]},
    ]


def test_additions_name_known_conditions_skills_and_sources():
    for master in MASTERS.values():
        for addition in (*masters.ADDITIONS, *master.additions):
            assert addition.when and set(addition.when) <= set(conditions.CONDITIONS)
            assert addition.modes and set(addition.modes) <= set(RESEARCH_MODES)
            assert set(addition.skills) <= set(SPECIALISTS) and set(addition.sources) <= set(EVIDENCE_SOURCES)
            for skill, resources in addition.skills.items():
                for resource in resources:
                    Skills().path(skill, resource)
    assert {f"class:{kind}" for kind in CLASSES} <= set(conditions.CONDITIONS)


def test_research_materials_follow_the_company_class(history, monkeypatch):
    skills = Skills()
    with database(history) as connection:
        # The fixture is cyclical: Munger's screen adds the forensic method and the cycle records.
        screen = codex.prepare(connection, skills, HISTORY_CIK, HISTORY_AS_OF, "screen", master="munger")
        task = build_input(connection, skills, HISTORY_CIK, HISTORY_AS_OF, "screen", master="munger")
        assert screen["skills"] == ["munger-investing", "financial-forensics"]
        assert "## financial-forensics/references/financial-review.md" in screen["instructions"]
        assert "## financial-forensics/assets/valuation-handoff.md" not in screen["instructions"]
        assert "本次研究按公司类别追加了 financial-forensics（公司类别为周期型）" in screen["instructions"]
        assert screen["dispatch"] == task.settings["dispatch"] == [
            {"conditions": ["class:cyclical"], "skills": {"financial-forensics": ["references/financial-review.md"]}},
            {"conditions": ["class:cyclical"], "sources": ["cycle"]},
        ]
        assert task.settings["evidence_sources"] == ["cycle"] and "growth" not in screen["research"]["evidence"]
        # A financial research already loads the method, so nothing is added and nothing is reported.
        financial = build_input(connection, skills, HISTORY_CIK, HISTORY_AS_OF, "financial", master="munger")
        assert financial.settings["dispatch"] == [{"conditions": ["class:cyclical"], "sources": ["cycle"]}]

        original = workflow.classification.classify
        monkeypatch.setattr(workflow.classification, "classify",
                            lambda *args, **options: {**original(*args, **options), "value": ["fast_grower"],
                                                      "labels": ["快速增长"], "status": "ok"})
        marks = codex.prepare(connection, skills, HISTORY_CIK, HISTORY_AS_OF, "screen", master="marks")
    assert marks["skills"] == ["marks-investing"]
    assert marks["dispatch"] == [{"conditions": ["class:fast_grower"], "sources": ["growth"]}]
    growth = {row["metric"]: row for row in marks["research"]["evidence"]["growth"]}
    assert growth["revenue_growth"]["id"].startswith("G-") and "evidence.growth 的 G- 条目" in marks["instructions"]
    assert "growth-runway" not in marks["instructions"] and "按公司类别追加了" not in marks["instructions"]
