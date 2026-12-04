import json
import shutil
import subprocess
import sys
from pathlib import Path

from pantheon.masters import MASTERS
from pantheon.skills import VERSIONS, Skills


ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "plugins/pantheon/skills/pantheon"


def test_plugin_agent_skill_runs_from_a_copied_directory(tmp_path, monkeypatch):
    assert "name: pantheon\n" in (RELEASE / "SKILL.md").read_text(encoding="utf-8")
    for name in ("PYTHONPATH", "PANTHEON_DATA_DIR", "PONDUX_DATA_DIR", "BUFFETT_DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    home = tmp_path / "user home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    install = tmp_path / "user skills/pantheon"
    shutil.copytree(RELEASE, install)
    work = tmp_path / "research workspace"
    work.mkdir()
    later_work = tmp_path / "second workspace"
    later_work.mkdir()
    assert list(install.rglob("SKILL.md")) == [install / "SKILL.md"]

    def cli(*args, draft=None, cwd=work):
        run = subprocess.run(
            [sys.executable, "-I", "-B", str(install / "scripts/pantheon_cli.py"), *map(str, args)],
            cwd=cwd, text=True, encoding="utf-8", capture_output=True, check=True, timeout=15,
            input=json.dumps(draft, ensure_ascii=False) if draft is not None else None,
        )
        return json.loads(run.stdout)

    assets = ROOT / "tests/fixtures"
    assert [path.name for path in (install / "assets").iterdir()] == ["us-large-cap.csv"]
    assert cli("storage")["data_dir"] == str((home / ".pantheon").resolve())
    skills = cli("doctor")["skills"]
    assert set(skills) == set(VERSIONS)
    assert all(Path(item["path"]).is_relative_to(install) for item in skills.values())
    source = Skills()
    installed = Skills(install / "runtime/pantheon/skill_resources")
    for master in MASTERS.values():
        for mode in master.modes:
            assert (installed.for_research(mode, valuation=True, master=master.key)
                    == source.for_research(mode, valuation=True, master=master.key))
    assert cli("value", assets / "dcf-single.json")["result"]["value_per_share"] == "30.000000"
    assert cli("sync", "9999999999", "--fixture", assets / "sec/initial")["new_filings"] > 0
    scope = ("9999999999", "--as-of", "2024-08-19", "--mode", "financial")
    prepared = work / "prepared.json"
    summary = cli("codex-prepare", *scope, "--output", prepared)
    ready = json.loads(prepared.read_text(encoding="utf-8"))
    assert cli("codex-page", prepared, "--page", 1, cwd=later_work)["research_key"] == summary["research_key"]
    assert any(row["section"] == "capital_allocation" for row in ready["research"]["evidence"]["capital_checks"])
    first_filing = ready["research"]["evidence"]["filings"][0]
    draft = {
        "status": "等待",
        "findings": [
            {"topic": "申报", "kind": "披露", "text": "已取得合成申报。", "citations": [first_filing["id"]]},
            {"topic": "商业机制", "kind": "缺口", "text": "待补经营资料。", "citations": []},
        ],
        "next_evidence": ["核对正式披露"],
        "claims": [], "business_check": None, "owner_earnings": None, "growth_runway": None,
        "judgment": {"summary": "资料有限", "confidence": "低", "thesis": None, "counterevidence": None,
                     "falsification": None, "priority_gap": None, "change": None},
    }
    assert cli("codex-validate", "--prepared", prepared, draft=draft, cwd=later_work)["status"] == "valid"
    assert cli("memos", cwd=later_work) == []
    saved = cli("codex-save", "--prepared", prepared, draft=draft, cwd=later_work)
    assert saved["backend"] == "codex"
    [previous] = cli("memos", "--codex", cwd=later_work)
    assert previous["id"] == saved["memo_id"] and previous["mode"] == "financial"
    assert cli("show", *scope, "--codex", cwd=later_work)["memo"] == draft
    cli("sync", "9999999999", "--fixture", assets / "sec/revised", cwd=later_work)
    next_scope = ("9999999999", "--as-of", "2024-11-04", "--mode", previous["mode"])
    updated = cli("codex-prepare", *next_scope, cwd=later_work)
    assert updated["baseline"] == {"memo_id": previous["id"], "as_of": previous["as_of"]}
    filing = updated["research"]["evidence"]["filings"][0]
    draft["findings"][0]["citations"] = [filing["id"]]
    new = cli("codex-save", *next_scope, "--research-key", updated["research_key"], draft=draft, cwd=later_work)
    assert cli("show", *next_scope, "--codex", cwd=later_work)["baseline_id"] == previous["id"]
    later = cli("codex-prepare", "9999999999", "--as-of", "2024-11-08", "--mode", previous["mode"], cwd=later_work)
    assert later["status"] == "unchanged" and later["memo_id"] == new["memo_id"]
    assert (home / ".pantheon/research.sqlite3").is_file()
    for directory in (work, later_work, install):
        for name in (".pantheon", ".pondux", ".buffett"):
            assert not (directory / name).exists()
