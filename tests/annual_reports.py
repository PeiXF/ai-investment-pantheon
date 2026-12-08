"""Synthetic annual reports written straight into a research database: one 10-K per fiscal year."""

import hashlib

from pantheon.storage.db import database


def add_company(connection, cik, name="Synthetic Co", ticker="SYNT", sic="3500"):
    connection.execute(
        "INSERT INTO company (cik, name, tickers, exchanges, sic, dataset, fetched_at) "
        "VALUES (?, ?, ?, '[\"NYSE\"]', ?, 'fixture', '2025-01-01T00:00:00+00:00')",
        (cik, name, f'["{ticker}"]', sic))


def add_annual_report(connection, cik, accession, year, facts, *, filed=None, available=None):
    """A 10-K for the fiscal year ending 31 December. Each fact is (taxonomy, tag, unit, start, end, kind, value);
    a None value is skipped. The report is filed on 15 February of the next year unless `filed` says otherwise."""
    filed = filed or f"{year + 1}-02-15"
    available = available or f"{filed}T21:00:00.000000+00:00"
    connection.execute(
        "INSERT INTO filing (cik, accession, form, filed, period_end, accepted_at, available_at, source, "
        "submissions_source, fetched_at) VALUES (?, ?, '10-K', ?, ?, ?, ?, 'https://www.sec.gov/x', 'x', ?)",
        (cik, accession, filed, f"{year}-12-31", available, available, available))
    for taxonomy, tag, unit, start, end, kind, value in facts:
        if value is None:
            continue
        # Evidence IDs take the first 16 characters of an observation ID, so it is a hash as in a real sync.
        identifier = hashlib.sha256(f"{accession}|{taxonomy}|{tag}|{start}|{end}".encode()).hexdigest()
        connection.execute(
            "INSERT INTO observation (id, cik, accession, taxonomy, tag, unit, start, end, kind, value, fact_filed, "
            "available_at, source, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'x', ?)",
            (identifier, cik, accession, taxonomy, tag, unit, start, end, kind, str(value),
             filed, available, available))


def annual(tag, value, year, *, taxonomy="us-gaap", unit="USD"):
    return taxonomy, tag, unit, f"{year}-01-01", f"{year}-12-31", "annual", value


def instant(tag, value, end, *, taxonomy="us-gaap", unit="USD"):
    return taxonomy, tag, unit, "", end, "instant", value


def seed_annual_reports(path, cik, reports, *, prefix, **company):
    """A company and its 10-Ks, one per (year, facts) in `reports`, with accessions `<prefix>-<yy>-<index>`."""
    with database(path) as connection:
        add_company(connection, cik, **company)
        for index, (year, facts) in enumerate(reports):
            add_annual_report(connection, cik, f"{prefix}-{year % 100:02d}-{index:06d}", year, facts)
        connection.commit()
