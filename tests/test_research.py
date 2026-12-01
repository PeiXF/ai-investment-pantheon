from decimal import Decimal
from pathlib import Path

import pytest

from pantheon.common import load_json
from pantheon.edgar.sec import SecFixture, sync
from pantheon.research import codex
from pantheon.research.workflow import bridges, show
from pantheon.skills import Skills
from pantheon.storage.db import database
from pantheon.storage.ledger import save_codex_memo
from run_offline import sample_draft

CIK = "9999999999"
EXAMPLES = Path(__file__).parent / "fixtures"
BEFORE = "2024-08-20T20:14:59Z"
AFTER = "2024-08-20T20:15:00Z"


def initial(connection):
    return sync(connection, SecFixture(EXAMPLES / "sec/initial"), CIK, archive_since="2023-01-01")


def revise(connection):
    return sync(connection, SecFixture(EXAMPLES / "sec/revised"), CIK)


def test_cash_bridge_accepts_productive_asset_purchases_without_double_counting():
    context = {
        "accession": "9999999999-24-000002", "start": "2024-01-01", "end": "2024-06-30",
        "kind": "six_months", "unit": "USD", "taxonomy": "us-gaap", "ambiguous": False,
    }
    operating = dict(context, id="O-cfo", tag="NetCashProvidedByUsedInOperatingActivities", value="740")
    productive = dict(context, id="O-productive", tag="PaymentsToAcquireProductiveAssets", value="44")
    property = dict(context, id="O-property", tag="PaymentsToAcquirePropertyPlantAndEquipment", value="40")

    [calculation] = bridges([operating, productive, property])
    assert calculation["value"] == "696"
    assert calculation["inputs"] == ["O-cfo", "O-productive"]
    assert calculation["formula"] == "reported_cfo_minus_productive_assets_purchases"
    assert bridges([operating, productive]) == [calculation]


def test_memo_incremental_basis_and_scenarios(tmp_path):
    skills = Skills()
    spec = load_json(EXAMPLES / "scenarios.json", decimals=True)
    with database(tmp_path / "research.sqlite3") as connection:
        initial(connection)
        prepared = codex.prepare(connection, skills, CIK, BEFORE, "full", spec=spec)
        first = codex.save(connection, skills, CIK, BEFORE, "full", prepared["research_key"],
                           sample_draft(prepared), spec=spec)
        base = show(connection, CIK, BEFORE, "full")
        assert first["status"] == "saved" and first["backend"] == "codex"
        assert base["baseline_id"] is None
        assert base["valuation_status"] == "仅限指定情景"
        assert base["evidence"]["calculations"][0]["value"] == "100000000"
        rate, cash = Decimal("0.11"), Decimal(90_000_000)
        terminal = cash * Decimal("1.01") / (rate - Decimal("0.01"))
        expected = (sum(cash / (1 + rate)**year for year in (1, 2, 3))
                    + terminal / (1 + rate)**3) / Decimal(25_000_000)
        assert base["valuation"]["scenarios"][0]["result"]["value_per_share"] == f"{expected:.6f}"
        sensitivity = base["valuation"]["scenarios"][1]["result"]["sensitivity"]
        assert len(sensitivity["rows"]) == len(sensitivity["growth_rates"]) == 3

        revise(connection)
        same = codex.prepare(connection, skills, CIK, BEFORE, "full", spec=spec)
        assert same["status"] == "unchanged" and same["memo_id"] == first["memo_id"]
        assert same["model_calls"] == 0
        prepared = codex.prepare(connection, skills, CIK, AFTER, "full", spec=spec)
        updated = codex.save(connection, skills, CIK, AFTER, "full", prepared["research_key"],
                             sample_draft(prepared), spec=spec)
        update = show(connection, CIK, AFTER, "full")
        assert updated["memo_id"] != first["memo_id"]
        assert update["baseline_id"] == base["id"]
        assert update["changes"]["added_filings"] == ["9999999999-24-000003"]
        assert any(change["before"][0][1] == "205000000" and change["after"][0][1] == "195000000"
                   for change in update["changes"]["fact_changes"] if change["before"] and change["after"])
        assert show(connection, CIK, BEFORE, "full") == base
        assert connection.execute("SELECT count(*) FROM memo").fetchone()[0] == 2


def test_invalid_draft_and_outdated_evidence_keep_baseline(tmp_path):
    skills = Skills()
    with database(tmp_path / "research.sqlite3") as connection:
        initial(connection)
        prepared = codex.prepare(connection, skills, CIK, BEFORE, "financial")
        first = codex.save(connection, skills, CIK, BEFORE, "financial", prepared["research_key"],
                           sample_draft(prepared))
        outdated = codex.prepare(connection, skills, CIK, AFTER, "financial", revise=True)
        revise(connection)
        with pytest.raises(ValueError, match="证据或底稿已更新"):
            codex.save(connection, skills, CIK, AFTER, "financial", outdated["research_key"],
                       sample_draft(outdated), revise=True)
        prepared = codex.prepare(connection, skills, CIK, AFTER, "financial")
        invalid = sample_draft(prepared)
        invalid["findings"][0]["citations"] = ["forged-id"]
        with pytest.raises(ValueError, match="无效证据引用"):
            codex.save(connection, skills, CIK, AFTER, "financial", prepared["research_key"], invalid)
        assert show(connection, CIK, AFTER, "financial")["id"] == first["memo_id"]
        assert connection.execute("SELECT count(*) FROM memo").fetchone()[0] == 1
        recovered = codex.save(connection, skills, CIK, AFTER, "financial", prepared["research_key"],
                               sample_draft(prepared))
        assert show(connection, CIK, AFTER, "financial")["baseline_id"] == first["memo_id"]
        assert recovered["backend"] == "codex"


def test_old_codex_memo_remains_readable_and_available_as_baseline(tmp_path):
    skills = Skills()
    old = {"as_of": "2024-08-20T20:14:59.000000+00:00", "fingerprint": "legacy", "baseline_id": None,
           "settings": {"backend": "codex", "mode": "full", "draft_version": 1},
           "valuation": None, "memo": {"status": "等待", "findings": [], "next_evidence": ["查阅年报"]},
           "evidence": {"facts": [], "filings": []}}
    with database(tmp_path / "research.sqlite3") as connection:
        initial(connection)
        with connection:
            memo_id = save_codex_memo(connection, (CIK, "full", "codex"), old)
        opened = show(connection, CIK, BEFORE, "full")
        assert opened["id"] == memo_id and opened["memo"] == old["memo"]
        prepared = codex.prepare(connection, skills, CIK, BEFORE, "full")
        assert prepared["status"] == "ready" and prepared["baseline"]["memo_id"] == memo_id
        assert prepared["research"]["baseline"]["judgment"] is None


def test_unavailable_valuation_evidence_blocks_preparation(tmp_path):
    spec = load_json(EXAMPLES / "scenarios.json", decimals=True)
    with database(tmp_path / "research.sqlite3") as connection:
        initial(connection)
        with pytest.raises(ValueError, match="尚未披露"):
            codex.prepare(connection, Skills(), CIK, "2024-06-30", "full", spec=spec)
        assert connection.execute("SELECT count(*) FROM memo").fetchone()[0] == 0
