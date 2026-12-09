"""Choose SIC peers: companies the SEC lists under an SIC code, ranked by annual revenue from XBRL frames.

Only companies of comparable size are candidates: revenue within SIZE_RATIO times the company's either way, from a
frame value no more than STALE_DAYS older than the company's fiscal year end, so a company that has stopped filing
does not take a place.

Both lists are cached by the New York date they were fetched, so a peer set made twice in one day reads the same
lists. A frame gives each company's latest filed value for a calendar period, which may include restatements filed
after a research cutoff, so frames only rank the candidates; research reads every chosen peer's own filings at the
cutoff (finance.peers).
"""

import html
import json
import re
from datetime import date, datetime
from decimal import Decimal

from ..common import canonical, now
from ..finance.metrics import REVENUE
from ..finance.peers import STALE_DAYS
from .sec import NEW_YORK, SEC, SecRequestError, cik_number

PAGE_SIZE = 100
MAX_PAGES = 40
SIC_PEERS = 10
# With fewer SIC candidates than this the search widens from the four-digit code to its three-digit group.
MIN_SIC_CANDIDATES = 5
# Candidates' revenue lies between 1/SIZE_RATIO and SIZE_RATIO times the company's.
SIZE_RATIO = 10
LISTING_SOURCE = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&SIC={sic}&owner=include"
ENTRY = re.compile(r"<entry\b.*?</entry>", re.IGNORECASE | re.DOTALL)
CIK_ELEMENT = re.compile(r"<cik>\s*([0-9]{1,10})\s*</cik>", re.IGNORECASE)
CIK_LINK = re.compile(r"CIK=([0-9]{1,10})", re.IGNORECASE)
NAME_ELEMENT = re.compile(r"<(?:name|conformed-name)>\s*(.*?)\s*</(?:name|conformed-name)>", re.IGNORECASE | re.DOTALL)
TITLE_ELEMENT = re.compile(r"<title>\s*(.*?)\s*</title>", re.IGNORECASE | re.DOTALL)
SIC_CODE = re.compile(r"[0-9]{4}")
METHOD = (f"SIC 补充同行：在 SEC 按 4 位 SIC 列出的公司中，取 XBRL frames 年收入在目标公司最近财年收入的 1/{SIZE_RATIO} 到 "
          f"{SIZE_RATIO} 倍之间、数值期末不早于公司期末 {STALE_DAYS} 天以上的公司，按收入之比最接近 1（按对数差）取"
          f"最多 {SIC_PEERS} 家，点名对手和目标公司不占名额；候选不足 {MIN_SIC_CANDIDATES} 家时放宽到同一 3 位 SIC。"
          "frames 是各公司最后一次申报的数值，可能含截止后的重述，只用来排序；对比数值按研究截止时点逐家读取")


def new_york_date():
    return datetime.now(NEW_YORK).date().isoformat()


def parse_listing(raw):
    """Companies in one page of the SEC company listing: Atom entries, or links to company pages."""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    companies = {}
    entries = ENTRY.findall(text)
    for entry in entries:
        found = CIK_ELEMENT.search(entry) or CIK_LINK.search(entry)
        if not found or not int(found[1]):
            continue
        name = NAME_ELEMENT.search(entry) or TITLE_ELEMENT.search(entry)
        companies.setdefault(cik_number(found[1]), html.unescape(name[1]).strip() if name else "")
    if not entries:
        for found in CIK_LINK.finditer(text):
            if int(found[1]):
                companies.setdefault(cik_number(found[1]), "")
    return [{"cik": cik, "name": name} for cik, name in companies.items()]


def cached(connection, key, today, fetch):
    """A listing fetched on `today` (New York date), from the cache or from `fetch`, which returns (rows, source)."""
    row = connection.execute("SELECT rows, source, fetched_at FROM sec_listing WHERE key = ? AND fetched_on = ?",
                             (key, today)).fetchone()
    if row:
        return json.loads(row["rows"]), row["source"], row["fetched_at"]
    rows, source = fetch()
    fetched_at = now()
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        connection.execute("INSERT INTO sec_listing (key, fetched_on, rows, source, fetched_at) VALUES (?, ?, ?, ?, ?) "
                           "ON CONFLICT (key, fetched_on) DO NOTHING", (key, today, canonical(rows), source, fetched_at))
    return rows, source, fetched_at


def listing_path(sic, start=0):
    return f"/cgi-bin/browse-edgar?action=getcompany&SIC={sic}&owner=include&count={PAGE_SIZE}&start={start}&output=atom"


def frame_path(tag, period):
    return f"/api/xbrl/frames/us-gaap/{tag}/USD/{period}.json"


def frame_rows(data):
    """Each company's value in one frame response."""
    return [{"cik": cik_number(item["cik"]), "value": str(item["val"]), "start": item.get("start"),
             "end": item.get("end"), "accession": item.get("accn"), "name": item.get("entityName"),
             "location": item.get("loc")}
            for item in data.get("data", ()) if int(item["cik"])]


def companies(connection, client, sic, *, today, max_pages=MAX_PAGES):
    """Every company the SEC lists under a four-digit SIC code, a page of PAGE_SIZE at a time, up to `max_pages`."""
    if not SIC_CODE.fullmatch(sic or ""):
        raise ValueError(f"SIC 须是 4 位数字：{sic!r}")
    key = f"sic:{sic}" if max_pages == MAX_PAGES else f"sic:{sic}:{max_pages}"

    def fetch():
        found = {}
        for page in range(max_pages):
            rows = parse_listing(client.get_listing(listing_path(sic, page * PAGE_SIZE)))
            for row in rows:
                found.setdefault(row["cik"], row)
            if len(rows) < PAGE_SIZE:
                break
        return list(found.values()), LISTING_SOURCE.format(sic=sic)

    rows, source, fetched_at = cached(connection, key, today, fetch)
    return rows, {"key": key, "source": source, "fetched_at": fetched_at, "companies": len(rows),
                  "complete": len(rows) < max_pages * PAGE_SIZE}


def frame_period(start, end):
    """The calendar year a fiscal year mostly covers, as frames align annual data: the year of its midpoint."""
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    return f"CY{(first + (last - first) / 2).year}"


def frame(connection, client, tag, period, *, today):
    """One XBRL frame: every company's annual USD value of a us-gaap tag for a calendar year."""
    path = frame_path(tag, period)

    def fetch():
        try:
            data = client.get(path)
        except SecRequestError as error:
            # Nobody reported the concept for the period.
            if error.category == "http" and "HTTP 404" in str(error):
                return [], SEC + path
            raise
        return frame_rows(data), SEC + path

    rows, source, fetched_at = cached(connection, f"frame:{tag}:{period}", today, fetch)
    return rows, {"key": f"frame:{tag}:{period}", "source": source, "fetched_at": fetched_at, "companies": len(rows)}


def frame_revenue(connection, client, periods, *, today):
    """Annual revenue by CIK: the first period that has a value, and within it the first tag in REVENUE."""
    revenue, sources = {}, []
    for period in periods:
        for tag in REVENUE:
            rows, source = frame(connection, client, tag, period, today=today)
            sources.append(source)
            for row in rows:
                if Decimal(row["value"]) > 0:
                    revenue.setdefault(row["cik"], {**row, "tag": tag, "period": period})
    return revenue, sources


def _distance(value, target):
    return abs((Decimal(value) / target).ln())


def ranked(pool, revenue, target_revenue, excluded):
    """Candidates with frame revenue, nearest the target's revenue first (by log ratio), then by CIK."""
    target = Decimal(target_revenue)
    rows = [{**company, "frame_revenue": revenue[company["cik"]]["value"], "frame_tag": revenue[company["cik"]]["tag"],
             "frame_period": revenue[company["cik"]]["period"], "frame_end": revenue[company["cik"]]["end"],
             "frame_name": revenue[company["cik"]]["name"],
             "distance": format(_distance(revenue[company["cik"]]["value"], target).quantize(Decimal("0.000001")), "f")}
            for company in pool if company["cik"] in revenue and company["cik"] not in excluded]
    return sorted(rows, key=lambda row: (Decimal(row["distance"]), row["cik"]))


def eligible(rows, end):
    """Candidates of comparable size whose frame value is recent, and how many each rule set aside."""
    sized = [row for row in rows if Decimal(row["distance"]) <= Decimal(SIZE_RATIO).ln()]
    latest = date.fromisoformat(end)
    recent = [row for row in sized
              if not row["frame_end"] or (latest - date.fromisoformat(row["frame_end"])).days <= STALE_DAYS]
    return recent, {"outside_size_band": len(rows) - len(sized), "stale": len(sized) - len(recent)}


def choose(connection, client, *, sic, start, end, target_revenue, excluded, today, limit=SIC_PEERS,
           minimum=MIN_SIC_CANDIDATES):
    """Up to `limit` SIC peers nearest the target's revenue in the fiscal year from `start` to `end`.

    `excluded` holds the target and the named competitors. Frames for the calendar year the fiscal year mostly
    covers come first; a company without a value there uses the year before. Only eligible candidates count, both
    for the places and for whether the search widens.
    """
    period = frame_period(start, end)
    earlier = f"CY{int(period[2:]) - 1}"
    revenue, frames = frame_revenue(connection, client, (period, earlier), today=today)
    listings, pool = [], {}
    codes = [sic]
    rows, listing = companies(connection, client, sic, today=today)
    listings.append(listing)
    for row in rows:
        pool.setdefault(row["cik"], {**row, "sic": sic})
    candidates, set_aside = eligible(ranked(pool.values(), revenue, target_revenue, excluded), end)
    widened = len(candidates) < minimum
    if widened:
        codes = [f"{sic[:3]}{digit}" for digit in range(10)]
        for code in codes:
            if code == sic:
                continue
            rows, listing = companies(connection, client, code, today=today)
            listings.append(listing)
            for row in rows:
                pool.setdefault(row["cik"], {**row, "sic": code})
        candidates, set_aside = eligible(ranked(pool.values(), revenue, target_revenue, excluded), end)
    return {"method": METHOD, "sic": sic, "codes": codes, "widened": widened, "period": period,
            "fallback_period": earlier, "target_revenue": str(target_revenue), "size_ratio": SIZE_RATIO,
            "listed": len(pool), "candidates": len(candidates), **set_aside, "selected": candidates[:limit],
            "listings": listings, "frames": frames}
