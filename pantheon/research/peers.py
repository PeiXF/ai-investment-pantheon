"""Save a company's peer set before research: competitors named in its annual report, then SIC peers.

peers-prepare picks the passages of the latest annual report most likely to name competitors and writes them to a
materials file. The agent reads them and lists each competitor with the passage it comes from. peers-save checks
every name appears in that passage before anything is downloaded, resolves the names to CIKs through the SEC company
directory, chooses SIC peers nearest the company's revenue (edgar.industry), syncs each peer's filings and stores the
set. A named competitor without SEC filings stays on the list, marked as having no SEC data. Research reads the
values at its own cutoff (finance.peers).
"""

import json
import re

from ..common import canonical, digest, missing_company, now
from ..edgar import industry
from ..edgar.filing_text import cache_annual_report, competition_passages
from ..edgar.sec import COMPANY_TICKERS_PATH, COMPANY_TICKERS_URL, SecRequestError, cik_number, company_matches, \
    cutoff_time, sync
from ..finance.peers import company_year

VERSION = 1
MAX_NAMED = 20
LEGAL_FORMS = {"inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "plc", "llc", "lp",
               "l", "p", "n", "v", "nv", "sa", "ag", "se"}
NAMING_INSTRUCTIONS = """逐段阅读 passages，列出年报点名的竞争对手，写成 JSON：{"competitors": [{"name": "年报原文里的名称", "passage": "名称所在段落的 T- 编号", "cik": null}]}。
- name 照抄段落原文，程序核对它确实出现在所注段落；不要写段落里没有的公司，也不要凭行业常识补充。
- 只列公司，不列产品、品牌、泛称（例如“大型零售商”）或公司自己的子公司。同一家公司只列一次，取最先出现的段落。
- cik 通常填 null，由程序在 SEC 公司目录里按名称查找；名称有歧义或已不在目录（例如被收购）时，可填你核实过的 CIK。
- 私营或境外公司照样列出，程序会标“无 SEC 数据”，不参与数值对比。
- 年报没有点名任何对手时写 {"competitors": []}，同行只取同 SIC 的公司。"""
DOWNLOAD_NOTICE = ("peers-save 会从 SEC 下载公司目录、同 SIC 公司名单（不足 5 家时再取同一 3 位 SIC 的 10 个代码）和 XBRL frames 年收入，"
                   "并同步年报点名的对手和最多 10 家同 SIC 同行的申报。运行前请征得用户同意")


def _normalized(text):
    return " ".join(text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"').split()).casefold()


def _scope(connection, cik, as_of):
    cik = cik_number(cik)
    company = connection.execute("SELECT name, tickers, sic FROM company WHERE cik = ?", (cik,)).fetchone()
    if not company:
        raise missing_company(connection, cik)
    if not industry.SIC_CODE.fullmatch(company["sic"] or ""):
        raise ValueError("公司缺少 4 位 SIC 行业代码，无法补充同 SIC 同行")
    return cik, company


def prepare(connection, client, cik, as_of):
    """The materials an agent reads to list named competitors. `client` None reads only cached filing text."""
    cik, company = _scope(connection, cik, as_of)
    filing, failures = cache_annual_report(connection, client, cik, as_of)
    if filing is None:
        raise ValueError("截止时点没有年报，无法确定同行名单")
    passages = competition_passages(connection, cik, filing)
    return {
        "version": VERSION, "kind": "peers", "status": "ready", "cik": cik, "as_of": as_of,
        "cutoff": cutoff_time(as_of),
        "company": {"name": company["name"], "tickers": json.loads(company["tickers"]), "sic": company["sic"]},
        "annual": {key: filing[key] for key in ("accession", "form", "period_end", "available_at", "source")},
        "passages": [{key: passage[key] for key in ("id", "locator", "source", "text")} for passage in passages],
        "fingerprint": digest([filing["accession"], [passage["id"] for passage in passages]]),
        "instructions": NAMING_INSTRUCTIONS, "template": {"competitors": []},
        "download_notice": DOWNLOAD_NOTICE, "unavailable": failures,
    }


def check_named(prepared, named):
    """Issues with the agent's competitor list, each with its path; an empty list means it passed."""
    passages = {passage["id"]: _normalized(passage["text"]) for passage in prepared["passages"]}
    if not isinstance(named, dict) or set(named) != {"competitors"} or not isinstance(named["competitors"], list):
        return [{"path": "", "message": '需要 {"competitors": [...]}'}]
    if len(named["competitors"]) > MAX_NAMED:
        return [{"path": "competitors", "message": f"最多列 {MAX_NAMED} 家点名对手"}]
    issues, seen = [], set()
    for index, item in enumerate(named["competitors"]):
        path = f"competitors[{index}]"
        if not isinstance(item, dict) or not {"name", "passage"} <= set(item) <= {"name", "passage", "cik"}:
            issues.append({"path": path, "message": "每家对手需要 name、passage，cik 可选"})
            continue
        name, passage, cik = item["name"], item["passage"], item.get("cik")
        if not isinstance(name, str) or not name.strip():
            issues.append({"path": f"{path}.name", "message": "name 须照抄年报原文里的名称"})
            continue
        if passage not in passages:
            issues.append({"path": f"{path}.passage", "message": f"{passage!r} 不是材料里的段落编号"})
        elif _normalized(name) not in passages[passage]:
            issues.append({"path": f"{path}.name", "message": f"「{name}」没有出现在 {passage}，请照抄原文"})
        if cik is not None:
            try:
                cik_number(cik)
            except ValueError:
                issues.append({"path": f"{path}.cik", "message": "cik 须是 1–10 位非零数字或 null"})
        if _normalized(name) in seen:
            issues.append({"path": f"{path}.name", "message": f"「{name}」重复列出"})
        seen.add(_normalized(name))
    return issues


def _directory(client):
    entries = client.get(COMPANY_TICKERS_PATH)
    if not isinstance(entries, dict) or not entries:
        raise ValueError("SEC 公司目录格式异常")
    return [{"cik": cik_number(entry["cik_str"]), "ticker": entry["ticker"], "name": entry["title"]}
            for entry in entries.values()]


def _stem(name):
    """A company name without punctuation, a leading "the" or trailing legal forms such as Inc. or Corp."""
    words = re.sub(r"[^\w&' ]+", " ", name.casefold()).split()
    if words[:1] == ["the"]:
        words = words[1:]
    while len(words) > 1 and words[-1] in LEGAL_FORMS:
        words.pop()
    return " ".join(words)


def _resolve(item, directory, target):
    """A named competitor's CIK: declared by the agent, else the one directory company whose name matches once legal
    forms are dropped, else the SEC directory's own match on ticker, exact name or name prefix."""
    entry = {"source": "named", "name_in_filing": item["name"], "passage": item["passage"]}
    if item.get("cik") is not None:
        cik = cik_number(item["cik"])
        listed = next((company for company in directory if company["cik"] == cik), None)
        entry.update(cik=cik, resolution="declared", name=listed["name"] if listed else None)
    else:
        stem = _stem(item["name"])
        same = {company["cik"]: company for company in directory if _stem(company["name"]) == stem}
        found = ({"status": "resolved" if len(same) == 1 else "ambiguous", "matches": list(same.values()),
                  "total_matches": len(same)} if same else company_matches(directory, item["name"], COMPANY_TICKERS_URL))
        if found["status"] == "ambiguous":
            names = "、".join(f"{company['name']}（{company['cik']}）" for company in found["matches"][:5])
            return {**entry, "status": "ambiguous", "reason": f"SEC 公司目录有 {found['total_matches']} 家可能的公司：{names}；"
                                                              "可在名单里填核实过的 CIK"}
        if found["status"] == "not_found":
            return {**entry, "status": "no_sec_data",
                    "reason": "SEC 公司目录没有这家公司，可能是私营或境外公司，或已不再申报（目录只列当前公司）"}
        match = found["matches"][0]
        entry.update(cik=match["cik"], resolution="matched", name=match["name"])
    if entry["cik"] == target:
        return {**entry, "status": "self", "reason": "名称指向公司自身"}
    return {**entry, "status": "pending"}


def _sync(connection, client, entry, sync_company):
    try:
        sync_company(connection, client, entry["cik"])
    except (SecRequestError, ValueError, OSError, KeyError, TypeError) as error:
        return {**entry, "status": "sync_failed", "reason": f"同步 SEC 申报失败：{error}"}
    row = connection.execute("SELECT name, sic FROM company WHERE cik = ?", (entry["cik"],)).fetchone()
    return {**entry, "status": "synced", "name": row["name"], "sic": row["sic"]}


def save(connection, client, prepared, named, *, sync_company=sync, today=None):
    """Check the named competitors, choose SIC peers, sync every peer and store the set.

    Returns status invalid with the issues, before any download, when the list does not match the passages, and
    status stale when the latest annual report or its passages changed since peers-prepare.
    """
    if prepared.get("kind") != "peers" or prepared.get("version") != VERSION:
        raise ValueError("不是 peers-prepare 写出的同行材料")
    cik, _ = _scope(connection, prepared["cik"], prepared["as_of"])
    filing, _ = cache_annual_report(connection, None, cik, prepared["as_of"])
    passages = competition_passages(connection, cik, filing) if filing else []
    current = digest([filing["accession"], [passage["id"] for passage in passages]]) if filing else None
    if current != prepared["fingerprint"]:
        return {"status": "stale", "reason": "年报或其竞争段落在准备材料后有变化，请重新运行 peers-prepare"}
    if issues := check_named(prepared, named):
        return {"status": "invalid", "issues": issues}
    target = company_year(connection, cik, prepared["cutoff"])
    if target is None:
        raise ValueError("公司截止时点没有可用的年度收入，无法按收入挑选同 SIC 同行")
    today = today or industry.new_york_date()
    directory = _directory(client) if named["competitors"] else []
    entries = [_resolve(item, directory, cik) for item in named["competitors"]]
    entries = [entry for entry in entries if entry["status"] != "self"]
    seen = {cik}
    for index, entry in enumerate(entries):
        if entry["status"] == "pending" and entry["cik"] in seen:
            entries[index] = {**entry, "status": "duplicate", "reason": "与名单里另一家对手是同一 CIK"}
        elif entry["status"] == "pending":
            seen.add(entry["cik"])
            entries[index] = _sync(connection, client, entry, sync_company)
    entries = [entry for entry in entries if entry["status"] != "duplicate"]
    selection = industry.choose(connection, client, sic=prepared["company"]["sic"], start=target["fiscal_year_start"],
                                end=target["fiscal_year_end"], target_revenue=target["metrics"]["revenue"],
                                excluded=seen, today=today)
    for row in selection["selected"]:
        entries.append(_sync(connection, client, {"source": "sic", "cik": row["cik"], "name": row["name"]
                                                  or row["frame_name"], "rank_distance": row["distance"],
                                                  "frame_revenue": row["frame_revenue"]}, sync_company))
    for entry in entries:
        if entry["status"] in ("ambiguous", "no_sec_data", "sync_failed"):
            entry.setdefault("reason", "无 SEC 数据")
    cited = {entry["passage"] for entry in entries if entry.get("passage")}
    summary = {key: selection[key] for key in ("sic", "codes", "widened", "period", "fallback_period", "size_ratio",
                                               "listed", "candidates", "outside_size_band", "stale")}
    document = {
        "version": VERSION, "cik": cik, "as_of": prepared["cutoff"], "annual": prepared["annual"],
        "sic": prepared["company"]["sic"], "target_fiscal_year_end": target["fiscal_year_end"],
        "passages": [passage for passage in prepared["passages"] if passage["id"] in cited],
        "peers": entries, "sic_selection": {**selection, "selected": [row["cik"] for row in selection["selected"]]},
        "sic_selection_summary": summary, "named_count": len(named["competitors"]), "created_at": now(),
    }
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        peer_set_id = connection.execute("INSERT INTO peer_set (cik, as_of, created_at, document) VALUES (?, ?, ?, ?)",
                                         (cik, prepared["cutoff"], document["created_at"], canonical(document))).lastrowid
    counts = {}
    for entry in entries:
        counts[entry["status"]] = counts.get(entry["status"], 0) + 1
    return {"status": "saved", "peer_set": peer_set_id, "cik": cik, "as_of": prepared["as_of"],
            "named": sum(entry["source"] == "named" for entry in entries),
            "sic": sum(entry["source"] == "sic" for entry in entries), "by_status": counts,
            "sic_selection": summary,
            "peers": [{key: entry.get(key) for key in ("source", "cik", "name", "name_in_filing", "status", "reason")}
                      for entry in entries]}
