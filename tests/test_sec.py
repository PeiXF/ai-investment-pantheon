import io
import json
import socket
import time
from email.utils import formatdate
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest

from pantheon.edgar import sec
from pantheon.storage.db import database
from pantheon.edgar.facts import facts_at, filings_at
from pantheon.edgar.sec import (
    COMPANY_TICKERS_PATH, COMPANY_TICKERS_URL, SecFixture, SecHTTP, SecRequestError, filing_rows,
    is_earnings_announcement, resolve_company, sync,
)

CIK = "9999999999"
EXAMPLES = Path(__file__).resolve().parents[1] / "tests/fixtures/sec"
TAG = "RevenueFromContractWithCustomerExcludingAssessedTax"


def test_incremental_pit_and_archive(tmp_path):
    with database(tmp_path / "test.sqlite3") as conn:
        initial = SecFixture(EXAMPLES / "initial")
        revised = SecFixture(EXAMPLES / "revised")
        first = sync(conn, initial, CIK)
        assert first["new_filings"] == 2
        assert first["skipped_unindexed_facts"] == 1
        retry = sync(conn, initial, CIK)
        assert retry["new_filings"] == retry["new_observations"] == 0
        archive = sync(conn, initial, CIK, archive_since="2023-01-01")
        assert (archive["historical_pages"], archive["new_filings"], archive["new_observations"]) == (1, 1, 1)
        assert filings_at(conn, CIK, "2023-02-16T20:00:00Z") == []
        assert len(filings_at(conn, CIK, "2023-02-16")) == 1
        base = facts_at(conn, CIK, "2024-08-19", tag=TAG)
        change = sync(conn, revised, CIK)
        assert change["new_filings"] == 4
        assert facts_at(conn, CIK, "2024-08-19", tag=TAG) == base
        assert len(filings_at(conn, CIK, "2024-08-20T20:14:59Z")) == 3
        cutoff = "2024-08-20T20:15:00Z"
        assert len(filings_at(conn, CIK, cutoff)) == 4
        q2 = [row for row in facts_at(conn, CIK, cutoff, tag=TAG) if row["end"] == "2024-06-30"]
        assert {(row["kind"], row["unit"], row["value"]) for row in q2} == {
            ("quarter", "USD", "195000000"), ("six_months", "USD", "395000000"),
            ("quarter", "EUR", "190000000"),
        }
        rows = facts_at(conn, CIK, cutoff, tag=TAG, unit="USD", all_versions=True)
        quarters = [row for row in rows if row["kind"] == "quarter"]
        assert [(row["form"], row["value"], row["latest"]) for row in quarters] == [
            ("10-Q/A", "195000000", True), ("10-Q", "205000000", False),
        ]
        assert quarters[0]["filing_source"].endswith("/sampleq2a.htm")
        assert quarters[0]["source"].startswith("https://data.sec.gov/")
        assert len(filings_at(conn, CIK, "2024-11-04")) == 7


def test_atomic_failure_and_retry(tmp_path):
    class BrokenFacts(SecFixture):
        def get(self, path):
            data = super().get(path)
            if "companyfacts" in path:
                data["facts"]["us-gaap"]["Assets"]["units"]["USD"][-1]["val"] = "unusable"
            return data

    with database(tmp_path / "test.sqlite3") as conn:
        sync(conn, SecFixture(EXAMPLES / "initial"), CIK)
        saved = facts_at(conn, CIK, "2024-12-31", all_versions=True)
        with pytest.raises(ValueError, match="必须是 JSON 数字"):
            sync(conn, BrokenFacts(EXAMPLES / "revised"), CIK)
        assert facts_at(conn, CIK, "2024-12-31", all_versions=True) == saved
        assert len(filings_at(conn, CIK, "2024-12-31")) == 2
        assert sync(conn, SecFixture(EXAMPLES / "revised"), CIK)["new_filings"] == 4


def test_conflicting_companyfacts_values_remain_visible(tmp_path):
    class Conflict(SecFixture):
        def get(self, path):
            data = super().get(path)
            if "companyfacts" in path:
                reports = data["facts"]["us-gaap"]["Assets"]["units"]["USD"]
                reports.append({**reports[-1], "val": 325000000})
            return data

    with database(tmp_path / "test.sqlite3") as conn:
        sync(conn, Conflict(EXAMPLES / "initial"), CIK)
        rows = [row for row in facts_at(conn, CIK, "2024-08-10", tag="Assets") if row["kind"] == "instant"
                and row["end"] == "2024-06-30"]
        assert {row["value"] for row in rows} == {"320000000", "325000000"}
        assert all(row["ambiguous"] for row in rows)


def test_earnings_announcement_is_visible_at_acceptance_without_becoming_financial_facts(tmp_path):
    with database(tmp_path / "test.sqlite3") as conn:
        revised = SecFixture(EXAMPLES / "revised")
        sync(conn, revised, CIK)
        before = "2024-10-30T20:14:59Z"
        accepted = "2024-10-30T20:15:00Z"
        assert all(row["form"] != "8-K" for row in filings_at(conn, CIK, before))
        events = [row for row in filings_at(conn, CIK, "2024-11-01") if row["form"] == "8-K"]
        [announcement] = [row for row in events if is_earnings_announcement(row)]
        [management] = [row for row in events if not is_earnings_announcement(row)]
        assert management["items"] == "5.02"
        assert filings_at(conn, CIK, accepted)[0] == announcement
        assert announcement["period_end"] is None
        assert announcement["source"].endswith("/9999999999-24-000005-index.htm")
        assert facts_at(conn, CIK, accepted, tag=TAG) == facts_at(conn, CIK, before, tag=TAG)
        quarter = [row for row in facts_at(conn, CIK, "2024-11-04", tag=TAG, all_versions=True)
                   if row["kind"] == "quarter" and row["end"] == "2024-09-30"]
        assert [(row["form"], row["value"]) for row in quarter] == [("10-Q", "212000000")]
        repeat = sync(conn, revised, CIK)
        assert repeat["new_filings"] == repeat["new_observations"] == 0


def test_earnings_amendment_requires_item_2_02():
    row = {
        "accessionNumber": ["9999999999-24-000005"], "form": ["8-K/A"],
        "filingDate": ["2024-10-30"], "reportDate": ["2024-10-29"],
    }
    source = "/submissions/CIK9999999999.json"
    assert list(filing_rows(row, cik=CIK, source=source)) == []
    [amendment] = filing_rows({**row, "items": ["2.02"]}, cik=CIK, source=source)
    assert amendment["form"] == "8-K/A" and amendment["period_end"] is None


def test_http_retries_and_identity():
    waits = []

    class FakeOpener:
        calls = 0

        def open(self, request, timeout):
            self.calls += 1
            assert request.full_url.startswith("https://data.sec.gov/")
            assert request.get_header("User-agent") == "Tests tests@example.invalid"
            assert timeout == 25
            if self.calls == 1:
                raise HTTPError(request.full_url, 429, "rate", {"Retry-After": "2"}, io.BytesIO())
            return io.BytesIO(json.dumps({"ok": True}).encode())

    opener = FakeOpener()
    client = SecHTTP("Tests tests@example.invalid", opener=opener, sleep=waits.append)
    assert client.get("/submissions/test.json") == {"ok": True}
    assert opener.calls == 2
    assert waits[0] == 2


class Scripted:
    """An opener that answers each request with the next scripted response or error."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), 0

    def open(self, request, timeout):
        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer)


def refusal(code, retry_after=None):
    headers = {"Retry-After": retry_after} if retry_after is not None else {}
    return HTTPError("https://data.sec.gov/x", code, "refused", headers, io.BytesIO())


@pytest.mark.parametrize("retry_after, low, high", [
    (9, 7, 10),        # an HTTP date nine seconds ahead: wait until then
    ("soon", 1, 1),    # unreadable: the usual backoff
])
def test_retry_after_may_be_a_date_and_an_unreadable_one_keeps_the_backoff(retry_after, low, high):
    if isinstance(retry_after, int):
        retry_after = formatdate(time.time() + retry_after, usegmt=True)
    waits = []
    opener = Scripted(refusal(503, retry_after), b'{"ok": true}')
    client = SecHTTP("Tests tests@example.invalid", opener=opener, sleep=waits.append)
    assert client.get("/submissions/test.json") == {"ok": True}
    assert opener.calls == 2 and low <= waits[0] <= high


def test_a_long_retry_after_a_forbidden_request_or_an_oversize_response_stop_at_once(monkeypatch):
    client = SecHTTP("Tests tests@example.invalid", opener=Scripted(refusal(429, "120")), sleep=lambda _: None)
    with pytest.raises(SecRequestError, match="要求等待 120 秒后再试"):
        client.get("/submissions/test.json")
    opener = Scripted(refusal(403))
    client = SecHTTP("Tests tests@example.invalid", opener=opener, sleep=lambda _: None)
    with pytest.raises(SecRequestError, match="HTTP 403，请核查 SEC 联系方式") as error:
        client.get("/submissions/test.json")
    assert error.value.category == "http" and opener.calls == 1

    monkeypatch.setattr(sec, "MAX_JSON_BYTES", 1024 * 1024)
    opener = Scripted(b" " * (1024 * 1024 + 1))
    client = SecHTTP("Tests tests@example.invalid", opener=opener, sleep=lambda _: None)
    with pytest.raises(ValueError, match="SEC 响应超过 1 MiB：/submissions/test.json"):
        client.get("/submissions/test.json")
    assert opener.calls == 1


@pytest.mark.parametrize("dns_errno, expected_calls", [(socket.EAI_NONAME, 1), (socket.EAI_AGAIN, 4)])
def test_dns_failure_reports_the_endpoint_and_only_retries_temporary_failures(dns_errno, expected_calls):
    class BrokenDNS:
        calls = 0

        def open(self, request, timeout):
            self.calls += 1
            raise URLError(socket.gaierror(dns_errno, "private proxy details"))

    opener = BrokenDNS()
    client = SecHTTP("Tests tests@example.invalid", opener=opener, sleep=lambda _: None)
    with pytest.raises(SecRequestError, match=r"DNS 解析失败.*www\.sec\.gov/files/company_tickers\.json") as exc:
        client.get(COMPANY_TICKERS_PATH)
    assert exc.value.category == "dns"
    assert "private proxy details" not in str(exc.value)
    assert opener.calls == expected_calls


def test_resolve_company_uses_sec_directory_and_preserves_ambiguity():
    rows = {
        "0": {"cik_str": 1045810, "ticker": "NVDA", "title": "NVIDIA CORP"},
        "1": {"cik_str": 1652044, "ticker": "GOOGL", "title": "Alphabet Inc."},
        "2": {"cik_str": 1652044, "ticker": "GOOG", "title": "Alphabet Inc."},
    }

    class DirectoryOpener:
        def open(self, request, timeout):
            assert request.full_url == COMPANY_TICKERS_URL
            assert request.get_header("User-agent") == "Tests tests@example.invalid"
            return io.BytesIO(json.dumps(rows).encode())

    client = SecHTTP("Tests tests@example.invalid", opener=DirectoryOpener(), sleep=lambda _: None)
    expected = [{"cik": "0001045810", "ticker": "NVDA", "name": "NVIDIA CORP"}]
    for query in ("nvda", "NVIDIA", "1045810"):
        result = resolve_company(client, query)
        assert result["status"] == "resolved" and result["matches"] == expected
    ambiguous = resolve_company(client, "Alphabet")
    assert ambiguous["status"] == "ambiguous" and ambiguous["total_matches"] == 2
    assert resolve_company(client, "NONE")["status"] == "not_found"
