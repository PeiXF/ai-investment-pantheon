import json
from decimal import Decimal
from pathlib import Path

from pantheon.storage import ledger
from pantheon.cli import main
from pantheon.storage.db import database
from pantheon.edgar.sec import SecFixture, cutoff_time
from pantheon.screening.universe import screen_universe
from pantheon.skills import Skills
from pantheon.finance.valuation import plan


FIXTURES = Path(__file__).parent / "fixtures"


def test_screen_cli_keeps_every_manifest_row_and_filing_sources(tmp_path, capsys):
    data = tmp_path / "store"
    cutoff = "2024-08-19"
    manifest = tmp_path / "universe.csv"
    manifest.write_text("ticker,cik\nWRONG,9999999999\nFCTN,9999999999\nFCTN,9999999999\nUNKNOWN,12\n123,no\n",
                        encoding="utf-8")
    assert main(["--data-dir", str(data), "sync", "9999999999", "--fixture", str(FIXTURES / "sec/initial")]) == 0
    capsys.readouterr()

    snapshot = tmp_path / "screen.json"
    assert main(["--data-dir", str(data), "screen", str(manifest), "--as-of", cutoff, "--output", str(snapshot)]) == 0
    summary = json.loads(capsys.readouterr().out)
    report = json.loads(snapshot.read_text())
    assert summary["model_calls"] == 0 and "rows" not in summary
    assert report["universe"]["input_rows"] == 5 and report["universe"]["issuers"] == 2
    assert [item["status"] for item in report["universe"]["exclusions"]] == [
        "identity_unresolved", "duplicate_issuer", "invalid",
    ]
    factual = next(row for row in report["rows"] if row["ticker"] == "FCTN")
    assert factual["status"] == "insufficient"
    assert factual["evidence"]["fiscal_years"][0]["fcf"]["sources"][0]["accession"] == "9999999999-24-000001"
    assert next(row for row in report["rows"] if row["ticker"] == "UNKNOWN")["evidence"]["data_issue"]
    coverage = report["metric_coverage"]
    assert coverage["issuers"] == 2 and coverage["without_metrics"] == 1
    assert sum(coverage["metrics"]["roic_pct"][status] for status in ("ok", "missing", "noncomparable")) == 1
    assert coverage["metrics"]["supplementary.fcf_after_sbc_y1"]["missing"] == 1
    assert "supplementary" in factual["evidence"] and summary["metric_coverage"] == coverage


def test_refreshing_a_universe_syncs_predecessors_and_records_a_failed_issuer(tmp_path):
    manifest = tmp_path / "universe.csv"
    origin = "https://www.sec.gov/Archives/edgar/data/9999999999/999999999924000001/x.htm"
    # The new issuer is not in the fixture; its predecessor, the fixture company, is synced through it.
    manifest.write_text("ticker,cik,predecessor_cik,predecessor_through,predecessor_source\n"
                        f"NEWC,0000000077,9999999999,2023-12-31,{origin}\n", encoding="utf-8")
    with database(tmp_path / "research.sqlite3") as connection:
        report = screen_universe(connection, manifest, "2024-08-19", client=SecFixture(FIXTURES / "sec/initial"),
                                 archive_since="2023-01-01")
        filings = connection.execute("SELECT count(*) FROM filing WHERE cik='9999999999'").fetchone()[0]
    [row] = report["rows"]
    assert row["ticker"] == "NEWC" and "CIK0000000077" in row["sync"]["error"]
    assert row["evidence"]["data_issue"] == "尚未入库 SEC 申报" and filings == 3


def test_screen_review_reuses_only_point_in_time_memos_and_records_the_tradeoff(tmp_path, capsys):
    path = tmp_path / "research.sqlite3"
    cutoff = cutoff_time("2024-08-19")
    names = [("CAND", "0000000001"), ("PEER", "0000000002"), ("OTHER", "0000000003"), ("LEGACY", "0000000004"),
             ("FRAG", "0000000005")]
    quotes = {
        "earning": "Manufacturers purchase controllers and pay yearly fees to monitor operating production lines.",
        "repeat": "Existing customers renew support because switching requires qualifying installed production lines.",
        "failure": "Competing suppliers can win new factory lines without clients replacing installed factory controls.",
    }
    check = {key: {"mechanism": phrase, "citations": [f"T-{key}"], "anchor": {"evidence_id": f"T-{key}", "quote": quote}}
             for (key, quote), phrase in zip(quotes.items(), (
                 "购买控制器并按年付费监控生产线。", "更换原有设备必须重新认证生产线。", "新厂项目竞争影响未来续费装机量。",
             ))}
    check["earning"]["payer"] = "自动化生产企业"
    check["failure"]["signal"] = "新厂项目连续丢单"
    check["open_question"] = {"question": "客户搬入新厂时是否保留原供应商", "evidence_needed": "老客户新工厂招标结果",
                              "decision_impact": "结果决定可否依靠新装机延伸服务收入"}
    basis = [{"id": "O-cfo", "tag": "NetCashProvidedByUsedInOperatingActivities", "unit": "USD",
              "start": "2023-01-01", "value": "120"},
             {"id": "O-shares", "tag": "CommonStockSharesOutstanding", "unit": "shares", "start": "", "value": "1"}]
    cases = [{"name": name, "assumptions": ["同股数、规模与期限的合成财务情景。"], "calc": {
        "status": "仅限指定情景", "cash_flow_type": "FCFE", "annual_cash_flows": [cash], "share_count": 1,
        "discount_rate": Decimal("0.10"), "terminal": {"type": "finite", "net_proceeds": 0},
    }} for name, cash in (("保守", 120), ("下行", 100))]
    with database(path) as connection, connection:
        for symbol, cik in names:
            connection.execute("INSERT INTO company VALUES (?, ?, ?, '[]', '3670', 'fixture', ?)",
                               (cik, symbol, json.dumps([symbol]), cutoff))
            as_of = cutoff if symbol != "OTHER" else cutoff_time("2024-08-18")
            valuation = None
            if symbol in {"PEER", "OTHER", "FRAG"}:
                spec = {"currency": "USD", "basis": basis, "scenarios": cases,
                        "priority": {"conservative_scenario": "保守", "downside_scenario": "下行", "quote": {
                            "cik": cik, "ticker": symbol, "currency": "USD", "kind": "close", "as_of": "2024-08-16",
                            "price": 99 if symbol == "FRAG" else 60, "source": "https://example.invalid/test-quote",
                        }}}
                valuation = plan(Skills(), spec, basis, lambda reference, _: reference, as_of, cik=cik, tickers=[symbol])
            ledger.save_codex_memo(connection, (cik, "screen", "codex"), {
                "as_of": as_of, "baseline_id": None, "fingerprint": symbol, "research_status": "研究候选",
                "valuation": valuation,
                "quality": {"status": "ready", "issues": []}, "memo": {"status": "研究候选", "judgment": {
                    "summary": f"{symbol} 有具体经营问题值得核查。", "counterevidence": {"text": "续约会受新合同冲击。"},
                    "thesis": {"text": "业务依赖续约。", "citations": ["T-test"]},
                }, **({"business_check": check} if symbol != "LEGACY" else {})},
                "evidence": {"passages": [{"id": f"T-{key}", "text": quote,
                    "source": f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/000000000123000001/test.htm"}
                    for key, quote in quotes.items()]},
            })

    screen = tmp_path / "screen.json"
    screen.write_text(json.dumps({"schema_version": 1, "as_of": cutoff,
        "rows": [{"ticker": symbol, "cik": cik, "rank": index, "status": "eligible"}
                 for index, (symbol, cik) in enumerate(names, 1)],
        "research_slots": [{"ticker": symbol, "assignment": "review" if symbol == "CAND" else "research"}
                           for symbol, _ in names],
    }))
    promotions = tmp_path / "promotions.json"
    decision = {"alternative": "PEER", "reason": "客户留存数据本季可核实，同业公布时间更晚。",
                "if_supported": "核查正常化现金。", "if_refuted": "留在观察名单。",
                "review_resolution": {"text": "现有客户续约与产线认证相关。", "citations": ["T-repeat"]}}
    promotions.write_text(json.dumps({"CAND": decision}))
    command = ["--db", str(path), "screen-review", str(screen), "--promotions", str(promotions)]
    assert main(command) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["promoted"] == ["CAND"] and result["rows"][0]["promotion"] == decision
    assert result["deep_research_queue"] == ["PEER", "CAND", "FRAG"]
    assert result["rows"][0]["research_rank_before_price"] == 1 and result["rows"][0]["deep_research_rank"] == 2
    assert result["rows"][0]["higher_priority_alternative"] == "PEER"
    assert result["rows"][1]["price_priority"]["status"] == "robust_margin"
    assert result["rows"][2]["stage"] == "quick_screen_needs_refresh"
    assert result["rows"][3]["stage"] == "needs_business_check"
    assert result["rows"][4]["price_priority"]["status"] == "stress_failed"
    assert main(["--db", str(path), "screen-review", str(screen), "--limit", "1"]) == 0
    ranked = json.loads(capsys.readouterr().out)
    assert ranked["deep_research_queue"] == ["PEER"] and ranked["promoted"] == []

    template_file = tmp_path / "choices.json"
    assert main(["--db", str(path), "screen-review", str(screen), "--promotions-template", str(template_file)]) == 0
    guide = json.loads(capsys.readouterr().out)["promotions_template"]
    template = json.loads(template_file.read_text())
    assert list(template) == guide["candidates"] == ["PEER", "CAND", "FRAG"]
    assert template["CAND"]["review_resolution"] == {"text": "", "citations": []} and "review_resolution" not in template["PEER"]
    assert guide["alternatives"] == ["CAND", "PEER", "FRAG"] and "--promotions" in guide["next"]
    assert main(["--db", str(path), "screen-review", str(screen), "--promotions-template", str(template_file)]) == 1
    assert "File exists" in capsys.readouterr().err
    assert main(["--db", str(path), "screen-review", str(screen), "--promotions", str(template_file)]) == 1
    assert "晋级记录尚有待填字段：PEER.alternative、PEER.reason" in capsys.readouterr().err

    promotions.write_text(json.dumps({"CAND": {**decision, "review_resolution": {"text": "缺证据", "citations": ["fake"]}}}))
    assert main(command) == 1 and "边界复核晋级需要" in capsys.readouterr().err
    promotions.write_text(json.dumps({"CAND": {**decision, "alternative": "OTHER"}}))
    assert main(command) == 1 and "对照候选需有同一截止时点" in capsys.readouterr().err
    promotions.write_text(json.dumps({"CAND": {**decision, "alternative": "LEGACY"}}))
    assert main(command) == 1 and "对照候选需有同一截止时点" in capsys.readouterr().err
