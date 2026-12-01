"""Build an auditable batch screen from a frozen security list and SEC evidence."""

import csv
import io
import json
import re
import sqlite3
from dataclasses import dataclass, replace
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from ..common import digest
from ..masters import DEFAULT_MASTER
from ..edgar.sec import ARCHIVE_PATH, NEW_YORK, cik_number, cutoff_display, cutoff_time, iso_date, sync
from ..finance.metrics import PredecessorHistory, extract_metrics
from ..finance.price_priority import assess as assess_price, rules as price_rules, sort_key as price_sort_key
from ..research.business_check import assess as assess_business
from ..research.evidence import records as evidence_records
from ..research.workflow import issuer_scope
from ..storage.ledger import latest_memo
from .rank import Rules, rank_universe


TICKER_PATTERN = re.compile(r"[A-Z][A-Z0-9.-]{0,19}")
PREDECESSOR_FIELDS = ("predecessor_cik", "predecessor_through", "predecessor_source")


@dataclass(frozen=True)
class Security:
    line: int
    ticker: str
    cik: str
    industry: str
    predecessor: PredecessorHistory | None = None


def ticker_key(ticker):
    return ticker.upper().replace(".", "-")


def predecessor_reference(url):
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.netloc != "www.sec.gov" or parts.query
            or not ARCHIVE_PATH.fullmatch(parts.path)):
        raise ValueError("前身证据需要 SEC Archives 原文链接")
    _, _, _, _, cik, accession, _ = parts.path.split("/", 6)
    return cik_number(cik), f"{accession[:10]}-{accession[10:12]}-{accession[12:]}"


def read_universe(path):
    raw = path.read_bytes()
    records, exclusions = [], []
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    headers = [(field or "").strip().lower() for field in reader.fieldnames or ()]
    if not {"ticker", "cik"} <= set(headers) or len(set(headers)) != len(headers):
        raise ValueError("筛查名单需包含唯一的 ticker 与 cik 列")
    reader.fieldnames = headers
    for fields in reader:
        values = {key: (value or "").strip() for key, value in fields.items() if key is not None}
        line, ticker = reader.line_num, values["ticker"].upper()
        try:
            if None in fields or not TICKER_PATTERN.fullmatch(ticker):
                raise ValueError("证券代码无效或行列数异常")
            cik = cik_number(values["cik"])
            prior = [values.get(key, "") for key in PREDECESSOR_FIELDS]
            predecessor = None
            if any(prior):
                if not all(prior):
                    raise ValueError("发行人承继需要前身 CIK、最后可用财年末及 SEC 原文链接")
                old_cik, through, origin = cik_number(prior[0]), iso_date(prior[1]), prior[2]
                if old_cik == cik or predecessor_reference(origin)[0] not in {cik, old_cik}:
                    raise ValueError("发行人承继来源与名单 CIK 不匹配")
                predecessor = PredecessorHistory(cik=old_cik, through=through, source=origin)
            records.append(Security(line, ticker, cik, values.get("industry", ""), predecessor))
        except ValueError as error:
            exclusions.append({"line": line, "ticker": ticker, "status": "invalid", "reason": str(error)})
    if not records and not exclusions:
        raise ValueError("筛查名单为空")
    return records, exclusions, sha256(raw).hexdigest()


def unique_securities(connection, records, exclusions):
    by_ticker, by_issuer = {}, {}
    for row in records:
        by_ticker.setdefault(ticker_key(row.ticker), set()).add(row.cik)
        links = by_issuer.setdefault(row.cik, set())
        if row.predecessor:
            links.add(row.predecessor)
    representatives = {}
    known = {}
    for cik in by_issuer:
        row = connection.execute("SELECT tickers FROM company WHERE cik=?", (cik,)).fetchone()
        if row:
            known[cik] = {ticker_key(item) for item in json.loads(row["tickers"])}
    for row in records:
        status, reason = None, None
        if len(by_ticker[ticker_key(row.ticker)]) > 1:
            status, reason = "identity_conflict", "同一证券代码对应多个 CIK"
        elif len(by_issuer[row.cik]) > 1:
            status, reason = "identity_conflict", "同一发行人有冲突的承继资料"
        elif known.get(row.cik) and ticker_key(row.ticker) not in known[row.cik]:
            status, reason = "identity_unresolved", "证券代码与入库的 SEC 发行人元数据不匹配"
        elif row.cik in representatives:
            status, reason = "duplicate_issuer", f"沿用名单中首先出现的 {representatives[row.cik].ticker}"
        if status:
            exclusions.append({"line": row.line, "ticker": row.ticker, "cik": row.cik, "status": status,
                               "reason": reason})
        else:
            relationship = next(iter(by_issuer[row.cik]), None)
            representatives[row.cik] = replace(row, predecessor=relationship)
    return list(representatives.values())


def issuer_metrics(connection, security, cutoff, years):
    base = {"ticker": security.ticker, "cik": security.cik, "industry": security.industry,
            "scope": "us_non_financial", "line": security.line}
    issuer = connection.execute("SELECT * FROM company WHERE cik = ?", (security.cik,)).fetchone()
    if not issuer:
        return {**base, "data_issue": "尚未入库 SEC 申报"}
    base["company"] = issuer["name"]
    if ticker_key(security.ticker) not in {ticker_key(item) for item in json.loads(issuer["tickers"])}:
        return {**base, "data_issue": "证券代码与入库的 SEC 发行人元数据不匹配"}
    try:
        issuer_scope(connection, security.cik)
    except ValueError as error:
        sic = issuer["sic"]
        if sic and sic.isascii() and sic.isdigit() and 6000 <= int(sic) <= 6799:
            base["scope"] = "specialized"
        return {**base, "data_issue": str(error)}

    predecessor = security.predecessor
    if predecessor:
        origin_cik, accession = predecessor_reference(predecessor.source)
        origin = connection.execute(
            """SELECT filing.source, filing_text.documents FROM filing LEFT JOIN filing_text USING (cik, accession)
               WHERE filing.cik=? AND filing.accession=? AND filing.available_at<=?""", (origin_cik, accession, cutoff),
        ).fetchone()
        old_issuer = connection.execute("SELECT dataset FROM company WHERE cik=?", (predecessor.cik,)).fetchone()
        study_date = datetime.fromisoformat(cutoff).astimezone(NEW_YORK).date().isoformat()
        known_sources = []
        if origin:
            known_sources = [origin["source"], *(item["source"] for item in json.loads(origin["documents"] or "{}").values())]
        published = any(urlsplit(source).path == urlsplit(predecessor.source).path for source in known_sources)
        if not published or not old_issuer or old_issuer["dataset"] != issuer["dataset"] or predecessor.through >= study_date:
            base["data_issue"] = "前身资料或承继申报尚未在截止时点核对，暂以本发行人记录计算"
            predecessor = None
    evidence = extract_metrics(connection, security.cik, cutoff, years=years, predecessor=predecessor)
    return {**evidence, **base, "dataset": issuer["dataset"]}


def refresh_universe(connection, securities, client, since):
    ciks = dict.fromkeys(row.cik for row in securities)
    ciks.update({row.predecessor.cik: None for row in securities if row.predecessor})
    refreshed = {}
    for cik in ciks:
        try:
            refreshed[cik] = sync(connection, client, cik, archive_since=since)
        except (ValueError, OSError, KeyError, TypeError, sqlite3.IntegrityError) as error:
            refreshed[cik] = {"error": str(error)}
    return refreshed


def metric_coverage(rows):
    """Batch-wide ok, missing and noncomparable counts per metric, with reason codes."""
    coverage = {}

    def count(name, item):
        entry = coverage.setdefault(name, {"ok": 0, "missing": 0, "noncomparable": 0, "codes": {}})
        entry[item["status"]] += 1
        if item.get("code"):
            entry["codes"][item["code"]] = entry["codes"].get(item["code"], 0) + 1

    for row in rows:
        if "metrics" not in row:
            continue
        for name, item in row["metrics"].items():
            count(name, item)
        for index, year in enumerate(row["fiscal_years"], 1):
            for name in ("fcf", "roic_pct", "ebitda", "invested_capital", "revenue"):
                count(f"{name}_y{index}", year[name])
        for name, item in row.get("supplementary", {}).items():
            count(f"supplementary.{name}", item)
    without = sum("metrics" not in row for row in rows)
    return {"issuers": len(rows), "without_metrics": without,
            "metrics": {name: {**entry, "codes": dict(sorted(entry["codes"].items()))}
                        for name, entry in coverage.items()}}


def screen_universe(connection, path, as_of, *, limit=30, review_limit=3, years=3, client=None,
                    archive_since=None, universe_source=None):
    cutoff = cutoff_time(as_of)
    day = datetime.fromisoformat(cutoff).astimezone(NEW_YORK).date()
    records, exclusions, manifest_hash = read_universe(path)
    rules = Rules(day, limit=limit, review_limit=review_limit, roic_years=years)
    since = archive_since or date(max(1, day.year - years - 2), 1, 1).isoformat()
    if archive_since:
        iso_date(archive_since)
    synced = refresh_universe(connection, records, client, since) if client else {}
    connection.execute("BEGIN")
    with connection:
        securities = unique_securities(connection, records, exclusions)
        rows = [issuer_metrics(connection, security, cutoff, years) for security in securities]
    result = rank_universe(rows, rules)
    audit = {row["ticker"]: row for row in rows}
    for entry in result["rows"]:
        row = audit[entry["ticker"]]
        entry["line"] = row["line"]
        entry["evidence"] = {key: row[key] for key in ("dataset", "data_available_at", "fiscal_years", "metrics",
                                                       "supplementary", "predecessor", "data_issue")
                             if key in row}
        if row["cik"] in synced:
            entry["sync"] = synced[row["cik"]]
    for slot in result["research_slots"]:
        row = audit[slot["ticker"]]
        slot.update(cik=row["cik"], company=row.get("company"))
    return {**result, "schema_version": 1, "as_of": cutoff, "model_calls": 0, "evidence_sha256": digest(rows),
            "metric_coverage": metric_coverage(rows),
            "universe": {"file": path.name, "source": universe_source, "sha256": manifest_hash,
                         "input_rows": len(securities) + len(exclusions), "issuers": len(securities),
                         "exclusions": sorted(exclusions, key=lambda item: item["line"])}}


STATUS_LABELS = {"eligible": "符合门槛", "deferred": "暂缓", "insufficient": "证据不足", "not_comparable": "口径不可比",
                 "out_of_scope": "超出范围"}
ASSIGNMENT_LABELS = {"research": "快筛研究", "review": "边界复核"}


def screen_text(result, *, output=None):
    """A readable summary of a screen; the JSON stays the auditable record."""
    universe = result["universe"]
    counts = " · ".join(f"{label} {result['counts'][status]}" for status, label in STATUS_LABELS.items())
    lines = [f"筛查截至 {cutoff_display(result['as_of'])} · 名单 {universe['input_rows']} 行、"
             f"{universe['issuers']} 家发行人 · 模型调用 {result['model_calls']} 次", f"结果：{counts}", ""]
    rows = {row["ticker"]: row for row in result.get("rows", ())}
    lines.append("研究名额：" if result["research_slots"] else "研究名额：无")
    for slot in result["research_slots"]:
        rank = f"排名 {slot['rank']}" if slot["rank"] else "未排名"
        check = f"，先核查：{slot['check']}" if slot.get("check") else ""
        lines.append(f"  {slot['ticker']}（{rank}，{ASSIGNMENT_LABELS[slot['assignment']]}{check}）")
    for status in STATUS_LABELS:
        group = [row for row in rows.values() if row["status"] == status]
        if not group:
            continue
        lines.extend(("", f"{STATUS_LABELS[status]}："))
        for row in group:
            if status == "eligible":
                detail = (f"FCF 为正 {row['positive_fcf_years']}/3 年 · ROIC 中位数 {row['roic_median_pct']}% · "
                          f"保守杠杆 {row['conservative_leverage']} 倍")
            else:
                detail = "；".join(row["reasons"]) or "—"
            lines.append(f"  {row['ticker']}  {detail}")
            lines.extend(f"    口径提示：{note['message']}" for note in row.get("basis_sensitivity", ()))
    exclusions = universe["exclusions"]
    if exclusions:
        lines.extend(("", f"名单排除 {len(exclusions)} 行："))
        lines.extend(f"  第 {item['line']} 行 {item.get('ticker') or '—'}：{item['reason']}" for item in exclusions)
    if output:
        lines.extend(("", f"完整结果和逐项证据：{output}"))
    lines.extend(("", "下一步：对研究名额里的公司运行 codex-prepare <CIK> --as-of <同一截止日> --mode screen，"
                      "再用 screen-review <完整结果.json> 对照取舍。"))
    return "\n".join(lines)


PROMOTION_FIELDS = ("alternative", "reason", "if_supported", "if_refuted")


def promotion_template(review):
    """Blank promotion records for candidates ready for deep research, in deep-research order."""
    ready = sorted((row for row in review["rows"] if row["stage"] == "consider_deep_research"),
                   key=lambda row: row["deep_research_rank"])[:review["deep_limit"]]
    template = {}
    for row in ready:
        entry = dict.fromkeys(PROMOTION_FIELDS, "")
        if row["assignment"] == "review":
            entry["review_resolution"] = {"text": "", "citations": []}
        template[row["ticker"]] = entry
    alternatives = [row["ticker"] for row in review["rows"] if row.get("quality") == "ready"
                    and row.get("business_check_quality", {}).get("status") == "ready"
                    and row.get("memo_as_of") == review["as_of"]]
    return template, alternatives


def unfilled_promotions(promotions):
    blanks = []
    for ticker, decision in promotions.items() if isinstance(promotions, dict) else ():
        if not isinstance(decision, dict):
            continue
        blanks.extend(f"{ticker}.{key}" for key in PROMOTION_FIELDS
                      if isinstance(decision.get(key), str) and not decision[key].strip())
        resolution = decision.get("review_resolution")
        if isinstance(resolution, dict):
            if isinstance(resolution.get("text"), str) and not resolution["text"].strip():
                blanks.append(f"{ticker}.review_resolution.text")
            if resolution.get("citations") == []:
                blanks.append(f"{ticker}.review_resolution.citations")
    return blanks


def write_report(path, report):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        location = Path(tmp.name)
        try:
            json.dump(report, tmp, ensure_ascii=False, indent=2, allow_nan=False)
            tmp.write("\n")
            tmp.close()
            location.replace(path)
        finally:
            location.unlink(missing_ok=True)


def shortlist_review(connection, screen_report, *, backend="codex", limit=5, promotions=None, master=DEFAULT_MASTER):
    """Read comparable quick screens and check explicit, evidence-backed deep-research choices."""
    if not isinstance(screen_report, dict) or screen_report.get("schema_version") != 1:
        raise ValueError("需提供 screen --output 生成的完整筛查结果")
    cutoff = cutoff_time(screen_report["as_of"])
    ranks = {row["ticker"]: row for row in screen_report["rows"]}
    rows, memo_citations = {}, {}
    for slot in screen_report["research_slots"]:
        ticker = slot["ticker"]
        candidate = ranks[ticker]
        if ticker in rows:
            raise ValueError("同一证券在快筛候选中重复出现")
        row = {"ticker": ticker, "cik": candidate["cik"], "rank": candidate["rank"],
               "assignment": slot["assignment"], "screen_check": slot.get("check")}
        prior = latest_memo(connection, (cik_number(candidate["cik"]), "screen", backend), cutoff, master=master)
        if not prior:
            row["stage"] = "awaiting_quick_screen"
        else:
            document = json.loads(prior["document"])
            judgment = document["memo"].get("judgment") or {}
            quality = document.get("quality", {}).get("status")
            status = document.get("research_status", document["memo"]["status"])
            row.update({key: judgment.get(key) for key in ("summary", "thesis", "counterevidence", "falsification", "priority_gap")})
            row.update(memo_id=prior["id"], memo_as_of=prior["as_of"], quality=quality, research_status=status)
            evidence = document.get("evidence", {})
            memo_citations[ticker] = evidence_records(evidence)
            row["business_check"] = document["memo"].get("business_check")
            row["business_check_quality"] = assess_business(row["business_check"], evidence)
            thesis_sources = (judgment.get("thesis") or {}).get("citations", [])
            row["business_source_present"] = bool(row["business_check_quality"]["passage_ids"]) or any(
                key.startswith("T-") and memo_citations[ticker].get(key, {}).get("text") for key in thesis_sources
            )
            row["price_context"] = [
                {"scenario": item["name"], "price": item["inputs"]["comparison_price"],
                 "as_of": item["comparison_price_as_of"], "source": item["comparison_price_source"],
                 "value_per_share": item["result"].get("value_per_share"), "stress": item.get("price_stress", [])}
                for item in (document.get("valuation") or {}).get("scenarios", ())
                if "comparison_price" in item["inputs"]
            ]
            row["price_priority"] = assess_price(document.get("valuation"), cik=candidate["cik"], ticker=ticker,
                                                 cutoff=cutoff)
            if prior["as_of"] != cutoff:
                row["stage"] = "quick_screen_needs_refresh"
            elif row["business_check_quality"]["status"] != "ready":
                row["stage"] = "needs_business_check"
            elif quality != "ready" or not judgment:
                row["stage"] = "needs_evidence"
            elif status != "研究候选":
                row["stage"] = "keep_on_watch"
            elif slot["assignment"] == "review" and candidate.get("status") != "eligible":
                row["stage"] = "resolve_screen_review"
            else:
                row["stage"] = "consider_deep_research"
        rows[ticker] = row

    eligible = [row for row in rows.values() if row["stage"] == "consider_deep_research"]
    for rank, row in enumerate(eligible, 1):
        row["research_rank_before_price"] = rank
    ranked = sorted(eligible, key=lambda row: price_sort_key(row["price_priority"]))
    for rank, row in enumerate(ranked, 1):
        row["deep_research_rank"] = rank

    if promotions is None:
        promotions = {}
    if blanks := unfilled_promotions(promotions):
        raise ValueError("晋级记录尚有待填字段：" + "、".join(blanks) + "。不晋级的公司可直接从文件中删除")
    if not isinstance(promotions, dict) or len(promotions) > limit:
        raise ValueError("晋级记录应为按证券代码索引且在深研预算内的对象")
    fields = {"alternative", "reason", "if_supported", "if_refuted"}
    for ticker, decision in promotions.items():
        if ticker not in rows or rows[ticker]["stage"] != "consider_deep_research":
            raise ValueError(f"{ticker} 需要有同一截止时点的有据快筛结论才能晋级")
        row = rows[ticker]
        reviewed = row["assignment"] == "review"
        if (not isinstance(decision, dict) or decision.keys() != (fields | {"review_resolution"} if reviewed else fields)
                or not all(isinstance(decision[key], str) and decision[key].strip() for key in fields)):
            raise ValueError("晋级需要对照候选、取舍理由，以及问题证实和证伪时的下一步")
        if reviewed:
            resolution = decision["review_resolution"]
            indexed = memo_citations[ticker]
            if (not isinstance(resolution, dict) or resolution.keys() != {"text", "citations"}
                    or not isinstance(resolution["text"], str) or not resolution["text"].strip()
                    or not isinstance(resolution["citations"], list) or not resolution["citations"]
                    or not all(isinstance(key, str) and key in indexed and key.startswith(("O-", "C-", "T-"))
                               and not indexed[key].get("ambiguous") for key in resolution["citations"])):
                raise ValueError("边界复核晋级需要说明原问题如何解决并引用快筛底稿的实质证据")
        alternative = rows.get(decision["alternative"])
        if (not alternative or alternative.get("quality") != "ready"
                or alternative.get("business_check_quality", {}).get("status") != "ready"
                or alternative.get("memo_as_of") != cutoff
                or decision["alternative"] in promotions):
            raise ValueError("对照候选需有同一截止时点的有据快筛，且本轮未晋级")
        row.update(stage="promoted", promotion=decision)
        if alternative.get("deep_research_rank", float("inf")) < row["deep_research_rank"]:
            row["higher_priority_alternative"] = alternative["ticker"]
    return {"as_of": cutoff, "master": master, "deep_limit": limit, "rows": list(rows.values()),
            "price_rules": price_rules(),
            "deep_research_queue": [row["ticker"] for row in ranked[:limit]],
            "screen_evidence_sha256": screen_report.get("evidence_sha256"),
            "universe_sha256": screen_report.get("universe", {}).get("sha256"),
            "promoted": list(promotions), "model_calls": 0}
