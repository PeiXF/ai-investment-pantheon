"""Audit which evidence tiers support each conclusion of a memo, and summarize memo quality across the database."""

import json

from .evidence import TIER_LABELS, tier

JUDGMENT_PARTS = {"thesis": "核心论点", "counterevidence": "最强反证", "change": "新披露的影响"}
BUSINESS_PARTS = {"earning": "商业快筛·谁付钱", "repeat": "商业快筛·为什么继续付", "failure": "商业快筛·什么会失效"}


def conclusions(draft, sections=()):
    """(path, label, cited IDs) for every conclusion in a draft. Sections are a master's checked results by name."""
    found = []
    judgment = draft.get("judgment") or {}
    for name, label in JUDGMENT_PARTS.items():
        if item := judgment.get(name):
            found.append((f"judgment.{name}", label, item.get("citations") or []))
    for index, item in enumerate(draft.get("findings") or (), start=1):
        found.append((f"findings[{index - 1}]", f"研究发现 {index}", item.get("citations") or []))
    business = draft.get("business_check") or {}
    for name, label in BUSINESS_PARTS.items():
        if isinstance(item := business.get(name), dict):
            found.append((f"business_check.{name}", label, item.get("citations") or []))
    for index, claim in enumerate(draft.get("claims") or (), start=1):
        ids = [claim[key] for key in ("evidence_id", "comparison_id") if claim.get(key)]
        found.append((f"claims[{index - 1}]", f"定量结论 {index}", ids))
    for index, figure in enumerate(draft.get("text_figures") or (), start=1):
        found.append((f"text_figures[{index - 1}]", f"原文数字 {index}", [figure["evidence_id"]]))
    for name, (title, result) in dict(sections).items():
        if isinstance(result, dict):
            ids = result.get("citations") or result.get("evidence_ids") or []
            found.append((name, title, ids))
    return found


def evidence_audit(draft, evidence_by_id, sections=()):
    """Tiers behind each conclusion, the count of cited records per tier, and conclusions without tier-1 support."""
    rows, cited = [], set()
    for path, label, ids in conclusions(draft, sections):
        known = [key for key in dict.fromkeys(ids) if key in evidence_by_id]
        if not known:
            continue
        cited.update(known)
        rows.append({"path": path, "label": label, "tiers": sorted({tier(evidence_by_id[key]) for key in known})})
    counts = {str(level): sum(tier(evidence_by_id[key]) == level for key in cited) for level in TIER_LABELS}
    return {"cited": counts, "conclusions": rows,
            "without_tier_one": [row["label"] for row in rows if 1 not in row["tiers"]]}


def summarize(connection, *, cik=None, master=None, limit=50):
    """Quality and evidence tiers of the latest saved Codex memos, overall and per master."""
    rows = connection.execute(
        """SELECT m.id, m.cik, c.name, m.master, m.mode, m.as_of, m.document
           FROM memo AS m JOIN company AS c ON c.cik = m.cik
           WHERE m.backend = 'codex' AND (? IS NULL OR m.cik = ?) AND (? IS NULL OR m.master = ?)
           ORDER BY m.created_at DESC, m.id DESC LIMIT ?""",
        (cik, cik, master, master, limit),
    )
    memos, totals = [], {}
    for row in rows:
        document = json.loads(row["document"])
        quality = document.get("quality") or {"status": "legacy", "issues": []}
        audit = document.get("evidence_audit")
        memos.append({
            "id": row["id"], "cik": row["cik"], "name": row["name"], "master": row["master"], "mode": row["mode"],
            "as_of": row["as_of"], "quality": quality["status"], "issues": len(quality["issues"]),
            "research_status": document.get("research_status", document["memo"].get("status")),
            "cited": audit["cited"] if audit else None,
            "without_tier_one": audit["without_tier_one"] if audit else None,
            "review": _review(document),
        })
        total = totals.setdefault(row["master"], {"memos": 0, "quality": {}, "audited": 0,
                                                  "cited": {str(level): 0 for level in TIER_LABELS},
                                                  "conclusions_without_tier_one": 0,
                                                  "reviewed": 0, "unsupported_conclusions": 0})
        total["memos"] += 1
        total["quality"][quality["status"]] = total["quality"].get(quality["status"], 0) + 1
        if audit:
            total["audited"] += 1
            for level, count in audit["cited"].items():
                total["cited"][level] += count
            total["conclusions_without_tier_one"] += len(audit["without_tier_one"])
        if (review := memos[-1]["review"]) and review["status"] == "reviewed":
            total["reviewed"] += 1
            total["unsupported_conclusions"] += len(review["failing"])
    for total in totals.values():
        cited = sum(total["cited"].values())
        total["tier_one_share"] = round(total["cited"]["1"] / cited, 4) if cited else None
    return {"masters": totals, "memos": memos}


def _review(document):
    """The evidence review of a memo; None for memos saved before reviews existed."""
    record = document.get("evidence_review")
    if record is None:
        return None
    if record["status"] != "reviewed":
        return {"status": record["status"]}
    return {"status": "reviewed", "isolation": record["isolation"], "failing": record["failing"]}


def summary_text(result, names=None):
    """Plain lines for the audit summary; names maps master keys to display names."""
    names = names or {}
    lines = ["底稿质量与证据等级：" if result["masters"] else "底稿质量与证据等级：无已保存底稿"]
    for key, total in result["masters"].items():
        quality = "、".join(f"{status} {count}" for status, count in sorted(total["quality"].items()))
        share = "无分级记录" if total["tier_one_share"] is None else f"一级证据占引用 {total['tier_one_share']:.0%}"
        lines.append(f"  {names.get(key, key)} · 底稿 {total['memos']} 份 · {quality} · {share} · "
                     f"缺少一级证据的结论 {total['conclusions_without_tier_one']} 条 · "
                     f"经证据复核 {total['reviewed']} 份，复核不支持的结论 {total['unsupported_conclusions']} 条")
    for memo in result["memos"]:
        gaps = "未审计" if memo["without_tier_one"] is None else (
            "、".join(memo["without_tier_one"]) or "全部有一级证据")
        review = memo["review"]
        checked = "复核前保存" if review is None else "未复核" if review["status"] != "reviewed" else (
            "复核不支持：" + "、".join(review["failing"]) if review["failing"] else "复核全部有据")
        lines.append(f"  #{memo['id']} {memo['name']} · {names.get(memo['master'], memo['master'])} · {memo['mode']} · "
                     f"{memo['quality']} · 问题 {memo['issues']} 项 · {gaps} · {checked}")
    return "\n".join(lines)
