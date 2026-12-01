from pantheon.finance import capital_allocation as allocation


def filing(accession, year, *, available=None, form="10-K"):
    return {"accession": accession, "form": form, "period_end": f"{year}-12-31",
            "available_at": available or f"{year + 1}-02-01T20:00:00+00:00"}


def observation(accession, year, tag, value, *, unit="USD", start=None, end=None, kind="annual", ambiguous=False):
    return {"id": f"O-{accession}-{year}-{tag}-{value}", "accession": accession, "tag": tag,
            "taxonomy": "us-gaap", "unit": unit, "start": start or f"{year}-01-01", "end": end or f"{year}-12-31",
            "kind": kind, "value": str(value), "ambiguous": ambiguous}


def annual_facts(accession, year, *, acquisitions=0, repurchases=20, shares=100, cfo=120, capex=27):
    rows = [observation(accession, year, tag, value) for tag, value in (
        (allocation.CFO, cfo), ("PaymentsToAcquireProductiveAssets", capex),
        ("PaymentsToAcquireBusinessesNetOfCashAcquired", acquisitions), ("PaymentsForRepurchaseOfCommonStock", repurchases),
    ) if value is not None]
    return [*rows, observation(accession, year, allocation.DILUTED_SHARES, shares, unit="shares")]


def test_uses_same_filing_for_annual_cash_and_keeps_multiple_cash_tags_separate():
    filings = [filing("A", 2024), filing("B", 2023), filing("C", 2022)]
    facts = annual_facts("A", 2024, acquisitions=3) + annual_facts("B", 2023) + annual_facts("C", 2022)
    separate_cash = observation("A", 2024, "PaymentsToAcquireBusinessTwoNetOfCashAcquired", 80)
    capex_only = observation("A", 2024, "PaymentsToAcquirePropertyPlantAndEquipment", 24)
    dividends_total = observation("A", 2024, "PaymentsOfDividends", 11)
    dividends_common = observation("A", 2024, "PaymentsOfDividendsCommonStock", 8)
    result = allocation.calculate([*facts, separate_cash, capex_only, dividends_total, dividends_common], filings)
    latest = result["years"][0]["metrics"]
    assert result["status"] == "ready"
    assert latest["acquisition_cash"]["value"] == "3" and latest["separately_tagged_business_cash"]["value"] == "80"
    assert latest["dividends"]["value"] == "11" and dividends_common["id"] not in result["evidence_ids"]
    assert latest["cash_after_asset_purchases"]["value"] == "93"
    assert capex_only["id"] not in result["evidence_ids"]
    assert latest["cash_after_asset_purchases"]["evidence_ids"] == [facts[0]["id"], facts[1]["id"]]
    assert latest["repurchases"]["value"] == "20"


def test_absent_observation_remains_unknown_while_reported_zero_is_retained():
    filings = [filing("A", 2024), filing("B", 2023)]
    facts = annual_facts("A", 2024, acquisitions=None, repurchases=None) + annual_facts("B", 2023, acquisitions=0)
    result = allocation.calculate(facts, filings)
    latest, prior = (year["metrics"] for year in result["years"])
    assert result["status"] == "mixed"
    assert latest["acquisition_cash"]["value"] is None and latest["acquisition_cash"]["status"] == "missing"
    assert latest["repurchases"]["value"] is None
    assert prior["acquisition_cash"]["value"] == "0" and prior["acquisition_cash"]["status"] == "ok"


def test_share_count_can_rise_despite_cash_spent_on_repurchase_using_comparatives_in_same_filing():
    filings = [filing("B", 2024), filing("A", 2023)]
    current = annual_facts("B", 2024, repurchases=45, shares=105)
    older_unadjusted = annual_facts("A", 2023, repurchases=10, shares=10)
    recent_comparative = observation("B", 2023, allocation.DILUTED_SHARES, 100, unit="shares")
    result = allocation.calculate([*current, *older_unadjusted, recent_comparative], filings)
    comparison, = result["comparisons"]
    assert comparison["status"] == "ok"
    assert comparison["prior"] == "100" and comparison["current"] == "105" and comparison["change_pct"] == "5"
    assert comparison["accession"] == "B"
    assert comparison["evidence_ids"] == [recent_comparative["id"], current[-1]["id"]]
    assert result["years"][0]["metrics"]["repurchases"]["value"] == "45"
    unsafe = allocation.calculate([*current, *older_unadjusted], filings)["comparisons"][0]
    assert unsafe["status"] == "missing" and unsafe["change_pct"] is None


def test_earlier_single_filing_pair_matches_selected_current_share_base():
    filings = [filing("C", 2025), filing("B", 2024), filing("A", 2023)]
    previous = observation("B", 2023, allocation.DILUTED_SHARES, 100, unit="shares")
    recent = annual_facts("C", 2024, shares=105)
    balanced = allocation.calculate([*recent, *annual_facts("B", 2024, shares=105), previous], filings)
    year = next(item for item in balanced["years"] if item["end"] == "2024-12-31")
    comparison = next(item for item in balanced["comparisons"] if item["end"] == year["end"])
    assert year["accession"] == "C" and comparison["accession"] == "B"
    assert comparison["change_pct"] == "5"
    split = allocation.calculate([*recent, *annual_facts("B", 2024, shares=10), previous], filings)
    assert next(item for item in split["comparisons"] if item["end"] == year["end"])["status"] == "missing"


def test_amendment_or_conflict_blocks_stale_amount_without_splicing_statements():
    reports = [filing("B", 2024, available="2025-03-01T20:00:00+00:00", form="10-K/A"),
               filing("A", 2024), filing("Q", 2024, form="10-Q")]
    facts = annual_facts("A", 2024)
    restated = observation("B", 2024, "PaymentsForRepurchaseOfCommonStock", 50)
    newer_incomplete = observation("B", 2024, "PaymentsOfDividends", 80)
    quarterly = observation("Q", 2024, "PaymentsOfDividends", 99)
    result = allocation.calculate([*facts, restated, newer_incomplete, quarterly], reports)
    selected, = result["years"]
    assert selected["accession"] == "A"
    assert selected["metrics"]["repurchases"] == {
        "value": None, "unit": "USD", "method": "PaymentsForRepurchaseOfCommonStock", "status": "conflicting",
        "evidence_ids": sorted([facts[3]["id"], restated["id"]]),
    }
    assert selected["metrics"]["dividends"]["status"] == "missing"
    assert not {newer_incomplete["id"], quarterly["id"]} & set(result["evidence_ids"])


def test_tied_annual_versions_and_wrong_length_or_negative_source_are_explicit():
    filings = [filing("A", 2024), filing("B", 2024), filing("OLD", 2023)]
    annual = annual_facts("B", 2024, capex=-1)
    wrong_length = observation("B", 2024, "PaymentsOfDividends", 9, start="2024-03-01")
    competing = observation("A", 2024, allocation.CFO, 121)
    result = allocation.calculate([*annual, wrong_length, competing], filings)
    latest, old = result["years"]
    assert latest["metrics"]["operating_cash_flow"]["status"] == "conflicting"
    assert latest["metrics"]["productive_asset_purchases"]["status"] == "invalid"
    assert latest["metrics"]["dividends"]["status"] == "missing"
    assert old["accession"] is None and old["issues"]


def test_uses_at_most_five_years_and_reports_no_annual_cash_evidence():
    filings = [filing(str(year), year) for year in range(2019, 2025)]
    facts = annual_facts("2019", 2019)
    result = allocation.calculate(facts, filings)
    assert result["status"] == "insufficient" and result["evidence_ids"] == []
    assert [year["end"] for year in result["years"]] == [f"{year}-12-31" for year in range(2024, 2019, -1)]
