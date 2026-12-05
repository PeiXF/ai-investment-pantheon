"""Marks: the cycle position (P-), joining the committee only on the evidence he requires, and his three sections."""

import pytest

from acceptance.blind_review import rubric
from pantheon import masters
from pantheon.edgar.sec import SecFixture, sync
from pantheon.finance import cycle
from pantheon.research import codex, committee, conditions, report
from pantheon.research import review as evidence_review
from pantheon.research.evidence import tier
from pantheon.research.workflow import build_input, show
from pantheon.skills import Skills
from pantheon.storage.db import database
from test_committee import AS_OF, CIK, ROOT, member_draft
from test_expectations import db, sourced_spec  # noqa: F401  (db is a fixture)

INITIAL = SecFixture(ROOT / "tests/fixtures/sec/initial")
PRETAX = "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"


# The cycle position ----------------------------------------------------------------------------------------------

def seed(path, rows, *, income_tag="OperatingIncomeLoss"):
    """One 10-K per fiscal year with revenue, an income line and closing total assets (and the first opening)."""
    with database(path) as connection:
        connection.execute("INSERT INTO company VALUES (?, 'Synthetic Co', '[\"SYNT\"]', '[\"NYSE\"]', '3500', "
                           "'fixture', '2025-01-01T00:00:00+00:00')", (CIK,))
        for index, (year, revenue, income, assets) in enumerate(rows):
            accession = f"0000000002-{year % 100:02d}-{index:06d}"
            filed, available = f"{year + 1}-02-15", f"{year + 1}-02-15T21:00:00.000000+00:00"
            connection.execute(
                "INSERT INTO filing (cik, accession, form, filed, period_end, accepted_at, available_at, source, "
                "submissions_source, fetched_at) VALUES (?, ?, '10-K', ?, ?, ?, ?, 'https://www.sec.gov/x', 'x', ?)",
                (CIK, accession, filed, f"{year}-12-31", available, available, available))
            facts = [("Revenues", "annual", f"{year}-12-31", revenue), (income_tag, "annual", f"{year}-12-31", income),
                     ("Assets", "instant", f"{year}-12-31", assets)]
            if index == 0:
                facts.append(("Assets", "instant", f"{year - 1}-12-31", assets))
            for tag, kind, end, value in facts:
                if value is None:
                    continue
                connection.execute(
                    "INSERT INTO observation VALUES (?, ?, ?, 'us-gaap', ?, 'USD', ?, ?, ?, ?, ?, ?, 'x', ?)",
                    (f"{year}{tag}{end}", CIK, accession, tag, "" if kind == "instant" else f"{year}-01-01", end,
                     kind, str(value), filed, available, available))
        connection.commit()


def positions(tmp_path, rows, **options):
    path = tmp_path / "cycle.sqlite3"
    seed(path, rows, **options)
    with database(path) as connection:
        return cycle.positions(connection, CIK, "2025-06-30")


def incomes(*values, start=2015):
    """Rows with revenue and total assets of 1000, so each margin and asset return is the income per mille."""
    return [(start + index, 1000, value, 1000) for index, value in enumerate(values)]


def test_the_latest_year_is_placed_in_the_company_s_own_range(tmp_path):
    margin, returns = positions(tmp_path, incomes(100, 150, 200, 50, 120, 180, 220, 60, 90, 70))
    assert [margin["metric"], returns["metric"]] == ["operating_margin", "asset_return"]
    for record in (margin, returns):
        assert record["id"].startswith("P-") and record["status"] == "ok" and tier(record) == 1
        assert record["value"] == "0.070000" and record["position"] == "low" and record["position_label"] == "低位"
        # 7% sits 2/17 of the way from the 5% trough to the 22% peak.
        assert record["range_position"] == "0.117647"
        assert record["low"] == {"end": "2018-12-31", "value": "0.050000"}
        assert record["high"] == {"end": "2021-12-31", "value": "0.220000"}
        assert len(record["history"]) == 10 and record["history"][-1]["end"] == "2024-12-31"
        assert record["thresholds"] == cycle.THRESHOLDS and all(key.startswith("O-") for key in record["inputs"])
        assert record["available_at"] == "2025-02-15T21:00:00.000000+00:00"
        assert "低位" in record["reason"] and "行业" not in record["reason"]
    assert margin["label"] == "周期位置·营业利润率" and returns["label"] == "周期位置·营业利润÷平均总资产"


def test_history_is_capped_and_high_and_middle_positions_follow_the_thresholds(tmp_path):
    rows = incomes(10, 10, 100, 150, 200, 50, 120, 180, 220, 60, 90, 210, start=2013)
    margin, _ = positions(tmp_path, rows)
    assert len(margin["history"]) == cycle.MAX_YEARS and margin["history"][0]["end"] == "2015-12-31"
    assert margin["position"] == "high"
    (tmp_path / "middle").mkdir()
    middle, _ = positions(tmp_path / "middle", incomes(100, 200, 150, 120, 140))
    assert middle["position"] == "middle" and middle["range_position"] == "0.400000"


def test_pre_tax_income_stands_in_and_short_or_flat_histories_are_reported(tmp_path):
    margin, returns = positions(tmp_path, incomes(100, 150, 50, 120, 140), income_tag=PRETAX)
    assert margin["label"] == "周期位置·税前利润率" and margin["income_tag"] == PRETAX
    assert returns["label"] == "周期位置·税前利润÷平均总资产"
    (tmp_path / "short").mkdir()
    short, _ = positions(tmp_path / "short", incomes(100, 150, 50, 120))
    assert short["status"] == "missing" and short["code"] == "insufficient_history" and short["value"] is None
    (tmp_path / "flat").mkdir()
    flat, _ = positions(tmp_path / "flat", incomes(100, 100, 100, 100, 100))
    assert flat["position"] == "flat" and flat["range_position"] is None and flat["position_label"] == "无波动"
    (tmp_path / "latest").mkdir()
    latest, _ = positions(tmp_path / "latest", incomes(100, 150, 50, 120, 140, None))
    assert latest["status"] == "missing" and latest["code"] == "latest_year_missing"


# Joining the committee ------------------------------------------------------------------------------------------

def test_conditions_and_requirements_are_registered():
    assert masters.MARKS.requires == ("verified_quote",)
    for master in masters.MASTERS.values():
        assert set(master.requires) <= set(conditions.CONDITIONS)
    assert {item["key"]: item["requires"] for item in masters.describe()}["marks"] == ["verified_quote"]
    assert committee.panel(None, "full") == ("buffett", "munger", "marks")
    assert committee.panel(None, "moat") == ("buffett", "munger")


def test_the_default_committee_leaves_marks_out_without_a_verified_quote(tmp_path):
    with database(tmp_path / "research.sqlite3") as connection:
        sync(connection, INITIAL, CIK)
        result = committee.prepare(connection, Skills(), CIK, AS_OF, "full", None)
        named = committee.prepare(connection, Skills(), CIK, AS_OF, "full", ["buffett", "marks"])
    assert result["members"] == ["buffett", "munger"] and list(result["materials"]) == ["buffett", "munger"]
    [left_out] = result["excluded"]
    assert left_out["master"] == "marks" and left_out["missing"] == ["verified_quote"]
    assert "已核实报价" in left_out["reason"] and "--members" in left_out["reason"]
    assert "cycle" not in result["materials"]["buffett"]["research"]["evidence"]
    # A member the user names joins without the evidence he would require by default.
    assert named["members"] == ["buffett", "marks"] and "excluded" not in named
    assert "cycle" in named["materials"]["buffett"]["research"]["evidence"]


def test_a_verified_quote_brings_marks_into_the_default_committee(db):
    with database(db) as connection:
        result = committee.prepare(connection, Skills(), CIK, AS_OF, "screen", None, spec=sourced_spec())
    assert result["members"] == ["buffett", "munger", "marks"] and "excluded" not in result
    marks = result["materials"]["marks"]
    assert marks["skills"] == ["marks-investing", "intrinsic-valuation", "market-expectations"]
    # The fixture company has a single 10-K, so neither its cycle position nor its normalized cash can be placed.
    assert [row["status"] for row in marks["research"]["evidence"]["cycle"]] == ["missing", "missing", "missing"]


# Marks's sections -----------------------------------------------------------------------------------------------

def extend_history(connection):
    """Five earlier 10-Ks and the 2023 operating income, so the fixture company has six comparable years."""
    for year, revenue, operating, assets in ((2018, 600, 90, 260), (2019, 650, 104, 270), (2020, 500, 25, 280),
                                             (2021, 700, 140, 285), (2022, 750, 165, 290)):
        accession = f"9999999999-{year % 100 + 1:02d}-000009"
        filed, available = f"{year + 1}-02-20", f"{year + 1}-02-20T14:30:00.000000+00:00"
        connection.execute(
            "INSERT INTO filing (cik, accession, form, filed, period_end, accepted_at, available_at, source, "
            "submissions_source, fetched_at) VALUES (?, ?, '10-K', ?, ?, ?, ?, 'https://www.sec.gov/x', 'x', ?)",
            (CIK, accession, filed, f"{year}-12-31", available, available, available))
        facts = [("RevenueFromContractWithCustomerExcludingAssessedTax", "annual", revenue),
                 ("OperatingIncomeLoss", "annual", operating), ("Assets", "instant", assets)]
        if year == 2018:
            facts.append(("Assets", "opening", 250))
        for tag, kind, value in facts:
            end = f"{year - 1}-12-31" if kind == "opening" else f"{year}-12-31"
            instant = kind != "annual"
            connection.execute(
                "INSERT INTO observation VALUES (?, ?, ?, 'us-gaap', ?, 'USD', ?, ?, ?, ?, ?, ?, 'x', ?)",
                (f"history-{year}-{tag}-{kind}", CIK, accession, tag, "" if instant else f"{year}-01-01", end,
                 "instant" if instant else "annual", str(value * 1_000_000), filed, available, available))
    connection.execute(
        "INSERT INTO observation VALUES ('history-2023-operating', ?, '9999999999-24-000001', 'us-gaap', "
        "'OperatingIncomeLoss', 'USD', '2023-01-01', '2023-12-31', 'annual', '200000000', '2024-02-20', "
        "'2024-02-20T14:30:00.000000+00:00', 'x', '2024-02-20T14:30:00.000000+00:00')", (CIK,))
    connection.commit()


@pytest.fixture
def history(tmp_path):
    path = tmp_path / "marks.sqlite3"
    with database(path) as connection:
        sync(connection, INITIAL, CIK)
        extend_history(connection)
    return path


def marks_draft(prepared, **sections):
    draft = member_draft(prepared)
    draft.update(sections)
    return draft


def test_marks_researches_with_the_cycle_and_his_three_sections(history):
    skills = Skills()
    with database(history) as connection:
        prepared = codex.prepare(connection, skills, CIK, AS_OF, "full", master="marks")
        task = build_input(connection, skills, CIK, AS_OF, "full", master="marks")
    assert prepared["skills"] == ["marks-investing", "financial-forensics"]
    assert task.settings["evidence_sources"] == ["cycle"]
    instructions = prepared["instructions"]
    assert "必须提交 business_check、priced_in、asymmetry 和 cycle_position 四个字段" in instructions
    assert "evidence.cycle" in instructions and "## marks-investing/references/cycles.md" in instructions
    margin, returns, normalized = prepared["research"]["evidence"]["cycle"]
    assert normalized["kind"] == "cycle_normalized" and normalized["id"].startswith("P-")
    # 2023: 200 of 800 is the highest margin in six years.
    assert margin["status"] == "ok" and margin["position_label"] == "高位" and margin["value"] == "0.250000"
    assert returns["status"] == "ok" and returns["position_label"] == "高位"
    fact = prepared["research"]["evidence"]["facts"][0]["id"]
    key = prepared["research_key"]
    asymmetry = {"downside": "利润率从高位回落时，固定成本会放大利润降幅。", "upside": "需求延续时，现有产能可以继续摊薄成本。",
                 "verdict": "无法判断", "citations": [fact]}
    position = {"text": "利润率和资产回报都处在自身历史高位，行业位置待补。", "position": "高位",
                "citations": [margin["id"], fact]}

    def check(**sections):
        with database(history) as connection:
            return codex.validate(connection, skills, CIK, AS_OF, "full", key, marks_draft(prepared, **sections),
                                  master="marks")

    def issue(**sections):
        result = check(**sections)
        assert result["status"] == "invalid"
        return {item["path"]: item["message"] for item in result["issues"]}

    priced = {"text": "价格隐含的增长高于历史。", "verdict": "过度乐观", "citations": [fact]}
    assert "priced_in" in issue(priced_in=priced, asymmetry=asymmetry, cycle_position=position)
    assert "asymmetry.verdict" in issue(priced_in=None, asymmetry={**asymmetry, "verdict": "有利"},
                                        cycle_position=position)
    assert "cycle_position.position" in issue(priced_in=None, asymmetry=asymmetry,
                                              cycle_position={**position, "position": "低位"})
    assert "cycle_position.citations" in issue(priced_in=None, asymmetry=asymmetry,
                                               cycle_position={**position, "citations": [fact]})
    assert "asymmetry.citations" in issue(priced_in=None, asymmetry={**asymmetry, "citations": [margin["id"]]},
                                          cycle_position=position)

    valid = check(priced_in=None, asymmetry=asymmetry, cycle_position=position)
    assert valid["status"] == "valid"
    assert "价格未核实：无法判断价格已反映的预期" in valid["quality"]["issues"]
    with database(history) as connection:
        saved = codex.save(connection, skills, CIK, AS_OF, "full", key,
                           marks_draft(prepared, priced_in=None, asymmetry=asymmetry, cycle_position=position),
                           master="marks")
        document = show(connection, CIK, AS_OF, "full", master="marks")
    assert saved["master"] == "marks" and document["cycle_position"]["position"] == "高位"
    assert document["priced_in"] == {"status": "price_unverified"}
    text = report.render(document)
    for heading in ("## 价格已反映的预期", "## 上下行不对称", "## 周期位置"):
        assert heading in text
    assert "价格未核实" in text and "**大师** 霍华德·马克斯" in text
    reviewed = [item["id"] for item in evidence_review.statements(document["memo"], masters.MARKS)]
    assert "asymmetry" in reviewed and "cycle_position" in reviewed and "priced_in" not in reviewed


def test_priced_in_cites_the_reverse_dcf_once_the_price_is_verified(db):
    skills = Skills()
    with database(db) as connection:
        prepared = codex.prepare(connection, skills, CIK, AS_OF, "screen", spec=sourced_spec(), master="marks")
    evidence = prepared["research"]["evidence"]
    [x] = evidence["expectations"]
    fact = evidence["facts"][0]["id"]
    key = prepared["research_key"]

    def check(priced_in, verdict="有利"):
        asymmetry = {"downside": "现金流低于情景时，价格没有安全边际。", "upside": "现金流维持时，价格隐含的预期偏低。",
                     "verdict": verdict, "citations": [fact]}
        with database(db) as connection:
            return codex.validate(connection, skills, CIK, AS_OF, "screen", key,
                                  marks_draft(prepared, priced_in=priced_in, asymmetry=asymmetry, cycle_position=None),
                                  spec=sourced_spec(), master="marks")

    priced = {"text": "价格隐含现金收缩，悲观程度超过历史经营证据。", "verdict": "过度悲观", "citations": [x["id"], fact]}
    valid = check(priced)
    assert valid["status"] == "valid" and not any("价格未核实" in gap for gap in valid["quality"]["issues"])
    # Without a cycle position the memo says what is missing rather than inventing one.
    assert "缺少周期位置计算：连续可比的年度数据不足" in valid["quality"]["issues"]
    without_dcf = check({**priced, "citations": [fact]})
    assert without_dcf["status"] == "invalid" and without_dcf["issues"][0]["path"] == "priced_in.citations"
    only_dcf = check({**priced, "citations": [x["id"]]})
    assert only_dcf["status"] == "invalid" and only_dcf["issues"][0]["path"] == "priced_in.citations"
    assert check(priced, verdict="不对称")["issues"][0]["path"] == "asymmetry.verdict"


def test_blind_review_grades_marks_on_his_sections():
    criteria, errors = rubric("marks")
    assert list(criteria) == ["business_mechanism", "disconfirming_evidence", "priced_in", "asymmetry",
                              "cycle_position", "action"]
    assert "unsupported_cycle_position" in errors
