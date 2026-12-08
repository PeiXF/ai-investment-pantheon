#!/usr/bin/env python3
"""Record real SEC filings once, then replay them offline to measure passage selection and coverage.

`fetch` runs the normal sync and filing-text paths against SEC through a recording transport. Every
response body is stored outside the repository under its SHA-256, and the manifest records the request
path, URL, size and hash. `check` replays the same requests from that store into a fresh database, so the
current selection code is measured on frozen inputs without network access.
"""

import argparse
import json
import re
import statistics
import sys
from collections import Counter
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pantheon.common import canonical, now  # noqa: E402
from pantheon.edgar.dimensions import REVENUE  # noqa: E402
from pantheon.edgar.facts import ANNUAL_FORMS, filings_at  # noqa: E402
from pantheon.edgar.filing_text import (annual_amendment_scopes, annual_text_filings, cached_excerpts, fetch_filing_text,  # noqa: E402
                                      part_iii_only_scopes, select_filings)
from pantheon.edgar.sec import NEW_YORK, SecHTTP, cik_number, cutoff_time, iso_date, sync  # noqa: E402
from pantheon.finance.metrics import extract_metrics  # noqa: E402
from pantheon.research import codex  # noqa: E402
from pantheon.skills import MODES, Skills  # noqa: E402
from pantheon.storage.db import database  # noqa: E402


MANIFEST = Path(__file__).with_name("real-fixtures.json")
PERCENT = r"\d{1,3}(?:\.\d+)?\s?(?:%|percent\b)"
# Heuristic detectors for sentences the research passages should carry. Table rows are excluded because
# text_figures does not accept them; the detectors are measurement aids, not evidence rules.
TARGETS = {
    "concentration": re.compile(
        r"\b(?:customers?|distributors?|resellers?|wholesalers?|retailers?|sales to|revenues? from)\b[^.;|]{0,200}?"
        rf"\b(?:accounted for|represented|comprised|constituted)\b[^.;|]{{0,120}}?{PERCENT}"
        r"|\bno (?:single |one )?customer accounted for\b"
        rf"|\bconcentrations? of credit risk\b[^.;|]{{0,200}}?{PERCENT}",
        re.IGNORECASE,
    ),
    "segments": re.compile(r"\b(?:reportable|operating) segments?\b|\bsegment information\b", re.IGNORECASE),
    "backlog": re.compile(r"\bremaining performance obligations?\b|\bbacklog\b", re.IGNORECASE),
}
SCREEN_FIELDS = ("roic_pct", "ebitda", "net_debt", "net_debt_to_ebitda")
# Graham's references compare a measure with his figure; short coverage must not read as a failure.
VERDICTS = {True: "met", False: "not_met", None: "not_comparable"}
YEAR_FIELDS = ("fcf", "ebitda", "invested_capital", "roic_pct", "revenue")


def read_manifest(path):
    manifest = json.loads(path.read_text(encoding="utf-8"))
    companies = manifest.get("companies")
    if not isinstance(companies, list) or not companies:
        raise ValueError("回归集清单需要 companies 列表")
    seen = set()
    for company in companies:
        if not isinstance(company, dict) or not all(isinstance(company.get(key), str) for key in ("ticker", "cik", "as_of")):
            raise ValueError("每家公司需要 ticker、cik 和 as_of")
        company["cik"] = cik_number(company["cik"])
        iso_date(company["as_of"])
        if company["ticker"] in seen:
            raise ValueError(f"回归集公司重复：{company['ticker']}")
        seen.add(company["ticker"])
    manifest.setdefault("files", {})
    return manifest


def write_manifest(path, manifest):
    # Sort a copy: the recording client keeps adding to the same files dict across companies.
    text = json.dumps({**manifest, "files": dict(sorted(manifest["files"].items()))},
                      ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def archive_since(as_of):
    # Match the screening window: three comparable fiscal years plus two years of lead-in.
    day = datetime.fromisoformat(cutoff_time(as_of)).astimezone(NEW_YORK).date()
    return date(day.year - 5, 1, 1).isoformat()


class RecordingSEC(SecHTTP):
    """Fetch through the rate-limited SEC transport and keep every response body by hash."""

    def __init__(self, user_agent, store, files, *, refresh=False, **options):
        super().__init__(user_agent, **options)
        self.store, self.files, self.refresh = store, files, refresh
        self.downloaded = 0

    def _fetch(self, url, path, accept, max_bytes):
        entry = self.files.get(path)
        if entry and not self.refresh:
            if entry.get("status") == 404:
                raise ValueError(f"SEC HTTP 404：{path}")
            if (self.store / entry["sha256"]).is_file():
                return stored_bytes(self.store, path, entry)
        try:
            raw = super()._fetch(url, path, accept, max_bytes)
        except ValueError as error:
            # A missing document is part of the frozen record, e.g. a filing without an XBRL instance.
            if str(error).startswith("SEC HTTP 404"):
                self.files[path] = {"url": url, "status": 404, "fetched_at": now()}
                self.downloaded += 1
            raise
        checksum = sha256(raw).hexdigest()
        self.store.mkdir(parents=True, exist_ok=True)
        target = self.store / checksum
        if not target.is_file():
            target.write_bytes(raw)
        self.files[path] = {"url": url, "sha256": checksum, "bytes": len(raw), "fetched_at": now()}
        self.downloaded += 1
        return raw


class ReplaySEC(SecHTTP):
    """Serve recorded SEC responses; the parsing and path checks are the production ones."""

    def __init__(self, store, files):  # noqa: D107 - no transport is created during replay
        self.store, self.files = store, files
        self.missing = []

    def _fetch(self, url, path, accept, max_bytes):
        entry = self.files.get(path)
        if entry is None:
            self.missing.append(path)
            raise ValueError(f"回归集缺少 {path}，请先运行 fetch")
        if entry.get("status") == 404:
            raise ValueError(f"SEC HTTP 404：{path}")
        raw = stored_bytes(self.store, path, entry)
        if len(raw) > max_bytes:
            raise ValueError(f"回归集文件超过大小限制：{path}")
        return raw


def stored_bytes(store, path, entry):
    try:
        raw = (store / entry["sha256"]).read_bytes()
    except FileNotFoundError:
        raise ValueError(f"回归集文件不在本地存储中：{path}") from None
    if sha256(raw).hexdigest() != entry["sha256"]:
        raise ValueError(f"回归集文件校验失败：{path}")
    return raw


def collect(connection, client, company):
    """Run the production ingestion paths for one company; the client decides fetch or replay."""
    cik, as_of = company["cik"], company["as_of"]
    synced = sync(connection, client, cik, archive_since=archive_since(as_of))
    tickers = json.loads(connection.execute("SELECT tickers FROM company WHERE cik=?", (cik,)).fetchone()["tickers"])
    if company["ticker"] not in tickers:
        raise ValueError(f"{company['ticker']} 不在 SEC 返回的代码 {tickers} 中，请核对 CIK")
    texts = {mode: fetch_filing_text(connection, client, cik, as_of, mode) for mode in MODES}
    return synced, texts


def fetch(manifest_path, store, *, user_agent, only=(), refresh=False, transport=None):
    manifest = read_manifest(manifest_path)
    options = transport or {}
    client = RecordingSEC(user_agent, store, manifest["files"], refresh=refresh, **options)
    results = []
    for company in manifest["companies"]:
        if only and company["ticker"] not in only:
            continue
        before = client.downloaded
        with TemporaryDirectory(prefix="buffett-real-fetch-") as directory:
            with database(Path(directory) / "fetch.sqlite3") as connection:
                try:
                    _, texts = collect(connection, client, company)
                    unavailable = [item for text in texts.values() for item in text["unavailable"]]
                    results.append({"ticker": company["ticker"], "status": "ok", "downloaded": client.downloaded - before,
                                    "unavailable": unavailable})
                except (OSError, ValueError, KeyError) as error:
                    results.append({"ticker": company["ticker"], "status": "failed", "reason": str(error)})
        # Persist progress after each company so an interrupted fetch keeps what it already verified.
        write_manifest(manifest_path, manifest)
    return {"store": str(store), "files": len(manifest["files"]), "companies": results}


def target_hits(blocks):
    return {kind: [block for block in blocks if " | " not in block["text"] and pattern.search(block["text"])]
            for kind, pattern in TARGETS.items()}


def latest_annual_blocks(connection, cik, filings, skipped):
    annual = annual_text_filings(filings, skipped)
    if not annual:
        return None, []
    blocks = []
    for filing in annual:
        cached = connection.execute("SELECT documents FROM filing_text WHERE cik=? AND accession=?",
                                    (cik, filing["accession"])).fetchone()
        if cached:
            blocks.extend(json.loads(cached["documents"]).get("primary", {}).get("blocks", []))
    return annual[0]["accession"], blocks


def screen_coverage(connection, cik, as_of):
    evidence = extract_metrics(connection, cik, cutoff_time(as_of), years=3)
    fields = {key: evidence["metrics"][key] for key in SCREEN_FIELDS}
    for index, year in enumerate(evidence["fiscal_years"], 1):
        fields.update({f"{key}_y{index}": year[key] for key in YEAR_FIELDS})
    # T6 side views: reported beside the core fields as the baseline for their coverage.
    fields.update({f"supplementary.{key}": item for key, item in evidence.get("supplementary", {}).items()})
    return {key: {"status": item["status"], "code": item["code"]} for key, item in fields.items()}


def derived(evidence):
    """The safety (S-) and growth (G-) records a full research carries, reduced to what a reader is told."""
    safety = {row["metric"]: {"status": row["status"], "code": row["code"],
                              **({"reference": VERDICTS[row["meets_reference"]]} if "meets_reference" in row else {})}
              for row in evidence.get("safety", [])}
    growth = {row["metric"]: {"status": row["status"], "code": row["code"], "label": row["label"]}
              for row in evidence.get("growth", [])}
    return safety, growth


def prepared(connection, skills, company, mode):
    """Prepare as Codex would; return its size summary and the evidence it actually carries."""
    try:
        result = codex.prepare(connection, skills, company["cik"], company["as_of"], mode)
    except ValueError as error:
        return {"status": "failed", "reason": str(error)}, None
    if result["status"] != "ready":
        return {"status": result["status"]}, None
    evidence = result["research"]["evidence"]
    return {"status": "ready", "input_bytes": len((result["instructions"] + canonical(result["research"])).encode()),
            "instruction_bytes": len(result["instructions"].encode()), "pages": len(codex.pages(result)),
            "evidence_counts": {key: len(value) for key, value in evidence.items() if isinstance(value, list)}}, \
        evidence


def measure(connection, client, company, skills):
    cik, as_of = company["cik"], company["as_of"]
    synced, texts = collect(connection, client, company)
    filings = filings_at(connection, cik, as_of)
    skipped = part_iii_only_scopes(annual_amendment_scopes(connection, cik, filings), filings)
    accession, blocks = latest_annual_blocks(connection, cik, filings, skipped)
    annual_accessions = {row["accession"] for row in filings if row["form"] in ANNUAL_FORMS}
    present = target_hits(blocks)
    modes = {}
    segments = {}
    safety, growth = {}, {}
    for mode in MODES:
        preparation, evidence = prepared(connection, skills, company, mode)
        # A failed preparation has no payload; fall back to the unbudgeted selection.
        passages = evidence["passages"] if evidence else cached_excerpts(connection, cik, filings, mode)
        if mode == "full" and evidence:
            safety, growth = derived(evidence)
            segments = Counter(row["category"] for row in evidence.get("segment_facts", []))
            segments["annual_segment_revenue"] = sum(
                row["category"] == "segments" and row["tag"] in REVENUE and row["accession"] in annual_accessions
                for row in evidence.get("segment_facts", []))
        found = target_hits(passages)
        modes[mode] = {
            "filings": [row["accession"] for row in select_filings(filings, mode, (), part_iii_only=skipped)],
            "passages": len(passages), "passage_bytes": len(canonical(passages).encode()),
            "max_passage_chars": max((len(row["text"]) for row in passages), default=0),
            "targets": {kind: bool(rows) for kind, rows in found.items()},
            "unavailable": texts[mode]["unavailable"], "prepare": preparation,
        }
    return {
        "ticker": company["ticker"], "cik": cik, "as_of": as_of, "profile": company.get("profile"),
        "status": "ok", "filings": synced["new_filings"], "observations": synced["new_observations"],
        "latest_annual": accession, "annual_blocks": len(blocks),
        "targets_present": {kind: len(rows) for kind, rows in present.items()},
        "target_examples": {kind: rows[0]["text"][:240] for kind, rows in present.items() if rows},
        "modes": modes, "screen": screen_coverage(connection, cik, as_of), "segment_facts": dict(segments),
        "safety": safety, "growth": growth,
        "dimensions": texts["full"].get("dimensions"),
    }


def summarize(companies):
    measured = [row for row in companies if row["status"] == "ok"]
    summary = {"companies": len(companies), "measured": len(measured), "modes": {}, "target_recall": {}, "screen": {},
               "safety": {}, "growth": {}}
    for mode in MODES:
        rows = [row["modes"][mode] for row in measured]
        prepared = [row["prepare"] for row in rows]
        ready = [item for item in prepared if item["status"] == "ready"]
        summary["modes"][mode] = {
            "passages": _spread(row["passages"] for row in rows),
            "passage_bytes": _spread(row["passage_bytes"] for row in rows),
            "prepare_ready": len(ready), "prepare_failed": [item["reason"] for item in prepared if item["status"] == "failed"],
            "input_bytes": _spread(item["input_bytes"] for item in ready),
            "pages": _spread(item["pages"] for item in ready),
        }
    for kind in TARGETS:
        disclosed = [row for row in measured if row["targets_present"][kind]]
        summary["target_recall"][kind] = {
            mode: {"disclosed": len(disclosed), "selected": sum(row["modes"][mode]["targets"][kind] for row in disclosed),
                   "missed": [row["ticker"] for row in disclosed if not row["modes"][mode]["targets"][kind]]}
            for mode in MODES
        }
    # T4 target: companies whose annual report discusses segments should yield annual segment revenue.
    with_segments = [row for row in measured if row["targets_present"]["segments"]]
    summary["segment_revenue"] = {
        "disclosed": len(with_segments),
        "covered": sum(bool(row["segment_facts"].get("annual_segment_revenue")) for row in with_segments),
        "missed": [row["ticker"] for row in with_segments if not row["segment_facts"].get("annual_segment_revenue")],
    }
    for field in measured[0]["screen"] if measured else ():
        statuses = Counter(row["screen"][field]["status"] for row in measured)
        codes = Counter(row["screen"][field]["code"] for row in measured if row["screen"][field]["code"])
        summary["screen"][field] = {**dict(sorted(statuses.items())), "codes": dict(sorted(codes.items()))}
    summary["safety"], summary["growth"] = derived_summary(measured, "safety"), derived_summary(measured, "growth")
    return summary


def derived_summary(measured, kind):
    """Per metric: statuses and codes across companies, with Graham's verdicts or the growth labels shown."""
    summary = {}
    for metric in dict.fromkeys(metric for row in measured for metric in row.get(kind, {})):
        rows = [row[kind][metric] for row in measured if metric in row.get(kind, {})]
        entry = {**dict(sorted(Counter(item["status"] for item in rows).items())),
                 "codes": dict(sorted(Counter(item["code"] for item in rows if item["code"]).items()))}
        if kind == "safety":
            entry["reference"] = dict(sorted(Counter(item["reference"] for item in rows if "reference" in item).items()))
        else:
            entry["labels"] = sorted({item["label"] for item in rows})
        summary[metric] = entry
    return summary


def _spread(values):
    values = sorted(values)
    if not values:
        return None
    return {"min": values[0], "median": statistics.median(values), "max": values[-1]}


def check(manifest_path, store, *, only=()):
    manifest = read_manifest(manifest_path)
    skills = Skills()
    companies = []
    for company in manifest["companies"]:
        if only and company["ticker"] not in only:
            continue
        client = ReplaySEC(store, manifest["files"])
        with TemporaryDirectory(prefix="buffett-real-check-") as directory:
            with database(Path(directory) / "check.sqlite3") as connection:
                try:
                    row = measure(connection, client, company, skills)
                except (OSError, ValueError, KeyError) as error:
                    row = {"ticker": company["ticker"], "status": "failed", "reason": str(error)}
        if client.missing:
            row["missing_files"] = sorted(set(client.missing))
        companies.append(row)
    return {"schema_version": 1, "checked_at": now(), "manifest": manifest_path.name,
            "summary": summarize(companies), "companies": companies}


def main(argv=None):
    from pantheon.cli import default_data_dir, sec_client

    home = Path.home()
    current_store, *legacy_stores = (home / name / "real-fixtures" for name in (".pantheon", ".pondux", ".ai-buffett"))
    default_store = current_store if current_store.is_dir() else next(
        (store for store in legacy_stores if store.is_dir()), current_store)
    root = argparse.ArgumentParser(description="真实公司回归集：抓取 SEC 原始文件，离线回放测量选段与覆盖率")
    root.add_argument("--manifest", type=Path, default=MANIFEST)
    root.add_argument("--store", type=Path, default=default_store, help="仓库外的原始文件存储目录")
    sub = root.add_subparsers(dest="command", required=True)
    fetching = sub.add_parser("fetch", help="按清单从 SEC 下载并记录 SHA-256")
    fetching.add_argument("--data-dir", type=Path, default=default_data_dir())
    fetching.add_argument("--refresh", action="store_true", help="重新下载清单里已有的文件")
    checking = sub.add_parser("check", help="离线回放并输出测量结果")
    checking.add_argument("--output", type=Path, help="把完整结果写入 JSON，终端只显示汇总")
    for command in (fetching, checking):
        command.add_argument("--only", action="append", default=[], metavar="TICKER")
    args = root.parse_args(argv)
    store = args.store.expanduser().resolve()
    try:
        if args.command == "fetch":
            result = fetch(args.manifest, store, user_agent=sec_client(args.data_dir.expanduser()).user_agent,
                           only=set(args.only), refresh=args.refresh)
        else:
            result = check(args.manifest, store, only=set(args.only))
            if args.output:
                args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n",
                                       encoding="utf-8")
                result = {"output": str(args.output), "summary": result["summary"]}
    except (OSError, ValueError) as error:
        print(f"real_fixtures: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
