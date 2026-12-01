#!/usr/bin/env python3
"""Check publication dates against two ISO-date research cutoffs on stdin."""

from datetime import date
import json
import sys


def iso_date(value, field):
    if not isinstance(value, str):
        raise ValueError(f"{field} must use YYYY-MM-DD")
    parsed = date.fromisoformat(value)
    if value != parsed.isoformat():
        raise ValueError(f"{field} must use YYYY-MM-DD")
    return parsed


def check_dates(data):
    baseline = iso_date(data["baseline_as_of"], "baseline_as_of")
    current = iso_date(data["as_of"], "as_of")
    if current < baseline:
        raise ValueError("as_of must be on or after baseline_as_of")

    entries = data["evidence"]
    if not isinstance(entries, list):
        raise ValueError("evidence must be an array")
    result = {key: [] for key in ("candidates", "background", "same_day_review", "after_cutoff", "undated")}
    for evidence in entries:
        timestamp = evidence.get("published_at")
        if timestamp is None:
            result["undated"].append(evidence)
            continue
        published = iso_date(timestamp, "published_at")
        if published < baseline:
            category = "background"
        elif published == baseline:
            category = "same_day_review"
        elif published > current:
            category = "after_cutoff"
        else:
            category = "candidates"
        result[category].append(evidence)
    return result


if __name__ == "__main__":
    try:
        print(json.dumps(check_dates(json.load(sys.stdin)), ensure_ascii=False, indent=2))
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        print(f"Invalid update evidence: {error}", file=sys.stderr)
        sys.exit(1)
