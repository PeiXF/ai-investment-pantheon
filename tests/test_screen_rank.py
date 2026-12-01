from datetime import date

import pytest

from pantheon.screening.rank import Rules, rank_universe


AS_OF = date(2026, 11, 24)


def issuer(ticker, returns=(15, 15, 15), **overrides):
    return {
        "ticker": ticker, "company": ticker, "scope": "us_non_financial", "data_as_of": "2026-02-20",
        "fiscal_year_end": "2025-12-31", "source": "sample annual reports",
        "fcf_y1": "20", "fcf_y2": "16", "fcf_y3": "12", "net_debt": "20", "ebitda": "10",
        **{f"roic_y{year}_pct": str(value) for year, value in enumerate(returns, 1)},
        **overrides,
    }


def by_ticker(outcome):
    return {row["ticker"]: row for row in outcome["rows"]}


def annual_audit(row, *roic_reasons):
    row["fiscal_years"] = []
    for year in range(1, 4):
        start = f"{2026 - year}-01-01"
        end = f"{2026 - year}-12-31"
        sources = [{"id": f"O-{tag}-{year}", "accession": "0001234567-26-000001", "start": start, "end": end}
                   for tag in ("cfo", "capex")]
        row["fiscal_years"].append({
            "start": start, "end": end, "consecutive": True,
            "fcf": {"status": "ok", "value": row[f"fcf_y{year}"], "sources": sources},
            "roic_pct": {"reason": roic_reasons[year - 1] if len(roic_reasons) >= year else None},
        })
    return row


def test_sustained_returns_outrank_the_peak_without_changing_the_comparator():
    sources = [issuer("PEAK", (55, 14, 7)), issuer("STEADY", (16, 17, 15)), issuer("UNDER", (9, 15, 15))]
    outcome = rank_universe(sources, Rules(AS_OF, limit=2, review_limit=0))
    rows = by_ticker(outcome)
    assert outcome["stability"] == {
        "old_top": ["PEAK", "STEADY"], "new_top": ["STEADY", "UNDER"],
        "retained": ["STEADY"], "added": ["UNDER"], "removed": ["PEAK"],
    }
    assert rows["STEADY"]["rank_change"] == 1
    assert rows["PEAK"]["roic_median_pct"] == "14"
    assert rows["PEAK"]["roic_lower_quartile_pct"] == "7"
    assert rows["PEAK"]["flags"][:2] == ["wide_roic_spread", "latest_roic_peak"]


def test_distinguish_unavailable_out_of_scope_and_structurally_incomparable():
    sources = [
        issuer("MISS", (), roic_pct="20"),
        issuer("NEG", invested_capital_y2="-1"),
        issuer("THIN", invested_capital_y3="1", revenue_y3="100"),
        issuer("ZERO", ebitda="0"),
        issuer("CONFLICT", roic_y2_pct=None, noncomparable={"roic_y2_pct": "比较报表金额冲突"}),
        issuer("BANK", (), scope="specialized", source=None),
        issuer("FUTURE", data_as_of="2026-11-25"),
        issuer("STALE", fiscal_year_end="2024-12-31"),
    ]
    outcome = rank_universe(sources, Rules(AS_OF))
    rows = by_ticker(outcome)
    assert outcome["counts"] == {
        "eligible": 0, "deferred": 0, "insufficient": 3, "not_comparable": 4, "out_of_scope": 1,
    }
    assert rows["MISS"]["legacy_rank"] == 1
    assert rows["MISS"]["missing_fields"] == ["roic_y1_pct", "roic_y2_pct", "roic_y3_pct"]
    assert rows["NEG"]["noncomparable_fields"] == {"roic_y2_pct": "投入资本分母为零或负数"}
    assert "roic_y3_pct" in rows["THIN"]["noncomparable_fields"]
    assert rows["ZERO"]["legacy_status"] == "deferred"
    assert rows["CONFLICT"]["missing_fields"] == []
    assert all(rows[key]["rank"] is None for key in rows)
    assert outcome["coverage"]["universe_count"] == 8


def test_conservative_ebitda_and_net_cash_prevent_peak_denominator_rewards():
    sources = [
        issuer("PEAK", ebitda="20", ebitda_y2="5", ebitda_y3="10", net_debt="32"),
        issuer("CASH", net_debt="-1000", ebitda="0.1"),
        issuer("NORMAL", net_debt="0", ebitda="10"),
        issuer("LOSS", ebitda_y2="-1", ebitda_y3="0"),
    ]
    rows = by_ticker(rank_universe(sources, Rules(AS_OF)))
    assert rows["PEAK"]["legacy_status"] == "eligible"
    assert rows["PEAK"]["status"] == "deferred"
    assert rows["PEAK"]["net_debt_to_ebitda"] == "1.6"
    assert rows["PEAK"]["conservative_leverage"] == "3.2"
    assert rows["CASH"]["conservative_leverage"] == rows["NORMAL"]["conservative_leverage"] == "0"
    assert rows["CASH"]["net_debt_to_ebitda"] == "-10000"
    assert rows["LOSS"]["status"] == "not_comparable"


def test_joint_leverage_uses_its_own_ebitda_and_never_crosses_an_explicit_gap():
    sources = [
        issuer("JOINT", net_debt="8", ebitda="5", ebitda_y2="5", ebitda_y3="10", net_debt_to_ebitda="1.6",
               metrics={"net_debt_to_ebitda": {"status": "ok", "details": {"ebitda": "20"}}}),
        issuer("MISSING", net_debt="20", ebitda="10", net_debt_to_ebitda=None),
        issuer("ZERO", net_debt="20", ebitda="10", net_debt_to_ebitda="2",
               metrics={"net_debt_to_ebitda": {"status": "ok", "details": {"ebitda": "0"}}}),
    ]
    rows = by_ticker(rank_universe(sources, Rules(AS_OF)))
    assert rows["JOINT"]["net_debt_to_ebitda"] == "1.6"
    assert rows["JOINT"]["conservative_leverage"] == "3.2"
    assert rows["JOINT"]["legacy_status"] == "eligible"
    assert rows["JOINT"]["status"] == "deferred"
    assert rows["MISSING"]["missing_fields"] == ["net_debt_to_ebitda"]
    assert rows["MISSING"]["legacy_rank"] is None
    assert rows["ZERO"]["legacy_status"] == "deferred"
    assert rows["ZERO"]["status"] == "not_comparable"
    assert rows["ZERO"]["conservative_leverage"] is None


def test_near_gate_review_and_core_share_budget_without_assigning_missing_rows():
    sources = [issuer("LEAD", (25, 25, 25)), issuer("CONTENDER", (13, 13, 13)),
               issuer("NEAR", (9, 9, 9)), issuer("FAR", (6, 6, 6)), issuer("MISS", ())]
    result = rank_universe(sources, Rules(AS_OF, limit=2, review_limit=1))
    assert result["stability"]["new_top"] == ["LEAD", "CONTENDER"]
    assert [slot["ticker"] for slot in result["research_slots"]] == ["LEAD", "NEAR"]
    assert result["research_slots"][1]["assignment"] == "review"
    assert "投入资本" in result["research_slots"][1]["check"]
    assert by_ticker(result)["CONTENDER"]["assignment"] == "reserve"
    assert rank_universe(sources, Rules(AS_OF, limit=0))["research_slots"] == []


def test_coverage_recovery_is_bounded_and_does_not_rank_unreconciled_rows():
    comparable = issuer("CORE", (25, 25, 25))
    limited = annual_audit(issuer("LIMITED", (18, 19)), None, None, "无年初投入资本")
    no_audit = issuer("NOAUDIT", (22, 22))
    weak = annual_audit(issuer("WEAK", (1, 2)))
    short = annual_audit(issuer("SHORT", (40, 40)))
    short["fiscal_years"][0]["fcf"]["sources"] = []
    crossed = annual_audit(issuer("CROSSED", (50, 50)))
    crossed["fiscal_years"][0]["fcf"]["sources"][0]["accession"] = "0001234567-26-000002"
    repeated = annual_audit(issuer("REPEATED", (60, 60)))
    repeated["fiscal_years"][1] = repeated["fiscal_years"][0]
    result = rank_universe([comparable, no_audit, weak, short, crossed, repeated, limited],
                           Rules(AS_OF, limit=3, review_limit=2))
    assert [slot["ticker"] for slot in result["research_slots"]] == ["CORE", "LIMITED"]
    review = result["research_slots"][1]
    assert review["assignment"] == "review" and review["rank"] is None
    assert "2023-12-31" in review["check"] and "投入资本" in review["check"]
    assert by_ticker(result)["LIMITED"]["status"] == "insufficient"


def test_common_debt_blocker_can_be_reviewed_with_three_audited_positive_fcf_years():
    debt_reason = "商业票据与短期借款合计尚未对平"
    positive = annual_audit(issuer("AUDIT", (), net_debt_to_ebitda=None,
                                  metrics={"net_debt_to_ebitda": {"reason": debt_reason}}),
                            debt_reason, "融资租赁附注无法对平长期债务", debt_reason)
    unrelated = annual_audit(issuer("OTHER", (), net_debt_to_ebitda=None,
                                   metrics={"net_debt_to_ebitda": {"reason": debt_reason}}),
                             debt_reason, "缺少所得税费用", debt_reason)
    result = rank_universe([unrelated, positive], Rules(AS_OF, limit=3, review_limit=2))
    slot, = result["research_slots"]
    assert slot["ticker"] == "AUDIT" and slot["assignment"] == "review" and slot["rank"] is None
    assert "10-K 债务附注" in slot["check"] and "商业票据" in slot["check"]
    assert by_ticker(result)["OTHER"]["data_review_check"] is None


def test_step_change_in_positive_capital_is_flagged_without_disqualification():
    sources = [issuer("LEAD", (25, 25, 25)),
               issuer("CAPSHIFT", invested_capital_y1="40", invested_capital_y2="80", invested_capital_y3="90")]
    result = rank_universe(sources, Rules(AS_OF, limit=2, review_limit=1))
    row = by_ticker(result)["CAPSHIFT"]
    assert row["status"] == "eligible" and row["rank"] == 2
    assert "latest_capital_far_from_median" in row["flags"]
    assert row["assignment"] == "review" and "分母变化" in row["review_check"]


def test_five_year_window_requires_complete_coverage_and_uses_lower_quartile():
    sources = [issuer("FIVE", (28, 17, 18, 8, 2)), issuer("THREE", (40, 38, 39))]
    outcome = rank_universe(sources, Rules(AS_OF, roic_years=5))
    rows = by_ticker(outcome)
    assert rows["FIVE"]["roic_lower_quartile_pct"] == "8"
    assert rows["FIVE"]["roic_median_pct"] == "17"
    assert rows["THREE"]["status"] == "insufficient"
    assert rows["THREE"]["legacy_rank"] == 1


def test_rank_requires_the_universe_to_be_fixed_and_deduplicated():
    with pytest.raises(ValueError, match="去重"):
        rank_universe([issuer("DUP"), issuer("DUP")], Rules(AS_OF))


def supplementary(**values):
    return {key: {"status": "ok", "value": value} for key, value in values.items()}


def test_basis_sensitivity_notes_flipped_gates_without_changing_ranks():
    plain = [issuer("LEASE"), issuer("CASHY", net_debt="40"), issuer("SBC")]
    adjusted = [
        issuer("LEASE", supplementary=supplementary(net_debt_with_leases="45")),
        issuer("CASHY", net_debt="40", supplementary=supplementary(net_debt_less_investments="10")),
        issuer("SBC", supplementary=supplementary(fcf_after_sbc_y1="-1", fcf_after_sbc_y2="-2", fcf_after_sbc_y3="5",
                                                  net_debt_with_leases="25")),
    ]
    rules = Rules(AS_OF, limit=3, review_limit=0)
    before, after = by_ticker(rank_universe(plain, rules)), by_ticker(rank_universe(adjusted, rules))
    for ticker in before:
        def core(row):
            return {key: value for key, value in row.items() if key != "basis_sensitivity"}
        assert core(after[ticker]) == core(before[ticker])
    lease = after["LEASE"]["basis_sensitivity"]
    assert [(note["gate"], note["basis"], note["value"]) for note in lease] == [("leverage", "net_debt_with_leases", "4.5")]
    assert "超过 3 倍门槛" in lease[0]["message"] and after["LEASE"]["status"] == "eligible"
    assert after["CASHY"]["status"] == "deferred"
    assert [note["basis"] for note in after["CASHY"]["basis_sensitivity"]] == ["net_debt_less_investments"]
    assert [note["gate"] for note in after["SBC"]["basis_sensitivity"]] == ["cash"]
    assert all(row["basis_sensitivity"] == [] for row in before.values())
