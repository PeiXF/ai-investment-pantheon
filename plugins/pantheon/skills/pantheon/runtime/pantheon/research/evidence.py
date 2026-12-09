"""Index the evidence saved with a Codex research memo."""

EVIDENCE_COLLECTIONS = ("passages", "facts", "filings", "calculations", "capital_checks", "segment_facts", "market",
                        "classification", "expectations", "cycle", "safety", "growth", "peers", "base_rates")
TIER_LABELS = {1: "一级", 2: "二级", 3: "三级"}
# Passage labels of material the company publishes itself, kept for memos saved before passages carried a tier.
COMPANY_MATERIAL_LABELS = {"业绩附件", "申报附件"}


def tier(record):
    """Evidence tier of a record.

    1: SEC filings and official government data such as Treasury yields (Y-), including figures computed from them.
    2: material the company publishes itself, such as press releases and presentations attached to an 8-K.
    3: third-party sources such as market quotes (Q-), which must record the data license that permits their use.
    """
    declared = record.get("tier")
    if declared == 3:
        if not record.get("license"):
            raise ValueError(f"第三方证据须先记录数据授权：{record.get('id')}")
        return 3
    if declared in (1, 2):
        return declared
    if str(record.get("id", "")).startswith("T-") and record.get("label") in COMPANY_MATERIAL_LABELS:
        return 2
    return 1


def records(evidence):
    return {row["id"]: row for kind in EVIDENCE_COLLECTIONS
            for row in evidence.get(kind, [])}


def new_disclosure_ids(evidence, previous):
    if previous is None:
        return []
    current, prior = records(evidence), records(previous["evidence"])

    def available_at(row):
        return row.get("available_at") or max((current[key].get("available_at", "")
                                               for key in row.get("inputs", ()) if key in current), default="")

    return [key for key, row in current.items()
            if prior.get(key) != row and available_at(row) > previous["as_of"]]

