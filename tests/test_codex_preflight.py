import json
import os
import subprocess
import sys
from pathlib import Path

from run_offline import sample_draft


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures"
CIK = "9999999999"
CUTOFF = "2024-08-20T20:15:00Z"


def run(data, *args, code=0, cwd=ROOT):
    result = subprocess.run(
        [sys.executable, "-m", "pantheon", "--data-dir", str(data), *map(str, args)],
        cwd=cwd, env={**os.environ, "PYTHONPATH": str(ROOT)}, capture_output=True, text=True, encoding="utf-8", timeout=15,
    )
    assert result.returncode == code, (result.stdout, result.stderr)
    return json.loads(result.stdout) if result.stdout else result.stderr


def test_preflight_resumes_across_processes_and_reports_precise_fields(tmp_path):
    data = tmp_path / "data with spaces"
    prepared, draft_path = (tmp_path / name for name in ("prepared.json", "draft.json"))
    run(data, "sync", CIK, "--fixture", FIXTURES / "sec/initial")
    summary = run(data, "codex-prepare", CIK, "--as-of", CUTOFF, "--mode", "financial",
                  "--scenarios", "tests/fixtures/scenarios.json", "--output", prepared)
    package = json.loads(prepared.read_text(encoding="utf-8"))
    assert package["request"]["scenarios"] == str(FIXTURES / "scenarios.json")
    assert package["research_key"] == summary["research_key"] and " --db " in summary["preflight"]
    draft = sample_draft(package)
    fact = next(row for row in package["research"]["evidence"]["facts"]
                if row["unit"] == "USD" and not row["ambiguous"])
    draft["claims"] = [{"operation": "value", "evidence_id": fact["id"], "metric": fact["tag"],
                        "unit": fact["unit"], "start": fact["start"], "end": fact["end"],
                        "value": "0" if fact["value"] != "0" else "1", "comparison_id": None}]
    draft["owner_earnings"] = {"net_income_id": "O-unavailable"}
    draft_path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
    resume = ("--prepared", prepared, "--draft", draft_path)
    invalid = run(data, "codex-validate", *resume, code=1, cwd=tmp_path)
    assert invalid["status"] == "invalid"
    assert any(issue["path"] == "claims[0].value" and fact["id"] in issue["evidence_ids"] for issue in invalid["issues"])
    assert any(issue["path"] == "owner_earnings.net_income_id" and issue["evidence_ids"] == ["O-unavailable"]
               for issue in invalid["issues"])
    assert run(data, "memos") == []

    draft["claims"][0]["value"] = fact["value"]
    draft["owner_earnings"] = None
    draft_path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
    valid = run(data, "codex-validate", *resume, cwd=tmp_path)
    assert valid["status"] == "valid" and not valid["issues"]
    assert run(data, "usage") == []
    saved = run(data, "codex-save", *resume, cwd=tmp_path)
    assert run(data, "show", CIK, "--as-of", CUTOFF, "--mode", "financial")["id"] == saved["memo_id"]
    assert run(data, "codex-validate", *resume)["status"] == "unchanged"


def test_preflight_rejects_stale_evidence_and_keeps_the_original_database(tmp_path):
    data, other_data = tmp_path / "data", tmp_path / "other data"
    prepared, draft_path = (tmp_path / name for name in ("prepared.json", "draft.json"))
    run(data, "sync", CIK, "--fixture", FIXTURES / "sec/initial")
    run(data, "codex-prepare", CIK, "--as-of", CUTOFF, "--output", prepared)
    draft = sample_draft(json.loads(prepared.read_text(encoding="utf-8")))
    draft_path.write_text(json.dumps(draft), encoding="utf-8")
    resume = ("--prepared", prepared, "--draft", draft_path)

    assert "属于另一个数据库" in run(other_data, "codex-validate", *resume, code=1)
    assert not other_data.exists()
    run(data, "sync", CIK, "--fixture", FIXTURES / "sec/revised")
    stale = run(data, "codex-validate", *resume, code=1)
    assert stale["status"] == "stale" and "重新准备" in stale["issues"][0]["message"]
    assert "重新准备" in run(data, "codex-save", *resume, code=1)
    assert run(data, "memos") == []


def test_preflight_reports_malformed_json_and_does_not_create_database(tmp_path):
    draft = tmp_path / "draft.json"
    draft.write_text('{"status":', encoding="utf-8")
    data = tmp_path / "absent"
    explicit = (CIK, "--as-of", CUTOFF, "--research-key", "example", "--draft", draft)
    invalid = run(data, "codex-validate", *explicit, code=1)
    assert invalid["status"] == "invalid" and invalid["issues"][0]["path"] == "$"
    assert "第 1 行" in invalid["issues"][0]["message"]
    draft.write_text("{}", encoding="utf-8")
    assert "unable to open database file" in run(data, "codex-validate", *explicit, code=1)
    assert not data.exists()
