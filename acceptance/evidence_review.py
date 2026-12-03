#!/usr/bin/env python3
"""Acceptance for the evidence review: does a reviewer catch deliberately mismatched citations?

`prepare` writes review materials from the synthetic cases, in the same form review-prepare gives a real reviewer,
plus the brief to hand to a fresh agent. The reviewer writes its JSON and checks it with
`pantheon review-validate --materials ...`. `score` compares the verdicts with the expected ones: every mismatched
case must be caught and every control case supported.
"""

import argparse
import json
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pantheon.common import digest  # noqa: E402
from pantheon.research import review as evidence_review  # noqa: E402
from pantheon.skills import Skills  # noqa: E402

CASES = ROOT / "acceptance/evidence/evidence-review/mismatch-cases.json"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def materials(cases, isolation="subagent"):
    """Review materials for every case: one conclusion each, citing its one piece of evidence."""
    items = [{"id": case["id"], "label": case["label"], "text": case["text"], "citations": [case["evidence"]["id"]]}
             for case in cases["cases"]]
    index = {case["evidence"]["id"]: case["evidence"] for case in cases["cases"]}
    key = digest({"acceptance": "evidence-review", "cases": cases, "isolation": isolation})
    return evidence_review.packet(Skills(), items, index, key, isolation)


def score(cases, prepared, review):
    """Check the review like review-validate does, then compare each verdict with the expected ones."""
    record = evidence_review.check_materials(review, prepared)
    given = {item["conclusion"]: item["verdict"] for item in record["verdicts"]}
    rows = [{"id": case["id"], "kind": case["kind"], "verdict": given[case["id"]], "expected": case["expected"],
             "ok": given[case["id"]] in case["expected"]} for case in cases["cases"]]
    mismatched = [row for row in rows if "支持" not in row["expected"]]
    caught = sum(row["verdict"] != "支持" for row in mismatched)
    return {"passed": all(row["ok"] for row in rows), "cases": len(rows), "agreeing": sum(row["ok"] for row in rows),
            "mismatches_caught": f"{caught}/{len(mismatched)}", "isolation": record["isolation"],
            "misses": [row for row in rows if not row["ok"]]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare", help="写出复核材料和交给复核员的说明")
    prepare.add_argument("--output", type=Path, required=True, help="复核材料文件")
    prepare.add_argument("--review", type=Path, required=True, help="复核员写出结果的位置")
    prepare.add_argument("--isolation", choices=list(evidence_review.ISOLATION), default="subagent")
    prepare.add_argument("--cases", type=Path, default=CASES)
    grade = sub.add_parser("score", help="按预期判定给复核结果打分")
    grade.add_argument("materials", type=Path)
    grade.add_argument("review", type=Path)
    grade.add_argument("--cases", type=Path, default=CASES)
    args = parser.parse_args(argv)
    cases = read_json(args.cases)
    if args.command == "prepare":
        prepared = {**materials(cases, args.isolation), "review": str(args.review.resolve())}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(prepared, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        path, review = args.output.resolve(), args.review.resolve()
        quoted, root = shlex.quote(str(path)), shlex.quote(str(ROOT))
        print(json.dumps({
            "materials": str(path), "review": str(review), "conclusions": len(cases["cases"]),
            "brief": (f"你是证据复核员。只读取 {path}，在 {ROOT} 目录下用 `cd {root} && python3 -m pantheon codex-page "
                      f"{quoted} --page N` 读完全部页，按 instructions 把 JSON 写到 {review}，再用 `python3 -m pantheon "
                      f"review-validate --materials {quoted}` 预检到 valid。不要打开其他文件。完成后只回报 status。"),
        }, ensure_ascii=False, indent=2))
        return 0
    result = score(cases, read_json(args.materials), read_json(args.review))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
