#!/usr/bin/env python3
"""Prepare blinded research pairs and replay a source-grounded review."""

import argparse
import hashlib
import json
import random
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pantheon import masters  # noqa: E402
from pantheon.masters import DEFAULT_MASTER  # noqa: E402
from pantheon.research.evidence import tier  # noqa: E402

CANDIDATE_IDS = ("A", "B")
# Every master is graded on these; each of the master's own draft sections adds a criterion before the action.
CORE_CRITERIA = {"business_mechanism": "经营机制", "disconfirming_evidence": "最强反证"}
ACTION_CRITERION = {"action": "研究状态与下一步"}
CORE_ERRORS = ("wrong_metric", "wrong_period", "wrong_scope", "bad_calculation", "unsupported_action", "lookahead",
               "citation_mismatch")
SOURCE_FIELDS = ("accession", "tag", "form", "formula", "unit", "start", "end", "period_end", "value",
                 "available_at", "ambiguous", "source", "filing_source", "label", "locator", "text", "inputs", "members")
SOURCE_COLLECTIONS = ("filings", "facts", "calculations", "passages", "segment_facts", "capital_checks")
# Computed records keep all their fields: capital checks, the quote, class, reverse DCF, cycle position, financial
# safety, growth history and peer comparison.
COMPUTED_COLLECTIONS = ("capital_checks", "market", "classification", "expectations", "cycle", "safety", "growth",
                        "peers")


def rubric(master=DEFAULT_MASTER):
    """Criteria (code to title) and critical-error codes for one master's memos.

    Each section the master adds to the draft becomes a criterion, and claiming it without support becomes the
    critical error unsupported_<section>.
    """
    sections = {section.name: section.title for section in masters.get(master).sections}
    criteria = {**CORE_CRITERIA, **sections, **ACTION_CRITERION}
    return criteria, (*CORE_ERRORS, *(f"unsupported_{name}" for name in sections))


def pass_mark(count):
    """At least 1.5 points per criterion on average, e.g. 6 of 8 for four criteria."""
    return -(-3 * count // 2)


CRITERIA = tuple(rubric()[0])
CRITICAL_ERRORS = set(rubric()[1])


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    with path.open("x", encoding="utf-8") as target:
        json.dump(data, target, indent=2, ensure_ascii=False, allow_nan=False)
        target.write("\n")


def sample_cutoff(value):
    if not nonblank(value):
        raise ValueError("证据可用时点需要 ISO 日期或带时区的时间")
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if len(value) == 10:
        return datetime.combine(moment.date(), time.max, ZoneInfo("America/New_York"))
    if moment.tzinfo is None:
        raise ValueError("研究截止和证据可用时间须注明时区")
    return moment


def validate_manifest(manifest):
    if not isinstance(manifest, dict) or not all(nonblank(manifest.get(key)) for key in ("case_id", "as_of", "task")):
        raise ValueError("需要 case_id、as_of 和两份底稿共用的 task")
    sources, candidates = manifest.get("sources"), manifest.get("candidates")
    if not isinstance(sources, dict) or not sources or not all(nonblank(key) for key in sources):
        raise ValueError("需要一组可按证据编号查找的固定来源")
    cutoff = sample_cutoff(manifest["as_of"])
    for identifier, source in sources.items():
        if isinstance(source, dict) and "available_at" in source and sample_cutoff(source["available_at"]) > cutoff:
            raise ValueError(f"证据 {identifier} 的可用时点晚于研究截止")
    if not isinstance(candidates, list) or len(candidates) != 2 or any(
        not isinstance(item, dict) or not all(nonblank(item.get(key)) for key in ("version", "text")) for item in candidates
    ):
        raise ValueError("每个盲评案例必须有两份带私有标签的可读底稿")
    if len({item["version"] for item in candidates}) != 2:
        raise ValueError("两份底稿的私有标签必须不同")
    if manifest.get("master", DEFAULT_MASTER) not in masters.MASTERS:
        raise ValueError(f"未知大师：{manifest.get('master')!r}")


def blind_pair(manifest, *, seed=None):
    validate_manifest(manifest)
    candidates = list(manifest["candidates"])
    generator = random.Random(seed) if seed is not None else random.SystemRandom()
    generator.shuffle(candidates)
    packet = {key: manifest[key] for key in ("case_id", "as_of", "task", "sources")}
    # Both memos of a pair come from one master, so its rubric is shown to the reviewer without revealing either.
    master = manifest.get("master", DEFAULT_MASTER)
    criteria, errors = rubric(master)
    packet.update(master=master, criteria=criteria, critical_errors=list(errors))
    packet["candidates"] = {label: item["text"].strip() for label, item in zip(CANDIDATE_IDS, candidates)}
    key = {"packet_sha256": fingerprint(packet),
           "versions": {label: item["version"] for label, item in zip(CANDIDATE_IDS, candidates)}}
    return packet, key


def cited_sources(values, known, label, *, at_least_one=False):
    if (not isinstance(values, list) or at_least_one and not values
            or any(not isinstance(item, str) or item not in known for item in values)):
        raise ValueError(f"{label} 的 evidence 必须引用固定证据包中的编号")


def score_pair(packet, grades):
    """Validate blinded reviewer notes and apply evidence floors and critical-error overrides."""
    if (not isinstance(packet, dict) or not isinstance(packet.get("candidates"), dict)
            or set(packet["candidates"]) != set(CANDIDATE_IDS) or not isinstance(packet.get("sources"), dict)):
        raise ValueError("评分需要由 prepare 或 archive 生成的双底稿匿名对照")
    packet_id = fingerprint(packet)
    if not isinstance(grades, dict) or grades.get("packet_sha256") != packet_id or not nonblank(grades.get("reviewer")):
        raise ValueError("评分表必须记录对应盲评包的哈希及评审编号")
    assessments = grades.get("candidates")
    if not isinstance(assessments, dict) or set(assessments) != set(CANDIDATE_IDS):
        raise ValueError("评分表必须覆盖全部盲评底稿")
    master = packet.get("master", DEFAULT_MASTER)
    criteria, allowed_errors = rubric(master)
    if "criteria" in packet and list(packet["criteria"]) != list(criteria):
        raise ValueError("盲评包的评分维度与该大师当前的评分标准不一致，请重新生成盲评包")
    required = pass_mark(len(criteria))

    results = {}
    for label, assessment in assessments.items():
        if not isinstance(assessment, dict) or set(assessment) != {"scores", "critical_errors"}:
            raise ValueError(f"{label} 需要各项评分和关键错误清单")
        scores, errors = assessment["scores"], assessment["critical_errors"]
        if not isinstance(scores, dict) or set(scores) != set(criteria) or not isinstance(errors, list):
            raise ValueError(f"{label} 未完整评估 {len(criteria)} 个维度：{'、'.join(criteria)}")
        points = []
        for criterion, rating in scores.items():
            if (not isinstance(rating, dict) or type(rating.get("points")) is not int
                    or rating["points"] not in (0, 1, 2) or not nonblank(rating.get("reason"))):
                raise ValueError(f"{label} 的 {criterion} 需要 0–2 整数及理由")
            cited_sources(rating.get("evidence"), packet["sources"], f"{label} 的 {criterion}",
                          at_least_one=rating["points"] == 2)
            points.append(rating["points"])
        for error in errors:
            if (not isinstance(error, dict) or error.get("code") not in allowed_errors
                    or not nonblank(error.get("reason"))):
                raise ValueError(f"{label} 的关键错误需使用规定代码并给出理由")
            cited_sources(error.get("evidence"), packet["sources"], f"{label} 的关键错误")
        total = sum(points)
        results[label] = {"total": total, "passed": total >= required and min(points) >= 1 and not errors,
                          "scores": scores, "critical_errors": errors}
    return {"case_id": packet["case_id"], "packet_sha256": packet_id, "master": master, "pass_mark": required,
            "reviewer": grades["reviewer"], "candidates": results}


def reveal(scored, key):
    if (not isinstance(key, dict) or key.get("packet_sha256") != scored["packet_sha256"]
            or set(key.get("versions", {})) != set(scored["candidates"])):
        raise ValueError("揭盲密钥与已审核的对照不匹配")
    return {**scored, "candidates": {label: {**result, "version": key["versions"][label]}
                                    for label, result in scored["candidates"].items()}}


def marked(text, citations=()):
    return f"{text} [{', '.join(citations)}]" if citations else text


def owner_earnings_text(cash):
    """Checked owner earnings as plain paragraphs with evidence markers."""
    paragraphs = ["股东盈余计算采用报告净利润加折旧摊销，经有据调整后，扣除维护投入和增量营运资金。"]
    for basis in (cash["basis"], cash["low_basis"]):
        if basis:
            for field, label in (("net_income", "报告净利润"), ("depreciation", "折旧摊销")):
                if item := basis.get(field):
                    paragraphs.append(marked(f"{item['start']} 至 {item['end']} {label} {item['value']} USD",
                                             [item["evidence_id"]]))
            for item in basis["adjustments"]:
                paragraphs.append(marked(f"税后调整 {item['signed_adjustment']} USD。{item['reason']}",
                                         [item["evidence_id"], *item["citations"]]))
    if item := cash["shares"]:
        period = f"{item['start']} 至 {item['end']}" if item["start"] else f"截至 {item['end']}"
        paragraphs.append(marked(f"{period} {item['tag']} {item['value']} 股", [item["evidence_id"]]))
    if item := cash["historical_cash_bridge"]:
        paragraphs.append(marked(f"{item['start']} 至 {item['end']} 历史经营现金流减披露购置支出 "
                                 f"{item['value']} USD", [item["evidence_id"]]))
    for field, item in cash["assumptions"].items():
        label = {"maintenance_capex": "维护投入", "working_capital": "增量营运资金"}[field]
        paragraphs.append(marked(f"{label}正常 {item['normal']} USD，低情景 {item['low']} USD。{item['rationale']}",
                                 item["citations"]))
    for label, item in cash["scenarios"].items():
        paragraphs.append(f"{'正常' if label == 'normal' else '低'}情景 "
                          f"{item['earnings_period_start']} 至 {item['earnings_period_end']}，"
                          f"股东盈余 {item['owner_earnings']} USD，每股 {item['per_share']} USD。")
    if cash["missing"]:
        paragraphs.append("股东盈余待核对 " + "；".join(cash["missing"]) + "。")
    return paragraphs


# Sections with their own plain rendering; other sections use the master's renderer with plain evidence markers.
PLAIN_SECTIONS = {"owner_earnings": owner_earnings_text}


def analyst_text(document):
    """Reproduce the analyst's words and persisted checked numbers, omitting app/version metadata."""
    memo = document["memo"]
    paragraphs = [f"研究状态 {memo['status']}"]
    judgment = memo.get("judgment") or {}
    if judgment.get("summary"):
        paragraphs.append(judgment["summary"])
    for field in ("thesis", "counterevidence"):
        if item := judgment.get(field):
            paragraphs.append(marked(item["text"], item["citations"]))
    if item := judgment.get("change"):
        paragraphs.extend((item["prior"], marked(item["impact"], item["citations"])))
    if item := judgment.get("falsification"):
        paragraphs.extend((item["condition"], item["review"]))
    if item := judgment.get("priority_gap"):
        paragraphs.extend((item["evidence"], item["reason"]))
    if business := memo.get("business_check"):
        if item := business.get("earning"):
            paragraphs.append(marked(f"{item['payer']}。{item['mechanism']}", item["citations"]))
        if item := business.get("repeat"):
            paragraphs.append(marked(item["mechanism"], item["citations"]))
        if item := business.get("failure"):
            paragraphs.append(marked(f"{item['mechanism']}。观察 {item['signal']}", item["citations"]))
        if item := business.get("open_question"):
            paragraphs.extend(item[key] for key in ("question", "evidence_needed", "decision_impact"))
    paragraphs.extend(marked(row["text"], row["citations"]) for row in memo["findings"])
    for claim in document.get("verified_claims", []):
        description = (f"{claim['start']} 至 {claim['end']} {claim['metric']} {claim['value']} {claim['unit']}")
        ids = [claim["evidence_id"]]
        if previous := claim.get("comparison"):
            ids.append(claim["comparison_id"])
            description += (f"，比较期 {previous['start']} 至 {previous['end']} {previous['metric']} "
                            f"{previous['value']} {previous['unit']}，{claim['operation']} {claim['result']}")
        paragraphs.append(marked(description, ids))
    for figure in document.get("verified_text_figures", []):
        paragraphs.append(marked(f"{figure['subject']} {figure['value']} {figure['unit']} {figure['scale']}。"
                                 f"原文 {figure['quote']}", [figure["evidence_id"]]))
    master = masters.of_document(document)
    for section in master.sections if master else ():
        if not (result := document.get(section.name)):
            continue
        if section.name in PLAIN_SECTIONS:
            paragraphs.extend(PLAIN_SECTIONS[section.name](result))
        else:
            paragraphs.extend(f"{section.title}：{line}" for line in section.render(result, cited=marked, escape=str))
    paragraphs.extend(memo["next_evidence"])
    return "\n\n".join(paragraphs)


def snapshot_sources(evidence):
    """The saved evidence a memo cites, with each record's tier; computed records keep all their details."""
    sources = {}
    for section in dict.fromkeys((*SOURCE_COLLECTIONS, *COMPUTED_COLLECTIONS)):
        for row in evidence.get(section, []):
            fields = ({key: value for key, value in row.items() if key != "id"} if section in COMPUTED_COLLECTIONS
                      else {key: row[key] for key in SOURCE_FIELDS if key in row})
            sources[row["id"]] = {"kind": section, "tier": tier(row), **fields}
    return sources


def archived_pair(database, first_id, second_id):
    """Extract an archival pair with a shared cutoff and source packet from saved research."""
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        # Databases from before masters were recorded hold only Buffett's research.
        columns = {row[1] for row in connection.execute("PRAGMA table_info(memo)")}
        master_column = "master" if "master" in columns else f"'{DEFAULT_MASTER}'"
        rows = connection.execute(f"SELECT id,cik,{master_column},mode,as_of,document FROM memo "
                                  "WHERE id IN (?,?) ORDER BY id", (first_id, second_id)).fetchall()
    if len(rows) != 2 or rows[0][1:5] != rows[1][1:5]:
        raise ValueError("归档对照需要同一发行人、同一大师、同一模式和完全相同截止时点的两个已存底稿")
    _, cik, master, mode, cutoff, _ = rows[0]
    focus = "".join(f"、{title}" for code, title in rubric(master)[0].items()
                    if code not in CORE_CRITERIA and code not in ACTION_CRITERION)
    variants, sources = [], {}
    for memo_id, _, _, _, _, raw in rows:
        document = json.loads(raw)
        variants.append({"version": f"memo-{memo_id}", "text": analyst_text(document)})
        for identifier, item in snapshot_sources(document["evidence"]).items():
            if identifier in sources and sources[identifier] != item:
                raise ValueError(f"同一证据编号在两份底稿中不一致：{identifier}")
            sources[identifier] = item
    return {"case_id": f"cik-{cik}-{mode}" if master == DEFAULT_MASTER else f"cik-{cik}-{master}-{mode}",
            "as_of": cutoff, "master": master, "sources": sources, "candidates": variants,
            "task": f"评估两份历史输出中的经营论点、主要反证{focus}及复查条件。两份均以此证据包评分。"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare", help="由自备文本和共同证据生成匿名对照和私有揭盲密钥")
    prepare.add_argument("manifest", type=Path)
    archive = commands.add_parser("archive", help="从本地只读数据库提取同截止日的历史对照")
    archive.add_argument("database", type=Path)
    archive.add_argument("memo_ids", type=int, nargs=2)
    for command in (prepare, archive):
        command.add_argument("--blind", type=Path, required=True)
        command.add_argument("--key", type=Path, required=True)
        command.add_argument("--seed", help="仅用于复现指定的匿名排列，现场盲评省略")
    score = commands.add_parser("score", help="查评分表引用与覆盖范围，按规则得出通过状态")
    score.add_argument("blind", type=Path)
    score.add_argument("grades", type=Path)
    score.add_argument("--key", type=Path, help="评分保存后才提供揭盲密钥")
    args = parser.parse_args(argv)
    try:
        if args.command == "score":
            result = score_pair(read_json(args.blind), read_json(args.grades))
            if args.key:
                result = reveal(result, read_json(args.key))
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            manifest = (read_json(args.manifest) if args.command == "prepare"
                        else archived_pair(args.database, *args.memo_ids))
            packet, key = blind_pair(manifest, seed=args.seed)
            if args.blind.resolve() == args.key.resolve() or args.blind.exists() or args.key.exists():
                raise ValueError("匿名对照和密钥需要使用两个尚不存在的文件")
            write_json(args.blind, packet)
            write_json(args.key, key)
            print(packet["case_id"], key["packet_sha256"])
    except (ValueError, OSError, KeyError, TypeError, sqlite3.Error) as error:
        print(f"blind-review: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
