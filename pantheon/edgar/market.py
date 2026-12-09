"""The whole-market sample behind base rates (B-) and the measurement of Lynch's thresholds.

scripts/build_base_rates.py collects it before a release; research only reads the table it produces
(finance.base_rate_table). Three SEC sources are read, each cached by the New York date it was fetched, as
edgar.industry caches peer lists:

- XBRL frames: every company's annual revenue and income for each calendar year, with its business location. A frame
  gives each company's latest filed value, so a year may show a later restatement.
- The quarterly index of filings that carried XBRL: which company filed a 10-K and when. Frames also hold figures from
  registration statements, so a company that went public later shows revenue for years before it filed any 10-K.
- SEC's company lists for the SIC codes from 6000 to 6799, to leave financial companies out as research does.
"""

from datetime import date

from ..finance.classification import NET_INCOME, OPERATING_INCOME
from ..finance.metrics import PRETAX_INCOME, REVENUE
from . import industry
from .sec import cik_number, iso_date

# XBRL filing became complete for smaller companies with fiscal periods ending after June 15, 2011.
FIRST_YEAR = 2011
INCOME_TAGS = (OPERATING_INCOME, *PRETAX_INCOME, NET_INCOME)
ANNUAL_REPORTS = ("10-K", "10-K/A", "10-KT", "10-KT/A")
# The SIC codes from 6000 to 6799 in the SEC's code list (last updated 2026-06-18).
FINANCIAL_SIC = (
    "6021", "6022", "6029", "6035", "6036", "6099", "6111", "6141", "6153", "6159", "6162", "6163", "6172", "6189",
    "6199", "6200", "6211", "6221", "6282", "6311", "6321", "6324", "6331", "6351", "6361", "6399", "6411", "6500",
    "6510", "6512", "6513", "6519", "6531", "6532", "6552", "6770", "6792", "6794", "6795", "6798", "6799",
)
# Asset-backed issuers alone list between 10,000 and 20,000 companies.
LISTING_PAGES = 400
INDEX_SOURCE = "https://www.sec.gov/Archives/edgar/full-index/{year}/QTR{quarter}/xbrl.gz"


def index_path(year, quarter):
    return f"/Archives/edgar/full-index/{year}/QTR{quarter}/xbrl.gz"


def parse_index(raw):
    """Annual reports in one quarter of the XBRL filing index, with lines CIK|Company Name|Form|Date Filed|File."""
    text = raw.decode("latin-1") if isinstance(raw, bytes) else raw
    rows = []
    for line in text.splitlines():
        parts = line.split("|")
        if len(parts) != 5 or parts[2] not in ANNUAL_REPORTS or not parts[0].strip().isdigit():
            continue
        rows.append({"cik": cik_number(parts[0].strip()), "form": parts[2], "filed": iso_date(parts[3].strip())})
    return rows


def filing_index(connection, client, year, quarter, *, today):
    """The annual reports filed with XBRL in one calendar quarter."""
    key = f"index:{year}Q{quarter}"

    def fetch():
        return parse_index(client.get_index(index_path(year, quarter))), INDEX_SOURCE.format(year=year, quarter=quarter)

    rows, source, fetched_at = industry.cached(connection, key, today, fetch)
    return rows, {"key": key, "source": source, "fetched_at": fetched_at, "filings": len(rows)}


def quarters(first_year, today):
    """Calendar quarters from the first year through the one `today` falls in."""
    current = date.fromisoformat(today)
    last = (current.year, (current.month - 1) // 3 + 1)
    return [(year, quarter) for year in range(first_year, current.year + 1) for quarter in range(1, 5)
            if (year, quarter) <= last]


def collect(connection, client, *, first_year, last_year, today, progress=None):
    """Everything the base-rate table reads: frames by tag and year, annual reports by company, financial companies.

    `progress`, if given, is called with a short message before each source.
    """
    report = progress or (lambda message: None)
    frames, sources = {}, {"frames": [], "index": [], "listings": []}
    for tag in (*REVENUE, *INCOME_TAGS):
        report(f"frames {tag} CY{first_year}–CY{last_year}")
        for year in range(first_year, last_year + 1):
            rows, source = industry.frame(connection, client, tag, f"CY{year}", today=today)
            frames[(tag, year)] = rows
            sources["frames"].append(source)
    filings = {}
    report(f"XBRL filing index {first_year}Q1 to {today}")
    for year, quarter in quarters(first_year, today):
        rows, source = filing_index(connection, client, year, quarter, today=today)
        sources["index"].append(source)
        for row in rows:
            filings.setdefault(row["cik"], []).append((row["filed"], row["form"]))
    financial = set()
    report(f"company lists for {len(FINANCIAL_SIC)} financial SIC codes")
    for sic in FINANCIAL_SIC:
        rows, source = industry.companies(connection, client, sic, today=today, max_pages=LISTING_PAGES)
        sources["listings"].append(source)
        financial.update(row["cik"] for row in rows)
    return {"frames": frames, "filings": {cik: sorted(rows) for cik, rows in filings.items()},
            "financial": financial, "sources": sources}
