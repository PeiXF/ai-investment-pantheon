"""Index the evidence saved with a Codex research memo."""

EVIDENCE_COLLECTIONS = ("passages", "facts", "filings", "calculations", "capital_checks", "segment_facts")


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

