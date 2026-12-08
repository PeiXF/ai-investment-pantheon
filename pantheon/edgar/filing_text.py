"""Cache bounded excerpts from SEC filing documents visible at a research cutoff."""

import json
import re
from hashlib import sha256
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote, urljoin, urlsplit

from ..common import canonical, digest, missing_company, now
from .dimensions import fetch_instances
from .facts import ANNUAL_FORMS, QUARTERLY_FORMS, filings_at, later_period, latest_period_filings
from .sec import (ACCESSION, ARCHIVE_PATH, EARNINGS_FORMS, EVENT_ITEMS, PERIODIC_FORMS, PROXY_FORMS, cik_number,
                  is_earnings_announcement)


FILING_TEXT_SCHEMA = """
CREATE TABLE IF NOT EXISTS filing_text (
    cik TEXT NOT NULL,
    accession TEXT NOT NULL,
    documents TEXT NOT NULL,
    complete INTEGER NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (cik, accession),
    FOREIGN KEY (cik, accession) REFERENCES filing (cik, accession)
);
"""
SEC_ARCHIVE = "https://www.sec.gov"
MAX_BLOCK_LENGTH = 1200
# Version 2 splits long paragraphs at sentence or clause ends. Cached documents without the field are version 1
# and stay readable; `filing-text --refresh` downloads and parses them again.
PARSER_VERSION = 2
# A sentence end after a lowercase letter, digit, percent sign or bracket, so "U.S. Steel" is not split.
SENTENCE_END = re.compile(r"(?<=[a-z0-9%)\]])[.!?][\"'”’)\]]*(?=\s)")
CLAUSE_END = re.compile(r";(?=\s)")
MAX_CACHED_BLOCKS = 1800
MAX_EXPLICIT_FILINGS = 4
PART_III = r"(?:part\s+iii\b|items?\s+1[0-4]\b)"
LIMITED_AMENDMENT = re.compile(
    r"\b(?:solely|only|sole purpose)\b[^.!?]{0,400}\b" + PART_III, re.IGNORECASE,
)
SUBSTANTIVE_AMENDMENT = re.compile(
    r"\b(?:restat\w*|revis\w*|correct\w*|amend\w*)\b[^.;!?]{0,100}\b"
    r"(?:financial statements|financial results|part\s+ii?\b|items?\s+[1-9][a-c]?\b)", re.IGNORECASE,
)
CORE_ITEM = re.compile(r"^item\s+[1-9][a-c]?(?:[.\s:]|$)", re.IGNORECASE)
# Modes whose evidence includes XBRL segment, geographic and customer facts.
DIMENSION_MODES = {"moat", "financial", "full"}
# (filings, passages) per research mode; the passage count is a ceiling under the byte budget.
PROFILE_LIMITS = {"screen": (2, 16), "moat": (3, 24), "financial": (3, 24), "full": (4, 36)}
TOPIC_PASSAGES = 3
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "wbr"}
BLOCK = {"p", "div", "li", "section", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6"}
HIDDEN = {"head", "script", "style", "noscript", "nav", "ix:hidden", "ix:header"}
SECTION = re.compile(
    r"^(?:ITEM\s+\d+(?:\.\d+|[A-Z])?\.?\s+|NOTE\s+\d+[.:\s–-]+"
    r"|Business Overview\b|Risk Factors\b|Management.s Discussion\b|Results of Operations\b"
    r"|Financial Highlights\b|Condensed Consolidated\b|Commitments and Contingencies\b)",
    re.IGNORECASE,
)
TERMS = {
    "business": ("business overview", "market platforms", "business model", "products and services",
                 "customers", "revenue", "segments", "markets", "operations"),
    "moat": ("competition", "compete", "substitut", "switching", "ecosystem", "competitive",
             "customer concentration", "major customer", "self-developed", "internally developed", "market share",
             "proprietary", "patent", "pricing", "renewal", "distributor", "licens"),
    "failure": ("customer concentration", "switching", "competing products", "substitution", "pricing pressure",
                "loss of", "renewals", "terminate", "concentrated customers", "self-developed", "competitors"),
    "cash": ("operating activities", "cash flows", "cash flow", "receivable", "inventory",
             "working capital", "capital expenditure", "capital spending", "depreciation", "stock-based",
             "maintenance capital", "replacement of", "capacity expansion"),
    "obligations": ("purchase obligation", "purchase commitment", "guarantee", "contingen",
                    "financing", "operating lease", "lease payment", "capital resources", "credit facility"),
    "results": ("gross margin", "revenue", "financial results", "quarter ended", "net income", "operating income"),
    "capital": ("repurchase", "buyback", "cash dividends", "capital allocation", "acquisition", "dilut"),
    "event": ("appointment", "appoint", "resign", "depart", "agreement", "review", "committee", "effective"),
    # Calibrated on the real-company set: bare "accounted for" mostly matched accounting-method prose.
    "concentration": ("customer accounted for", "customers accounted for", "accounted for more than",
                      "accounted for approximately", "10% or more", "% of total revenue", "% of net sales",
                      "% of revenue", "largest customer", "single customer", "no customer", "one customer",
                      "individual customer", "direct customer", "significant customers", "major customer",
                      "concentration of credit risk", "of total trade receivables"),
    "segments": ("reportable segment", "segment information", "chief operating decision maker",
                 "disaggregation of revenue", "geographic area", "end market"),
    "backlog": ("remaining performance obligation", "backlog", "deferred revenue"),
    "compensation": ("stock-based compensation expense", "share-based compensation", "restricted stock units"),
}
PROFILE_TERMS = {
    "screen": ("business", "moat", "failure", "results", "concentration"),
    "moat": ("moat", "business", "results", "concentration", "segments"),
    "financial": ("cash", "obligations", "results", "capital", "segments", "backlog", "compensation"),
    "full": ("moat", "cash", "obligations", "business", "results", "capital",
             "concentration", "segments", "backlog", "compensation"),
}
# Narrow disclosures that broad business passages tend to crowd out. Each periodic report reserves its best
# match per focus topic right after the leading and annual business passages.
FOCUS_TOPICS = ("concentration", "segments", "backlog", "compensation")
# text_figures rejects table rows, so these topics take running text whenever any matches.
PROSE_TOPICS = {"concentration", "backlog"}
# Proxy statements have their own headings. Top-level ones are listed so a section ends where the next begins.
PROXY_SECTION = re.compile(
    r"^(?:Compensation Discussion and Analysis\b|Executive Compensation\b|Summary Compensation Table\b"
    r"|Grants of Plan.Based Awards\b|Outstanding Equity Awards\b|Option Exercises\b|Pension Benefits\b"
    r"|Nonqualified Deferred Compensation\b|Potential Payments\b|(?:CEO )?Pay Ratio\b|Pay.Versus.Performance\b"
    r"|Director Compensation\b|Compensation Committee\b|Certain Relationships\b|Related (?:Person|Party)\b"
    r"|Transactions with Related\b|Security Ownership\b|Stock Ownership\b|Beneficial Ownership\b"
    r"|Corporate Governance\b|Board of Directors\b|Executive Officers\b|Audit Committee\b|Proposal\b"
    r"|Questions and Answers\b|General Information\b|Other Matters\b)",
    re.IGNORECASE,
)
PROXY_PAY = re.compile(
    r"^(?:Compensation Discussion and Analysis|Executive Compensation|Summary Compensation|Grants of Plan"
    r"|Outstanding Equity|Pay.Versus.Performance|Potential Payments|(?:CEO )?Pay Ratio|Compensation Committee)",
    re.IGNORECASE,
)
PROXY_RELATED = re.compile(r"^(?:Certain Relationships|Related (?:Person|Party)|Transactions with Related)",
                           re.IGNORECASE)
# One passage per topic: how pay is earned, what it rewards over time, and who else benefits from the company.
PROXY_TOPICS = (
    ("metrics", PROXY_PAY, ("performance metric", "performance measure", "performance goal", "performance criteria",
                            "weighting", "weighted", "payout", "threshold", "achievement", "earned")),
    ("long_term", PROXY_PAY, ("long-term incentive", "performance share", "performance stock unit",
                              "performance-based restricted", "restricted stock unit", "stock option", "vesting",
                              "total shareholder return", "relative tsr", "return on invested capital",
                              "free cash flow")),
    ("annual", PROXY_PAY, ("annual incentive", "annual bonus", "short-term incentive", "annual cash incentive",
                           "bonus plan", "management incentive")),
    ("alignment", PROXY_PAY, ("stock ownership guideline", "ownership guideline", "ownership requirement", "clawback",
                              "hedging", "pledging", "say-on-pay", "pay for performance", "pay-for-performance",
                              "compensation philosophy", "peer group")),
    ("related", PROXY_RELATED, ("related person transaction", "related party transaction", "related person",
                                "related party", "family member", "immediate family")),
)
ANNUAL_BUSINESS = re.compile(r"^(?:item\s+1\b|business overview\b)", re.IGNORECASE)
ANNUAL_RISK = re.compile(r"^(?:item\s+1a\b|risk factors\b)", re.IGNORECASE)
# Where an annual report names its competitors, for the peer list an agent writes before research (research.peers).
COMPETITION_PASSAGES = 8
COMPETITION_HEADING_LENGTH = 60
COMPETITOR_CUES = ("competitors include", "competitors are", "competitors such as", "competitors, including",
                   "compete with", "compete against", "competing with", "competition from", "principal competitors",
                   "primary competitors", "major competitors", "main competitors", "our competitors",
                   "significant competitors", "key competitors")
ANNUAL_TOPICS = (
    (ANNUAL_BUSINESS, ("direct customer", "direct sales", "customers include", "end customer", "sell to",
                       "revenue from", "purchase from us", "distributors", "channel partners")),
    (ANNUAL_BUSINESS, ("installed base", "recurring", "renewal", "repeat purchase", "customer retention",
                       "long-term contract", "software stack", "workflow", "integration", "co-design", "switching")),
    (ANNUAL_RISK, ("cancel", "customer concentration", "defer orders", "develop their own", "loss of any",
                   "pricing pressure", "purchase order", "substitut", "switching", "terminate")),
)


def cleaned(text):
    return " ".join(text.split())


def decoded(raw):
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("windows-1252", errors="replace")


class FilingIndex(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cells = []
        self.rows = []
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.cells = []
        elif tag == "td":
            self.cell = {"text": [], "links": []}
        elif tag == "a" and self.cell is not None and (href := dict(attrs).get("href")):
            self.cell["links"].append(href)

    def handle_data(self, data):
        if self.cell is not None:
            self.cell["text"].append(data)

    def handle_endtag(self, tag):
        if tag == "td" and self.cell is not None:
            self.cells.append(self.cell)
            self.cell = None
        elif tag == "tr" and len(self.cells) >= 4:
            kind = cleaned("".join(self.cells[3]["text"])).upper()
            self.rows.append((kind, self.cells[2]["links"]))


def archive_document(link, directory, *, pattern=ARCHIVE_PATH):
    if not link or len(link) > 600:
        return None
    try:
        url = urlsplit(urljoin(SEC_ARCHIVE + directory, link))
        if url.scheme != "https" or url.netloc.lower() != "www.sec.gov":
            return None
        path = url.path
        if path == "/ix" or path.startswith("/ixviewer/"):
            documents = parse_qs(url.query).get("doc", [])
            if len(documents) != 1:
                return None
            path = documents[0]
    except ValueError:
        return None
    if pattern.fullmatch(path) and path.rsplit("/", 1)[0] + "/" == directory:
        return path
    return None


def indexed_documents(raw, directory, form, with_exhibit):
    index = FilingIndex()
    index.feed(decoded(raw))
    documents = {}
    for kind, links in index.rows:
        for link in links:
            if (path := archive_document(link, directory)) is not None:
                documents.setdefault(kind, path)
                break
    paths = {"primary": documents.get(form)}
    if with_exhibit:
        paths["exhibit"] = next((documents[key] for key in ("EX-99.1", "EX-99.01", "EX-99", "EX-99.2")
                                 if key in documents), None)
    return paths


class FilingHTML(HTMLParser):
    def __init__(self, sections=SECTION):
        super().__init__()
        self.sections = sections
        self.blocks = []
        self.fragments = []
        self.skip = []
        self.row_depth = 0
        self.anchor = ""
        self.section = ""

    def flush(self):
        text = cleaned("".join(self.fragments)).strip(" |")
        self.fragments.clear()
        if text and len(text) <= 180 and self.sections.match(text):
            self.section = text
        if text:
            self.blocks.append((self.anchor, self.section, text))

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        style = re.sub(r"\s+", "", attrs.get("style") or "").casefold()
        hidden = tag in HIDDEN or "hidden" in attrs or "display:none" in style or "visibility:hidden" in style
        if self.skip or hidden:
            if tag not in VOID:
                self.skip.append(tag)
            return
        if not self.row_depth and (tag in BLOCK or tag in {"br", "tr"}):
            self.flush()
        anchor = attrs.get("id") or (attrs.get("name") if tag == "a" else None)
        if anchor and not self.fragments and len(anchor) <= 160:
            self.anchor = anchor
        if tag == "tr":
            self.row_depth += 1
        elif self.row_depth and tag in {"td", "th"}:
            self.fragments.append(" | ")
        elif self.row_depth and tag == "br":
            self.fragments.append(" ")

    def handle_endtag(self, tag):
        if self.skip:
            if tag in self.skip:
                last = len(self.skip) - 1 - self.skip[::-1].index(tag)
                del self.skip[last:]
            return
        if tag == "tr" and self.row_depth:
            self.row_depth -= 1
            if not self.row_depth:
                self.flush()
        elif not self.row_depth and tag in BLOCK:
            self.flush()

    def handle_data(self, data):
        if not self.skip:
            self.fragments.append(data)


def split_point(text, limit=MAX_BLOCK_LENGTH):
    """Return where to cut a long block: the last sentence end, then clause end, then space, past half the limit."""
    if len(text) <= limit:
        return len(text)
    window = text[:limit]
    floor = limit // 2
    for pattern in (SENTENCE_END, CLAUSE_END):
        ends = [match.end() for match in pattern.finditer(window) if match.end() >= floor]
        if ends:
            return ends[-1]
    return max(window.rfind(" "), floor)


def blocks_from(raw, path, *, proxy=False):
    decoded_text = decoded(raw)
    if any(marker in decoded_text[:8192].casefold() for marker in (
        "request originates from an undeclared automated tool", "request rate threshold exceeded",
    )):
        raise ValueError("SEC 没有返回申报原文")
    if path.lower().endswith(".txt"):
        blocks = [("", "", text) for text in map(cleaned, decoded_text.splitlines()) if text]
    else:
        parser = FilingHTML(PROXY_SECTION if proxy else SECTION)
        parser.feed(decoded_text)
        parser.close()
        parser.flush()
        blocks = parser.blocks
    result = []
    seen = set()
    for index, (anchor, section, block) in enumerate(blocks, start=1):
        if len(block) < 28 or block in seen:
            continue
        seen.add(block)
        remaining = block
        part = 1
        while remaining:
            end = split_point(remaining)
            text = remaining[:end]
            if len(text) >= 28:
                locator = f"段落 {index}" if part == 1 and len(block) <= end else f"段落 {index}.{part}"
                result.append({"text": text, "anchor": anchor, "section": section, "locator": locator})
            remaining = remaining[end:].lstrip()
            part += 1
    if len(result) > MAX_CACHED_BLOCKS:
        keep = set(range(24))
        topics = [terms for _, _, terms in PROXY_TOPICS] if proxy else list(TERMS.values())
        per_topic = (MAX_CACHED_BLOCKS - len(keep)) // len(topics)
        for terms in topics:
            ranked = sorted(range(24, len(result)), key=lambda i: -match_score(result[i], terms))
            keep.update(ranked[:per_topic])
        result = [row for index, row in enumerate(result) if index in keep]
    return result


def match_score(row, terms):
    text = row["text"].casefold()
    section = row["section"].casefold()
    return sum(2 * (term in text) + (term in section) for term in terms)


def topic_blocks(blocks, topic):
    terms = TERMS[topic]
    candidates = [block for block in blocks if match_score(block, terms)]
    if topic in PROSE_TOPICS:
        candidates = [block for block in candidates if " | " not in block["text"]] or candidates
    return sorted(candidates, key=lambda block: -match_score(block, terms))[:TOPIC_PASSAGES]


def proxy_blocks(blocks):
    """The best passage per proxy topic, preferring running text inside the matching proxy section."""
    chosen = {}
    for _, section, terms in PROXY_TOPICS:
        def score(block, section=section, terms=terms):
            base = match_score(block, terms)
            return base + 3 * bool(section.match(block["section"])) if base else 0

        # A heading line becomes its own section, so it is skipped in favor of the text below it.
        candidates = [block for block in blocks if block["locator"] not in chosen and block["text"] != block["section"]
                      and score(block)]
        prose = [block for block in candidates if " | " not in block["text"]] or candidates
        if prose:
            best = max(prose, key=lambda block: (score(block), len(block["text"])))
            chosen[best["locator"]] = best
    return list(chosen.values())


def latest_proxy(filings):
    """The newest definitive proxy statement visible at the cutoff."""
    return next((row for row in filings if row["form"] in PROXY_FORMS), None)


def annual_business_blocks(blocks):
    selected = {}
    for section, terms in ANNUAL_TOPICS:
        candidates = (block for block in blocks if section.match(block["section"]) and " | " not in block["text"])
        best = max(candidates, key=lambda block: match_score(block, terms), default=None)
        if best is not None and match_score(best, terms):
            selected.setdefault(best["locator"], best)
    return selected.values()


def amendment_scope(blocks):
    """Skip an amendment only with positive evidence of a Part III-only correction."""
    for block in blocks:
        if CORE_ITEM.match(block["section"]) or CORE_ITEM.match(block["text"]):
            return "substantive"
    opening = [block["text"] for block in blocks[:75]]
    # The cover page itself asks about restatements. Read the explanatory note or the actual statement of purpose.
    note = next((index for index, text in enumerate(opening) if text.casefold().startswith("explanatory note")), None)
    if note is None:
        note = next((index for index, text in enumerate(opening)
                     if re.search(r"\bthis (?:amendment|form 10-k/a)\b", text, re.IGNORECASE)), None)
    if note is None:
        return "unclassified"
    explanation = " ".join(opening[note:note + 10])
    if SUBSTANTIVE_AMENDMENT.search(explanation):
        return "substantive"
    return "part_iii_only" if LIMITED_AMENDMENT.search(explanation) else "unclassified"


def annual_text_filings(filings, part_iii_only=()):
    """Keep the original for context and the latest amendment that may change it."""
    annual = latest_period_filings(filings, ANNUAL_FORMS)
    if not annual or not annual[0]["period_end"] or annual[0]["form"] == "10-K":
        return annual[:1]
    original = next((row for row in annual if row["form"] == "10-K"), None)
    if original is None:
        return annual[:1]
    amendment = next((row for row in annual if row["form"] == "10-K/A"
                      and row["available_at"] >= original["available_at"]
                      and row["accession"] not in part_iii_only), None)
    return [original, amendment] if amendment else [original]


def select_filings(filings, mode, accessions, *, part_iii_only=()):
    by_accession = {filing["accession"]: filing for filing in filings}
    requested = tuple(dict.fromkeys(accessions))[:MAX_EXPLICIT_FILINGS]
    chosen = {accession: by_accession[accession] for accession in requested if accession in by_accession}
    annual = annual_text_filings(filings, part_iii_only)
    latest_annual = annual[0] if annual else None
    quarterly = next(iter(latest_period_filings(filings, QUARTERLY_FORMS)), None)
    latest_periodic = quarterly if quarterly and later_period(quarterly, latest_annual) else latest_annual
    earnings = next((row for row in filings if is_earnings_announcement(row)), None)
    relevant_events = {item for item, (specialty, _) in EVENT_ITEMS.items()
                       if specialty and (mode == "full" or specialty == mode)}
    event = next((row for row in filings if row["form"] in EARNINGS_FORMS
                  and relevant_events.intersection((row.get("items") or "").split(","))
                  and (not latest_periodic or row["available_at"] > latest_periodic["available_at"])), None)
    priorities = {
        "screen": (latest_annual or latest_periodic, earnings),
        "moat": (latest_annual, event, latest_periodic, earnings),
        "financial": (latest_periodic, earnings, event, latest_annual),
        "full": (latest_periodic, earnings, event, latest_annual),
    }
    if len(annual) > 1:
        amendment = annual[1]
        # Reserve the annual context and newer quarter before filling the slots for event filings.
        leading = (latest_annual, amendment, latest_periodic) if mode in {"screen", "moat"} else (
            latest_periodic, amendment, latest_annual,
        )
    else:
        leading = ()
    limit = max(len(chosen), PROFILE_LIMITS[mode][0] + (len(annual) > 1))
    for filing in (*leading, *priorities[mode]):
        if filing:
            chosen.setdefault(filing["accession"], filing)
    return list(chosen.values())[:limit]


def _cache_row(connection, cik, accession):
    return connection.execute(
        "SELECT documents, complete FROM filing_text WHERE cik = ? AND accession = ?", (cik, accession),
    ).fetchone()


def annual_amendment_scopes(connection, cik, filings):
    scopes = {}
    for filing in latest_period_filings(filings, ANNUAL_FORMS):
        if filing["form"] == "10-K/A" and (cached := _cache_row(connection, cik, filing["accession"])):
            document = json.loads(cached["documents"]).get("primary")
            if document:
                scopes[filing["accession"]] = amendment_scope(document["blocks"])
    return scopes


def part_iii_only_scopes(scopes, filings):
    originals = latest_period_filings(filings, ANNUAL_FORMS)
    if any(row["form"] == "10-K" and row["period_end"] for row in originals):
        return {accession for accession, scope in scopes.items() if scope == "part_iii_only"}
    return set()


def _load_documents(client, cik, filing, cached):
    accession = filing["accession"]
    if not ACCESSION.fullmatch(accession):
        raise ValueError("SEC 申报号格式错误")
    directory = f"/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/"
    source = archive_document(filing["source"], directory)
    from_index = not source or source.rsplit("/", 1)[1].startswith(f"{accession}-index.")
    source = source or f"{directory}{accession}-index.htm"
    paths = (indexed_documents(client.get_archive(source), directory, filing["form"],
                               filing["form"] in EARNINGS_FORMS) if from_index else {"primary": source})
    documents, failures = dict(cached), []
    for role, path in paths.items():
        if role in documents:
            continue
        if path is None:
            if role == "primary" or is_earnings_announcement(filing):
                failures.append({"accession": accession, "document": role, "reason": "SEC 申报索引未列出可读原文"})
            continue
        try:
            raw = client.get_archive(path)
            blocks = blocks_from(raw, path, proxy=filing["form"] in PROXY_FORMS)
            if not blocks:
                raise ValueError("原文没有可提取的正文")
        except (OSError, ValueError) as error:
            failures.append({"accession": accession, "document": role, "reason": str(error)})
            continue
        documents[role] = {"source": SEC_ARCHIVE + path, "document": path.rsplit("/", 1)[-1],
                           "sha256": sha256(raw).hexdigest(), "parser_version": PARSER_VERSION, "blocks": blocks}
    return documents, failures


def _cache_documents(connection, client, cik, filing, refresh):
    accession = filing["accession"]
    cached = _cache_row(connection, cik, accession)
    documents = json.loads(cached["documents"]) if cached else {}
    if not refresh and cached and cached["complete"]:
        return documents, []
    try:
        documents, failures = _load_documents(client, cik, filing, {} if refresh else documents)
    except (OSError, ValueError) as error:
        return documents, [{"accession": accession, "reason": str(error)}]
    if documents:
        connection.execute("BEGIN IMMEDIATE")
        with connection:
            stored = _cache_row(connection, cik, accession)
            documents = {**(json.loads(stored["documents"]) if stored else {}), **documents}
            complete = not failures or bool(stored and stored["complete"])
            connection.execute(
                """INSERT INTO filing_text (cik, accession, documents, complete, fetched_at)
                   VALUES (?, ?, ?, ?, ?) ON CONFLICT (cik, accession) DO UPDATE SET
                   documents=excluded.documents, complete=excluded.complete, fetched_at=excluded.fetched_at""",
                (cik, accession, canonical(documents), complete, now()),
            )
    elif cached:
        documents = json.loads(cached["documents"])
    return documents, failures


def fetch_filing_text(connection, client, cik, as_of, mode, *, accessions=(), refresh=False, extras=()):
    """Fetch selected official documents outside the database transaction, then cache successes.

    With refresh, cached documents are downloaded and parsed again; a document that fails to load keeps its
    earlier cached version. Extras name further evidence a master asks for: "proxy" adds the newest definitive
    proxy statement.
    """
    cik = cik_number(cik)
    company = connection.execute("SELECT dataset FROM company WHERE cik = ?", (cik,)).fetchone()
    if not company:
        raise missing_company(connection, cik)
    if company["dataset"] != client.dataset:
        raise ValueError("离线样本与 SEC 正式披露原文需要使用不同数据库")
    requested = tuple(dict.fromkeys(accessions))
    accessions = requested[:MAX_EXPLICIT_FILINGS]
    filings = filings_at(connection, cik, as_of)
    visible = {row["accession"] for row in filings}
    unavailable = [{"accession": accession, "reason": "截止时点无已入库申报"}
                   for accession in accessions if accession not in visible]
    unavailable.extend({"accession": accession, "reason": "本次最多优先采集四份指定申报"}
                       for accession in requested[MAX_EXPLICIT_FILINGS:])
    scopes = {} if refresh else annual_amendment_scopes(connection, cik, filings)
    documents_by_filing = {}
    while True:
        skipped = part_iii_only_scopes(scopes, filings)
        selected = select_filings(filings, mode, accessions, part_iii_only=skipped)
        pending = [filing for filing in selected if filing["accession"] not in documents_by_filing]
        if not pending:
            break
        for filing in pending:
            documents, failures = _cache_documents(connection, client, cik, filing, refresh)
            unavailable.extend(failures)
            documents_by_filing[filing["accession"]] = documents
        # A proven Part III-only amendment makes room for the preceding amendment of the same period, if one exists.
        scopes = annual_amendment_scopes(connection, cik, filings)
    additional = []
    if "proxy" in extras and (proxy := latest_proxy(filings)) and proxy["accession"] not in documents_by_filing:
        documents, failures = _cache_documents(connection, client, cik, proxy, refresh)
        unavailable.extend(failures)
        documents_by_filing[proxy["accession"]] = documents
        additional.append(proxy)
    sources = [{"accession": filing["accession"], "role": role, "source": document["source"],
                "parser_version": document.get("parser_version", 1)}
               for filing in (*selected, *additional)
               for role, document in sorted(documents_by_filing[filing["accession"]].items())]
    result = {"cik": cik, "sources": sources, "unavailable": unavailable}
    if scopes:
        result["annual_amendments"] = scopes
    if mode in DIMENSION_MODES:
        instances, failures = fetch_instances(connection, client, cik, filings, refresh=refresh, excluded=skipped)
        result["dimensions"] = {"sources": instances, "unavailable": failures}
    return result


def _excerpt(filing, role, document, block):
    source = document["source"] + ("#" + quote(block["anchor"], safe="") if block["anchor"] else "")
    locator = " · ".join(filter(None, (block["section"], block["locator"])))
    label = "业绩附件" if role == "exhibit" and is_earnings_announcement(filing) else (
        "申报附件" if role == "exhibit" else "代理声明" if filing["form"] in PROXY_FORMS else "申报原文"
    )
    return {
        "id": "T-" + digest([source, locator, block["text"]])[:20],
        "accession": filing["accession"], "source": source, "document": document["document"],
        "document_sha256": document.get("sha256"),
        "form": filing["form"], "available_at": filing["available_at"], "filed": filing.get("filed"),
        "period_end": filing.get("period_end"), "label": label, "locator": locator, "text": block["text"],
        # Exhibits are material the company publishes itself; the filing's own documents are tier 1.
        "tier": 2 if role == "exhibit" else 1,
    }


def cache_annual_report(connection, client, cik, as_of):
    """The original annual report visible at the cutoff, with its documents fetched and cached when a client is
    given. Returns the filing (None without one) and the documents that failed to load."""
    cik = cik_number(cik)
    annual = annual_text_filings(filings_at(connection, cik, as_of))
    if not annual:
        return None, []
    filing = annual[0]
    if client is None:
        return filing, []
    company = connection.execute("SELECT dataset FROM company WHERE cik = ?", (cik,)).fetchone()
    if company["dataset"] != client.dataset:
        raise ValueError("离线样本与 SEC 正式披露原文需要使用不同数据库")
    return filing, _cache_documents(connection, client, cik, filing, False)[1]


def _competition_heading(block):
    text = block["text"].casefold()
    return len(text) <= COMPETITION_HEADING_LENGTH and "competition" in text


def competition_passages(connection, cik, filing, limit=COMPETITION_PASSAGES):
    """Passages of an annual report most likely to name competitors, in document order.

    A paragraph scores for every competitor cue it contains, for following a short "Competition" heading and for
    sitting in Item 1; one that never mentions competition counts only right under such a heading.
    """
    cached = _cache_row(connection, cik_number(cik), filing["accession"])
    document = json.loads(cached["documents"]).get("primary") if cached else None
    if not document:
        return []
    blocks = document["blocks"]
    scored = []
    for index, block in enumerate(blocks):
        text = block["text"].casefold()
        follows = index > 0 and _competition_heading(blocks[index - 1])
        if _competition_heading(block) or not ("compet" in text or follows):
            continue
        score = (3 * sum(cue in text for cue in COMPETITOR_CUES) + 2 * follows
                 + bool(ANNUAL_BUSINESS.match(block["section"])) + ("compet" in text))
        scored.append((score, index, block))
    chosen = sorted(sorted(scored, key=lambda item: (-item[0], item[1]))[:limit], key=lambda item: item[1])
    return [_excerpt(filing, "primary", document, block) for _, _, block in chosen]


def excerpt_bytes(excerpt):
    # Same compact JSON as the research payload, plus the list separator.
    return len(canonical(excerpt).encode()) + 1


def cached_excerpts(connection, cik, filings, mode, *, accessions=(), max_bytes=None, extras=()):
    """Select different document passages by research mode from point-in-time visible filings.

    Passages are taken in priority order (each document's leading passage, annual business and risk
    disclosures, proxy pay and related-person passages when the extras ask for them, focus topics in periodic
    reports, then further topic matches) until the mode's count or the byte budget is reached.
    """
    groups, focused = [], []
    annual_business = []
    cik = cik_number(cik)
    scopes = annual_amendment_scopes(connection, cik, filings)
    skipped = part_iii_only_scopes(scopes, filings)
    annual = annual_text_filings(filings, skipped)
    annual_context = annual[0]["accession"] if annual else None
    for filing in select_filings(filings, mode, accessions, part_iii_only=skipped):
        cached = _cache_row(connection, cik, filing["accession"])
        if not cached:
            continue
        documents = json.loads(cached["documents"])
        topics = PROFILE_TERMS[mode]
        if filing["form"] in EARNINGS_FORMS:
            topics = ("results", *topics) if is_earnings_announcement(filing) else ("event", *topics)
        for role, document in sorted(documents.items()):
            if (mode in {"screen", "moat", "full"} and filing["form"] in ANNUAL_FORMS and role == "primary"
                    and (not annual_business or filing["accession"] == annual_context)):
                priority_blocks = annual_business_blocks(document["blocks"])
                if priority_blocks:
                    annual_business = [_excerpt(filing, role, document, block) for block in priority_blocks]
            ranked, focus = {}, {}
            for topic in dict.fromkeys(topics):
                chosen = topic_blocks(document["blocks"], topic)
                if chosen and topic in FOCUS_TOPICS and filing["form"] in PERIODIC_FORMS:
                    focus[topic] = chosen[0]
                for block in chosen:
                    ranked.setdefault(block["locator"], block)
            groups.append([_excerpt(filing, role, document, block) for block in
                           (list(ranked.values()) or document["blocks"][:1])])
            focused.append({topic: _excerpt(filing, role, document, block) for topic, block in focus.items()})
    proxy = []
    if "proxy" in extras and (filing := latest_proxy(filings)) and (cached := _cache_row(connection, cik,
                                                                                         filing["accession"])):
        if document := json.loads(cached["documents"]).get("primary"):
            proxy = [_excerpt(filing, "primary", document, block) for block in proxy_blocks(document["blocks"])]
    result = {}
    limit = PROFILE_LIMITS[mode][1]
    # Keep each document's leading passage before reserving space for annual business and risk disclosures.
    leading = [group[0] for group in groups if group]
    # Focus passages go topic by topic, so each topic's best match in every periodic report comes early.
    focus = [group[topic] for topic in FOCUS_TOPICS for group in focused if topic in group]
    further = [group[index] for index in range(1, max(map(len, groups), default=0))
               for group in groups if index < len(group)]
    used = 0
    for excerpt in (*leading, *(annual_business or ()), *proxy, *focus, *further):
        if excerpt["id"] in result:
            continue
        size = excerpt_bytes(excerpt)
        if max_bytes is not None and used + size > max_bytes:
            break
        result[excerpt["id"]] = excerpt
        used += size
        if len(result) >= limit:
            break
    return list(result.values())
