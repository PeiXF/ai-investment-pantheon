"""Evidence review: each conclusion is checked against the evidence it cites, and the result is bound to the draft."""

import json
from pathlib import Path

import pytest

from pantheon.research import codex, committee, report
from pantheon.research import review as evidence_review
from pantheon.research.draft import DraftValidationError
from pantheon.research.workflow import show
from pantheon.skills import Skills
from pantheon.storage.db import database
from test_committee import AS_OF, CIK, PANEL, chair_draft, member_draft, prepared_database, run, write
from test_proxy import fixture_with_proxy

THESIS_GAP = "证据复核判定「核心论点」不支持"
# Munger reads the proxy statement, so the fixture gives his memo filing passages to quote.
MASTER = "munger"


@pytest.fixture
def proxy_fixture(tmp_path):
    return fixture_with_proxy(tmp_path)


def verdicts(materials, overrides=None):
    """A review that supports every conclusion with its first cited evidence, unless overridden."""
    evidence = {row["id"]: row for row in materials["research"]["evidence"]}
    entries = []
    for item in materials["research"]["conclusions"]:
        identifier = item["citations"][0]
        text = evidence[identifier].get("text")
        entries.append({"conclusion": item["id"], "verdict": "支持", "reason": "所引证据直接说明了这一点。",
                        "basis": {"evidence_id": identifier, "quote": text[:60] if text else None}})
        entries[-1].update((overrides or {}).get(item["id"], {}))
    return {"review_key": materials["review_key"], "isolation": materials["isolation"], "verdicts": entries}


def single(tmp_path, proxy_fixture):
    path = tmp_path / "research.sqlite3"
    prepared_database(path, proxy_fixture)
    skills = Skills()
    with database(path) as connection:
        prepared = codex.prepare(connection, skills, CIK, AS_OF, "full", master=MASTER)
    return path, skills, prepared, member_draft(prepared, argued=True)


def test_materials_hold_only_the_conclusions_and_the_evidence_they_cite(tmp_path, proxy_fixture):
    path, skills, prepared, draft = single(tmp_path, proxy_fixture)
    key = prepared["research_key"]
    with database(path, read_only=True) as connection:
        materials = codex.review_materials(connection, skills, CIK, AS_OF, "full", key, draft, "subagent",
                                           master=MASTER)
    conclusions = {item["id"]: item for item in materials["research"]["conclusions"]}
    # The finding with no citations is a gap, not a conclusion; claims and quoted figures are checked by Python.
    assert set(conclusions) == {"judgment.thesis", "judgment.counterevidence", "findings[0]"}
    assert conclusions["judgment.thesis"]["label"] == "核心论点"
    cited = {identifier for item in conclusions.values() for identifier in item["citations"]}
    shown = materials["research"]["evidence"]
    assert {row["id"] for row in shown} == cited and len(shown) < len(prepared["research"]["evidence"]["facts"])
    assert all("source" not in row and "tier" in row for row in shown)
    assert "## evidence-review/SKILL.md" in materials["instructions"]
    assert "## evidence-review/references/verdicts.md" in materials["instructions"]
    assert set(materials["research"]) == {"conclusions", "evidence"} and "master" not in materials
    assert materials["review_key"] == evidence_review.key(key, draft, "subagent")
    assert materials["review_key"] != evidence_review.key(key, draft, "same-chat")
    # The reviewer's own preflight works from the materials alone.
    assert evidence_review.check_materials(verdicts(materials), materials)["counts"]["支持"] == 3


def test_unsupported_conclusions_limit_the_memo_and_lead_its_gaps(tmp_path, proxy_fixture):
    path, skills, prepared, draft = single(tmp_path, proxy_fixture)
    key = prepared["research_key"]
    scope = (CIK, AS_OF, "full", key, draft)
    with database(path, read_only=True) as connection:
        materials = codex.review_materials(connection, skills, *scope, "subagent", master=MASTER)
        unreviewed = codex.validate(connection, skills, *scope, master=MASTER)
        supported = codex.validate(connection, skills, *scope, review=verdicts(materials), master=MASTER)
        failing = verdicts(materials, {"judgment.thesis": {
            "verdict": "不支持", "reason": "所引财务观察只给出一个期间的数值，看不出收入延续性。", "basis": None}})
        limited = codex.validate(connection, skills, *scope, review=failing, master=MASTER)
    assert unreviewed["evidence_review"] == {"status": "missing"}
    assert supported["status"] == "valid" and supported["quality"] == unreviewed["quality"]
    assert supported["evidence_review"]["counts"] == {"支持": 3, "部分支持": 0, "不支持": 0, "证据不相关": 0}
    assert limited["status"] == "valid" and limited["quality"]["status"] == "partial"
    assert limited["quality"]["issues"][0] == THESIS_GAP
    assert limited["evidence_review"]["failing"] == ["核心论点"]

    with database(path) as connection:
        saved = codex.save(connection, skills, *scope, review=failing, master=MASTER)
        document = show(connection, CIK, AS_OF, "full", master=MASTER)
    assert saved["status"] == "saved" and saved["quality"]["issues"][0] == THESIS_GAP
    assert document["evidence_review"]["isolation"] == "subagent"
    text = report.render(document)
    assert "## 证据复核" in text and "独立子 agent" in text and "**核心论点** 不支持" in text
    # The evidence only the unsupported thesis cites no longer counts as support.
    thesis = draft["judgment"]["thesis"]["citations"][0]
    assert thesis not in evidence_review.supported_ids(document)


@pytest.mark.parametrize(("change", "message"), [
    ({"verdicts": []}, "缺少对这些结论的判定"),
    ({"isolation": "same-chat"}, "复核结果与当前底稿"),
    ({"review_key": "0" * 64}, "复核结果与当前底稿"),
    ({"isolation": "someone"}, "复核方式只接受"),
    ({"extra": True}, "未知字段"),
])
def test_reviews_must_cover_every_conclusion_and_match_the_draft(tmp_path, proxy_fixture, change, message):
    path, skills, prepared, draft = single(tmp_path, proxy_fixture)
    with database(path, read_only=True) as connection:
        materials = codex.review_materials(connection, skills, CIK, AS_OF, "full", prepared["research_key"], draft,
                                           "subagent", master=MASTER)
    with pytest.raises(DraftValidationError, match=message):
        evidence_review.check_materials({**verdicts(materials), **change}, materials)


def test_each_verdict_quotes_the_evidence_it_relies_on(tmp_path, proxy_fixture):
    path, skills, prepared, draft = single(tmp_path, proxy_fixture)
    with database(path, read_only=True) as connection:
        materials = codex.review_materials(connection, skills, CIK, AS_OF, "full", prepared["research_key"], draft,
                                           "subagent", master=MASTER)
    fact = draft["judgment"]["thesis"]["citations"][0]
    passage = draft["judgment"]["counterevidence"]["citations"][0]
    cases = [
        ({"judgment.counterevidence": {"basis": {"evidence_id": passage, "quote": "这句话不在原文中出现过"}}},
         "无法在所引证据原文中逐字定位"),
        ({"judgment.counterevidence": {"basis": {"evidence_id": passage, "quote": "短"}}}, "逐字摘取"),
        ({"judgment.thesis": {"basis": {"evidence_id": fact, "quote": "a quote for a number"}}}, "quote 填 null"),
        ({"judgment.thesis": {"basis": {"evidence_id": passage, "quote": None}}}, "该结论自己引用的证据"),
        ({"judgment.thesis": {"basis": None}}, "支持或部分支持需要"),
        ({"judgment.thesis": {"verdict": "存疑"}}, "判定只接受"),
        ({"judgment.thesis": {"reason": " "}}, "理由需要具体内容"),
    ]
    for overrides, message in cases:
        with pytest.raises(DraftValidationError, match=message):
            evidence_review.check_materials(verdicts(materials, overrides), materials)
    duplicated = verdicts(materials)
    duplicated["verdicts"].append(duplicated["verdicts"][0])
    with pytest.raises(DraftValidationError, match="重复判定"):
        evidence_review.check_materials(duplicated, materials)
    # Unsupported verdicts may point at the sentence that contradicts the conclusion, or at nothing.
    contradicted = verdicts(materials, {"judgment.counterevidence": {"verdict": "证据不相关", "basis": None}})
    assert evidence_review.check_materials(contradicted, materials)["failing"] == ["最强反证"]


def test_a_review_goes_stale_when_the_draft_changes(tmp_path, proxy_fixture):
    path, skills, prepared, draft = single(tmp_path, proxy_fixture)
    key = prepared["research_key"]
    with database(path, read_only=True) as connection:
        materials = codex.review_materials(connection, skills, CIK, AS_OF, "full", key, draft, "same-chat",
                                           master=MASTER)
        edited = json.loads(json.dumps(draft))
        edited["judgment"]["thesis"]["text"] = "核心产品的收入延续性来自长期客户合同和续约记录。"
        result = codex.validate(connection, skills, CIK, AS_OF, "full", key, edited, review=verdicts(materials),
                                master=MASTER)
    assert result["status"] == "invalid" and result["issues"][0]["path"] == "review.review_key"


def test_committee_reviews_feed_the_chair_and_keep_unsupported_points_out_of_consensus(tmp_path, proxy_fixture):
    path = tmp_path / "research.sqlite3"
    prepared_database(path, proxy_fixture)
    skills = Skills()
    with database(path) as connection:
        ready = committee.prepare(connection, skills, CIK, AS_OF, "full", PANEL)
    scope = {"cik": CIK, "as_of": AS_OF, "mode": "full", "members": PANEL, "accessions": [], "revise": False,
             "spec": None, "key": ready["research_key"]}
    drafts = {key: member_draft(material, argued=True) for key, material in ready["materials"].items()}
    with database(path, read_only=True) as connection:
        packets = {key: committee.review_materials(connection, skills, scope, drafts, key, "subagent")
                   for key in PANEL}
        # Munger's review finds the thesis unsupported.
        reviews = {"buffett": verdicts(packets["buffett"]),
                   "munger": verdicts(packets["munger"], {"judgment.thesis": {
                       "verdict": "不支持", "reason": "所引数值只有一个期间，说明不了收入延续性。", "basis": None}})}
        assert packets["buffett"]["review_key"] != packets["munger"]["review_key"]
        checked = committee.validate(connection, skills, scope, drafts, member="munger", reviews=reviews)
        assert checked["status"] == "valid" and checked["quality"]["issues"][0] == THESIS_GAP
        stale = committee.validate(connection, skills, scope, drafts, member="buffett",
                                   reviews={"buffett": reviews["munger"]})
        assert stale["status"] == "invalid" and stale["issues"][0]["path"] == "review.review_key"
        unreviewed = committee.chair(connection, skills, scope, drafts)
        materials = committee.chair(connection, skills, scope, drafts, reviews)
    assert materials["research_key"] != unreviewed["research_key"]
    research = materials["research"]
    assert [row["review"]["failing"] for row in research["comparison"]] == [[], ["核心论点"]]
    assert research["memos"]["munger"]["evidence_review"]["not_supported"][0]["label"] == "核心论点"
    fact = drafts["munger"]["judgment"]["thesis"]["citations"][0]
    assert fact in research["memos"]["munger"]["cited"] and fact not in research["memos"]["munger"]["supported"]

    chair_value = chair_draft(ready["materials"])
    chair_value["consensus"] = [{"text": "两位委员都认为长期合同支持收入延续。", "members": list(PANEL),
                                 "citations": [fact]}]
    with database(path, read_only=True) as connection:
        result = committee.validate(connection, skills, scope, drafts, chair=chair_value,
                                    chair_materials_key=materials["research_key"], reviews=reviews)
        assert result["status"] == "invalid" and "证据复核未判为不支持" in result["issues"][0]["message"]
        # The same chair summary written before the reviews existed no longer matches the materials.
        result = committee.validate(connection, skills, scope, drafts, chair=chair_draft(ready["materials"]),
                                    chair_materials_key=unreviewed["research_key"], reviews=reviews)
        assert result["status"] == "stale"
    with database(path) as connection:
        saved = committee.save(connection, skills, scope, drafts, chair_draft(ready["materials"]),
                               materials["research_key"], reviews)
        document = committee.show(connection, CIK, AS_OF, "full")
        memos = committee.member_documents(connection, document["id"])
    assert saved["quality"]["status"] == "partial"
    assert memos["munger"]["evidence_review"]["failing"] == ["核心论点"]
    assert "1 条不支持（独立子 agent）" in committee.render(document, memos)


def test_review_commands_from_materials_to_the_saved_memo(tmp_path, proxy_fixture, capsys):
    data = ["--data-dir", tmp_path / "data"]
    run(capsys, *data, "sync", CIK, "--fixture", proxy_fixture)
    run(capsys, *data, "filing-text", CIK, "--as-of", AS_OF, "--mode", "full", "--master", MASTER,
        "--fixture", proxy_fixture)
    output = tmp_path / "data/prepared/single.json"
    ready = run(capsys, *data, "codex-prepare", CIK, "--as-of", AS_OF, "--master", MASTER, "--cached-only",
                "--output", output)
    assert "review-prepare" in ready["review"] and "--isolation <subagent|same-chat>" in ready["review"]
    draft = tmp_path / "draft.json"
    write(draft, member_draft(json.loads(output.read_text(encoding="utf-8")), argued=True))
    assert run(capsys, *data, "codex-validate", "--prepared", output, "--draft", draft)["status"] == "valid"

    packet = run(capsys, *data, "review-prepare", "--prepared", output, "--draft", draft, "--isolation", "subagent")
    assert packet["status"] == "ready" and packet["conclusions"] == 3
    materials = Path(packet["materials"])
    review = Path(packet["review"])
    assert materials == output.with_name("single-review.json") and review == tmp_path / "draft-review.json"
    assert str(materials) in packet["brief"] and str(review) in packet["brief"] and "不要打开底稿" in packet["brief"]
    # The reviewer reads its materials page by page, as the brief says; they carry a review_key, not a research_key.
    pages = [run(capsys, "codex-page", materials, "--page", number) for number in range(1, packet["pages"] + 1)]
    assert all(page["review_key"] == packet["review_key"] and page["isolation"] == "subagent"
               and "research_key" not in page for page in pages)
    assert pages[-1]["next"] is None and "conclusions" in json.dumps([page["content"] for page in pages])
    assert run(capsys, "review-validate", "--materials", materials, code=1)
    write(review, verdicts(json.loads(materials.read_text(encoding="utf-8"))))
    checked = run(capsys, "review-validate", "--materials", materials)
    assert checked["status"] == "valid" and checked["failing"] == []
    assert run(capsys, *data, "codex-validate", "--prepared", output, "--draft", draft, "--review", review)[
        "evidence_review"]["status"] == "reviewed"
    saved = run(capsys, *data, "codex-save", "--prepared", output, "--draft", draft, "--review", review)
    assert saved["status"] == "saved" and saved["evidence_review"]["isolation"] == "subagent"
    shown = main_text(capsys, *data, "show", CIK, "--as-of", AS_OF, "--master", MASTER, "--format", "markdown")
    assert shown.count("## 证据复核") == 1
    with pytest.raises(SystemExit):
        run(capsys, *data, "review-prepare", "--prepared", output, "--draft", draft)
    assert "--member" in run(capsys, *data, "review-prepare", "--prepared", output, "--member", MASTER,
                             "--isolation", "subagent", code=1)


def test_committee_review_commands_use_the_run_directory(tmp_path, proxy_fixture, capsys):
    data = ["--data-dir", tmp_path / "data"]
    run(capsys, *data, "sync", CIK, "--fixture", proxy_fixture)
    run(capsys, *data, "filing-text", CIK, "--as-of", AS_OF, "--mode", "full", "--master", "munger",
        "--fixture", proxy_fixture)
    ready = run(capsys, *data, "committee-prepare", CIK, "--as-of", AS_OF, "--cached-only")
    prepared = Path(ready["prepared"])
    assert all("--member" in item["review"] for item in ready["independent_drafts"])
    for item in ready["independent_drafts"]:
        write(Path(item["draft"]), member_draft(json.loads(Path(item["materials"]).read_text(encoding="utf-8")),
                                                argued=True))
    packet = run(capsys, *data, "review-prepare", "--prepared", prepared, "--member", "munger", "--isolation",
                 "same-chat")
    assert Path(packet["materials"]) == prepared / "review-munger.json"
    assert Path(packet["review"]) == prepared / "reviews/munger.json" and packet["member"] == "munger"
    first = run(capsys, "codex-page", packet["materials"], "--page", 1)
    assert first["review_key"] == packet["review_key"] and first["isolation"] == "same-chat"
    review = Path(packet["review"])
    review.parent.mkdir(exist_ok=True)
    write(review, verdicts(json.loads(Path(packet["materials"]).read_text(encoding="utf-8"))))
    checked = run(capsys, *data, "committee-validate", "--prepared", prepared, "--member", "munger")
    assert checked["evidence_review"]["isolation"] == "same-chat"
    chair = run(capsys, *data, "committee-chair", "--prepared", prepared)
    assert chair["reviews"]["munger"]["status"] == "reviewed" and chair["reviews"]["buffett"] == {"status": "missing"}
    assert "--member" in run(capsys, *data, "review-prepare", "--prepared", prepared, "--draft", review,
                             "--isolation", "subagent", code=1)


def main_text(capsys, *args):
    from pantheon.cli import main

    assert main([str(arg) for arg in args]) == 0
    return capsys.readouterr().out


def test_mismatch_acceptance_cases_score_a_reviewer():
    from acceptance import evidence_review as acceptance

    cases = acceptance.read_json(acceptance.CASES)
    prepared = acceptance.materials(cases)
    assert len(prepared["research"]["conclusions"]) == len(cases["cases"]) >= 10
    evidence = {row["id"]: row for row in prepared["research"]["evidence"]}

    def answer(pick):
        entries = []
        for case in cases["cases"]:
            verdict = pick(case)
            text = evidence[case["evidence"]["id"]].get("text")
            basis = {"evidence_id": case["evidence"]["id"], "quote": text[:50] if text else None}
            entries.append({"conclusion": case["id"], "verdict": verdict, "reason": f"{case['kind']}。",
                            "basis": basis if verdict in ("支持", "部分支持") or text else None})
        return {"review_key": prepared["review_key"], "isolation": "subagent", "verdicts": entries}

    expected = acceptance.score(cases, prepared, answer(lambda case: case["expected"][0]))
    assert expected["passed"] and expected["mismatches_caught"] == "8/8"
    lenient = acceptance.score(cases, prepared, answer(lambda case: "支持"))
    assert not lenient["passed"] and lenient["mismatches_caught"] == "0/8" and len(lenient["misses"]) == 8


def test_mismatch_acceptance_brief_works_from_a_path_with_spaces(tmp_path, capsys):
    from acceptance import evidence_review as acceptance

    folder = tmp_path / "a folder"
    assert acceptance.main(["prepare", "--output", str(folder / "materials.json"),
                            "--review", str(folder / "review.json")]) == 0
    brief = json.loads(capsys.readouterr().out)["brief"]
    assert f"codex-page '{folder / 'materials.json'}' --page N" in brief
    assert f"review-validate --materials '{folder / 'materials.json'}'" in brief
    page = run(capsys, "codex-page", folder / "materials.json", "--page", 1)
    assert page["page"] == 1 and "review_key" in page and page["isolation"] == "subagent"
