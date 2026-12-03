"""Daily Treasury par yield curve rates: official government data for the risk-free rate (tier 1).

The Treasury publishes one XML file per calendar year in the OData Atom format its XML feed documents. The
documented feed address (`/resource-center/data-chart-center/interest-rates/pages/xml`) answered 404 when this
module was written; the yearly files the rates pages link for download carry the same entries.
"""

import json
import re
import time
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, build_opener
from xml.etree import ElementTree

from ..common import canonical, now
from .sec import NoRedirects, connection_failure, cutoff_time, end_of_day, NEW_YORK

HOST = "home.treasury.gov"
ARCHIVE = (f"https://{HOST}/resource-center/data-chart-center/interest-rates/daily-treasury-rate-archives/"
           "par-yield-curve-rates-{year}.xml")
FEED_PAGE = f"https://{HOST}/treasury-daily-interest-rate-xml-feed"
# Treasury asks for no contact details; a generic client name keeps the user's identity out of the request.
USER_AGENT = "AI Investment Pantheon"
MAX_BYTES = 8 * 1024 * 1024
FIRST_YEAR = 1990
MAX_RATE_AGE_DAYS = 7
TEN_YEAR = "10Y"
TENOR = re.compile(r"BC_([0-9]+)(?:_([0-9]+))?(MONTH|YEAR)")
ATOM = "{http://www.w3.org/2005/Atom}"
DATA = "{http://schemas.microsoft.com/ado/2007/08/dataservices}"
META = "{http://schemas.microsoft.com/ado/2007/08/dataservices/metadata}"
METHOD = "美国财政部每日国债平价收益率曲线"
TREASURY_SCHEMA = """
CREATE TABLE IF NOT EXISTS treasury_yield (
    record_date TEXT PRIMARY KEY,
    rates TEXT NOT NULL,
    source TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);
"""


class TreasuryRequestError(ValueError):
    def __init__(self, category, detail):
        self.category = category
        super().__init__(f"财政部 {detail}：{HOST}")


class TreasuryHTTP:
    dataset = "treasury"

    def __init__(self, *, opener=None, attempts=3, sleep=time.sleep):
        self.opener = opener or build_opener(NoRedirects())
        self.attempts = attempts
        self.sleep = sleep

    def get_year(self, year):
        request = Request(ARCHIVE.format(year=year), headers={"User-Agent": USER_AGENT,
                                                              "Accept": "application/xml,text/xml"})
        for attempt in range(self.attempts):
            try:
                with self.opener.open(request, timeout=25) as response:
                    raw = response.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise ValueError(f"财政部响应超过 {MAX_BYTES // 1024 // 1024} MiB：{year}")
                return raw
            except HTTPError as error:
                error.close()
                if error.code not in (408, 429, 500, 502, 503, 504) or attempt + 1 == self.attempts:
                    raise TreasuryRequestError("http", f"HTTP {error.code}") from None
            except (OSError, IncompleteRead) as error:
                category, detail, retry = connection_failure(error)
                if not retry or attempt + 1 == self.attempts:
                    raise TreasuryRequestError(category, detail) from None
            self.sleep(min(2**attempt, 8))
        raise RuntimeError("财政部重试次数必须大于零")


class TreasuryFixture:
    """Yearly files saved under the names the Treasury publishes, for offline tests and frozen samples."""
    dataset = "fixture"

    def __init__(self, directory):
        self.directory = Path(directory)

    def get_year(self, year):
        path = self.directory / f"par-yield-curve-rates-{year}.xml"
        if not path.is_file():
            return None
        raw = path.read_bytes()
        if len(raw) > MAX_BYTES:
            raise ValueError(f"财政部样本超出大小限制：{path.name}")
        return raw


def _tenor(field):
    match = TENOR.fullmatch(field)
    if not match:
        return None
    whole, fraction, unit = match.groups()
    return f"{whole}{'.' + fraction if fraction else ''}{'M' if unit == 'MONTH' else 'Y'}"


def parse(raw):
    """Rates by date from one yearly file, in percent as published. Entity declarations are refused."""
    data = raw if isinstance(raw, bytes) else raw.encode()
    lowered = data.lower()
    if b"<!doctype" in lowered or b"<!entity" in lowered:
        raise ValueError("财政部收益率文件含有文档类型或实体声明，已拒绝解析")
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as error:
        raise ValueError("财政部收益率文件不是有效 XML，请检查代理或网络认证页面") from error
    if root.tag != ATOM + "feed":
        raise ValueError("财政部收益率文件不是预期的 Atom 数据源")
    rows = {}
    for entry in root.iter(ATOM + "entry"):
        properties = entry.find(f"{ATOM}content/{META}properties")
        if properties is None:
            continue
        stamp = properties.findtext(DATA + "NEW_DATE") or ""
        try:
            record_date = date.fromisoformat(stamp[:10]).isoformat()
        except ValueError:
            raise ValueError(f"财政部收益率日期无效：{stamp[:32]!r}") from None
        rates = {}
        for item in properties:
            field = item.tag.removeprefix(DATA)
            tenor = _tenor(field)
            if tenor is None or item.get(META + "null") == "true" or not (item.text or "").strip():
                continue
            text = item.text.strip()
            try:
                value = Decimal(text)
            except InvalidOperation:
                raise ValueError(f"财政部收益率数值无效：{record_date} {field}") from None
            if not value.is_finite() or not Decimal(-5) < value < Decimal(50):
                raise ValueError(f"财政部收益率超出合理范围：{record_date} {field}")
            rates[tenor] = text
        if record_date in rows:
            raise ValueError(f"财政部收益率日期重复：{record_date}")
        if rates:
            rows[record_date] = rates
    return [{"date": key, "rates": rows[key]} for key in sorted(rows)]


def sync(connection, client, years):
    """Store the curves of the given years. A revised curve replaces the stored one and is counted."""
    added = revised = 0
    latest = None
    fetched = []
    for year in sorted(set(years)):
        if not FIRST_YEAR <= year <= date.today().year:
            raise ValueError(f"财政部收益率年份应在 {FIRST_YEAR}–{date.today().year}")
        raw = client.get_year(year)
        if raw is None:
            continue
        rows = parse(raw)
        fetched.append(year)
        source = ARCHIVE.format(year=year)
        stamp = now()
        with connection:
            for row in rows:
                rates = canonical(row["rates"])
                stored = connection.execute("SELECT rates FROM treasury_yield WHERE record_date = ?",
                                            (row["date"],)).fetchone()
                if stored and stored["rates"] == rates:
                    continue
                added += stored is None
                revised += stored is not None
                connection.execute(
                    "INSERT INTO treasury_yield (record_date, rates, source, fetched_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(record_date) DO UPDATE SET rates = excluded.rates, source = excluded.source, "
                    "fetched_at = excluded.fetched_at", (row["date"], rates, source, stamp))
        if rows:
            latest = max(latest or "", rows[-1]["date"])
    return {"dataset": client.dataset, "years": fetched, "added": added, "revised": revised, "latest": latest}


def available_at(record_date):
    """A curve is taken as public at the end of its New York day; Treasury posts it that afternoon."""
    return end_of_day(record_date)


def needed_years(cutoff):
    """The cutoff's year, and the year before while its first trading days may be missing."""
    day = _local_date(cutoff)
    return [day.year - 1, day.year] if day.month == 1 and day.day <= MAX_RATE_AGE_DAYS + 3 else [day.year]


def _local_date(cutoff):
    return datetime.fromisoformat(cutoff_time(cutoff)).astimezone(NEW_YORK).date()


def is_current(connection, cutoff):
    """Whether a 10-year rate within the age limit is already stored for this cutoff."""
    record = ten_year(connection, cutoff)
    return record is not None and record["status"] == "ok"


def ten_year(connection, cutoff):
    """The latest 10-year par yield public by the cutoff, as a Y- evidence record, or None."""
    cutoff = cutoff_time(cutoff)
    day = _local_date(cutoff)
    rows = connection.execute(
        "SELECT record_date, rates, source FROM treasury_yield WHERE record_date <= ? ORDER BY record_date DESC "
        "LIMIT 30", (day.isoformat(),)).fetchall()
    for row in rows:
        rates = json.loads(row["rates"])
        if TEN_YEAR not in rates or available_at(row["record_date"]) > cutoff:
            continue
        age = (day - date.fromisoformat(row["record_date"])).days
        stale = age > MAX_RATE_AGE_DAYS
        return {
            "id": f"Y-{row['record_date']}-{TEN_YEAR}", "label": "10 年期国债收益率", "kind": "treasury_par_yield",
            "tenor": TEN_YEAR, "date": row["record_date"], "value": rates[TEN_YEAR], "unit": "percent",
            "method": f"{METHOD}，10 年期", "status": "stale" if stale else "ok",
            "code": "stale_rate" if stale else "official_rate",
            "reason": (f"最近一条 10 年期收益率早于研究截止 {age} 天，超过 {MAX_RATE_AGE_DAYS} 天上限，请运行 treasury-sync"
                       if stale else "取研究截止前已公布的最近一个交易日"),
            "age_days": age, "max_age_days": MAX_RATE_AGE_DAYS, "ambiguous": stale,
            "available_at": available_at(row["record_date"]), "source": row["source"], "tier": 1,
        }
    return None

