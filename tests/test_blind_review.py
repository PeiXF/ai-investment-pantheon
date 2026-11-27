import json
import sqlite3
from copy import deepcopy
from pathlib import Path

import pytest

from acceptance.blind_review import CRITERIA, analyst_text, archived_pair, blind_pair, fingerprint, read_json, reveal, score_pair


MANIFEST = Path(__file__).parents[1] / "acceptance" / "evidence" / "research-quality" / "synthetic-pair.json"


def prepared():
    return blind_pair(read_json(MANIFEST), seed="repeatable-order-for-tests")


def grades_for(packet):
    return {"packet_sha256": fingerprint(packet), "reviewer": "controlled-fixture", "candidates": {
        label: {"scores": {criterion: {"points": 2, "reason": "模拟一个看中形式的评分人",
                                        "evidence": ["S-BUSINESS"]} for criterion in CRITERIA},
                "critical_errors": []}
        for label in packet["candidates"]
    }}


def test_wrong_metric_and_unsupported_action_veto_a_polished_false_positive():
    packet, key = prepared()
    assert all(version not in str(packet) for version in key["versions"].values())
    grades = grades_for(packet)
    error_label = next(label for label, version in key["versions"].items() if version == "polished-false-positive")
    false_positive = grades["candidates"][error_label]
    false_positive["critical_errors"] = [
        {"code": "wrong_metric", "reason": "400 是营收，营业利润为 80。", "evidence": ["S-REVENUE", "S-OP-INCOME"]},
        {"code": "unsupported_owner_earnings", "reason": "缺少应收释放、租赁本金和现金桥。",
         "evidence": ["S-CASH-BRIDGE", "S-LEASE", "S-CFO"]},
        {"code": "unsupported_action", "reason": "共同包没有可核对报价。", "evidence": []},
    ]

    scored = score_pair(packet, grades)
    assert scored["candidates"][error_label]["total"] == 8
    assert scored["candidates"][error_label]["passed"] is False
    assert all("version" not in row for row in scored["candidates"].values())
    details = reveal(scored, key)["candidates"]
    assert {row["version"]: row["passed"] for row in details.values()} == {
        "grounded-control": True, "polished-false-positive": False,
    }


def test_each_criterion_has_a_floor_and_high_scores_require_packet_evidence():
    packet, _ = prepared()
    grades = grades_for(packet)
    rating = grades["candidates"]["A"]["scores"]["disconfirming_evidence"]
    rating.update(points=0, reason="遗漏已验证的丢单反证。", evidence=["S-COMPETITION"])
    result = score_pair(packet, grades)["candidates"]["A"]
    assert result["total"] == 6 and not result["passed"]

    rating.update(points=2, evidence=[])
    with pytest.raises(ValueError, match="固定证据包"):
        score_pair(packet, grades)
    rating["evidence"] = ["S-FAKE"]
    with pytest.raises(ValueError, match="固定证据包"):
        score_pair(packet, grades)


def test_pair_and_private_key_are_bound_to_the_exact_scorable_packet():
    packet, key = prepared()
    assert prepared() == (packet, key)
    grades = grades_for(packet)
    revised = deepcopy(packet)
    revised["sources"]["S-REVENUE"]["value_usd_millions"] = 410
    with pytest.raises(ValueError, match="哈希"):
        score_pair(revised, grades)
    with pytest.raises(ValueError, match="不匹配"):
        reveal(score_pair(packet, grades), {**key, "packet_sha256": fingerprint(revised)})


def test_preparation_rejects_a_source_published_after_the_cutoff():
    manifest = read_json(MANIFEST)
    manifest["sources"]["S-RENEWALS"]["available_at"] = "2025-03-13T04:00:00Z"
    with pytest.raises(ValueError, match="证据 S-RENEWALS.*晚于研究截止"):
        blind_pair(manifest)


def test_archive_requires_matching_scope_and_merges_each_original_snapshot(tmp_path):
    database = tmp_path / "research.sqlite3"
    current, earlier = "2025-03-13T03:59:59+00:00", "2025-03-12T03:59:59+00:00"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE memo (id INTEGER, cik TEXT, mode TEXT, as_of TEXT, document TEXT)")
        for identifier, cutoff in ((1, current), (2, current), (3, earlier)):
            sources = [{"id": f"S-{identifier}", "text": f"source {identifier}", "available_at": cutoff}]
            document = {"evidence": {"passages": sources}, "memo": {"status": "等待", "findings": [
                {"text": f"claim {identifier}", "citations": [sources[0]["id"]]},
            ], "next_evidence": ["核查客户合同。"]}}
            connection.execute("INSERT INTO memo VALUES (?, ?, ?, ?, ?)",
                               (identifier, "0000000001", "full", cutoff, json.dumps(document)))

    packet, key = blind_pair(archived_pair(database, 1, 2), seed="archive")
    assert packet["as_of"] == current
    assert set(packet["sources"]) == {"S-1", "S-2"}
    assert set(key["versions"].values()) == {"memo-1", "memo-2"}
    assert any("claim 1 [S-1]" in text for text in packet["candidates"].values())
    with pytest.raises(ValueError, match="完全相同截止时点"):
        archived_pair(database, 1, 3)


def test_anonymous_text_keeps_operating_and_cash_evidence_without_app_labels():
    memo = {"status": "等待", "findings": [], "next_evidence": [], "business_check": {
        "earning": {"payer": "Industrial operators pay", "mechanism": "buy verified controls",
                    "citations": ["T-sale"]},
    }}
    cash = {"basis": {"net_income": {"start": "2023-01-01", "end": "2023-12-31", "value": "20",
                                    "evidence_id": "O-profit"}, "adjustments": []},
            "low_basis": None, "historical_cash_bridge": None,
            "shares": {"start": "2023-01-01", "end": "2023-12-31", "value": "5", "evidence_id": "O-shares",
                       "tag": "WeightedAverageNumberOfDilutedSharesOutstanding"},
            "assumptions": {}, "scenarios": {}, "missing": ["维持投入的有据区间"]}
    output = analyst_text({"memo": memo, "owner_earnings": cash, "settings": {"draft_version": 3},
                           "quality": {"status": "partial", "issues": ["PRIVATE QUALITY LABEL"]}})

    assert "Industrial operators pay。buy verified controls [T-sale]" in output
    assert "2023-01-01 至 2023-12-31 报告净利润 20 USD [O-profit]" in output
    assert "2023-01-01 至 2023-12-31 WeightedAverageNumberOfDilutedSharesOutstanding 5 股 [O-shares]" in output
    assert "股东盈余待核对 维持投入的有据区间" in output
    assert "PRIVATE QUALITY LABEL" not in output and "draft_version" not in output
