import json
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest

from pantheon.cli import main
from pantheon.common import canonical
from pantheon.edgar.facts import compact_fact, facts_at
from pantheon.edgar.sec import SecFixture, cutoff_time, sync
from pantheon.finance import scenario_template
from pantheon.finance.price_priority import OPTIONAL_QUOTE_FIELDS, QUOTE_FIELDS
from pantheon.finance.valuation import plan
from pantheon.research.workflow import resolve_basis
from pantheon.skills import Skills
from pantheon.storage.db import database


CIK = "9999999999"
AS_OF = "2024-08-19"
FIXTURES = Path(__file__).parent / "fixtures"
HANDWRITTEN = json.loads((FIXTURES / "scenarios.json").read_text(), parse_float=Decimal)


def pool(connection):
    return [compact_fact(row) for row in facts_at(connection, CIK, AS_OF) if row["unit"] in {"USD", "shares"}]


def filled(template):
    spec = json.loads(json.dumps(template), parse_float=Decimal)
    prudent = HANDWRITTEN["scenarios"][0]
    for item in spec["scenarios"]:
        item["assumptions"] = list(prudent["assumptions"])
        item["discount_rate_basis"] = {"equity_risk_premium": "0.0614", "source": "合成测试的风险溢价"}
        item["calc"].update({key: value for key, value in prudent["calc"].items() if key != "share_count"})
    return spec


@pytest.fixture
def connection(tmp_path):
    with database(tmp_path / "template.sqlite3") as connection:
        sync(connection, SecFixture(FIXTURES / "sec" / "initial"), CIK)
        yield connection


def test_template_prefills_resolvable_basis_and_leaves_assumptions_blank(connection):
    template = scenario_template.build(connection, CIK, AS_OF)
    roles = {row["role"]: row for row in template["basis"]}
    assert roles["operating_cash_flow"]["value"] == "130000000" and roles["capital_expenditure"]["value"] == "30000000"
    assert roles["shares_outstanding"]["taxonomy"] == "dei" and roles["shares_outstanding"]["end"] == "2024-06-30"
    visible = pool(connection)
    for row in template["basis"]:
        assert resolve_basis(row, visible)["id"] == row["evidence_id"]
    assert template["template"]["net_debt"]["status"] == "missing"
    assert any("净债务" in gap for gap in template["template"]["gaps"])
    for item in template["scenarios"]:
        calc = item["calc"]
        assert item["assumptions"] == [] and calc["annual_cash_flows"] is None and calc["discount_rate"] is None
        assert calc["terminal"] == {"type": "perpetuity", "base_cash_flow": None, "growth_rate": None}
        assert calc["share_count"] == 25000000
    assert set(template["quote_template"]) == QUOTE_FIELDS | OPTIONAL_QUOTE_FIELDS
    assert template["quote_template"]["price"] is None and template["quote_template"]["license"] is None
    assert template["quote_rules"]["max_quote_age_calendar_days"] == 7


def test_unfilled_template_names_every_missing_field(connection):
    template = json.loads(json.dumps(scenario_template.build(connection, CIK, AS_OF)), parse_float=Decimal)
    with pytest.raises(ValueError) as error:
        plan(Skills(), template, pool(connection), resolve_basis, cutoff_time(AS_OF), cik=CIK, tickers=["FCTN"])
    message = str(error.value)
    for name in ("审慎情景", "基准情景"):
        assert f"「{name}」assumptions" in message
    for field in ("calc.annual_cash_flows", "calc.discount_rate", "calc.terminal.base_cash_flow",
                  "calc.terminal.growth_rate"):
        assert message.count(field) == 2
    partly = filled(template)
    partly["scenarios"][1]["calc"]["discount_rate"] = None
    partly["priority"] = {"conservative_scenario": "审慎情景", "downside_scenario": None,
                          "quote": {**template["quote_template"]}}
    message = scenario_template.missing_fields(partly)
    assert message == ["「基准情景」calc.discount_rate（折现率）",
                       "「priority」downside_scenario、quote.as_of、quote.price、quote.source"]
    # The license is optional and never listed as a gap; a top-level quote is checked like the priority quote.
    alone = {**filled(template), "quote": {**template["quote_template"], "price": "20"}}
    assert scenario_template.missing_fields(alone) == ["「quote」quote.as_of、quote.source"]


def test_filled_template_matches_the_handwritten_scenario(connection):
    template = scenario_template.build(connection, CIK, AS_OF)
    cutoff = cutoff_time(AS_OF)
    ours = plan(Skills(), filled(template), pool(connection), resolve_basis, cutoff, cik=CIK, tickers=["FCTN"])
    theirs = plan(Skills(), deepcopy(HANDWRITTEN), pool(connection), resolve_basis, cutoff, cik=CIK, tickers=["FCTN"])
    assert ours["scenarios"][0]["result"] == theirs["scenarios"][0]["result"]
    assert ours["scenarios"][0]["result"]["value_per_share"] == "35.383492"
    assert {row["id"] for row in ours["basis"]} == {row["id"] for row in theirs["basis"]}


def memo(connection, memo_id, as_of, backend, cash):
    connection.execute(
        """INSERT INTO research_attempt (id, cik, mode, backend, as_of, fingerprint, model, started_at, status)
           VALUES (?, ?, 'financial', ?, ?, 'f', 'm', ?, 'succeeded')""", (memo_id, CIK, backend, as_of, as_of))
    connection.execute(
        """INSERT INTO memo (id, cik, mode, backend, as_of, fingerprint, created_at, document)
           VALUES (?, ?, 'financial', ?, ?, 'f', ?, ?)""",
        (memo_id, CIK, backend, as_of, as_of, canonical({"owner_earnings": cash})))


def test_checked_owner_earnings_become_a_cited_cash_flow_candidate(connection):
    cash = {"missing": [], "evidence_ids": ["O-1", "O-2"],
            "scenarios": {"normal": {"owner_earnings": "96000000", "earnings_period_end": "2023-12-31"}}}
    with connection:
        memo(connection, 1, cutoff_time("2024-08-01"), "codex", cash)
        memo(connection, 2, cutoff_time("2024-08-10"), "offline", {**cash, "scenarios": {"normal": {"owner_earnings": "1"}}})
        memo(connection, 3, cutoff_time("2024-09-01"), "codex", {**cash, "scenarios": {"normal": {"owner_earnings": "2"}}})
        memo(connection, 4, cutoff_time("2024-08-05"), "openai", {**cash, "missing": ["维护投入"]})
    prudent, base = scenario_template.build(connection, CIK, AS_OF)["scenarios"]
    assert "cash_flow_candidates" not in prudent
    [candidate] = base["cash_flow_candidates"]
    assert candidate["memo_id"] == 1 and candidate["value"] == "96000000" and candidate["evidence_ids"] == ["O-1", "O-2"]
    assert base["calc"]["annual_cash_flows"] is None


def test_cli_writes_a_new_template_and_never_overwrites(tmp_path, capsys):
    data = tmp_path / "data"
    output = tmp_path / "plans" / "fctn.json"
    assert main(["--data-dir", str(data), "sync", CIK, "--fixture", str(FIXTURES / "sec" / "initial")]) == 0
    capsys.readouterr()
    assert main(["--data-dir", str(data), "scenario-template", CIK, "--as-of", AS_OF, "--output", str(output)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["basis"] == ["operating_cash_flow", "capital_expenditure", "shares_outstanding"]
    assert summary["next"].startswith("填写假设后运行 codex-prepare") and json.loads(output.read_text())["basis"]
    assert main(["--data-dir", str(data), "scenario-template", CIK, "--as-of", AS_OF, "--output", str(output)]) == 1
    assert "File exists" in capsys.readouterr().err


def test_debt_components_resolve_to_the_version_a_valuation_run_sees():
    from test_screen_metrics import CIK as ISSUER, CUT, PERIODS, annual, filing, issuer, observations
    from pantheon.finance.metrics import CASH

    with database(":memory:") as connection:
        issuer(connection)
        for period in PERIODS[:3]:
            annual(connection, ISSUER, period)
        _, end, _ = PERIODS[0]
        # A later quarterly report repeats the year-end cash; the newer accession is what plan resolves.
        quarter = filing(connection, ISSUER, "2026-03-20", "2026-05-03", form="10-Q", sequence=9)
        observations(connection, ISSUER, quarter, "", end, {CASH: 30})
        template = scenario_template.build(connection, ISSUER, CUT)
        visible = [compact_fact(row) for row in facts_at(connection, ISSUER, CUT) if row["unit"] == "USD"]
        roles = [row["role"] for row in template["basis"]]
        assert roles.count("debt_component") == 2 and roles.count("cash_component") == 1
        cash = next(row for row in template["basis"] if row["role"] == "cash_component")
        assert cash["accession"] == quarter[0]
        for row in template["basis"]:
            assert resolve_basis(row, visible)["id"] == row["evidence_id"]
        observations(connection, ISSUER, quarter, "", end, {CASH: 31})
        changed = scenario_template.build(connection, ISSUER, CUT)
    assert "cash_component" not in [row["role"] for row in changed["basis"]]
    assert any(CASH in gap for gap in changed["template"]["gaps"])
