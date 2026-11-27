import json
from decimal import Decimal
from pathlib import Path

import pytest

from buffett.skills import MODES, PLUGIN_VERSION, VALUATION, VERSIONS, Skills
from buffett.finance.valuation import calculate, price_stress


def test_bundled_skill_links_and_loading(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    skills = Skills()
    assert skills.root == Path(__file__).resolve().parents[1] / "buffett" / "skill_resources"
    assert set(skills.check()) == set(VERSIONS)
    for mode, selected in MODES.items():
        assert {item.split("/")[0] for item in skills.for_research(mode)} == set(selected)
    assert f"{VALUATION}/SKILL.md" in skills.for_research("full", valuation=True)


def test_missing_skill_and_incompatible_manifest(tmp_path, monkeypatch):
    monkeypatch.setenv("BUFFETT_SKILL_ROOT", str(tmp_path))
    with pytest.raises(ValueError, match="技能资源缺失"):
        Skills().for_research("screen")
    (tmp_path / "plugin.json").write_text('{"name": "ai-buffett", "version": "9.0.0"}')
    with pytest.raises(ValueError, match="版本不兼容"):
        Skills(tmp_path)
    (tmp_path / "plugin.json").write_text('{"name": "ai-buffett", "version": "0.4.1"}')
    with pytest.raises(ValueError, match="版本不兼容"):
        Skills(tmp_path)


def test_renamed_and_legacy_plugin_manifests_remain_compatible(tmp_path, monkeypatch):
    legacy, current = tmp_path / "legacy", tmp_path / "current"
    for root, name in ((legacy, "ai-buffett"), (current, "pondux")):
        (root / "skills").mkdir(parents=True)
        (root / "plugin.json").write_text(json.dumps({"name": name, "version": PLUGIN_VERSION}), encoding="utf-8")
    monkeypatch.setenv("BUFFETT_SKILL_ROOT", str(legacy))
    assert Skills().root == legacy / "skills"
    monkeypatch.setenv("PONDUX_SKILL_ROOT", str(current))
    assert Skills().root == current / "skills"
    assert Skills(legacy / "skills").root == legacy / "skills"


def test_dcf_contract():
    source = Path(__file__).resolve().parents[1] / "tests/fixtures/dcf-single.json"
    scenario = json.loads(source.read_text(), parse_float=Decimal)
    calculation = calculate(Skills(), scenario)
    assert calculation["result"]["value_per_share"] == "30.000000"
    assert calculation["result"]["discount_to_scenario_value"] == "0.333333"
    assert len(calculation["calculator_sha256"]) == 64
    with pytest.raises(ValueError, match="关键缺口"):
        calculate(Skills(), {**scenario, "status": "关键输入待补"})
    with pytest.raises(ValueError, match="discount_rate"):
        calculate(Skills(), {**scenario, "terminal": {
            "type": "perpetuity", "base_cash_flow": 121, "growth_rate": Decimal("0.10"),
        }})


def test_small_discount_rate_stress_can_consume_price_advantage():
    case = {
        "status": "仅限指定情景", "cash_flow_type": "FCFE", "share_count": Decimal("0.3955"), "comparison_price": 230,
        "annual_cash_flows": list(map(Decimal, ["8.08", "8.1608", "8.242408", "8.32483208", "8.4080804"])),
        "discount_rate": Decimal("0.105"), "terminal": {
            "type": "perpetuity", "base_cash_flow": Decimal("8.4080804"), "growth_rate": Decimal("0.02"),
        },
    }
    skills = Skills()
    base = calculate(skills, case)
    rate, growth = price_stress(skills, case, base)
    assert base["result"]["value_per_share"] == "232.709601"
    assert rate["value_per_share"] == "219.858584" and rate["price_advantage_lost"]
    assert growth["price_advantage_lost"]
    joint = price_stress(skills, case, base, joint=True)[-1]
    assert joint["case"] == "discount_rate_and_terminal_growth"
    assert Decimal(joint["value_per_share"]) < min(Decimal(rate["value_per_share"]), Decimal(growth["value_per_share"]))


def test_stress_that_eliminates_common_equity_consumes_price_advantage():
    case = {
        "status": "仅限指定情景", "cash_flow_type": "FCFF", "annual_cash_flows": [100], "share_count": 1,
        "comparison_price": Decimal("0.20"), "discount_rate": Decimal("0.10"), "equity_adjustments": [Decimal("-90.5")],
        "terminal": {"type": "finite", "net_proceeds": 0},
    }
    skills = Skills()
    base = calculate(skills, case)
    assert base["result"]["value_per_share"] == "0.409091"
    [stress] = price_stress(skills, case, base)
    assert stress["value_per_share"] is None and stress["status"] == "nonpositive_equity" and stress["price_advantage_lost"]
