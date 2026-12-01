import io
import json
from pathlib import Path

import pytest

from pantheon.storage.db import database
from pantheon.edgar.facts import filings_at
from pantheon.edgar.filing_text import PROFILE_LIMITS, cached_excerpts, excerpt_bytes, fetch_filing_text
from pantheon.edgar.sec import SecFixture, SecHTTP, sync


CIK = "9999999999"
FIXTURES = Path(__file__).parent / "fixtures" / "sec" / "revised"
EARNINGS = "9999999999-24-000005"
MANAGEMENT = "9999999999-24-000006"
BEFORE_EARNINGS = "2024-10-30T20:14:59Z"
AFTER = "2024-11-01"
ARCHIVE = f"/Archives/edgar/data/{CIK}/{EARNINGS.replace('-', '')}"

PERIODIC = b"""<h2 id="business">Business Overview</h2>
<p>Our products and services are designed to let customers keep production processes running.</p>
<h2 id="risk">Item 1A. Risk Factors</h2>
<p>Competition increased as customers investigated competing platforms despite switching costs.</p>
<h2 id="cash">Management's Discussion and Analysis</h2>
<p>Operating activities used cash as receivables and inventory increased working capital requirements.</p>
<h2 id="note">Note 7. Commitments and Contingencies</h2>
<p>Purchase commitments and operating lease payments increased through the next fiscal year.</p>
<div style="display: none;"><div>customers Hidden text must never become evidence.</div></div>
<ix:header><ix:hidden>Undisclosed cost of capital is hidden here.</ix:hidden></ix:header>
"""
EXHIBIT = b"""<h2 id="results">Financial Highlights</h2>
<p>Revenue increased 25% from the comparable quarter and gross margin declined.</p>
<table><tr><td><div>Operating income</div></td><td>17.5</td><td>15.2</td></tr></table>
"""


class TextFixture(SecFixture):
    annual = PERIODIC

    def __init__(self):
        super().__init__(FIXTURES)
        self.requests = []
        self.has_exhibit = True

    def get_archive(self, path):
        self.requests.append(path)
        name = path.rsplit("/", 1)[1]
        if name == f"{EARNINGS}-index.htm":
            return f"""<table><tr><td>1</td><td>Primary</td><td>
                 <a href="/ix?doc={ARCHIVE}/sampleearnings.htm">View</a></td><td>8-K</td></tr>
                 <tr><td>2</td><td>Unrelated</td><td>
                 <a href="https://other.example/exhibit.htm">Wrong host</a>
                 <a href="../wrong/exhibit.htm">Wrong filing</a></td><td>EX-99.1</td></tr>
                 <tr><td>3</td><td>Results</td><td><a href="earnings-release.htm">Press release</a></td>
                 <td>EX-99.1</td></tr></table>""".encode()
        if name == f"{MANAGEMENT}-index.htm":
            return b"""<table><tr><td>1</td><td>Primary</td><td><a href="sampleother.htm">View</a></td>
                   <td>8-K</td></tr></table>"""
        if name == "sampleearnings.htm":
            return b"<p>Item 2.02. Results of Operations and Financial Condition for the third quarter.</p>"
        if name == "earnings-release.htm" and self.has_exhibit:
            return EXHIBIT
        if name == "sampleother.htm":
            return b"<p>Item 5.02. The board announced an interim chief financial officer appointment.</p>"
        if name == "sample2023.htm":
            return self.annual
        if name == "sampleq2a.htm":
            return PERIODIC
        raise FileNotFoundError(f"Unavailable: {name}")


def test_caches_point_in_time_primary_exhibit_and_mode_specific_excerpts(tmp_path):
    fixture = TextFixture()
    with database(tmp_path / "text.sqlite3") as connection:
        sync(connection, fixture, CIK)
        earlier = fetch_filing_text(connection, fixture, CIK, BEFORE_EARNINGS, "financial", accessions=(EARNINGS,))
        assert earlier["unavailable"] == [{"accession": EARNINGS, "reason": "截止时点无已入库申报"}]
        assert not any(EARNINGS.replace("-", "") in path for path in fixture.requests)
        after = fetch_filing_text(connection, fixture, CIK, AFTER, "full", accessions=(MANAGEMENT,))
        assert after["unavailable"] == []
        assert after["sources"][0]["source"].endswith("/sampleother.htm")
        assert any(source["source"].endswith("/earnings-release.htm") for source in after["sources"])
        assert fixture.requests.count(ARCHIVE + "/earnings-release.htm") == 1
        assert not any("wrong" in path or "other.example" in path for path in fixture.requests)

        visible = filings_at(connection, CIK, AFTER)
        full = cached_excerpts(connection, CIK, visible, "full", accessions=(MANAGEMENT,))
        assert full == cached_excerpts(connection, CIK, visible, "full", accessions=(MANAGEMENT,))
        assert full[0]["accession"] == MANAGEMENT
        exhibit = next(row for row in full if "Revenue increased 25%" in row["text"])
        assert exhibit["source"].endswith("/earnings-release.htm#results")
        assert exhibit["label"] == "业绩附件" and exhibit["available_at"].startswith("2024-10-30T20:15:00")
        assert len(exhibit["document_sha256"]) == 64
        assert all(row["id"].startswith("T-") and "Hidden text" not in row["text"] for row in full)
        screen = cached_excerpts(connection, CIK, visible, "screen")
        moat = cached_excerpts(connection, CIK, visible, "moat")
        financial = cached_excerpts(connection, CIK, visible, "financial")
        assert screen != moat != financial
        assert any("switching costs" in row["text"] for row in moat)
        assert any("working capital" in row["text"] for row in financial)
        assert all(row["accession"] != EARNINGS for row in
                   cached_excerpts(connection, CIK, filings_at(connection, CIK, BEFORE_EARNINGS), "full"))
        requests = list(fixture.requests)
        assert fetch_filing_text(connection, fixture, CIK, AFTER, "full", accessions=(MANAGEMENT,)) == after
        assert fixture.requests == requests


def test_recovers_missing_exhibit_without_refetching_cached_primary(tmp_path):
    fixture = TextFixture()
    fixture.has_exhibit = False
    with database(tmp_path / "partial.sqlite3") as connection:
        sync(connection, fixture, CIK)
        partial = fetch_filing_text(connection, fixture, CIK, AFTER, "full")
        assert [item["document"] for item in partial["unavailable"]] == ["exhibit"]
        assert any(source["source"].endswith("/sampleearnings.htm") for source in partial["sources"])
        fixture.has_exhibit = True
        complete = fetch_filing_text(connection, fixture, CIK, AFTER, "full")
        assert complete["unavailable"] == []
        assert fixture.requests.count(ARCHIVE + "/sampleearnings.htm") == 1
        assert fixture.requests.count(ARCHIVE + "/earnings-release.htm") == 2


@pytest.mark.parametrize("mode", ["screen", "moat", "full"])
def test_business_profiles_keep_annual_payer_repeat_and_breakage_with_other_filings(tmp_path, mode):
    limit = PROFILE_LIMITS[mode][1]
    fixture = TextFixture()
    fixture.annual = PERIODIC + b"""
<h2 id="company">Item 1. Business</h2>
<p>Our direct customers include equipment manufacturers. We sell to them through channel partners.</p>
<p>The installed base has recurring renewal fees for maintaining certified production workflows.</p>
<h2 id="customer-risk">Item 1A. Risk Factors</h2>
<p>Competition may increase among competitors with patents, lower pricing and broader market share.</p>
<p>Competitors with distributor agreements can compete for proprietary products. Competition may intensify.</p>
<p>Customers can cancel a purchase order with no penalty and develop their own equipment.</p>
"""
    with database(tmp_path / "annual.sqlite3") as connection:
        sync(connection, fixture, CIK)
        fetch_filing_text(connection, fixture, CIK, AFTER, "full", accessions=(MANAGEMENT,))
        passages = cached_excerpts(connection, CIK, filings_at(connection, CIK, AFTER), mode,
                                   accessions=(MANAGEMENT,) if mode == "full" else ())

    assert len(passages) <= limit
    if mode == "full":
        assert passages[0]["accession"] == MANAGEMENT
        assert any(row["accession"] == EARNINGS and row["label"] == "业绩附件" for row in passages)
        assert any(row["form"] == "10-Q/A" for row in passages)
    annual = [row for row in passages if row["form"] == "10-K"]
    assert any("direct customers include equipment" in row["text"] for row in annual)
    assert any("recurring renewal fees" in row["text"] for row in annual)
    assert any("cancel a purchase order with no penalty" in row["text"] for row in annual)


def test_archive_http_rejects_non_archive_path_and_preserves_response_bytes():
    class ArchiveOpener:
        def open(self, request, timeout):
            assert request.full_url == "https://www.sec.gov" + ARCHIVE + "/earnings-release.htm"
            assert request.get_header("User-agent") == "Tests tests@example.invalid"
            return io.BytesIO(EXHIBIT)

    client = SecHTTP("Tests tests@example.invalid", opener=ArchiveOpener(), sleep=lambda _: None)
    assert client.get_archive(ARCHIVE + "/earnings-release.htm") == EXHIBIT
    with pytest.raises(ValueError, match="路径格式"):
        client.get_archive(ARCHIVE + "/../earnings-release.htm")


TOPIC_WORDS = ("competition and switching costs", "operating activities and working capital", "purchase obligation",
               "gross margin and revenue", "repurchase and cash dividends", "customers and products and services")


def long_annual(count):
    paragraphs = "".join(
        f"<p>Paragraph {index} covers {TOPIC_WORDS[index % len(TOPIC_WORDS)]} for factory line {index} "
        f"with enough distinct wording to stand as its own block of filing text.</p>"
        for index in range(count)
    )
    return PERIODIC + f'<h2 id="company">Item 1. Business</h2>{paragraphs}'.encode()


def test_full_mode_fills_more_passages_within_count_and_byte_budget(tmp_path):
    fixture = TextFixture()
    fixture.annual = long_annual(60)
    with database(tmp_path / "budget.sqlite3") as connection:
        sync(connection, fixture, CIK)
        fetch_filing_text(connection, fixture, CIK, AFTER, "full")
        visible = filings_at(connection, CIK, AFTER)
        unbounded = cached_excerpts(connection, CIK, visible, "full")
        budget = sum(map(excerpt_bytes, unbounded[:9])) + excerpt_bytes(unbounded[9]) // 2
        bounded = cached_excerpts(connection, CIK, visible, "full", max_bytes=budget)
        modes = {mode: {row["id"] for row in cached_excerpts(connection, CIK, visible, mode)}
                 for mode in ("screen", "moat", "financial")}

    assert 12 < len(unbounded) <= PROFILE_LIMITS["full"][1]
    assert bounded == unbounded[:9] and sum(map(excerpt_bytes, bounded)) <= budget
    assert len({frozenset(ids) for ids in modes.values()}) == 3


CONCENTRATION = "Sales to our largest customer, a contract manufacturer, accounted for 14% of total revenue in 2023."
CONCENTRATION_TABLE = "<table><tr><td>Largest customer accounted for</td><td>14% of total revenue</td></tr></table>"


def buried_concentration():
    filler = "".join(
        f"<p>Paragraph {index}: our products and services help customers keep operations running, and revenue "
        f"depends on the markets for factory line {index}.</p>" for index in range(40)
    )
    return PERIODIC + (f'<h2 id="company">Item 1. Business</h2>{filler[:len(filler) // 2]}<p>{CONCENTRATION}</p>'
                       f'{filler[len(filler) // 2:]}{CONCENTRATION_TABLE}'
                       '<h2 id="segments">Note 12. Segment Information</h2>'
                       '<p>We have two reportable segments and the chief operating decision maker reviews each.</p>'
                       '<p>Remaining performance obligation from multi-year support contracts grew.</p>'
                       '<p>Stock-based compensation expense rose as restricted stock units vested.</p>').encode()


@pytest.mark.parametrize("mode", ["screen", "moat", "financial", "full"])
def test_focus_topics_reach_passages_and_skip_table_rows(tmp_path, mode):
    fixture = TextFixture()
    fixture.annual = buried_concentration()
    with database(tmp_path / "focus.sqlite3") as connection:
        sync(connection, fixture, CIK)
        fetch_filing_text(connection, fixture, CIK, AFTER, "full")
        passages = cached_excerpts(connection, CIK, filings_at(connection, CIK, AFTER), mode)

    texts = [row["text"] for row in passages]
    assert (CONCENTRATION in texts) == (mode != "financial")
    assert not any(" | " in text and "14% of total revenue" in text for text in texts)
    expected = {"screen": (), "moat": ("reportable segments",),
                "financial": ("reportable segments", "Remaining performance obligation", "Stock-based compensation"),
                "full": ("reportable segments", "Remaining performance obligation", "Stock-based compensation")}[mode]
    assert all(any(phrase in text for text in texts) for phrase in expected)


KEY_SENTENCE = "Our two largest distributors together accounted for 31% of net revenue in fiscal 2023."


def long_paragraph():
    lead = "Distribution partners stock our controllers in regional warehouses for rapid delivery. "
    text = lead * 9 + KEY_SENTENCE + " " + "They also provide first-line technical support to plant engineers. " * 8
    assert text.index(KEY_SENTENCE) < 850 < text.index(KEY_SENTENCE) + len(KEY_SENTENCE) and len(text) > 1200
    return text


def test_long_paragraphs_split_at_sentence_ends_and_keep_key_sentence_whole():
    from pantheon.edgar.filing_text import MAX_BLOCK_LENGTH, blocks_from, split_point

    blocks = blocks_from(f"<p>{long_paragraph()}</p>".encode(), "sample.htm")
    assert len(blocks) == 2 and all(len(row["text"]) <= MAX_BLOCK_LENGTH for row in blocks)
    assert any(KEY_SENTENCE in row["text"] for row in blocks)
    assert blocks[0]["text"].endswith(".") and [row["locator"] for row in blocks] == ["段落 1.1", "段落 1.2"]
    assert split_point("Revenue from U.S. Steel rose; " + "x" * 30, 40) == 29
    assert split_point("word " * 20, 40) == 39


def test_old_cache_stays_readable_and_refresh_reparses(tmp_path):
    fixture = TextFixture()
    fixture.annual = f"<h2>Item 1. Business</h2><p>{long_paragraph()}</p>".encode()
    with database(tmp_path / "refresh.sqlite3") as connection:
        sync(connection, fixture, CIK)
        first = fetch_filing_text(connection, fixture, CIK, AFTER, "screen")
        assert {row["parser_version"] for row in first["sources"]} == {2}
        annual = "9999999999-24-000001"
        row = connection.execute("SELECT documents FROM filing_text WHERE accession=?", (annual,)).fetchone()
        documents = json.loads(row["documents"])
        # Rewrite the annual cache as a version 1 document split at 850 characters.
        documents["primary"].pop("parser_version")
        documents["primary"]["blocks"] = [{"text": "Legacy block split mid-sentence before our two largest distri",
                                           "anchor": "", "section": "Item 1. Business", "locator": "段落 1.1"}]
        with connection:
            connection.execute("UPDATE filing_text SET documents=? WHERE accession=?", (json.dumps(documents), annual))
        requests = len(fixture.requests)
        cached = fetch_filing_text(connection, fixture, CIK, AFTER, "screen")
        assert len(fixture.requests) == requests
        assert next(item for item in cached["sources"] if item["accession"] == annual)["parser_version"] == 1
        legacy = cached_excerpts(connection, CIK, filings_at(connection, CIK, AFTER), "screen")
        assert any(row["text"].startswith("Legacy block") for row in legacy)

        refreshed = fetch_filing_text(connection, fixture, CIK, AFTER, "screen", refresh=True)
        assert len(fixture.requests) > requests and {row["parser_version"] for row in refreshed["sources"]} == {2}
        current = cached_excerpts(connection, CIK, filings_at(connection, CIK, AFTER), "screen")
        assert any(KEY_SENTENCE in row["text"] for row in current)
        assert not any(row["text"].startswith("Legacy block") for row in current)


def test_concentration_ranks_customer_sentences_above_accounting_method_prose():
    from pantheon.edgar.filing_text import topic_blocks

    def block(text):
        return {"text": text, "section": "Note 1. Summary of Significant Accounting Policies", "anchor": "", "locator": text[:8]}

    blocks = [block("Investments in marketable debt securities are classified and accounted for as available-for-sale."),
              block("Equity securities not accounted for under the equity method are recorded at fair value."),
              block("No customer represented 10% or more of total revenue during the years presented.")]
    assert topic_blocks(blocks, "concentration")[0]["text"].startswith("No customer represented")


@pytest.mark.parametrize(("body", "scope"), [
    (b"This Amendment is being filed solely to provide Part III information about executive compensation.",
     "part_iii_only"),
    (b"This Amendment is being filed solely to amend Part III and restate the consolidated financial statements.",
     "substantive"),
    (b"This Amendment includes an update to the revenue disclosure for the most recent fiscal year.", "unclassified"),
])
def test_late_annual_amendment_keeps_original_and_newer_quarter_point_in_time(tmp_path, body, scope):
    original, quarter, amendment = (f"9999999999-24-{serial:06d}" for serial in (1, 4, 7))
    name = "updated-annual.htm"
    before, after = "2024-11-05", "2024-11-08"

    class AmendmentFixture(TextFixture):
        def get_archive(self, path):
            if path.endswith(f"/{name}"):
                self.requests.append(path)
                return b"<p>" + body + b"</p>"
            if path.endswith("/sampleq3.htm"):
                self.requests.append(path)
                return b"<p>Operating activities generated cash during the latest reporting quarter.</p>"
            return super().get_archive(path)

    fixture = AmendmentFixture()
    source = f"https://www.sec.gov/Archives/edgar/data/{CIK}/{amendment.replace('-', '')}/{name}"
    with database(tmp_path / "late-amendment.sqlite3") as connection:
        sync(connection, fixture, CIK)
        with connection:
            connection.execute(
                """INSERT INTO filing (cik, accession, form, filed, period_end, accepted_at, available_at,
                                       source, submissions_source, fetched_at)
                   SELECT cik, ?, '10-K/A', '2024-11-06', period_end, ?, ?, ?, submissions_source, fetched_at
                   FROM filing WHERE cik=? AND accession=?""",
                (amendment, "2024-11-06T15:00:00+00:00", "2024-11-06T15:00:00+00:00", source, CIK, original),
            )
        early = fetch_filing_text(connection, fixture, CIK, before, "full", accessions=(amendment,))
        assert amendment not in {item["accession"] for item in early["sources"]}
        assert not any(request.endswith(f"/{name}") for request in fixture.requests)

        current = fetch_filing_text(connection, fixture, CIK, after, "full")
        assert current["annual_amendments"] == {amendment: scope}
        assert {original, quarter} <= {item["accession"] for item in current["sources"]}
        visible = filings_at(connection, CIK, after)
        passages = cached_excerpts(connection, CIK, visible, "full")
        assert {original, quarter} <= {item["accession"] for item in passages}
        assert (amendment in {item["accession"] for item in passages}) is (scope != "part_iii_only")
        explicit = cached_excerpts(connection, CIK, visible, "full", accessions=(amendment,))
        assert explicit[0]["accession"] == amendment and body.decode() in explicit[0]["text"]
        assert fetch_filing_text(connection, fixture, CIK, after, "full") == current


def test_prior_year_amendment_does_not_replace_newer_annual_with_earlier_filing_date():
    from pantheon.edgar.filing_text import select_filings

    older = {"accession": "A", "form": "10-K/A", "period_end": "2023-12-31", "available_at": "2025-05-01"}
    current = {"accession": "O", "form": "10-K", "period_end": "2024-12-31", "available_at": "2025-01-29"}
    assert select_filings([older, current], "full", ()) == [current]
    assert select_filings([older, current], "full", ("A",)) == [older, current]
