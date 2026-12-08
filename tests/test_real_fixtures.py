import io
import json
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError

import pytest

from acceptance.real_fixtures import TARGETS, check, derived, derived_summary, fetch, read_manifest, write_manifest


CIK = "9999999999"
SEC = Path(__file__).parent / "fixtures" / "sec" / "revised"
ARCHIVE = f"https://www.sec.gov/Archives/edgar/data/{CIK}"
EARNINGS = "999999999924000005"
FILLER = "".join(f"<p>Paragraph {index} describes factory controller installation and field service routines.</p>"
                 for index in range(40))
ANNUAL = f"""<h2 id="business">Item 1. Business</h2>{FILLER}
<p>Sales to our largest distributor accounted for 14% of total revenue in fiscal 2023.</p>
<p>We have two reportable segments: controllers and services.</p>
<table><tr><td>Customer A</td><td>14%</td></tr></table>
<p>Remaining performance obligations were concentrated in multi-year support contracts.</p>
""".encode()
INSTANCE = b"""<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi"
  xmlns:us-gaap="http://fasb.org/us-gaap/2023" xmlns:fctn="http://fictional.example/2023">
  <xbrli:context id="seg"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">9999999999</xbrli:identifier>
    <xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementBusinessSegmentsAxis">fctn:ControllersMember
    </xbrldi:explicitMember></xbrli:segment></xbrli:entity>
    <xbrli:period><xbrli:startDate>2023-01-01</xbrli:startDate><xbrli:endDate>2023-12-31</xbrli:endDate></xbrli:period>
  </xbrli:context>
  <xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
  <us-gaap:Revenues contextRef="seg" unitRef="usd" decimals="-6">600000000</us-gaap:Revenues>
</xbrli:xbrl>"""
DOCUMENTS = {
    f"{ARCHIVE}/999999999924000001/sample2023.htm": ANNUAL,
    f"{ARCHIVE}/999999999924000001/sample2023_htm.xml": INSTANCE,
    f"{ARCHIVE}/999999999924000004/sampleq3.htm":
        b"<h2>Management's Discussion and Analysis</h2><p>Operating activities and working capital improved.</p>",
    f"{ARCHIVE}/{EARNINGS}/9999999999-24-000005-index.htm":
        b"""<table><tr><td>1</td><td>Form</td><td><a href="sampleearnings.htm">8-K</a></td><td>8-K</td></tr>
        <tr><td>2</td><td>Release</td><td><a href="release.htm">Release</a></td><td>EX-99.1</td></tr></table>""",
    f"{ARCHIVE}/{EARNINGS}/sampleearnings.htm": b"<p>Item 2.02. Results of Operations and Financial Condition.</p>",
    f"{ARCHIVE}/{EARNINGS}/release.htm": b"<h2>Financial Highlights</h2><p>Revenue increased and gross margin held.</p>",
}


class Opener:
    def __init__(self):
        self.urls = []

    def open(self, request, timeout):
        url = request.full_url
        self.urls.append(url)
        if url.startswith("https://data.sec.gov/"):
            name = url.rsplit("/", 1)[1]
            path = SEC / "companyfacts" / name if "/companyfacts/" in url else SEC / name
            return io.BytesIO(path.read_bytes())
        if url in DOCUMENTS:
            return io.BytesIO(DOCUMENTS[url])
        raise HTTPError(url, 404, "Not Found", Message(), None)


@pytest.fixture
def recorded(tmp_path):
    manifest = tmp_path / "real-fixtures.json"
    manifest.write_text(json.dumps({"companies": [
        {"ticker": "FCTN", "cik": CIK, "as_of": "2024-11-05", "profile": "合成样本"},
    ]}), encoding="utf-8")
    store = tmp_path / "store"
    opener = Opener()
    result = fetch(manifest, store, user_agent="Tests tests@example.invalid",
                   transport={"opener": opener, "sleep": lambda _: None})
    return manifest, store, opener, result


def test_fetch_records_hashes_outside_the_manifest_and_reuses_stored_files(recorded):
    manifest, store, opener, result = recorded
    assert result["companies"][0]["status"] == "ok"
    files = read_manifest(manifest)["files"]
    assert f"/submissions/CIK{CIK}.json" in files and f"/api/xbrl/companyfacts/CIK{CIK}.json" in files
    stored = [entry for entry in files.values() if "sha256" in entry]
    assert all((store / entry["sha256"]).is_file() and len(entry["sha256"]) == 64 for entry in stored)
    assert all(entry["status"] == 404 for entry in files.values() if "sha256" not in entry)
    assert f"/Archives/edgar/data/{CIK}/999999999924000001/sample2023.htm" in files
    requests = len(opener.urls)
    again = fetch(manifest, store, user_agent="Tests tests@example.invalid",
                  transport={"opener": opener, "sleep": lambda _: None})
    assert again["companies"][0]["downloaded"] == 0 and len(opener.urls) == requests


def test_check_replays_offline_and_measures_passages_targets_and_coverage(recorded):
    manifest, store, _, _ = recorded
    report = check(manifest, store)
    company = report["companies"][0]
    assert company["status"] == "ok" and "missing_files" not in company
    assert company["targets_present"] == {"concentration": 1, "segments": 1, "backlog": 1}
    assert "largest distributor accounted for 14%" in company["target_examples"]["concentration"]
    for mode, row in company["modes"].items():
        assert row["passages"] >= 1 and row["passage_bytes"] > 0
        assert row["prepare"]["status"] == "ready" and row["prepare"]["pages"] >= 1, mode
    assert company["screen"]["roic_pct"]["status"] in {"ok", "missing", "noncomparable"}
    recall = report["summary"]["target_recall"]["concentration"]["full"]
    assert recall["disclosed"] == 1 and recall["selected"] + len(recall["missed"]) == 1
    assert company["segment_facts"]["annual_segment_revenue"] == 1
    assert report["summary"]["segment_revenue"] == {"disclosed": 1, "covered": 1, "missed": []}
    # The quarterly report has no instance; the recorded 404s replay as a definitive miss, not a gap.
    assert {row["status"] for row in company["dimensions"]["sources"]} == {"loaded", "absent"}
    # The full research's safety and growth records are measured too, as a reader would see them.
    assert company["safety"]["earnings_stability"] == {"status": "missing", "code": "insufficient_history"}
    assert company["growth"]["operating_margin"]["label"] == "增长·营业利润率"
    assert report["summary"]["safety"]["dividend_record"] == {
        "partial": 1, "codes": {"no_dividend_reported": 1}, "reference": {}}
    assert set(report["summary"]["growth"]) == set(company["growth"])


def test_check_reports_tampered_and_unrecorded_files(recorded):
    manifest, store, _, _ = recorded
    data = json.loads(manifest.read_text())
    annual = f"/Archives/edgar/data/{CIK}/999999999924000001/sample2023.htm"
    (store / data["files"][annual]["sha256"]).write_bytes(b"<p>Altered after download.</p>")
    company = check(manifest, store)["companies"][0]
    assert any("校验失败" in item.get("reason", "") for mode in company["modes"].values() for item in mode["unavailable"])

    del data["files"][f"/api/xbrl/companyfacts/CIK{CIK}.json"]
    manifest.write_text(json.dumps(data), encoding="utf-8")
    company = check(manifest, store)["companies"][0]
    assert company["status"] == "failed" and company["missing_files"] == [f"/api/xbrl/companyfacts/CIK{CIK}.json"]


def test_short_coverage_is_counted_apart_from_a_failed_reference():
    first = derived({
        "safety": [{"metric": "earnings_stability", "status": "ok", "code": "calculated", "meets_reference": None},
                   {"metric": "current_ratio", "status": "ok", "code": "calculated", "meets_reference": False},
                   {"metric": "ncav", "status": "missing", "code": "missing_inputs"}],
        "growth": [{"metric": "operating_margin", "status": "ok", "code": "calculated", "label": "增长·税前利润率"}],
    })
    second = derived({
        "safety": [{"metric": "earnings_stability", "status": "ok", "code": "calculated", "meets_reference": True}],
        "growth": [{"metric": "operating_margin", "status": "ok", "code": "calculated", "label": "增长·营业利润率"}],
    })
    measured = [dict(zip(("safety", "growth"), first)), dict(zip(("safety", "growth"), second))]
    safety = derived_summary(measured, "safety")
    assert safety["earnings_stability"] == {"ok": 2, "codes": {"calculated": 2},
                                            "reference": {"met": 1, "not_comparable": 1}}
    assert safety["current_ratio"]["reference"] == {"not_met": 1}
    assert safety["ncav"] == {"missing": 1, "codes": {"missing_inputs": 1}, "reference": {}}
    assert derived_summary(measured, "growth")["operating_margin"]["labels"] == sorted(["增长·营业利润率", "增长·税前利润率"])


def test_target_detectors_skip_table_rows():
    assert TARGETS["concentration"].search("No single customer accounted for 10% or more of net sales.")
    assert TARGETS["concentration"].search("Customer A represented 12 percent of our revenue.")
    assert not TARGETS["concentration"].search("Our customers value reliability.")


def test_manifest_writes_keep_recording_into_the_same_files_dict(tmp_path):
    path = tmp_path / "manifest.json"
    manifest = {"companies": [], "files": {"/b": {"sha256": "2"}}}
    files = manifest["files"]
    write_manifest(path, manifest)
    files["/a"] = {"sha256": "1"}
    write_manifest(path, manifest)
    assert list(json.loads(path.read_text())["files"]) == ["/a", "/b"] and manifest["files"] is files
