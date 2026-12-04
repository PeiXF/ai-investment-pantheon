"""Exercise the bundled research skills, SQLite, and CLI without live services."""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
CIK = "9999999999"
TAG = "RevenueFromContractWithCustomerExcludingAssessedTax"
BEFORE = "2024-08-20T20:14:59Z"
AFTER = "2024-08-20T20:15:00Z"
EARNINGS_AT = "2024-10-30T20:15:00Z"
EARNINGS_ACCESSION = "9999999999-24-000005"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sample_draft(prepared):
    filing = prepared["research"]["evidence"]["filings"][0]
    return {
        "status": "等待",
        "findings": [
            {"topic": "申报", "kind": "披露", "text": "已取得合成申报。", "citations": [filing["id"]]},
            {"topic": "经营证据", "kind": "缺口", "text": "待核对经营披露。", "citations": []},
        ],
        "next_evidence": ["核对财报附注"],
        "claims": [],
        "business_check": None,
        "owner_earnings": None,
        "growth_runway": None,
        "text_figures": [],
        "judgment": {
            "summary": "资料有限", "confidence": "低", "thesis": None, "counterevidence": None,
            "falsification": None, "priority_gap": None, "change": None,
        },
    }


def demo(db):
    env = {key: value for key, value in os.environ.items()
           if key not in {"PANTHEON_SKILL_ROOT", "PONDUX_SKILL_ROOT", "BUFFETT_SKILL_ROOT"}}

    def cli(*args, draft=None):
        result = subprocess.run(
            [sys.executable, "-S", "-m", "pantheon", "--db", str(db), *args],
            cwd=ROOT, env=env, capture_output=True, encoding="utf-8", check=False,
            input=json.dumps(draft, ensure_ascii=False) if draft is not None else None,
        )
        require(result.returncode == 0, result.stderr.strip())
        return json.loads(result.stdout)

    def study(cutoff):
        request = (CIK, "--as-of", cutoff, "--scenarios", "tests/fixtures/scenarios.json")
        prepared = cli("codex-prepare", *request, "--cached-only")
        if prepared["status"] == "unchanged":
            return prepared
        return cli("codex-save", *request, "--research-key", prepared["research_key"], draft=sample_draft(prepared))

    skills = cli("doctor")
    first = cli("sync", CIK, "--fixture", "tests/fixtures/sec/initial", "--archive-since", "2023-01-01")
    require(first["new_filings"] == 3 and first["historical_pages"] == 1, "首次导入结果异常")
    base = study(BEFORE)
    require(base["status"] == "saved", "首次底稿未保存")
    initial_watch = cli("watch", "tests/fixtures/watchlist.csv", "--as-of", BEFORE)
    require(initial_watch["companies"][0]["status"] == "unchanged", "观察名单的初始证据不一致")
    amendment = cli("sync", CIK, "--fixture", "tests/fixtures/sec/revised")
    require(amendment["new_filings"] == 4, "修订、新季报、业绩公告和管理层变更索引未完整导入")
    retried_sync = cli("sync", CIK, "--fixture", "tests/fixtures/sec/revised")
    require(retried_sync["new_filings"] == retried_sync["new_observations"] == 0, "同步重复写入")
    changed_watch = cli("watch", "tests/fixtures/watchlist.csv", "--as-of", AFTER)
    require(changed_watch["companies"][0]["status"] == "evidence_changed", "观察名单漏报修订")
    no_change = study(BEFORE)
    require(no_change["status"] == "unchanged" and no_change["model_calls"] == 0, "历史查询看到未来披露")

    def quarter(cutoff):
        rows = cli("facts", CIK, "--as-of", cutoff, "--tag", TAG, "--unit", "USD")
        current = [row for row in rows if row["end"] == "2024-06-30" and row["kind"] == "quarter"]
        require(len(current) == 1, "单季度版本不唯一")
        return current[0]["value"]

    original, revised = quarter(BEFORE), quarter(AFTER)
    require((original, revised) == ("205000000", "195000000"), "修订前后值有误")
    updated = study(AFTER)
    memo = cli("show", CIK, "--as-of", AFTER)
    repeat = study(AFTER)
    require(repeat["status"] == "unchanged", "重复研究没有跳过")
    require(memo["baseline_id"] == base["memo_id"] and memo["id"] == updated["memo_id"], "底稿链不完整")
    amounts = [item["result"]["value_per_share"] for item in memo["valuation"]["scenarios"]]
    require(amounts == ["35.383492", "50.842975"], "DCF 每股结果偏离样本")

    announcement_watch = cli("watch", "tests/fixtures/watchlist.csv", "--as-of", EARNINGS_AT)
    company = announcement_watch["companies"][0]
    announcements = company["new_earnings_announcements"]
    require(company["status"] == "evidence_changed" and announcement_watch["model_calls"] == 0,
            "观察名单应零模型调用识别新公告")
    require(len(announcements) == 1 and announcements[0]["accession"] == EARNINGS_ACCESSION,
            "观察名单未识别业绩公告")
    require(company["latest_periodic_filing"]["period_end"] == "2024-06-30",
            "公告不应替换最近的正式财报")

    event = study(EARNINGS_AT)
    event_memo = cli("show", CIK, "--as-of", EARNINGS_AT)
    require(event_memo["baseline_id"] == memo["id"] and event_memo["id"] == event["memo_id"]
            and event_memo["changes"]["added_filings"] == [EARNINGS_ACCESSION], "底稿未记录新公告")
    later_watch = cli("watch", "tests/fixtures/watchlist.csv", "--as-of", "2024-11-04")
    later_company = later_watch["companies"][0]
    require(later_company["status"] == "evidence_changed" and not later_company["new_earnings_announcements"]
            and later_company["latest_periodic_filing"]["period_end"] == "2024-09-30",
            "正式季报入库后，观察名单应保留已处理公告和新财报的区别")
    attempts = cli("usage")
    require(len(attempts) == 3 and all(item["backend"] == "codex" and item["status"] == "succeeded"
                                      for item in attempts), "底稿存档记录不一致")
    return {
        "result": "passed", "skills": len(skills["skills"]),
        "initial_filings": first["new_filings"], "additional_filings": amendment["new_filings"],
        "quarter_usd_before": original, "quarter_usd_after": revised,
        "memo_chain": [base["memo_id"], memo["id"]], "unchanged_model_calls": repeat["model_calls"],
        "earnings_announcement": announcements[0], "earnings_memo_id": event_memo["id"],
        "fixture_drafts_saved": len(attempts), "model_calls": 0,
        "valuation_usd_per_share": amounts,
    }


if __name__ == "__main__":
    with TemporaryDirectory(prefix="pantheon-offline-") as target:
        print(json.dumps(demo(Path(target) / "demo.sqlite3"), ensure_ascii=False, indent=2))
