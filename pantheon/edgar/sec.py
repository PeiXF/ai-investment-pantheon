"""EDGAR transport, observations, and atomic incremental ingestion."""

import gzip
import io
import json
import re
import socket
import ssl
import time
from datetime import date, datetime, time as wall_time, timedelta, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from http.client import IncompleteRead
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from ..common import canonical, digest, load_json, now, reject_constant

SEC = "https://data.sec.gov"
COMPANY_TICKERS_PATH = "/files/company_tickers.json"
COMPANY_TICKERS_URL = "https://www.sec.gov" + COMPANY_TICKERS_PATH
PERIODIC_FORMS = {"10-K", "10-Q", "10-K/A", "10-Q/A"}
EARNINGS_FORMS = {"8-K", "8-K/A"}
# Definitive proxy statements describe executive pay, performance metrics and related-person transactions.
PROXY_FORMS = {"DEF 14A"}
EVENT_ITEMS = {
    "1.01": ("moat", "material_agreement"),
    "1.02": ("moat", "material_agreement_termination"),
    "2.01": ("full", "acquisition_or_disposition"),
    "2.02": (None, "earnings_announcement"),
    "2.03": ("financial", "material_financing"),
    "2.05": ("financial", "restructuring"),
    "2.06": ("financial", "impairment"),
    "4.01": ("financial", "auditor_change"),
    "4.02": ("financial", "accounting_non_reliance"),
    "5.02": ("full", "management_change"),
}


def is_earnings_announcement(filing):
    # Before schema v3, only Item 2.02 reports were imported as 8-K.
    return filing["form"] in EARNINGS_FORMS and "2.02" in (filing.get("items") or "2.02").split(",")
TAXONOMIES = {"us-gaap", "dei"}
NEW_YORK = ZoneInfo("America/New_York")
ACCESSION = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
PAGE = re.compile(r"CIK[0-9]{10}-submissions-[0-9]+\.json")
UNIT = re.compile(r"[A-Za-z0-9._*/-]{1,40}")
TAG = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,199}")
DOCUMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,199}")
ARCHIVE_PATH = re.compile(
    r"/Archives/edgar/data/[1-9][0-9]{0,9}/[0-9]{18}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,195}\.(?:html?|txt)",
    re.IGNORECASE,
)
# XBRL instances sit in the same filing directory but are XML only, and can be much larger than documents.
INSTANCE_PATH = re.compile(
    r"/Archives/edgar/data/[1-9][0-9]{0,9}/[0-9]{18}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,195}\.xml",
    re.IGNORECASE,
)
# Companies the SEC lists under one four-digit SIC code, a page at a time.
LISTING_PATH = re.compile(r"/cgi-bin/browse-edgar\?action=getcompany&SIC=([0-9]{4})&owner=include&count=100"
                          r"&start=([0-9]{1,5})&output=atom")
FRAME_PATH = re.compile(r"/api/xbrl/frames/us-gaap/([A-Za-z][A-Za-z0-9_]{0,199})/USD/(CY[0-9]{4})\.json")
# One quarter of the EDGAR index of filings that carried XBRL, gzip-compressed: which company filed which form when.
INDEX_PATH = re.compile(r"/Archives/edgar/full-index/([0-9]{4})/QTR([1-4])/xbrl\.gz")
MAX_LISTING_BYTES = 8 * 1024 * 1024
MAX_INDEX_BYTES = 16 * 1024 * 1024
MAX_INDEX_TEXT_BYTES = 128 * 1024 * 1024
MAX_JSON_BYTES = 64 * 1024 * 1024
MAX_ARCHIVE_BYTES = 12 * 1024 * 1024
MAX_INSTANCE_BYTES = 40 * 1024 * 1024


def cik_number(value):
    value = str(value)
    if not re.fullmatch(r"[0-9]{1,10}", value) or not int(value):
        raise ValueError("CIK 必须是 1–10 位非零数字")
    return value.zfill(10)


def resolve_company(client, query):
    """Look up a CIK, ticker, or company name in the SEC's current directory."""
    query = query.strip()
    if not query:
        raise ValueError("请提供公司名称、股票代码或 CIK")
    entries = client.get(COMPANY_TICKERS_PATH)
    if not isinstance(entries, dict) or not entries:
        raise ValueError("SEC 公司目录格式异常")
    companies = [{"cik": cik_number(entry["cik_str"]), "ticker": entry["ticker"], "name": entry["title"]}
                 for entry in entries.values()]
    return company_matches(companies, query, COMPANY_TICKERS_URL)


def resolve_cached_company(rows, query):
    """Only use issuer identities from earlier live SEC syncs."""
    companies = [
        {"cik": row["cik"], "ticker": ticker, "name": row["name"], "fetched_at": row["fetched_at"]}
        for row in rows
        for ticker in json.loads(row["tickers"])
    ]
    return company_matches(companies, query, "sec_cache")


def company_matches(companies, query, source):
    query = query.strip()
    if not query:
        raise ValueError("请提供公司名称、股票代码或 CIK")
    term = query.casefold()
    if query.isascii() and query.isdecimal():
        cik = cik_number(query)
        matches = [company for company in companies if company["cik"] == cik]
    else:
        matches = [company for company in companies if company["ticker"].casefold() == term]
        if not matches:
            matches = [company for company in companies if company["name"].casefold() == term]
        if not matches:
            matches = [company for company in companies if company["name"].casefold().startswith(term + " ")]
    matches.sort(key=lambda company: (company["ticker"], company["cik"]))
    status = {0: "not_found", 1: "resolved"}.get(len(matches), "ambiguous")
    return {"status": status, "query": query, "matches": matches[:10], "total_matches": len(matches),
            "source": source}


def iso_date(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f"需要 YYYY-MM-DD 日期：{value}")
    return value


def utc_stamp(value, *, naive_zone=None):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        if naive_zone is None:
            raise ValueError("历史时间必须含时区偏移或 Z")
        parsed = parsed.replace(tzinfo=naive_zone)
    return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")


def end_of_day(value):
    tomorrow = date.fromisoformat(iso_date(value)) + timedelta(days=1)
    end = datetime.combine(tomorrow, wall_time.min, NEW_YORK) - timedelta(microseconds=1)
    return end.astimezone(timezone.utc).isoformat(timespec="microseconds")


def cutoff_time(value):
    return end_of_day(value) if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) else utc_stamp(value)


def cutoff_argument(value):
    """The shortest --as-of value that names the same cutoff: a date for New York end of day."""
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return value
    try:
        local = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(NEW_YORK)
    except (TypeError, ValueError):
        return value
    return local.date().isoformat() if local.time() == wall_time.max else value


def cutoff_display(value):
    """Show a stored cutoff in New York time; storage and JSON output stay in UTC."""
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return f"{value}（美东时间日终）"
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    if parsed.tzinfo is None:
        return value
    local = parsed.astimezone(NEW_YORK)
    if local.time() == wall_time.max:
        return f"{local.date().isoformat()}（美东时间日终）"
    return f"{local:%Y-%m-%d %H:%M}（美东时间）"


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class SecRequestError(ValueError):
    def __init__(self, url, category, detail):
        self.category = category
        endpoint = urlsplit(url)
        super().__init__(f"SEC {detail}：{endpoint.hostname}{endpoint.path}")


def connection_failure(error):
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, socket.gaierror):
        return "dns", "DNS 解析失败，请检查当前执行环境的 DNS 和出站联网权限", reason.errno == socket.EAI_AGAIN
    if isinstance(reason, PermissionError):
        return "permission", "连接权限被拒绝，请检查当前执行环境的出站联网权限", False
    if isinstance(reason, ssl.SSLError):
        return "tls", "TLS 连接失败，请检查证书信任链和 HTTPS 代理", not isinstance(reason, ssl.SSLCertVerificationError)
    if isinstance(reason, TimeoutError):
        return "timeout", "请求超时，请检查网络和 HTTPS 代理", True
    return "network", "连接失败，请检查网络和 HTTPS 代理", True


class SecHTTP:
    dataset = "sec"

    def __init__(self, user_agent, *, opener=None, interval=0.21, attempts=4, sleep=time.sleep):
        if not user_agent or not re.search(r"@|https://", user_agent):
            raise ValueError("请在 SEC_USER_AGENT 或 storage 显示的 sec_contact_file 中提供机构或项目名和有效联系邮箱或网址")
        self.user_agent = user_agent
        self.opener = opener or build_opener(NoRedirects())
        self.interval = max(interval, 0.21)
        self.attempts = attempts
        self.sleep = sleep
        self.last_request = None

    def get(self, path):
        url = COMPANY_TICKERS_URL if path == COMPANY_TICKERS_PATH else SEC + path
        raw = self._fetch(url, path, "application/json", MAX_JSON_BYTES)
        try:
            return json.loads(raw, parse_float=Decimal, parse_constant=reject_constant)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise SecRequestError(url, "response", "返回了无效 JSON，请检查代理或网络认证页面") from None

    def get_archive(self, path):
        if not ARCHIVE_PATH.fullmatch(path):
            raise ValueError("SEC 原文路径格式错误")
        return self._fetch("https://www.sec.gov" + path, path, "text/html,text/plain", MAX_ARCHIVE_BYTES)

    def get_instance(self, path):
        if not INSTANCE_PATH.fullmatch(path):
            raise ValueError("SEC XBRL 实例路径格式错误")
        return self._fetch("https://www.sec.gov" + path, path, "application/xml,text/xml", MAX_INSTANCE_BYTES)

    def get_listing(self, path):
        if not LISTING_PATH.fullmatch(path):
            raise ValueError("SEC 行业公司列表路径格式错误")
        return self._fetch("https://www.sec.gov" + path, path, "application/atom+xml,application/xml,text/html",
                           MAX_LISTING_BYTES)

    def get_index(self, path):
        """One quarter of the EDGAR XBRL filing index, decompressed."""
        if not INDEX_PATH.fullmatch(path):
            raise ValueError("SEC 申报索引路径格式错误")
        url = "https://www.sec.gov" + path
        raw = self._fetch(url, path, "application/gzip,application/x-gzip,application/octet-stream", MAX_INDEX_BYTES)
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as file:
                text = file.read(MAX_INDEX_TEXT_BYTES + 1)
        except (OSError, EOFError):
            raise SecRequestError(url, "response", "返回的申报索引不是有效的 gzip 文件，请检查代理或网络认证页面") from None
        if len(text) > MAX_INDEX_TEXT_BYTES:
            raise ValueError(f"SEC 申报索引解压后超过 {MAX_INDEX_TEXT_BYTES // 1024 // 1024} MiB：{path}")
        return text

    def _fetch(self, url, path, accept, max_bytes):
        request = Request(url, headers={"User-Agent": self.user_agent, "Accept": accept})
        for attempt in range(self.attempts):
            if self.last_request is not None:
                self.sleep(max(0, self.interval - (time.monotonic() - self.last_request)))
            self.last_request = time.monotonic()
            backoff = min(2**attempt, 15)
            try:
                with self.opener.open(request, timeout=25) as response:
                    raw = response.read(max_bytes + 1)
                    if len(raw) > max_bytes:
                        raise ValueError(f"SEC 响应超过 {max_bytes // 1024 // 1024} MiB：{path}")
                    return raw
            except HTTPError as error:
                retry_after = error.headers.get("Retry-After", "")
                error.close()
                if error.code not in (408, 429, 500, 502, 503, 504) or attempt + 1 == self.attempts:
                    hint = {403: "，请核查 SEC 联系方式、访问策略和请求频率",
                            407: "，请检查代理身份验证",
                            429: "，请求已被限流"}.get(error.code, "")
                    raise SecRequestError(url, "http", f"HTTP {error.code}{hint}") from None
                if retry_after.isdigit():
                    backoff = max(backoff, int(retry_after))
                elif retry_after:
                    try:
                        retry_at = parsedate_to_datetime(retry_after)
                        backoff = max(backoff, retry_at.timestamp() - time.time())
                    except (TypeError, ValueError, OverflowError):
                        pass
                if backoff > 60:
                    raise SecRequestError(url, "http", f"要求等待 {backoff:.0f} 秒后再试") from None
            except (OSError, IncompleteRead) as error:
                category, detail, retry = connection_failure(error)
                if not retry or attempt + 1 == self.attempts:
                    raise SecRequestError(url, category, detail) from None
            self.sleep(backoff)
        raise RuntimeError("SEC 重试次数必须大于零")


class SecFixture:
    dataset = "fixture"

    def __init__(self, directory):
        self.directory = directory

    def get(self, path):
        if frame := FRAME_PATH.fullmatch(path):
            # A frame missing from the fixture is a concept nobody reported for the period, as SEC answers 404.
            file = self.directory / "frames" / f"{frame[1]}-{frame[2]}.json"
            if not file.exists():
                raise SecRequestError("https://data.sec.gov" + path, "http", "HTTP 404")
            return load_json(file, decimals=True)
        folder = self.directory / "companyfacts" if path.startswith("/api/xbrl/companyfacts/") else self.directory
        return load_json(folder / urlsplit(path).path.rsplit("/", 1)[-1], decimals=True)

    def get_listing(self, path):
        listing = LISTING_PATH.fullmatch(path)
        if not listing:
            raise ValueError("SEC 行业公司列表路径格式错误")
        file = self.directory / "sic" / f"{listing[1]}-{listing[2]}.xml"
        return file.read_bytes() if file.exists() else b""

    def get_index(self, path):
        index = INDEX_PATH.fullmatch(path)
        if not index:
            raise ValueError("SEC 申报索引路径格式错误")
        # Fixtures keep the decompressed text; a quarter missing from them had no filings.
        file = self.directory / "index" / f"{index[1]}-QTR{index[2]}.idx"
        return file.read_bytes() if file.exists() else b""

    def get_archive(self, path):
        if not ARCHIVE_PATH.fullmatch(path):
            raise ValueError("SEC 原文路径格式错误")
        return self._archive_file(path, MAX_ARCHIVE_BYTES)

    def get_instance(self, path):
        if not INSTANCE_PATH.fullmatch(path):
            raise ValueError("SEC XBRL 实例路径格式错误")
        return self._archive_file(path, MAX_INSTANCE_BYTES)

    def _archive_file(self, path, max_bytes):
        _, accession, name = path.rsplit("/", 2)
        with (self.directory / "archive" / accession / name).open("rb") as file:
            raw = file.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise ValueError(f"SEC 原文样本超出大小限制：{path}")
        return raw


def filing_rows(data, *, cik, source):
    required = ("accessionNumber", "form", "filingDate", "reportDate")
    count = len(data["accessionNumber"])
    columns = (*required, "acceptanceDateTime", "primaryDocument", "items")
    for field in columns:
        if field in data and (not isinstance(data[field], list) or len(data[field]) != count):
            raise ValueError(f"SEC 申报字段长度异常：{field}")
    items = data.get("items")
    for index in range(count):
        accession, form, filed, period_end = (data[key][index] for key in required)
        codes = set()
        if form in EARNINGS_FORMS and items is not None and isinstance(items[index], str):
            codes = {item.strip() for item in items[index].split(",")} & EVENT_ITEMS.keys()
        if form not in PERIODIC_FORMS and form not in PROXY_FORMS and not codes:
            continue
        if not ACCESSION.fullmatch(accession):
            raise ValueError("SEC 申报号格式错误")
        filed = iso_date(filed)
        # Only periodic reports cover a financial period; an 8-K reportDate is the event date.
        period_end = iso_date(period_end) if period_end and form in PERIODIC_FORMS else None
        timestamp = data.get("acceptanceDateTime")
        accepted = utc_stamp(timestamp[index], naive_zone=NEW_YORK) if timestamp and timestamp[index] else None
        archive = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}"
        documents = data.get("primaryDocument")
        primary = documents[index] if documents else ""
        if codes:
            document = f"{accession}-index.htm"
        else:
            document = primary if DOCUMENT.fullmatch(primary or "") else f"{accession}-index.html"
        yield {
            "accession": accession, "form": form, "filed": filed, "period_end": period_end,
            "accepted_at": accepted, "available_at": accepted or end_of_day(filed),
            "source": f"{archive}/{document}", "submissions_source": SEC + source,
            "items": ",".join(sorted(codes)),
        }


def period_kind(start, end):
    if not start:
        return "instant"
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    if days < 1:
        raise ValueError("SEC 财务区间结束日早于开始日")
    for label, minimum, maximum in [
        ("quarter", 75, 105), ("six_months", 155, 200),
        ("nine_months", 240, 295), ("annual", 350, 385),
    ]:
        if minimum <= days <= maximum:
            return label
    return "other_duration"


def decimal_text(value):
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise ValueError("SEC 财务观察必须是 JSON 数字")
    value = Decimal(value)
    if not value.is_finite() or abs(value.adjusted()) > 100:
        raise ValueError("SEC 财务观察超出支持的数字范围")
    if not value:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def observation_rows(data, filings, source, metrics):
    for taxonomy, concepts in data["facts"].items():
        if taxonomy not in TAXONOMIES:
            continue
        for tag, concept in concepts.items():
            if not TAG.fullmatch(tag):
                raise ValueError("SEC 原始标签格式不支持")
            for unit, observations in concept["units"].items():
                if not UNIT.fullmatch(unit):
                    raise ValueError("SEC 原始单位格式不支持")
                for observation in observations:
                    if observation["form"] not in PERIODIC_FORMS:
                        continue
                    accession = observation["accn"]
                    if accession not in filings:
                        metrics["skipped_unindexed_facts"] += 1
                        continue
                    filing = filings[accession]
                    if observation["form"] != filing["form"]:
                        raise ValueError(f"Company Facts 和 Submissions 的表单不一致：{accession}")
                    start = iso_date(observation["start"]) if "start" in observation else ""
                    end = iso_date(observation["end"])
                    filed = iso_date(observation["filed"])
                    available = filing["available_at"]
                    if filed > filing["filed"]:
                        available = max(available, end_of_day(filed))
                    yield {
                        "accession": accession, "taxonomy": taxonomy, "tag": tag, "unit": unit,
                        "start": start, "end": end, "kind": period_kind(start, end),
                        "value": decimal_text(observation["val"]), "fact_filed": filed,
                        "available_at": available, "source": SEC + source,
                    }


def insert(connection, table, fields, conflict="DO NOTHING"):
    # Table and field names are internal constants. All provider values are bound parameters.
    names = ", ".join(fields)
    placeholders = ", ".join("?" for _ in fields)
    return connection.execute(
        f"INSERT INTO {table} ({names}) VALUES ({placeholders}) ON CONFLICT {conflict}",
        tuple(fields.values()),
    ).rowcount


def sync(connection, client, cik, *, archive_since=None):
    cik = cik_number(cik)
    if archive_since:
        iso_date(archive_since)
    metadata_path = f"/submissions/CIK{cik}.json"
    facts_path = f"/api/xbrl/companyfacts/CIK{cik}.json"
    submissions = client.get(metadata_path)
    if cik_number(submissions["cik"]) != cik:
        raise ValueError("SEC Submissions 返回了不同发行人")
    filings = {}
    pages = 0
    if archive_since:
        for entry in submissions["filings"]["files"]:
            if iso_date(entry["filingTo"]) < archive_since:
                continue
            name = entry["name"]
            if not PAGE.fullmatch(name) or not name.startswith(f"CIK{cik}-"):
                raise ValueError("SEC 历史分页名称无效")
            path = "/submissions/" + name
            for filing in filing_rows(client.get(path), cik=cik, source=path):
                if filing["filed"] >= archive_since:
                    filings[filing["accession"]] = filing
            pages += 1
    for filing in filing_rows(submissions["filings"]["recent"], cik=cik, source=metadata_path):
        filings[filing["accession"]] = filing
    data = client.get(facts_path)
    if cik_number(data["cik"]) != cik:
        raise ValueError("SEC Company Facts 返回了不同发行人")
    fetched_at = now()
    metrics = dict(new_filings=0, new_observations=0, skipped_unindexed_facts=0)
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        company = connection.execute("SELECT dataset FROM company WHERE cik = ?", (cik,)).fetchone()
        if company and company["dataset"] != client.dataset:
            raise ValueError("同一 CIK 的离线样本与 SEC 正式数据需要使用不同数据库")
        insert(connection, "company", {
            "cik": cik, "name": submissions["name"], "tickers": canonical(submissions.get("tickers", [])),
            "exchanges": canonical(submissions.get("exchanges", [])), "sic": submissions.get("sic"),
            "dataset": client.dataset, "fetched_at": fetched_at,
        }, """(cik) DO UPDATE SET name=excluded.name, tickers=excluded.tickers,
               exchanges=excluded.exchanges, sic=excluded.sic, fetched_at=excluded.fetched_at
               WHERE excluded.fetched_at > company.fetched_at""")
        for filing in filings.values():
            added = insert(connection, "filing", {
                "cik": cik, **filing, "fetched_at": fetched_at,
            })
            metrics["new_filings"] += added
            if not added and filing["items"]:
                connection.execute(
                    "UPDATE filing SET items=? WHERE cik=? AND accession=? AND items=''",
                    (filing["items"], cik, filing["accession"]),
                )
        stored_filings = {item["accession"]: item for item in connection.execute(
            "SELECT * FROM filing WHERE cik = ?", (cik,),
        )}
        for observation in observation_rows(data, stored_filings, facts_path, metrics):
            # Filing accession remains immutable. Distinct contexts and conflicting values coexist.
            fields = {"cik": cik, **observation}
            metrics["new_observations"] += insert(connection, "observation", {
                "id": digest(fields), **fields, "fetched_at": fetched_at,
            })
        insert(connection, "sync_run", {"cik": cik, "fetched_at": fetched_at,
               "archive_since": archive_since, "pages": pages, **metrics})
    return {"cik": cik, "dataset": client.dataset, "fetched_at": fetched_at,
            "historical_pages": pages, "archive_since": archive_since, **metrics}
