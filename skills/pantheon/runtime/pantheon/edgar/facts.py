from collections import defaultdict
from datetime import datetime

from .sec import NEW_YORK, cik_number, cutoff_time


CFO = "NetCashProvidedByUsedInOperatingActivities"
ANNUAL_FORMS = {"10-K", "10-K/A"}
QUARTERLY_FORMS = {"10-Q", "10-Q/A"}
CAPEX_FORMULAS = {
    "PaymentsToAcquireProductiveAssets": "reported_cfo_minus_productive_assets_purchases",
    "PaymentsToAcquirePropertyPlantAndEquipment": "reported_cfo_minus_total_capex",
}


def filings_at(connection, cik, as_of):
    return [dict(row) for row in connection.execute(
        """SELECT * FROM filing WHERE cik = ? AND available_at <= ?
           ORDER BY available_at DESC, accession""", (cik_number(cik), cutoff_time(as_of)),
    )]


def latest_period_filings(filings, forms):
    """Order the reports for the newest covered period by when they became public."""
    candidates = [row for row in filings if row["form"] in forms]
    latest_period = max((row["period_end"] or "" for row in candidates), default=None)
    return sorted((row for row in candidates if (row["period_end"] or "") == latest_period),
                  key=lambda row: (row["available_at"], row["accession"]), reverse=True)


def later_period(filing, reference):
    if reference is None:
        return True
    if filing["period_end"] and reference["period_end"]:
        return filing["period_end"] > reference["period_end"]
    return filing["available_at"] > reference["available_at"]


def context_key(row):
    return tuple(row[key] for key in ("taxonomy", "tag", "unit", "start", "end"))


def compact_fact(row):
    return {
        **{key: row[key] for key in ("accession", "taxonomy", "tag", "unit", "start", "end",
            "kind", "value", "available_at", "fact_filed", "source", "filing_source", "ambiguous")},
        "id": "O-" + row["id"][:16],
    }


def facts_at(connection, cik, as_of, *, tag=None, unit=None, all_versions=False):
    cutoff = cutoff_time(as_of)
    local_date = datetime.fromisoformat(cutoff).astimezone(NEW_YORK).date().isoformat()
    matching = [dict(row) for row in connection.execute(
        """SELECT o.*, f.source AS filing_source, f.form, f.filed, f.accepted_at,
                  f.period_end AS filing_period_end
           FROM observation o JOIN filing f USING (cik, accession)
           WHERE o.cik = ? AND f.available_at <= ? AND o.available_at <= ? AND o.end <= ?
           AND (? IS NULL OR o.tag = ?) AND (? IS NULL OR o.unit = ?)
           ORDER BY o.available_at DESC, o.taxonomy, o.tag, o.unit, o.end DESC,
                    o.start, o.accession, o.id""",
        (cik_number(cik), cutoff, cutoff, local_date, tag, tag, unit, unit),
    )]
    contexts = defaultdict(list)
    for row in matching:
        contexts[context_key(row)].append(row)
    result = []
    for rows in contexts.values():
        # Same-time competing disclosures, and same-accession conflicts, stay visible together.
        latest = rows[0]["available_at"]
        latest_day = datetime.fromisoformat(latest).astimezone(NEW_YORK).date().isoformat()
        same_day = [row for row in rows if
                    datetime.fromisoformat(row["available_at"]).astimezone(NEW_YORK).date().isoformat() == latest_day]
        uncertain_order = any(row["accepted_at"] is None for row in same_day)
        selected = same_day if uncertain_order else [row for row in rows if row["available_at"] == latest]
        ambiguous = len({row["value"] for row in selected}) > 1
        selected_ids = {row["id"] for row in selected}
        for row in rows if all_versions else selected:
            is_latest = row["id"] in selected_ids
            result.append({**row, "latest": is_latest, "ambiguous": is_latest and ambiguous})
    return result
