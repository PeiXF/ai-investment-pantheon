"""Long Codex preparations are written to a file and read back in bounded, ordered pages."""

import io
import json
import shutil
import sys
from pathlib import Path

from pantheon.cli import main
from pantheon.research import codex


def prepared_task():
    instructions = "\n".join(f"## method {index}\n" + "研究方法说明，" * 400 for index in range(6))
    passages = [{"id": f"T-{index:04d}", "text": "Customers renew support contracts. " * 20} for index in range(60)]
    return {"research_key": "key", "instructions": instructions,
            "research": {"cutoff_utc": "2024-08-20T03:59:59.999999+00:00", "mode": "full",
                         "evidence": {"passages": passages, "facts": [{"id": "O-1", "value": "1"}]}}}


def test_pages_stay_bounded_and_preserve_every_part_in_order():
    task = prepared_task()
    pages = codex.pages(task)
    assert len(pages) > 3
    assert all(len(json.dumps(page, ensure_ascii=False).encode()) <= codex.PAGE_BYTES + 512 for page in pages)
    labels = [label for page in pages for label in page]
    assert "".join(page[label] for page in pages for label in page if label.startswith("instructions")) == \
        task["instructions"]
    seen = [row["id"] for page in pages for label, value in page.items()
            if label.startswith("research.evidence.passages") for row in value]
    assert seen == [row["id"] for row in task["research"]["evidence"]["passages"]]
    assert labels.index("research.cutoff_utc") < labels.index("research.evidence.facts")
    first, last = codex.page(task, 1), codex.page(task, len(pages))
    assert first["pages"] == len(pages) and first["next"] == "--page 2" and last["next"] is None


def test_prepare_output_file_and_page_reader(tmp_path, monkeypatch, capsys):
    files = tmp_path / "sec"
    shutil.copytree(Path(__file__).parent / "fixtures" / "sec" / "initial", files)
    data, output = tmp_path / "data", tmp_path / "data" / "prepared" / "full.json"

    def cli(*args, ok=True):
        code = main(["--data-dir", str(data), *map(str, args)])
        captured = capsys.readouterr()
        assert (code == 0) == ok, captured.err
        return json.loads(captured.out) if ok else captured.err

    scope = ("9999999999", "--as-of", "2024-08-19")
    cli("sync", "9999999999", "--fixture", files)
    summary = cli("codex-prepare", *scope, "--cached-only", "--output", output)
    assert summary["status"] == "ready" and "research" not in summary and "instructions" not in summary
    full = json.loads(output.read_text(encoding="utf-8"))
    assert full["research_key"] == summary["research_key"] and summary["pages"] == len(codex.pages(full))
    pages = [cli("codex-page", output, "--page", number) for number in range(1, summary["pages"] + 1)]
    instructions = "".join(page["content"][label] for page in pages for label in page["parts"]
                           if label.startswith("instructions"))
    assert instructions == full["instructions"] and all(page["research_key"] == summary["research_key"] for page in pages)
    assert "页码" in cli("codex-page", output, "--page", summary["pages"] + 1, ok=False)
    assert "独立的输出文件" in cli("codex-prepare", *scope, "--cached-only", "--output", data / "research.sqlite3",
                                ok=False)
    assert "独立的输出文件" in cli("codex-prepare", *scope, "--cached-only", "--output", data / "research.sqlite3-wal",
                                ok=False)
