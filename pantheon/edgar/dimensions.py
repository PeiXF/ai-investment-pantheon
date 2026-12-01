"""Segment, geographic and customer facts from a filing's XBRL instance, visible at its filing time.

Company Facts drops XBRL dimensions, so segment revenue and customer concentration tables never reach it.
The instance document of each recent 10-K or 10-Q carries them. Only whitelisted axes and concepts are kept,
and each fact inherits the visibility time of the filing it came from.
"""

import json
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
from urllib.parse import urlsplit
from xml.etree.ElementTree import ParseError, iterparse

from ..common import canonical, digest, now
from .facts import ANNUAL_FORMS, QUARTERLY_FORMS, later_period, latest_period_filings
from .sec import ACCESSION, decimal_text, iso_date, period_kind

DIMENSION_SCHEMA = """
CREATE TABLE IF NOT EXISTS dimension_instance (
    cik TEXT NOT NULL,
    accession TEXT NOT NULL,
    source TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    facts INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('loaded', 'absent', 'rejected')),
    reason TEXT,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (cik, accession),
    FOREIGN KEY (cik, accession) REFERENCES filing (cik, accession)
);
CREATE TABLE IF NOT EXISTS dimension_fact (
    id TEXT PRIMARY KEY,
    cik TEXT NOT NULL,
    accession TEXT NOT NULL,
    concept TEXT NOT NULL,
    unit TEXT NOT NULL,
    start TEXT NOT NULL,
    end TEXT NOT NULL,
    members TEXT NOT NULL,
    value TEXT NOT NULL,
    decimals TEXT,
    source TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    FOREIGN KEY (cik, accession) REFERENCES dimension_instance (cik, accession)
);
CREATE INDEX IF NOT EXISTS dimension_fact_filing ON dimension_fact (cik, accession);
"""
XBRLI = "http://www.xbrl.org/2003/instance"
XBRLDI = "http://xbrl.org/2006/xbrldi"
STANDARD = re.compile(r"http://fasb\.org/(us-gaap|srt)/[0-9]{4}(?:-[0-9]{2}-[0-9]{2})?")
AXES = {
    "StatementBusinessSegmentsAxis": "分部", "StatementGeographicalAxis": "地区", "ProductOrServiceAxis": "产品或服务",
    "MajorCustomersAxis": "主要客户", "ConcentrationRiskByBenchmarkAxis": "集中度基准",
    "ConcentrationRiskByTypeAxis": "集中度类型",
}
# Segment tables often qualify members with this axis; it is kept so comparisons stay like for like.
QUALIFIER_AXES = {"ConsolidationItemsAxis": "合并项目"}
REVENUE = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax")
# Listed in the order rows are kept under each category's cap, so revenue is never crowded out.
CONCEPT_ORDER = (
    "ConcentrationRiskPercentage1", *REVENUE, "OperatingIncomeLoss", "GrossProfit",
    "RevenueRemainingPerformanceObligation", "NoncurrentAssets", "PropertyPlantAndEquipmentNet",
    "DepreciationDepletionAndAmortization", "DepreciationAndAmortization",
)
CONCEPTS = set(CONCEPT_ORDER)
UNITS = {"iso4217:USD": "USD", "xbrli:pure": "pure", "xbrli:shares": "shares"}
CATEGORIES = (
    ("concentration", {"MajorCustomersAxis", "ConcentrationRiskByBenchmarkAxis", "ConcentrationRiskByTypeAxis"}),
    ("segments", {"StatementBusinessSegmentsAxis"}),
    ("geographic", {"StatementGeographicalAxis"}),
    ("products", {"ProductOrServiceAxis"}),
)
CATEGORY_LIMIT = 24
TOTAL_LIMIT = 4
MAX_INSTANCE_FACTS = 200_000
UNSAFE = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)", re.IGNORECASE)


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _namespace(tag):
    return tag[1:].split("}", 1)[0] if tag.startswith("{") else ""


def _standard_axis(qname, namespaces):
    prefix, _, name = qname.strip().rpartition(":")
    known = name in AXES or name in QUALIFIER_AXES
    return name if known and STANDARD.fullmatch(namespaces.get(prefix, "")) else None


def _context(element, namespaces):
    """Return (start, end, members) for a context, or None when it carries typed or unlisted dimensions."""
    period = element.find(f"{{{XBRLI}}}period")
    if period is None:
        return None
    instant, start, end = (period.findtext(f"{{{XBRLI}}}{name}") for name in ("instant", "startDate", "endDate"))
    members = {}
    for container in ("segment", "scenario"):
        for parent in element.iter(f"{{{XBRLI}}}{container}"):
            for member in parent:
                if member.tag == f"{{{XBRLDI}}}typedMember":
                    return None
                if member.tag != f"{{{XBRLDI}}}explicitMember":
                    return None
                axis = _standard_axis(member.get("dimension", ""), namespaces)
                if axis is None or axis in members:
                    return None
                members[axis] = (member.text or "").strip()
    if members and not members.keys() & AXES.keys():
        return None
    try:
        if instant:
            return "", iso_date(instant.strip()), members
        if start and end:
            return iso_date(start.strip()), iso_date(end.strip()), members
    except ValueError:
        return None
    return None


def _unit(element):
    measures = [measure.text.strip() for measure in element.iter(f"{{{XBRLI}}}measure") if measure.text]
    return UNITS.get(measures[0]) if len(measures) == 1 else None


def parse_instance(raw):
    """Parse whitelisted facts from an XBRL instance without resolving DTDs or entities."""
    if UNSAFE.search(raw):
        raise ValueError("XBRL 实例含 DOCTYPE 或实体声明，已拒绝解析")
    namespaces, contexts, units, facts = {}, {}, {}, []
    depth, root = 0, None
    try:
        for event, item in iterparse(BytesIO(raw), events=("start-ns", "start", "end")):
            if event == "start-ns":
                prefix, uri = item
                namespaces.setdefault(prefix, uri)
                continue
            if event == "start":
                if root is None:
                    root = item
                depth += 1
                continue
            depth -= 1
            if depth != 1:
                continue
            tag = item.tag
            if tag == f"{{{XBRLI}}}context" and item.get("id"):
                contexts[item.get("id")] = _context(item, namespaces)
            elif tag == f"{{{XBRLI}}}unit" and item.get("id"):
                units[item.get("id")] = _unit(item)
            elif _local(tag) in CONCEPTS and (match := STANDARD.fullmatch(_namespace(tag))) and match[1] == "us-gaap":
                nil = item.get("{http://www.w3.org/2001/XMLSchema-instance}nil") in ("true", "1")
                if not nil and (item.text or "").strip():
                    facts.append((_local(tag), item.get("contextRef"), item.get("unitRef"), item.text.strip(),
                                  item.get("decimals")))
                    if len(facts) > MAX_INSTANCE_FACTS:
                        raise ValueError("XBRL 实例事实数量超出支持范围")
            root.clear()
    except ParseError as error:
        raise ValueError(f"XBRL 实例无法解析：{error}") from None
    rows, seen = [], set()
    for concept, context_id, unit_id, text, decimals in facts:
        context = contexts.get(context_id)
        unit = units.get(unit_id)
        if context is None or unit is None:
            continue
        start, end, members = context
        if not members and concept not in REVENUE:
            continue
        try:
            value = decimal_text(_number(text))
        except ValueError:
            continue
        row = {"concept": concept, "unit": unit, "start": start, "end": end,
               "members": canonical(dict(sorted(members.items()))), "value": value, "decimals": decimals}
        key = tuple(row[field] for field in ("concept", "unit", "start", "end", "members", "value"))
        if key not in seen:
            seen.add(key)
            rows.append(row)
    return rows


def _number(text):
    try:
        return Decimal(text)
    except InvalidOperation:
        raise ValueError("XBRL 数值格式错误") from None


def instance_path(filing, cik):
    """Guess the extracted inline-XBRL instance next to the primary document."""
    directory = f"/Archives/edgar/data/{int(cik)}/{filing['accession'].replace('-', '')}/"
    name = urlsplit(filing["source"]).path.rsplit("/", 1)[-1]
    stem, dot, suffix = name.rpartition(".")
    if not dot or suffix.lower() not in {"htm", "html"} or name.startswith(f"{filing['accession']}-index"):
        return directory, None
    return directory, f"{directory}{stem}_{suffix.lower()}.xml"


def indexed_instance(client, directory, accession):
    from .filing_text import FilingIndex, archive_document, decoded
    from .sec import INSTANCE_PATH

    index = FilingIndex()
    index.feed(decoded(client.get_archive(f"{directory}{accession}-index.htm")))
    for kind, links in index.rows:
        if kind in {"XML", "EX-101.INS"}:
            for link in links:
                if (path := archive_document(link, directory, pattern=INSTANCE_PATH)) is not None:
                    return path
    return None


def _instance_periods(filings, excluded):
    """Group same-period corrections with originals, independent of the latest amendment's filing date."""
    filings = [row for row in filings if row["accession"] not in excluded and row["period_end"]]
    annual = latest_period_filings(filings, ANNUAL_FORMS)
    quarterly = latest_period_filings(filings, QUARTERLY_FORMS)
    if quarterly and not later_period(quarterly[0], annual[0] if annual else None):
        quarterly = []
    return (annual, "annual"), (quarterly, "quarter")


def _not_found(error):
    return isinstance(error, FileNotFoundError) or str(error).startswith("SEC HTTP 404")


def _locate(client, filing, cik):
    """Return (path, raw) for the instance, or (index source, None) when SEC shows the filing has none."""
    directory, guess = instance_path(filing, cik)
    if guess:
        try:
            return guess, client.get_instance(guess)
        except (OSError, ValueError):
            pass
    index = f"{directory}{filing['accession']}-index.htm"
    try:
        path = indexed_instance(client, directory, filing["accession"])
    except (OSError, ValueError) as error:
        if _not_found(error):
            return index, None
        raise
    return (path, client.get_instance(path)) if path else (index, None)


def _store(connection, cik, accession, source, raw, rows, status, reason=None):
    fetched_at = now()
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        connection.execute(
            """INSERT INTO dimension_instance (cik, accession, source, sha256, facts, status, reason, fetched_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (cik, accession) DO UPDATE SET source=excluded.source,
               sha256=excluded.sha256, facts=excluded.facts, status=excluded.status, reason=excluded.reason,
               fetched_at=excluded.fetched_at""",
            (cik, accession, source, sha256(raw).hexdigest() if raw else "", len(rows), status, reason, fetched_at),
        )
        for row in rows:
            fields = {"cik": cik, "accession": accession, **row, "source": source}
            # Re-reading an unchanged instance adds nothing; a differing value is kept beside the old one.
            connection.execute(
                """INSERT INTO dimension_fact (id, cik, accession, concept, unit, start, end, members, value,
                   decimals, source, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT DO NOTHING""",
                (digest(fields), cik, accession, row["concept"], row["unit"], row["start"], row["end"],
                 row["members"], row["value"], row["decimals"], source, fetched_at),
            )


def fetch_instances(connection, client, cik, filings, *, refresh=False, excluded=()):
    """Download and store instance facts for the filings segment evidence draws on.

    A filing SEC shows without an instance, or an instance that fails the safety checks, is recorded so it is
    not requested again; connection errors are reported and retried on the next run.
    """
    sources, failures = [], []
    for filing in (row for period, _ in _instance_periods(filings, excluded) for row in period):
        accession = filing["accession"]
        if not ACCESSION.fullmatch(accession):
            raise ValueError("SEC 申报号格式错误")
        stored = connection.execute("SELECT * FROM dimension_instance WHERE cik=? AND accession=?",
                                    (cik, accession)).fetchone()
        if not stored or refresh:
            try:
                path, raw = _locate(client, filing, cik)
            except (OSError, ValueError) as error:
                failures.append({"accession": accession, "document": "xbrl_instance", "reason": str(error)})
                continue
            source = "https://www.sec.gov" + path
            if raw is None:
                _store(connection, cik, accession, source, None, [], "absent", "SEC 申报索引未列出 XBRL 实例")
            else:
                try:
                    _store(connection, cik, accession, source, raw, parse_instance(raw), "loaded")
                except ValueError as error:
                    _store(connection, cik, accession, source, raw, [], "rejected", str(error))
            stored = connection.execute("SELECT * FROM dimension_instance WHERE cik=? AND accession=?",
                                        (cik, accession)).fetchone()
        sources.append({key: stored[key] for key in ("accession", "source", "facts", "status", "reason")})
    return sources, failures


def member_label(member):
    name = member.rpartition(":")[2]
    name = name[:-6] if name.endswith("Member") and len(name) > 6 else name
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name)


def members_label(members):
    if not members:
        return "合并"
    return " · ".join(f"{AXES.get(axis) or QUALIFIER_AXES.get(axis, axis)} {member_label(member)}"
                      for axis, member in members.items())


def category(members):
    axes = set(members)
    if not axes:
        return "total"
    return next((name for name, group in CATEGORIES if axes & group), None)


def _comparable(end, period_end):
    days = (date.fromisoformat(period_end) - date.fromisoformat(end)).days
    return days == 0 or 350 <= days <= 380


def snapshot(connection, cik, filings):
    """Current and prior-year dimensional facts from the latest instance-backed annual and quarterly reports."""
    from .filing_text import annual_amendment_scopes, part_iii_only_scopes

    excluded = part_iii_only_scopes(annual_amendment_scopes(connection, cik, filings), filings)
    backed = {row["accession"] for row in connection.execute(
        "SELECT accession FROM dimension_instance WHERE cik=? AND facts > 0", (cik,))}
    usable = [filing for filing in filings if filing["accession"] in backed]
    result = []
    for period, duration in _instance_periods(usable, excluded):
        grouped = defaultdict(list)
        contexts = {}
        for filing in period:
            stored = connection.execute("SELECT * FROM dimension_fact WHERE cik=? AND accession=?",
                                        (cik, filing["accession"]))
            for row in stored:
                kind = period_kind(row["start"], row["end"]) if row["start"] else "instant"
                if kind not in (duration, "instant") or not _comparable(row["end"], filing["period_end"]):
                    continue
                members = json.loads(row["members"])
                group = category(members)
                if group is None or (group == "total" and kind == "instant"):
                    continue
                key = (row["concept"], row["unit"], row["start"], row["end"], row["members"])
                # Take a corrected value where published, and retain the original's other contexts.
                available, values = contexts.setdefault(key, (filing["available_at"], []))
                if available == filing["available_at"]:
                    values.append((row, filing, kind, members, group))
        for _, values in contexts.values():
            ambiguous = len({row["value"] for row, *_ in values}) > 1
            for row, filing, kind, members, group in values:
                record = {
                    "accession": filing["accession"], "taxonomy": "us-gaap", "tag": row["concept"],
                    "unit": row["unit"], "start": row["start"], "end": row["end"], "kind": kind,
                    "value": row["value"], "decimals": row["decimals"], "members": members,
                    "category": group, "label": f"{filing['form']} XBRL · {members_label(members)}",
                    "form": filing["form"], "available_at": filing["available_at"], "source": row["source"],
                    "filing_source": filing["source"], "ambiguous": ambiguous,
                }
                grouped[group].append({"id": "D-" + digest(record)[:16], **record})
        for group in (*(name for name, _ in CATEGORIES), "total"):
            rows = grouped.get(group, [])
            # Concept priority, then member, then the current period before the prior year.
            rows.sort(key=lambda row: (row["start"], row["value"], row["accession"]))
            rows.sort(key=lambda row: row["end"], reverse=True)
            rows.sort(key=lambda row: (CONCEPT_ORDER.index(row["tag"]), canonical(row["members"])))
            limit = TOTAL_LIMIT if group == "total" else CATEGORY_LIMIT
            result.extend(rows[:limit])
    return result
