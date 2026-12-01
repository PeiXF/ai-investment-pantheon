import csv
import json
import re

from ..common import digest
from ..masters import DEFAULT_MASTER
from ..storage.ledger import latest_memo
from ..research.workflow import issuer_scope, snapshot_at
from ..edgar.sec import PERIODIC_FORMS, cik_number, cutoff_display, cutoff_time, is_earnings_announcement, sync


def read_watchlist(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if not reader.fieldnames or not {"ticker", "cik"}.issubset(reader.fieldnames):
            raise ValueError("观察名单 CSV 需要 ticker、cik 两列")
        result = {}
        for row in reader:
            ticker = (row.get("ticker") or "").strip().upper()
            if not re.fullmatch(r"[A-Z0-9.-]{1,16}", ticker):
                raise ValueError(f"观察名单第 {reader.line_num} 行的 ticker 无效")
            cik = cik_number((row.get("cik") or "").strip())
            if ticker in result and result[ticker] != cik:
                raise ValueError(f"同一股票代码关联多个 CIK：{ticker}")
            result[ticker] = cik
        if not result:
            raise ValueError("观察名单为空")
        return result.items()


def check_watchlist(connection, path, as_of, mode, client=None, archive_since=None, *, backend="codex",
                    master=DEFAULT_MASTER):
    cutoff = cutoff_time(as_of)
    companies = []
    for ticker, cik in read_watchlist(path):
        report = {"ticker": ticker, "cik": cik}
        companies.append(report)
        try:
            if client:
                report["sync"] = sync(connection, client, cik, archive_since=archive_since)
            connection.execute("BEGIN")
            with connection:
                issuer = connection.execute("SELECT tickers FROM company WHERE cik = ?", (cik,)).fetchone()
                if issuer is None:
                    report["status"] = "not_imported"
                    continue
                if ticker not in json.loads(issuer["tickers"]):
                    report["status"] = "ticker_mismatch"
                    continue
                dataset = issuer_scope(connection, cik)
                visible, _, _ = snapshot_at(connection, cik, as_of, dataset)
                latest = latest_memo(connection, (cik, mode, backend), cutoff, master=master)
            filings = visible["filings"]
            prior_filings = set()
            report["status"] = "needs_research"
            if latest is not None:
                prior = json.loads(latest["document"])
                report["memo_id"] = latest["id"]
                report["status"] = "unchanged" if prior["snapshot_hash"] == digest(visible) else "evidence_changed"
                prior_filings = {row["accession"] for row in prior["evidence"]["filings"]}
            new_filings = [row for row in filings if row["accession"] not in prior_filings]
            if latest is not None:
                report["new_evidence_filings"] = sorted(row["accession"] for row in new_filings)
            report["latest_periodic_filing"] = next((row for row in filings if row["form"] in PERIODIC_FORMS), None)
            report["new_earnings_announcements"] = [row for row in new_filings if is_earnings_announcement(row)]
        except (ValueError, OSError, KeyError, TypeError) as error:
            report.update(status="error", error=str(error))
    return {"as_of": cutoff, "master": master, "mode": mode, "model_calls": 0, "companies": companies}


WATCH_LABELS = {"needs_research": "尚无底稿，需要研究", "unchanged": "证据未变", "evidence_changed": "证据有变化，建议更新底稿",
                "not_imported": "尚未导入", "ticker_mismatch": "代码与 SEC 发行人记录不符", "error": "检查失败"}


def watch_text(result):
    """One readable line per company; the JSON keeps the full filing records."""
    lines = [f"观察名单截至 {cutoff_display(result['as_of'])} · 模式 {result['mode']} · 模型调用 {result['model_calls']} 次", ""]
    for company in result["companies"]:
        parts = [WATCH_LABELS.get(company.get("status"), company.get("status") or "—")]
        if "memo_id" in company:
            parts.append(f"底稿 #{company['memo_id']}")
        if company.get("new_evidence_filings"):
            parts.append(f"新申报 {len(company['new_evidence_filings'])} 份")
        if company.get("new_earnings_announcements"):
            parts.append(f"业绩公告 {len(company['new_earnings_announcements'])} 份")
        if latest := company.get("latest_periodic_filing"):
            parts.append(f"最近定期报告 {latest['form']} {latest['period_end']}")
        if company.get("status") == "not_imported":
            parts.append(f"先运行 pantheon sync {company['cik']}")
        if company.get("error"):
            parts.append(company["error"])
        lines.append(f"{company['ticker']}  " + " · ".join(parts))
    return "\n".join(lines)
