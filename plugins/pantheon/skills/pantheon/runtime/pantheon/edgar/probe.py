"""Live checks behind `doctor --check-sec`: every SEC endpoint the project reads answers, and still parses.

Each check sends one request and reads the answer with the same parser research uses, so a check fails either
because the request failed (network, DNS, proxy, TLS, HTTP status such as 403 or 429; the category says which) or
because SEC changed the format (category `format`). One large, long-standing filer serves as the sample.
"""

from collections import Counter
from urllib.parse import urlsplit

from .industry import frame_path, frame_rows, listing_path, parse_listing
from .sec import SecRequestError, cik_number, filing_rows, observation_rows, resolve_company

SAMPLE_CIK = "0000320193"
SAMPLE_SIC = "3571"
SAMPLE_FRAME = ("Revenues", "CY2023")
WWW, DATA = "www.sec.gov", "data.sec.gov"


class FormatChanged(ValueError):
    """SEC answered, but not in the shape the project's parsers read."""


def _company_directory(client, found):
    result = resolve_company(client, SAMPLE_CIK)
    if result["status"] != "resolved":
        raise FormatChanged("公司目录里找不到样本发行人")
    return {"sample": result["matches"][0]["name"]}


def _submissions(client, found):
    path = f"/submissions/CIK{SAMPLE_CIK}.json"
    data = client.get(path)
    if cik_number(data["cik"]) != SAMPLE_CIK:
        raise FormatChanged("申报列表返回了不同发行人")
    filings = {row["accession"]: row for row in filing_rows(data["filings"]["recent"], cik=SAMPLE_CIK, source=path)}
    annual = sorted((row for row in filings.values() if row["form"] == "10-K"), key=lambda row: row["filed"])
    if not annual:
        raise FormatChanged("申报列表里没有年报")
    found["filings"], found["document"] = filings, urlsplit(annual[-1]["source"]).path
    return {"filings": len(filings), "latest_annual": annual[-1]["accession"]}


def _company_facts(client, found):
    if "filings" not in found:
        return None
    path = f"/api/xbrl/companyfacts/CIK{SAMPLE_CIK}.json"
    data = client.get(path)
    if cik_number(data["cik"]) != SAMPLE_CIK:
        raise FormatChanged("XBRL 财务数据返回了不同发行人")
    observations = sum(1 for _ in observation_rows(data, found["filings"], path, Counter()))
    if not observations:
        raise FormatChanged("XBRL 财务数据没有解析出定期报告数值")
    return {"observations": observations}


def _filing_document(client, found):
    if "document" not in found:
        return None
    raw = client.get_archive(found["document"])
    if not raw.strip():
        raise FormatChanged("年报正文为空")
    return {"document": found["document"], "bytes": len(raw)}


def _sic_listing(client, found):
    companies = parse_listing(client.get_listing(listing_path(SAMPLE_SIC)))
    if not companies:
        raise FormatChanged("同 SIC 公司名单没有解析出公司")
    return {"sic": SAMPLE_SIC, "companies": len(companies), "named": sum(1 for row in companies if row["name"])}


def _frames(client, found):
    rows = frame_rows(client.get(frame_path(*SAMPLE_FRAME)))
    if not rows:
        raise FormatChanged("XBRL frames 没有解析出公司数值")
    return {"frame": "/".join(SAMPLE_FRAME), "companies": len(rows)}


CHECKS = (
    ("company_directory", WWW, "公司目录（resolve）", _company_directory),
    ("submissions", DATA, "申报列表（sync）", _submissions),
    ("company_facts", DATA, "XBRL 财务数据（sync）", _company_facts),
    ("filing_document", WWW, "申报正文（filing-text、研究准备）", _filing_document),
    ("sic_listing", WWW, "同 SIC 公司名单（peers-save）", _sic_listing),
    ("frames", DATA, "XBRL frames 年收入（peers-save）", _frames),
)


def check(client):
    """One entry per endpoint: status ok, failed (with category and message) or skipped (an earlier check failed)."""
    found, results = {}, {}
    for name, host, used_by, run in CHECKS:
        entry = {"host": host, "used_by": used_by}
        try:
            detail = run(client, found)
        except SecRequestError as error:
            entry |= {"status": "failed", "category": error.category, "message": str(error)}
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as error:
            detail = str(error) if isinstance(error, ValueError) else f"缺少或无法读取字段 {error!r}"
            entry |= {"status": "failed", "category": "format", "message": f"SEC 返回格式与项目解析代码不符：{detail}"}
        else:
            entry |= ({"status": "skipped", "message": "申报列表检查未通过，无法继续"} if detail is None
                      else {"status": "ok", **detail})
        results[name] = entry
    return results
