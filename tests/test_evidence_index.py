"""Codex materials carry full passages and the values referred to by evidence IDs."""

import json
from types import SimpleNamespace

from pantheon.research.evidence import new_disclosure_ids
from pantheon.research.workflow import research_payload


def test_codex_materials_include_passages_and_dimensional_values():
    text = "Customers renew support because switching vendors requires requalifying existing lines. " * 8
    segment = {"id": "D-1", "accession": "0001", "tag": "Revenues", "unit": "USD", "start": "2023-01-01",
               "end": "2023-12-31", "value": "600000000", "members": {"StatementBusinessSegmentsAxis": "x:AMember"},
               "kind": "annual", "category": "segments", "ambiguous": False, "source": "https://www.sec.gov/x.xml"}
    evidence = {"facts": [], "filings": [], "calculations": [], "segment_facts": [segment],
                "passages": [{"id": "T-1", "accession": "0001", "locator": "Item 1 · 段落 2", "text": text}]}
    task = SimpleNamespace(cutoff="2024-08-20T03:59:59.999999+00:00", valuation=None, instructions="方法",
                           settings={"mode": "full"}, evidence=evidence)
    _, payload = research_payload(task, None)
    material = json.loads(payload)["evidence"]
    assert material["passages"] == evidence["passages"]
    [listed] = material["segment_facts"]
    assert listed["value"] == segment["value"] and listed["members"] == segment["members"]
    assert "source" not in listed and evidence["segment_facts"][0]["source"] == segment["source"]


def test_retrieval_of_old_passages_is_not_a_new_disclosure():
    old = "2024-08-19T00:00:00+00:00"
    new = "2024-08-21T00:00:00+00:00"
    previous = {"as_of": "2024-08-20T00:00:00+00:00", "evidence": {"facts": [{"id": "O-old", "available_at": old}]}}
    evidence = {"facts": [{"id": "O-old", "available_at": old}, {"id": "O-new", "available_at": new}],
                "passages": [{"id": "T-old", "available_at": old}, {"id": "T-new", "available_at": new}],
                "calculations": [{"id": "C-new", "inputs": ["O-new"]}]}
    assert new_disclosure_ids(evidence, previous) == ["T-new", "O-new", "C-new"]
