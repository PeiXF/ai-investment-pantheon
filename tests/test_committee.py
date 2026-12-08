"""An investment committee: members write independent memos on one evidence package and a chair compares them."""

import json
import sqlite3
from pathlib import Path

import pytest

from pantheon import masters
from pantheon.cli import main
from pantheon.edgar.filing_text import fetch_filing_text
from pantheon.edgar.sec import SecFixture, sync
from pantheon.research import committee
from pantheon.research.draft import DraftValidationError
from pantheon.research.workflow import (COMMITTEE_INSTRUCTIONS, PROXY_INSTRUCTIONS, SHARED_PROXY_NOTE, build_input,
                                        build_panel)
from pantheon.skills import Skills
from pantheon.storage import ledger
from pantheon.storage.db import SCHEMA_VERSION, database
from run_offline import sample_draft
from test_proxy import fixture_with_proxy

CIK = "9999999999"
AS_OF = "2024-08-19"
LATER = "2024-11-04"
ROOT = Path(__file__).resolve().parents[1]
REVISED = SecFixture(ROOT / "tests/fixtures/sec/revised")
PANEL = ("buffett", "munger")


def member_draft(material, *, argued=False):
    """A draft that passes the checks; an argued draft holds a thesis and a falsification condition, so a memo with
    limited evidence keeps its 等待 status instead of becoming 无法判断."""
    draft = {key: value for key, value in sample_draft(material).items() if key not in ("owner_earnings", "growth_runway")}
    draft.update({section.name: None for section in masters.get(material["master"]).sections})
    if argued:
        evidence = material["research"]["evidence"]
        fact, passage = evidence["facts"][0]["id"], evidence["passages"][0]["id"]
        draft["judgment"] = {
            **draft["judgment"], "summary": "企业值得继续跟踪，价格和现金质量待核。", "confidence": "中",
            "thesis": {"text": "核心产品的收入延续性来自长期客户合同。", "citations": [fact]},
            "counterevidence": {"text": "主要客户集中，议价能力可能压缩利润。", "citations": [passage]},
            "falsification": {"condition": "下一份年报显示主要客户流失", "review": "下一份 10-K 发布后"},
            "priority_gap": {"evidence": "客户合同续约条款", "reason": "决定收入延续性的判断"},
        }
    return draft


def chair_draft(materials, *, disagreements=True):
    buffett = materials["buffett"]["research"]["evidence"]
    fact, filing = buffett["facts"][0]["id"], buffett["filings"][0]["id"]
    return {
        "summary": "委员会意见分歧：巴菲特愿意继续跟踪，芒格认为证据不足以判断。",
        "consensus": [{"text": "两位委员都认为现有申报只支持初步判断。", "members": list(PANEL), "citations": [filing]}],
        "disagreements": [{
            "topic": "收入延续性",
            "positions": [
                {"member": "buffett", "view": "长期合同支持收入延续，可以继续研究。", "citations": [fact]},
                {"member": "munger", "view": "只有申报索引，看不出客户为何继续付费。", "citations": [filing]},
            ],
            "cause": "对同一份申报能支持多强的结论看法不同。",
            "resolution": "客户合同续约条款和主要客户流失情况。",
        }] if disagreements else [],
        "next_evidence": ["客户合同续约条款", "主要客户集中度的正文披露"],
    }


@pytest.fixture
def proxy_fixture(tmp_path):
    return fixture_with_proxy(tmp_path)


def prepared_database(path, fixture):
    client = SecFixture(fixture)
    with database(path) as connection:
        sync(connection, client, CIK)
        fetch_filing_text(connection, client, CIK, AS_OF, "full", extras=("proxy",))


def test_members_share_one_evidence_package(tmp_path, proxy_fixture):
    path = tmp_path / "research.sqlite3"
    prepared_database(path, proxy_fixture)
    skills = Skills()
    with database(path) as connection:
        tasks = build_panel(connection, skills, CIK, AS_OF, "full", PANEL)
        solo = build_input(connection, skills, CIK, AS_OF, "full")
    buffett, munger = tasks["buffett"], tasks["munger"]
    assert buffett.evidence is munger.evidence
    proxy = [row for row in buffett.evidence["passages"] if row["form"] == "DEF 14A"]
    assert proxy and not [row for row in solo.evidence["passages"] if row["form"] == "DEF 14A"]
    # Buffett reads the proxy Munger asked for without taking on Munger's instructions about it.
    assert SHARED_PROXY_NOTE in buffett.instructions and PROXY_INSTRUCTIONS not in buffett.instructions
    assert PROXY_INSTRUCTIONS in munger.instructions and SHARED_PROXY_NOTE not in munger.instructions
    assert all(COMMITTEE_INSTRUCTIONS in task.instructions for task in tasks.values())
    assert COMMITTEE_INSTRUCTIONS not in solo.instructions
    assert "owner_earnings 在有证据时" in buffett.instructions and "inversion 回答" not in buffett.instructions
    assert "inversion 回答" in munger.instructions and "owner_earnings 在有证据时" not in munger.instructions
    for key, task in tasks.items():
        assert task.settings["master"] == key and task.settings["backend"] == "committee"
        assert task.settings["committee"] == list(PANEL) and task.settings["evidence_sources"] == ["proxy", "growth", "peers"]
    assert solo.settings["backend"] == "codex" and "committee" not in solo.settings
    assert buffett.fingerprint != munger.fingerprint != solo.fingerprint


def test_panel_defaults_to_every_master_and_keeps_registry_order():
    # Marks is a candidate in the modes he supports; without a verified quote committee.prepare leaves him out.
    assert committee.panel(None, "full") == (*PANEL, "marks") == committee.default_panel("full")
    assert committee.panel(None, "moat") == PANEL and committee.conditional(committee.panel(None, "full")) == ("marks",)
    assert committee.panel(["munger", "buffett"], "screen") == PANEL
    for keys, message in ((["buffett"], "至少需要两位"), (["buffett", "buffett"], "不能重复"),
                          (["buffett", "nobody"], "未知大师")):
        with pytest.raises(ValueError, match=message):
            committee.panel(keys, "full")
    assert not {"chair", "committee"} & set(masters.MASTERS)


def run(capsys, *args, code=0):
    assert main([str(arg) for arg in args]) == code
    captured = capsys.readouterr()
    return json.loads(captured.out) if code == 0 or captured.out else captured.err


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def test_committee_cli_from_independent_drafts_to_the_chair(tmp_path, proxy_fixture, capsys):
    data = ["--data-dir", tmp_path / "data"]
    run(capsys, *data, "sync", CIK, "--fixture", proxy_fixture)
    run(capsys, *data, "filing-text", CIK, "--as-of", AS_OF, "--mode", "full", "--master", "munger",
        "--fixture", proxy_fixture)
    ready = run(capsys, *data, "committee-prepare", CIK, "--as-of", AS_OF, "--cached-only")
    assert ready["status"] == "ready" and ready["members"] == list(PANEL) and ready["baseline"] is None
    # Without a scenario file there is no verified quote, so the default committee leaves Marks out and says why.
    assert [item["master"] for item in ready["excluded"]] == ["marks"]
    assert json.loads((Path(ready["prepared"]) / "committee.json").read_text(encoding="utf-8"))["members"] == list(PANEL)
    prepared = Path(ready["prepared"])
    assert prepared.parent == tmp_path / "data/prepared" / f"{CIK}-committee-full"
    assert prepared.name == f"run-{ready['research_key'][:12]}"
    briefs = {item["master"]: item for item in ready["independent_drafts"]}
    materials = {key: json.loads(Path(item["materials"]).read_text(encoding="utf-8")) for key, item in briefs.items()}
    # The fixture has a single 10-K, so no class can be placed and nothing is added by class.
    assert ready["classification"] == {"labels": [], "status": "missing"}
    for key, item in briefs.items():
        assert item["dispatch"] == materials[key]["dispatch"] == []
        assert item["draft"] == str(prepared / "drafts" / f"{key}.json")
        assert f"--member {key}" in item["brief"] and "不要打开同一目录下其他委员的材料" in item["brief"]
        assert materials[key]["research_key"] == ready["research_key"]
        assert materials[key]["committee"] == {"members": list(PANEL), "role": "member"}
        page = run(capsys, "codex-page", item["materials"], "--page", 1)
        assert page["research_key"] == ready["research_key"] and page["pages"] == item["pages"]
    assert materials["buffett"]["research"]["evidence"] == materials["munger"]["research"]["evidence"]

    drafts = prepared / "drafts"
    write(drafts / "buffett.json", member_draft(materials["buffett"], argued=True))
    misuse = run(capsys, *data, "codex-validate", "--prepared", briefs["buffett"]["materials"],
                 "--draft", drafts / "buffett.json", code=1)
    assert "投资委员会的委员材料" in misuse
    early = run(capsys, *data, "committee-chair", "--prepared", prepared, code=1)
    assert early["status"] == "invalid" and set(early["members"]) == {"munger"}
    assert early["members"]["munger"]["status"] == "missing"
    write(drafts / "munger.json", member_draft(materials["munger"]))
    for key in PANEL:
        checked = run(capsys, *data, "committee-validate", "--prepared", prepared, "--member", key)
        assert checked["status"] == "valid" and checked["member"] == key
    no_materials = run(capsys, *data, "committee-validate", "--prepared", prepared, "--chair", code=1)
    assert no_materials["status"] == "stale" and "committee-chair" in no_materials["issues"][0]["message"]

    chair = run(capsys, *data, "committee-chair", "--prepared", prepared)
    assert chair["status"] == "ready" and Path(chair["chair"]).is_file()
    assert chair["agreement"]["status"] == "分歧"
    assert chair["agreement"]["statuses"] == {"等待": ["buffett"], "无法判断": ["munger"]}
    chair_materials = json.loads(Path(chair["chair"]).read_text(encoding="utf-8"))
    assert [row["member"] for row in chair_materials["research"]["comparison"]] == list(PANEL)
    assert chair_materials["research"]["comparison"][1]["stated_status"] == "等待"
    assert run(capsys, "codex-page", chair["chair"], "--page", 1)["research_key"] == chair["research_key"]

    missing = run(capsys, *data, "committee-validate", "--prepared", prepared, "--chair", code=1)
    assert missing["status"] == "missing"
    write(drafts / "chair.json", chair_draft(materials, disagreements=False))
    split = run(capsys, *data, "committee-validate", "--prepared", prepared, "--chair", code=1)
    assert split["status"] == "invalid" and [issue["path"] for issue in split["issues"]] == ["disagreements"]
    write(drafts / "chair.json", chair_draft(materials))
    assert run(capsys, *data, "committee-validate", "--prepared", prepared, "--chair")["status"] == "valid"

    # A member draft revised after the chair's materials were made would let the chair compare a stale draft.
    revised = {**member_draft(materials["munger"]), "next_evidence": ["核对代理声明中的激励条款"]}
    write(drafts / "munger.json", revised)
    stale = run(capsys, *data, "committee-validate", "--prepared", prepared, "--chair", code=1)
    assert stale["status"] == "stale" and "重新运行 committee-chair" in stale["issues"][0]["message"]
    assert "重新运行 committee-chair" in run(capsys, *data, "committee-save", "--prepared", prepared, code=1)
    run(capsys, *data, "committee-chair", "--prepared", prepared)
    saved = run(capsys, *data, "committee-save", "--prepared", prepared)
    assert saved["status"] == "saved" and set(saved["memo_ids"]) == set(PANEL)
    assert saved["agreement"]["status"] == "分歧" and saved["quality"]["status"] == "partial"
    assert run(capsys, *data, "committee-save", "--prepared", prepared, code=1)

    document = run(capsys, *data, "committee-show", CIK, "--as-of", AS_OF)
    assert document["id"] == saved["committee_id"] and document["member_memos"] == saved["memo_ids"]
    assert document["chair"] == chair_draft(materials) and document["baseline_id"] is None
    assert main([*map(str, data), "committee-show", CIK, "--as-of", AS_OF, "--format", "markdown"]) == 0
    text = capsys.readouterr().out
    assert "投资委员会" in text and "**委员会意见** 分歧 · 等待：沃伦·巴菲特；无法判断：查理·芒格" in text
    assert "## 委员意见对照" in text and "## 主席汇总" in text and "## 共识" in text and "### 收入延续性" in text
    assert "无法判断（底稿原写等待，证据有限）" in text
    assert "--master munger --backend committee --format markdown" in text and "committee-prepare" in text
    assert main([*map(str, data), "show", CIK, "--as-of", AS_OF, "--master", "munger", "--backend", "committee",
                 "--format", "markdown"]) == 0
    member = capsys.readouterr().out
    assert "**投资委员会** 沃伦·巴菲特、查理·芒格" in member and "pantheon committee-show" in member
    assert "codex-prepare" not in member

    again = run(capsys, *data, "committee-prepare", CIK, "--as-of", AS_OF, "--cached-only")
    assert again["status"] == "unchanged" and again["committee_id"] == saved["committee_id"]
    assert "committee-show" in again["show"]
    # Committee memos stay out of each master's own research chain.
    solo = run(capsys, *data, "codex-prepare", CIK, "--as-of", AS_OF, "--cached-only")
    assert solo["status"] == "ready" and solo["baseline"] is None
    assert run(capsys, *data, "memos", "--codex") == []
    listed = run(capsys, *data, "memos", "--backend", "committee")
    assert sorted(row["master"] for row in listed) == sorted(PANEL)


def test_databases_from_before_committees_gain_the_committee_tables(tmp_path, proxy_fixture):
    path = tmp_path / "version-7.sqlite3"
    prepared_database(path, proxy_fixture)
    raw = sqlite3.connect(path)
    raw.executescript("DROP TABLE committee_member; DROP TABLE committee; PRAGMA user_version = 7;")
    raw.close()
    with pytest.raises(ValueError, match="数据库需要升级"):
        with database(path, read_only=True):
            pass
    with database(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 10
        tables = {row["name"] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"committee", "committee_member"} <= tables
        assert committee.prepare(connection, Skills(), CIK, AS_OF, "full", None)["status"] == "ready"


def checked(connection, skills, scope, drafts, chair_value):
    materials = committee.chair(connection, skills, scope, drafts)
    assert materials["status"] == "ready"
    return committee.save(connection, skills, scope, drafts, chair_value, materials["research_key"])


def test_committee_chain_compares_each_member_with_its_previous_memo(tmp_path, proxy_fixture):
    path = tmp_path / "research.sqlite3"
    prepared_database(path, proxy_fixture)
    skills = Skills()
    with database(path) as connection:
        first = committee.prepare(connection, skills, CIK, AS_OF, "full", None)
        scope = {"cik": CIK, "as_of": AS_OF, "mode": "full", "members": PANEL, "key": first["research_key"]}
        drafts = {key: member_draft(material, argued=True) for key, material in first["materials"].items()}
        saved = checked(connection, skills, scope, drafts, chair_draft(first["materials"], disagreements=False))
        assert saved["agreement"] == {"status": "一致", "research_status": "等待",
                                      "statuses": {"等待": list(PANEL)}, "confidence": {"低": list(PANEL)}}

        sync(connection, REVISED, CIK)
        later = committee.prepare(connection, skills, CIK, LATER, "full", None)
        assert later["status"] == "ready" and later["baseline"]["committee_id"] == saved["committee_id"]
        assert {key: material["baseline"]["memo_id"] for key, material in later["materials"].items()} == \
            saved["memo_ids"]
        assert later["research_key"] != first["research_key"]
        stale = committee.validate(connection, skills, scope, drafts, member="buffett")
        assert stale["status"] == "stale"

        scope = {**scope, "as_of": LATER, "key": later["research_key"]}
        drafts = {key: member_draft(material) for key, material in later["materials"].items()}
        second = checked(connection, skills, scope, drafts, chair_draft(later["materials"], disagreements=False))
        record = committee.show(connection, CIK, LATER, "full")
        assert record["id"] == second["committee_id"] and record["baseline_id"] == saved["committee_id"]
        members = committee.member_documents(connection, second["committee_id"])
        assert {key: memo["baseline_id"] for key, memo in members.items()} == saved["memo_ids"]
        assert committee.show(connection, CIK, AS_OF, "full", members=["munger", "buffett"])["id"] == \
            saved["committee_id"]
        assert ledger.latest_memo(connection, (CIK, "full", "codex"), "2025-01-01") is None


def test_chair_cites_only_what_members_cited_and_covers_each_side():
    rows = [{"member": "buffett", "status": "研究候选", "confidence": "中"},
            {"member": "munger", "status": "等待", "confidence": "低"}]
    cited_by = {"buffett": {"O-1", "T-1"}, "munger": {"T-2"}}
    position = {"member": "buffett", "view": "合同续约支持收入延续。", "citations": ["T-1"]}
    other = {"member": "munger", "view": "客户集中使延续性存疑。", "citations": ["T-2"]}
    base = {
        "summary": "委员会在收入延续性上分歧。",
        "consensus": [{"text": "两位委员都关注客户集中。", "members": ["buffett", "munger"], "citations": ["T-1", "T-2"]}],
        "disagreements": [{"topic": "收入延续性", "positions": [position, other], "cause": "证据权重不同。",
                           "resolution": "续约条款披露。"}],
        "next_evidence": ["续约条款"],
    }
    committee.check_chair(base, rows, cited_by)

    def issues(change):
        with pytest.raises(DraftValidationError) as error:
            committee.check_chair({**base, **change}, rows, cited_by)
        return [issue["path"] for issue in error.value.issues]

    disagreement = base["disagreements"][0]
    assert issues({"extra": 1}) == ["extra"]
    assert issues({"summary": "两位委员的营业利润率相差 12%。"}) == ["summary"]
    assert issues({"consensus": [{**base["consensus"][0], "members": ["buffett"]}]}) == ["consensus[0].members"]
    assert issues({"consensus": [{**base["consensus"][0], "citations": ["O-9"]}]}) == ["consensus[0].citations"]
    # The same member twice is no disagreement, and Munger's 等待 is then left unheard.
    assert issues({"disagreements": [{**disagreement, "positions": [position, {**position, "view": "另一种说法。"}]}]}) \
        == ["disagreements[0].positions", "disagreements"]
    assert issues({"disagreements": [{**disagreement, "positions": [position, {**other, "citations": ["T-1"]}]}]}) \
        == ["disagreements[0].positions[1].citations"]
    assert issues({"disagreements": []}) == ["disagreements"]
    three = rows + [{"member": "tester", "status": "排除", "confidence": "低"}]
    with pytest.raises(DraftValidationError, match="缺少排除"):
        committee.check_chair(base, three, {**cited_by, "tester": set()})
    assert issues({"next_evidence": []}) == ["next_evidence"]
    assert issues({"consensus": [{**base["consensus"][0], "members": [{"key": "buffett"}, "munger"]}]}) == \
        ["consensus[0].members"]
    assert issues({"disagreements": [{**disagreement, "positions": [position, "munger"]}]}) == \
        ["disagreements[0].positions", "disagreements"]
    with pytest.raises(DraftValidationError):
        committee.check_chair({"summary": "缺字段"}, rows, cited_by)
