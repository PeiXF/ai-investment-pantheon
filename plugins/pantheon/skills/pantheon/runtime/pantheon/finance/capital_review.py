"""Prepare audited capital deployment and incremental returns for a research snapshot."""

from . import capital_allocation, incremental_returns
from ..common import digest
from ..edgar.facts import compact_fact, facts_at
from .metrics import ANNUAL_FORMS, extract_incremental_history


def _check(cik, section, label, detail, sources):
    timestamps = [row["available_at"] for row in sources]
    return {"id": "R-" + digest([cik, section, detail])[:16], "label": label, "section": section,
            "available_at": max(timestamps, default=None), "ambiguous": not timestamps, **detail}


def build(connection, cik, cutoff, filings):
    tags = capital_allocation.CAPITAL_ALLOCATION_TAGS | incremental_returns.ACQUISITION_TAGS
    facts = [row for row in facts_at(connection, cik, cutoff, all_versions=True)
             if row["tag"] in tags and row["form"] in ANNUAL_FORMS and row["kind"] == "annual"
             and row["unit"] in {"USD", "shares"} and row["taxonomy"] == "us-gaap"]
    allocation_facts = [compact_fact(row) for row in facts if row["tag"] in capital_allocation.CAPITAL_ALLOCATION_TAGS]
    allocation = capital_allocation.calculate(allocation_facts, filings)
    allocation_ids = set(allocation["evidence_ids"])
    allocation_sources = {row["id"]: row for row in allocation_facts if row["id"] in allocation_ids}

    history = extract_incremental_history(connection, cik, cutoff)
    returns = incremental_returns.calculate(history, acquisition_rows=[row for row in facts
                                                                      if row["tag"] in incremental_returns.ACQUISITION_TAGS])
    checks = []
    for window, item in returns["windows"].items():
        detail = {key: item[key] for key in ("status", "value", "reason", "delta_nopat", "delta_invested_capital")}
        detail.update(flags=[flag["message"] for flag in item["flags"]])
        detail.update(window=window, fiscal_years=item["fiscal_years"])
        checks.append(_check(cik, "incremental_returns", f"{window} 年增量资本回报", detail, item["sources"]))
    comparisons = {item["end"]: item for item in allocation["comparisons"]}
    for year in allocation["years"]:
        selected = year["metrics"]
        detail = {key: year[key] for key in ("start", "end", "issues")}
        detail["metrics"] = {key: {field: item[field] for field in ("value", "unit", "status", "method")}
                             for key, item in selected.items()}
        share_comparison = comparisons.get(year["end"])
        if share_comparison:
            detail["diluted_share_comparison"] = {key: share_comparison[key] for key in (
                "reference_end", "prior", "current", "change_pct", "status", "reason",
            )}
        ids = {key for item in selected.values() for key in item["evidence_ids"]}
        if share_comparison:
            ids.update(share_comparison["evidence_ids"])
        sources = [allocation_sources[key] for key in sorted(ids)]
        checks.append(_check(cik, "capital_allocation", f"{year['end']} 财年资本配置", detail, sources))
    return {"incremental_returns": returns, "capital_allocation": allocation,
            "allocation_sources": allocation_sources}, checks
