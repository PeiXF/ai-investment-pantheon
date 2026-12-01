"""Point-in-time annual inputs for deterministic company screening."""

from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
from itertools import combinations

from ..edgar.facts import CAPEX_FORMULAS, CFO, facts_at, filings_at
from ..edgar.sec import NEW_YORK, cik_number, cutoff_time


ANNUAL_FORMS = {"10-K", "10-K/A"}
OPERATING_INCOME = "OperatingIncomeLoss"
DEPRECIATION = ("DepreciationDepletionAndAmortization", "DepreciationAndAmortization")
OPERATING_TAGS = {OPERATING_INCOME, "GrossProfit", "OperatingExpenses", "Revenues", "CostsAndExpenses"}
PRETAX_INCOME = (
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
)
TAX_EXPENSE = "IncomeTaxExpenseBenefit"
CASH = "CashAndCashEquivalentsAtCarryingValue"
CASH_WITH_RESTRICTED = "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"
CASH_WITH_INVESTMENTS = "CashCashEquivalentsAndShortTermInvestments"
RESTRICTED_CASH = ("RestrictedCashAndCashEquivalents", "RestrictedCashAndCashEquivalentsAtCarryingValue")
RESTRICTED_CASH_PARTS = (("RestrictedCashAndCashEquivalentsCurrent", "RestrictedCashAndCashEquivalentsNoncurrent"),
                         ("RestrictedCash", "RestrictedCashEquivalents"))
CURRENT_LIABILITY_COMPONENTS = ("LiabilitiesCurrent", "AccountsPayableCurrent", "OtherLiabilitiesCurrent",
                                "ContractWithCustomerLiabilityCurrent")
LIABILITY_LINES = (
    "AccountsPayableCurrent", "AccountsPayableTradeCurrent", "AccountsPayableAndAccruedLiabilitiesCurrent",
    "AccruedLiabilitiesCurrent", "EmployeeRelatedLiabilitiesCurrent", "OtherAccruedLiabilitiesCurrent",
    "OtherLiabilitiesCurrent", "ContractWithCustomerLiabilityCurrent", "OperatingLeaseLiabilityCurrent",
    "TaxesPayableCurrent", "AccruedIncomeTaxesCurrent", "DividendsPayableCurrent", "InterestPayableCurrent",
)
LIABILITY_OVERLAPS = (
    {"AccountsPayableCurrent", "AccountsPayableTradeCurrent", "AccountsPayableAndAccruedLiabilitiesCurrent"},
    {"AccountsPayableAndAccruedLiabilitiesCurrent", "AccruedLiabilitiesCurrent", "EmployeeRelatedLiabilitiesCurrent"},
    {"AccountsPayableAndAccruedLiabilitiesCurrent", "AccruedLiabilitiesCurrent", "OtherAccruedLiabilitiesCurrent"},
    {"TaxesPayableCurrent", "AccruedIncomeTaxesCurrent"},
)
OTHER_SHORT_DEBT = ("OtherShortTermBorrowings", "ShortTermBankLoansAndNotesPayable")
TOTAL_DEBT = "DebtLongtermAndShorttermCombinedAmount"
TOTAL_DEBT_WITH_LEASES = "DebtAndCapitalLeaseObligations"
LONG_DEBT = "LongTermDebt"
LONG_CURRENT = "LongTermDebtCurrent"
LONG_NONCURRENT = "LongTermDebtNoncurrent"
LONG_WITH_LEASES = "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities"
LONG_CURRENT_WITH_LEASES = "LongTermDebtAndCapitalLeaseObligationsCurrent"
LONG_NONCURRENT_WITH_LEASES = "LongTermDebtAndCapitalLeaseObligations"
SHORT_BORROWINGS = "ShortTermBorrowings"
CURRENT_DEBT = "DebtCurrent"
COMMERCIAL_PAPER = "CommercialPaper"
FINANCE_LEASES = ("FinanceLeaseLiability", "CapitalLeaseObligations")
CURRENT_FINANCE_LEASES = ("FinanceLeaseLiabilityCurrent", "CapitalLeaseObligationsCurrent")
NONCURRENT_FINANCE_LEASES = ("FinanceLeaseLiabilityNoncurrent", "CapitalLeaseObligationsNoncurrent")
EQUITY = ("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "StockholdersEquity")
# Supplementary views only. They are shown beside the conservative measures and never enter the ranking.
OPERATING_LEASES = "OperatingLeaseLiability"
OPERATING_LEASE_PARTS = ("OperatingLeaseLiabilityCurrent", "OperatingLeaseLiabilityNoncurrent")
SHORT_TERM_INVESTMENTS = ("ShortTermInvestments", "MarketableSecuritiesCurrent",
                          "AvailableForSaleSecuritiesDebtSecuritiesCurrent")
SHARE_BASED_COMPENSATION = "ShareBasedCompensation"
SUPPLEMENTARY_DURATION_TAGS = {SHARE_BASED_COMPENSATION}
REVENUE = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet")
NONOPERATING = "NonoperatingIncomeExpense"
OPERATING_COST_LINES = (
    "CostOfRevenue", "CostOfGoodsAndServicesSold", "ResearchAndDevelopmentExpense",
    "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost",
    "ResearchAndDevelopmentAssetAcquiredOtherThanThroughBusinessCombinationWrittenOff",
    "SellingGeneralAndAdministrativeExpense", "SellingAndMarketingExpense", "GeneralAndAdministrativeExpense",
    "RestructuringSettlementAndImpairmentProvisions", "RestructuringCharges", "AssetImpairmentCharges",
)
EXPENSE_OVERLAPS = (
    {"CostOfRevenue", "CostOfGoodsAndServicesSold"},
    {"ResearchAndDevelopmentExpense", "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost"},
    {"ResearchAndDevelopmentExpense", "ResearchAndDevelopmentAssetAcquiredOtherThanThroughBusinessCombinationWrittenOff"},
    {"SellingGeneralAndAdministrativeExpense", "SellingAndMarketingExpense"},
    {"SellingGeneralAndAdministrativeExpense", "GeneralAndAdministrativeExpense"},
    {"RestructuringSettlementAndImpairmentProvisions", "RestructuringCharges"},
    {"RestructuringSettlementAndImpairmentProvisions", "AssetImpairmentCharges"},
)
DURATION_TAGS = {CFO, *CAPEX_FORMULAS, *OPERATING_TAGS, *DEPRECIATION, *PRETAX_INCOME, TAX_EXPENSE, *REVENUE}
SUPPORT_DURATION_TAGS = SUPPLEMENTARY_DURATION_TAGS | {NONOPERATING, *OPERATING_COST_LINES}
INSTANT_TAGS = {CASH, CASH_WITH_RESTRICTED, CASH_WITH_INVESTMENTS, "ShortTermInvestments", *RESTRICTED_CASH,
                *(tag for pair in RESTRICTED_CASH_PARTS for tag in pair), *CURRENT_LIABILITY_COMPONENTS,
                TOTAL_DEBT, TOTAL_DEBT_WITH_LEASES, LONG_DEBT, LONG_CURRENT, LONG_NONCURRENT,
                LONG_WITH_LEASES, LONG_CURRENT_WITH_LEASES, LONG_NONCURRENT_WITH_LEASES,
                SHORT_BORROWINGS, CURRENT_DEBT, COMMERCIAL_PAPER,
                *FINANCE_LEASES, *CURRENT_FINANCE_LEASES, *NONCURRENT_FINANCE_LEASES, *EQUITY,
                OPERATING_LEASES, *OPERATING_LEASE_PARTS, *SHORT_TERM_INVESTMENTS, *LIABILITY_LINES, *OTHER_SHORT_DEBT}
SOURCE_FIELDS = ("id", "cik", "accession", "form", "taxonomy", "tag", "unit", "start", "end",
                 "value", "available_at", "fact_filed", "source", "filing_source")


@dataclass(frozen=True)
class PredecessorHistory:
    """An issuer relationship and last usable fiscal end verified by the caller."""

    cik: str
    through: str
    source: str


class _Unavailable(ValueError):
    def __init__(self, reason, *, status="missing", code="missing_inputs"):
        super().__init__(reason)
        self.status = status
        self.code = code


def _date_in_new_york(timestamp):
    return datetime.fromisoformat(timestamp).astimezone(NEW_YORK).date()


def _serial(value, unit):
    if not value:
        return "0"
    text = format(value, "f" if unit == "USD" else ".8f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _source(row):
    return {key: row[key] for key in SOURCE_FIELDS}


def _unique(sources):
    return list({row["id"]: row for row in sources}.values())


def _result(unit, *, value=None, method=None, status="ok", code=None, reason=None, sources=(), details=None):
    return {
        "value": _serial(value, unit) if value is not None else None, "unit": unit, "method": method,
        "status": status, "code": code, "reason": reason, "sources": _unique(sources), "details": details or {},
    }


def _unavailable(unit, reason, *, status="missing", code="missing_inputs", sources=()):
    return _result(unit, status=status, code=code, reason=reason, sources=sources)


class _Inputs:
    def __init__(self, start, end, rows):
        self.start = start
        self.end = end
        self.rows = rows
        self.sources = []
        self.reconciliations = []

    def peek(self, tag, period, *, nonnegative=True):
        values = {row["value"] for row in self.rows.get((*period, tag), ())}
        if len(values) == 1:
            value = Decimal(values.pop())
            if not nonnegative or value >= 0:
                return value
        return None

    def read(self, tag, *, instant=None, duration=None, optional=False, nonnegative=False):
        period = ("", instant) if instant else duration or (self.start, self.end)
        rows = self.rows.get((*period, tag), ())
        values = {row["value"] for row in rows}
        if not rows:
            if optional:
                return None
            raise _Unavailable(f"缺少同份年报、同口径的 {tag}")
        if len(values) > 1:
            self.sources.extend(_source(row) for row in rows)
            raise _Unavailable(f"同份年报的 {tag} 存在冲突", status="noncomparable", code="conflicting_facts")
        row = rows[0]
        self.sources.append(_source(row))
        value = Decimal(row["value"])
        if nonnegative and value < 0:
            raise _Unavailable(f"{tag} 为负，无法按统一口径使用", status="noncomparable", code="invalid_sign")
        return value

    def first(self, tags, *, instant=None, nonnegative=False):
        for tag in tags:
            value = self.read(tag, instant=instant, optional=True, nonnegative=nonnegative)
            if value is not None:
                return value, tag
        raise _Unavailable(f"缺少可用的 {' / '.join(tags)}")


class _AnnualEvidence:
    def __init__(self, connection, cik, as_of, *, through=None):
        self.cik = cik
        self.filings = {row["accession"]: row for row in filings_at(connection, cik, as_of)
                        if row["form"] in ANNUAL_FORMS and row["period_end"]}
        self.rows = defaultdict(lambda: defaultdict(list))
        self.contexts = defaultdict(lambda: defaultdict(set))
        self.years = {row["period_end"] for row in self.filings.values()
                      if not through or row["period_end"] <= through}
        for row in facts_at(connection, cik, as_of, unit="USD", all_versions=True):
            accession, start, end, tag = (row[key] for key in ("accession", "start", "end", "tag"))
            if (accession not in self.filings or row["taxonomy"] != "us-gaap"
                    or end > self.filings[accession]["period_end"] or (through and end > through)):
                continue
            if tag in DURATION_TAGS and row["kind"] == "annual":
                self.contexts[end][accession].add(start)
                self.years.add(end)
            elif not ((tag in INSTANT_TAGS and row["kind"] == "instant")
                      or (tag in SUPPORT_DURATION_TAGS and row["kind"] == "annual")):
                # Supplementary and proof inputs do not define an issuer's fiscal calendar.
                continue
            self.rows[accession][(start, end, tag)].append(row)

    def versions(self, end, anchor_tags):
        for accession, filing in self.filings.items():
            rows = self.rows.get(accession, {})
            starts = [start for start in sorted(self.contexts[end].get(accession, ()))
                      if any((start, end, tag) in rows for tag in anchor_tags)]
            if starts:
                yield filing, starts, rows

    def start(self, end):
        first = next(self.versions(end, DURATION_TAGS), None)
        return first[1][0] if first and len(first[1]) == 1 else None

    def annual_filing(self, end):
        return next((row for row in self.filings.values() if row["period_end"] == end), None)


def _disagrees(sources, rows):
    conflicts = []
    for source in sources:
        key = (source["start"], source["end"], source["tag"])
        conflicts.extend(_source(row) for row in rows.get(key, ()) if source["value"] != row["value"])
    return conflicts


def _tied(first, second):
    if first["available_at"] == second["available_at"]:
        return True
    return first["filed"] == second["filed"] and (not first["accepted_at"] or not second["accepted_at"])


def _measure(evidence, end, unit, calculate, anchor_tags):
    versions = list(evidence.versions(end, anchor_tags))
    earlier_attempts = []
    for index, (filing, starts, rows) in enumerate(versions):
        if len(starts) != 1:
            return _unavailable(unit, "同份年报有多个全年起点", status="noncomparable", code="conflicting_periods")
        inputs = _Inputs(starts[0], end, rows)
        try:
            value, method, details = calculate(inputs)
        except _Unavailable as error:
            failed = _unavailable(unit, str(error), status=error.status, code=error.code, sources=inputs.sources)
            if error.status == "noncomparable":
                return earlier_attempts[0][0] if earlier_attempts else failed
            earlier_attempts.append((failed, starts[0], rows))
            continue
        # Only fall back to a complete filing when newer comparative disclosures did not change its inputs.
        if any(start != starts[0] for _, start, _ in earlier_attempts):
            return _unavailable(unit, "较新申报的全年起点不同", status="noncomparable", code="conflicting_periods",
                                sources=inputs.sources)
        competing = [version_rows for _, _, version_rows in earlier_attempts]
        competing.extend(other_rows for other, _, other_rows in versions[index + 1:] if _tied(filing, other))
        conflicts = [item for version_rows in competing for item in _disagrees(inputs.sources, version_rows)]
        if conflicts:
            return _unavailable(unit, "较新或同日申报存在不同数值，无法确认统一版本",
                                status="noncomparable", code="conflicting_versions", sources=inputs.sources + conflicts)
        if inputs.reconciliations:
            details = {**details, "reconciliations": inputs.reconciliations}
        return _result(unit, value=value, method=method, sources=inputs.sources, details=details)
    return earlier_attempts[0][0] if earlier_attempts else _unavailable(unit, "缺少可见的可比全年申报数据")


def _fcf(inputs):
    cfo = inputs.read(CFO)
    capex, tag = inputs.first(CAPEX_FORMULAS, nonnegative=True)
    return cfo - capex, CAPEX_FORMULAS[tag], {"operating_cash_flow": _serial(cfo, "USD"),
                                             "cash_capex": _serial(capex, "USD"), "capex_tag": tag}


def _exact_lines(inputs, candidates, columns, targets, overlaps):
    """Find a single supported decomposition that balances in every column."""
    values = {}
    for tag in candidates:
        figures = tuple(inputs.peek(tag, period) for period in columns)
        if None not in figures and any(figures):
            values[tag] = figures
    match = None
    for size in range(len(values) + 1):
        for lines in combinations(values, size):
            if any(len(group.intersection(lines)) > 1 for group in overlaps):
                continue
            if all(sum((values[tag][index] for tag in lines), Decimal(0)) == target
                   for index, target in enumerate(targets)):
                if match is not None:
                    return None
                match = lines
    return match


def _operating_income_from_pretax(inputs):
    current = (inputs.start, inputs.end)
    pretax = next((tag for tag in PRETAX_INCOME if inputs.peek(tag, current, nonnegative=False) is not None), None)
    revenue = next((tag for tag in REVENUE if inputs.peek(tag, current) is not None), None)
    if pretax is None or revenue is None:
        return None
    main = (pretax, NONOPERATING, revenue)
    periods = sorted({(start, end) for start, end, tag in inputs.rows if start and tag in main}, reverse=True)
    if len(periods) < 2 or len({end for _, end in periods}) != len(periods):
        return None
    targets = []
    for period in periods:
        before_tax = inputs.peek(pretax, period, nonnegative=False)
        nonoperating = inputs.peek(NONOPERATING, period, nonnegative=False)
        sales = inputs.peek(revenue, period)
        if None in (before_tax, nonoperating, sales):
            return None
        operating = before_tax - nonoperating
        if (*period, OPERATING_INCOME) in inputs.rows and (
            inputs.peek(OPERATING_INCOME, period, nonnegative=False) != operating
        ):
            return None
        targets.append(sales - operating)
    lines = _exact_lines(inputs, OPERATING_COST_LINES, periods, targets, EXPENSE_OVERLAPS)
    if not lines:
        return None
    for period in periods:
        for tag in (*main, *lines):
            inputs.read(tag, duration=period)
        if (*period, OPERATING_INCOME) in inputs.rows:
            inputs.read(OPERATING_INCOME, duration=period)
    inputs.reconciliations.append({"check": "operating_income_reconciled", "periods": [list(day) for day in periods],
                                   "pretax_tag": pretax, "nonoperating_tag": NONOPERATING, "revenue_tag": revenue,
                                   "cost_lines": list(lines)})
    return (inputs.peek(pretax, current, nonnegative=False) - inputs.peek(NONOPERATING, current, nonnegative=False),
            "pretax_income_less_nonoperating_items_reconciled_to_revenue_less_operating_costs")


def _operating_income(inputs):
    direct = inputs.read(OPERATING_INCOME, optional=True)
    if direct is not None:
        return direct, OPERATING_INCOME
    for sales_tag, costs_tag in (("GrossProfit", "OperatingExpenses"), ("Revenues", "CostsAndExpenses")):
        sales = inputs.read(sales_tag, optional=True)
        costs = inputs.read(costs_tag, optional=True, nonnegative=True)
        if sales is not None and costs is not None:
            return sales - costs, f"{sales_tag}_less_{costs_tag}"
    if (derived := _operating_income_from_pretax(inputs)) is not None:
        return derived
    raise _Unavailable("缺少同份年报直接披露或由完整销售额与经营成本复算的营业利润")


def _ebitda(inputs):
    operating, operating_method = _operating_income(inputs)
    depreciation, da_tag = inputs.first(DEPRECIATION, nonnegative=True)
    return operating + depreciation, "annual_operating_income_plus_consolidated_da", {
        "operating_income_method": operating_method, "da_tag": da_tag,
    }


def _revenue(inputs):
    value, tag = inputs.first(REVENUE, nonnegative=True)
    return value, "reported_annual_revenue", {"revenue_tag": tag}


def _without_leases(debt, leases):
    if debt is None or leases is None:
        return None
    if leases > debt:
        raise _Unavailable("融资租赁负债超过包含租赁的债务合计",
                           status="noncomparable", code="debt_scope_conflict")
    return debt - leases


def _commercial_paper_reconciles(read, paper, long_current):
    if paper is None or long_current is None or any(read(tag) for tag in OTHER_SHORT_DEBT):
        return False
    liabilities, payables, other, deferred_revenue = (read(tag) for tag in CURRENT_LIABILITY_COMPONENTS)
    return (None not in (liabilities, payables, other, deferred_revenue)
            and liabilities == payables + other + deferred_revenue + paper + long_current)


def _current_liabilities_reconcile(inputs, fixed):
    """Require the same disjoint set in both balance-sheet columns of one filing."""
    opening = (date.fromisoformat(inputs.start) - timedelta(days=1)).isoformat()
    columns = (("", inputs.end), ("", opening))
    targets = []
    corroborating = []
    for column in columns:
        total = inputs.peek("LiabilitiesCurrent", column)
        disclosed = {tag: inputs.peek(tag, column) for tag in fixed}
        # Any separate financing component must be accounted for. Absence alone does not establish zero.
        if total is None or None in disclosed.values():
            return False
        current_funding = sum(disclosed.values(), Decimal(0))
        paper = disclosed.get(COMMERCIAL_PAPER, Decimal(0))
        expected = {CURRENT_DEBT: current_funding, SHORT_BORROWINGS: paper, **{tag: 0 for tag in OTHER_SHORT_DEBT}}
        if COMMERCIAL_PAPER not in fixed:
            expected[COMMERCIAL_PAPER] = 0
        observed = [tag for tag in expected if (*column, tag) in inputs.rows]
        if any(inputs.peek(tag, column) != expected[tag] for tag in observed):
            return False
        corroborating.append(observed)
        targets.append(total - current_funding)
    candidates = LIABILITY_LINES + (() if LONG_CURRENT_WITH_LEASES in fixed else CURRENT_FINANCE_LEASES)
    lines = _exact_lines(inputs, candidates, columns, targets,
                         (*LIABILITY_OVERLAPS, set(CURRENT_FINANCE_LEASES)))
    if lines is None:
        return False
    zero_current = not {LONG_CURRENT, LONG_CURRENT_WITH_LEASES}.intersection(fixed)
    if zero_current:
        for column in columns:
            # The missing current portion is a permissible zero only when both debt columns establish it.
            total = inputs.peek(LONG_DEBT, column)
            if total is None or total != inputs.peek(LONG_NONCURRENT, column):
                return False
    for (_, day), checks in zip(columns, corroborating):
        for tag in ("LiabilitiesCurrent", *fixed, *lines, *checks, *((LONG_DEBT, LONG_NONCURRENT) if zero_current else ())):
            inputs.read(tag, instant=day)
    record = {"check": "current_liabilities_reconciled", "dates": [day for _, day in columns],
              "total_tag": "LiabilitiesCurrent", "fixed_tags": list(fixed), "other_lines": list(lines)}
    if record not in inputs.reconciliations:
        inputs.reconciliations.append(record)
    return True


def _short_borrowing_parts_explain(inputs, end, remainder):
    """Prove separately reported short-term funding without assuming rounding or adding nested detail."""
    period = ("", end)
    parts = {tag: inputs.peek(tag, period) for tag in (COMMERCIAL_PAPER, *OTHER_SHORT_DEBT)
             if (*period, tag) in inputs.rows}
    if (not parts or None in parts.values() or all(parts.get(tag) for tag in OTHER_SHORT_DEBT)
            or sum(parts.values(), Decimal(0)) != remainder):
        return ()
    for tag in parts:
        inputs.read(tag, instant=end)
    inputs.reconciliations.append({"check": "current_debt_reconciled_to_short_term_borrowings",
                                   "date": end, "parts": list(parts)})
    return tuple(parts)


def _debt(inputs, end):
    def read(tag):
        return inputs.read(tag, instant=end, optional=True, nonnegative=True)

    combined = read(TOTAL_DEBT)
    if combined is not None:
        return combined, TOTAL_DEBT, ((TOTAL_DEBT, 1),)

    def leases(tags):
        for tag in tags:
            if (value := read(tag)) is not None:
                return value, ((tag, -1),)
        return None, ()

    with_leases = read(TOTAL_DEBT_WITH_LEASES)
    if with_leases is not None:
        finance_leases, lease_parts = leases(FINANCE_LEASES)
        if finance_leases is None:
            lease_current, current_parts = leases(CURRENT_FINANCE_LEASES)
            lease_noncurrent, noncurrent_parts = leases(NONCURRENT_FINANCE_LEASES)
            if lease_current is not None and lease_noncurrent is not None:
                finance_leases = lease_current + lease_noncurrent
                lease_parts = current_parts + noncurrent_parts
        if (net := _without_leases(with_leases, finance_leases)) is not None:
            return (net, "combined_funded_debt_and_finance_leases_less_reported_finance_leases",
                    ((TOTAL_DEBT_WITH_LEASES, 1), *lease_parts))

    long = read(LONG_DEBT)
    long_current, long_noncurrent = read(LONG_CURRENT), read(LONG_NONCURRENT)
    long_parts, current_parts, noncurrent_parts = ((LONG_DEBT, 1),), ((LONG_CURRENT, 1),), ((LONG_NONCURRENT, 1),)
    if long_current is None and (gross_current := read(LONG_CURRENT_WITH_LEASES)) is not None:
        amount, adjustments = leases(CURRENT_FINANCE_LEASES)
        long_current = _without_leases(gross_current, amount)
        current_parts = ((LONG_CURRENT_WITH_LEASES, 1), *adjustments)
    if long_noncurrent is None and (gross_noncurrent := read(LONG_NONCURRENT_WITH_LEASES)) is not None:
        amount, adjustments = leases(NONCURRENT_FINANCE_LEASES)
        long_noncurrent = _without_leases(gross_noncurrent, amount)
        noncurrent_parts = ((LONG_NONCURRENT_WITH_LEASES, 1), *adjustments)
    if long is None and (gross_long := read(LONG_WITH_LEASES)) is not None:
        amount, adjustments = leases(FINANCE_LEASES)
        long = _without_leases(gross_long, amount)
        long_parts = ((LONG_WITH_LEASES, 1), *adjustments)
    if long_current is not None and long_noncurrent is not None:
        split = long_current + long_noncurrent
        if long is not None and long != split:
            raise _Unavailable("长期债务合计与流动、非流动分项不一致", status="noncomparable", code="debt_scope_conflict")
        if long is None:
            long_parts = current_parts + noncurrent_parts
        long = split
    short = read(SHORT_BORROWINGS)
    paper = read(COMMERCIAL_PAPER)
    if short is not None and long is not None:
        if paper is not None and paper > short:
            raise _Unavailable("商业票据超过短期借款合计，不能确认债务口径",
                               status="noncomparable", code="debt_scope_conflict")
        return long + short, "long_term_debt_plus_short_term_borrowings", (*long_parts, (SHORT_BORROWINGS, 1))

    current = read(CURRENT_DEBT)
    if current is None and long is not None and _commercial_paper_reconciles(read, paper, long_current):
        return (long + paper, "long_term_debt_plus_separately_reported_commercial_paper_reconciled_to_current_liabilities",
                (*long_parts, (COMMERCIAL_PAPER, 1)))
    if current is not None and long_noncurrent is not None and long_current is None:
        finance_leases, lease_parts = leases(CURRENT_FINANCE_LEASES)
        funded_current = _without_leases(current, finance_leases)
        if funded_current is not None:
            if (short is not None and short > funded_current) or (paper is not None and paper > funded_current):
                raise _Unavailable("短期融资分项超过流动债务", status="noncomparable", code="debt_scope_conflict")
            return (long_noncurrent + funded_current, "noncurrent_funded_debt_plus_current_debt_less_finance_leases",
                    (*noncurrent_parts, (CURRENT_DEBT, 1), *lease_parts))
    if long is None:
        raise _Unavailable("缺少同份年报中可拆分的长期债务合计")
    if current is None and (long_current is None and long == long_noncurrent
                            or long_current is not None and long_current <= long):
        fixed = ((current_parts[0][0],) if long_current is not None else ()) + (
            (COMMERCIAL_PAPER,) if paper is not None else ())
        if _current_liabilities_reconcile(inputs, fixed):
            if paper is None:
                return long, "long_term_debt_with_current_liabilities_reconciled_on_both_balance_sheet_dates", long_parts
            return (long + paper, "long_term_debt_plus_commercial_paper_with_current_liabilities_reconciled"
                    "_on_both_balance_sheet_dates", (*long_parts, (COMMERCIAL_PAPER, 1)))
    if current is None or long_current is None:
        raise _Unavailable("短期借款合计缺失，商业票据单项不足以确认全部借款")
    # DebtCurrent can include both current long-term debt and finance leases.
    # A zero remainder establishes zero short-term debt; otherwise reconcile the lease component explicitly.
    remainder = current - long_current
    parts = long_parts
    if remainder != 0:
        finance, lease_parts = leases(CURRENT_FINANCE_LEASES)
        if finance is None:
            if remainder > 0 and (short_parts := _short_borrowing_parts_explain(inputs, end, remainder)):
                return (long + remainder, "long_term_debt_plus_current_debt_reconciled_to_short_term_borrowings",
                        (*long_parts, *((tag, 1) for tag in short_parts)))
            raise _Unavailable("流动债务含多个分项，缺少融资租赁明细以核对短债")
        remainder -= finance
        parts = (*long_parts, (CURRENT_DEBT, 1), *((tag, -sign) for tag, sign in current_parts), *lease_parts)
    if remainder < 0 or (paper is not None and paper > remainder):
        raise _Unavailable("流动债务与长期债务流动部分、商业票据或融资租赁不一致",
                           status="noncomparable", code="debt_scope_conflict")
    return long + remainder, "long_term_debt_plus_reconciled_short_term_borrowings", parts


def _cash(inputs, end):
    def read(tag):
        return inputs.read(tag, instant=end, optional=True, nonnegative=True)

    if (cash := read(CASH)) is not None:
        return cash, CASH, ((CASH, 1),)
    with_restricted = read(CASH_WITH_RESTRICTED)
    if with_restricted is not None:
        restricted, tags = next(((value, (tag,)) for tag in RESTRICTED_CASH
                                 if (value := read(tag)) is not None), (None, ()))
        for pair in RESTRICTED_CASH_PARTS:
            if restricted is not None:
                break
            first, second = (read(tag) for tag in pair)
            if first is not None and second is not None:
                restricted = first + second
                tags = pair
        if restricted is not None:
            if restricted > with_restricted:
                raise _Unavailable("受限现金超过含受限现金的总额", status="noncomparable", code="cash_scope_conflict")
            return (with_restricted - restricted, "total_cash_and_restricted_cash_less_reported_restricted_cash",
                    ((CASH_WITH_RESTRICTED, 1), *((tag, -1) for tag in tags)))
    with_investments, investments = read(CASH_WITH_INVESTMENTS), read("ShortTermInvestments")
    if with_investments is not None and investments is not None:
        if investments > with_investments:
            raise _Unavailable("短期投资超过现金及短期投资合计", status="noncomparable", code="cash_scope_conflict")
        return (with_investments - investments, "cash_and_short_term_investments_less_reported_short_term_investments",
                ((CASH_WITH_INVESTMENTS, 1), ("ShortTermInvestments", -1)))
    raise _Unavailable("缺少同份年报中可单独确认的现金及现金等价物")


def _net_debt_at(inputs, end):
    debt, debt_method, debt_parts = _debt(inputs, end)
    cash, cash_method, cash_parts = _cash(inputs, end)
    components = defaultdict(int)
    for tag, sign in debt_parts:
        components[tag] += sign
    return debt - cash, {"debt_method": debt_method, "cash_method": cash_method,
                         "funded_debt": _serial(debt, "USD"), "cash_equivalents": _serial(cash, "USD"),
                         "debt_components": {tag: sign for tag, sign in components.items() if sign},
                         "cash_components": dict(cash_parts)}


def _net_debt(inputs):
    net, details = _net_debt_at(inputs, inputs.end)
    return net, "reported_funded_debt_minus_cash_equivalents", details


def _leverage(inputs):
    net, _, details = _net_debt(inputs)
    earnings, _, earnings_details = _ebitda(inputs)
    if earnings <= 0:
        raise _Unavailable("全年 EBITDA 代理值非正，杠杆倍数不适用",
                           status="noncomparable", code="nonpositive_ebitda")
    return net / earnings, "funded_net_debt_over_annual_ebitda_proxy", {
        **details, **earnings_details, "ebitda": _serial(earnings, "USD"),
    }


def _capital(inputs, net_debt_at=None):
    net_debt_at = net_debt_at or _net_debt_at
    opening = (date.fromisoformat(inputs.start) - timedelta(days=1)).isoformat()
    opening_net, opening_details = net_debt_at(inputs, opening)
    closing_net, closing_details = net_debt_at(inputs, inputs.end)
    opening_equity, opening_tag = inputs.first(EQUITY, instant=opening)
    closing_equity, closing_tag = inputs.first(EQUITY, instant=inputs.end)
    if opening_tag != closing_tag:
        raise _Unavailable("期初和期末股东权益归属口径不同", status="noncomparable", code="equity_scope_conflict")
    opening_capital, closing_capital = opening_net + opening_equity, closing_net + closing_equity
    return (opening_capital + closing_capital) / 2, "average_equity_plus_funded_debt_minus_cash_equivalents", {
        "opening": _serial(opening_capital, "USD"), "closing": _serial(closing_capital, "USD"),
        "both_positive": opening_capital > 0 and closing_capital > 0, "equity_tag": opening_tag,
        "opening_net_debt_details": opening_details, "closing_net_debt_details": closing_details,
    }


def _roic(inputs, net_debt_at=None):
    capital, _, details = _capital(inputs, net_debt_at)
    if not details["both_positive"]:
        raise _Unavailable("期初或期末投入资本代理值非正，ROIC 不适用",
                           status="noncomparable", code="nonpositive_invested_capital")
    operating, tax_rate, tax_details = _taxed_operating_result(inputs)
    return 100 * operating * (1 - tax_rate) / capital, "effective_tax_nopat_over_average_funded_capital", {
        **details, **tax_details, "average_invested_capital": _serial(capital, "USD"),
    }


def _reader(inputs, end):
    return lambda tag: inputs.read(tag, instant=end, optional=True, nonnegative=True)


def _finance_leases(inputs, end):
    read = _reader(inputs, end)
    for tag in FINANCE_LEASES:
        if (value := read(tag)) is not None:
            return value, tag
    current = next((value for tag in CURRENT_FINANCE_LEASES if (value := read(tag)) is not None), None)
    noncurrent = next((value for tag in NONCURRENT_FINANCE_LEASES if (value := read(tag)) is not None), None)
    if current is not None and noncurrent is not None:
        return current + noncurrent, "finance_lease_current_plus_noncurrent"
    return None, None


def _operating_leases(inputs, end):
    read = _reader(inputs, end)
    if (total := read(OPERATING_LEASES)) is not None:
        return total, OPERATING_LEASES
    current, noncurrent = (read(tag) for tag in OPERATING_LEASE_PARTS)
    if current is not None and noncurrent is not None:
        return current + noncurrent, "operating_lease_current_plus_noncurrent"
    raise _Unavailable("缺少经营租赁负债，含租赁的净债务不计算")


def _net_debt_with_leases(inputs):
    debt, debt_method, _ = _debt(inputs, inputs.end)
    cash, cash_method, _ = _cash(inputs, inputs.end)
    operating, operating_tag = _operating_leases(inputs, inputs.end)
    finance, finance_tag = _finance_leases(inputs, inputs.end)
    details = {"debt_method": debt_method, "cash_method": cash_method, "funded_debt": _serial(debt, "USD"),
               "cash_equivalents": _serial(cash, "USD"), "operating_leases": _serial(operating, "USD"),
               "operating_lease_tag": operating_tag, "finance_leases": None, "finance_lease_tag": finance_tag}
    # The combined debt tag may already carry finance leases, so they are not added a second time.
    if finance is None or debt_method == TOTAL_DEBT:
        return debt + operating - cash, "funded_debt_plus_operating_leases_minus_cash", details
    details["finance_leases"] = _serial(finance, "USD")
    return debt + finance + operating - cash, "funded_debt_plus_finance_and_operating_leases_minus_cash", details


def _leverage_with_leases(inputs):
    net, _, details = _net_debt_with_leases(inputs)
    earnings, _, earnings_details = _ebitda(inputs)
    if earnings <= 0:
        raise _Unavailable("全年 EBITDA 代理值非正，杠杆倍数不适用", status="noncomparable", code="nonpositive_ebitda")
    # EBITDA is not lease-adjusted, so this overstates leverage when rent sits in operating expense.
    return net / earnings, "net_debt_with_leases_over_unadjusted_ebitda_proxy", {
        **details, **earnings_details, "ebitda": _serial(earnings, "USD"),
    }


def _net_debt_less_investments_at(inputs, end):
    net, details = _net_debt_at(inputs, end)
    read = _reader(inputs, end)
    for tag in SHORT_TERM_INVESTMENTS:
        if (investments := read(tag)) is not None:
            return net - investments, {**details, "short_term_investments": _serial(investments, "USD"),
                                       "investments_tag": tag}
    raise _Unavailable("缺少短期投资标签，扣除短期投资的净债务不计算")


def _net_debt_less_investments(inputs):
    net, details = _net_debt_less_investments_at(inputs, inputs.end)
    return net, "funded_debt_minus_cash_and_short_term_investments", details


def _roic_less_investments(inputs):
    value, _, details = _roic(inputs, _net_debt_less_investments_at)
    return value, "effective_tax_nopat_over_average_capital_net_of_short_term_investments", details


def _fcf_after_sbc(inputs):
    fcf, method, details = _fcf(inputs)
    compensation = inputs.read(SHARE_BASED_COMPENSATION, nonnegative=True)
    return fcf - compensation, f"{method}_minus_share_based_compensation", {
        **details, "share_based_compensation": _serial(compensation, "USD"),
    }


def _supplementary(current, end, year_records, years):
    """Side views for basis sensitivity: computed like the core measures, excluded from ranking and dates."""
    if current is None or end is None:
        return {}
    views = {
        "net_debt_with_leases": _measure(current, end, "USD", _net_debt_with_leases, DURATION_TAGS),
        "net_debt_with_leases_to_ebitda": _measure(current, end, "x", _leverage_with_leases,
                                                   {*OPERATING_TAGS, *DEPRECIATION}),
        "net_debt_less_investments": _measure(current, end, "USD", _net_debt_less_investments, DURATION_TAGS),
    }
    for index, year in enumerate(year_records[:years], 1):
        evidence = current if year["cik"] == current.cik and year["consecutive"] else None
        for key, unit, calculate, anchors in (
            (f"fcf_after_sbc_y{index}", "USD", _fcf_after_sbc, {CFO, *CAPEX_FORMULAS}),
            (f"roic_y{index}_pct_less_investments", "%", _roic_less_investments,
             {*OPERATING_TAGS, *PRETAX_INCOME, TAX_EXPENSE}),
        ):
            if index > 3 and key.startswith("fcf"):
                continue
            views[key] = (_measure(evidence, year["end"], unit, calculate, anchors) if evidence and year["end"]
                          else _unavailable(unit, "没有可与前一财年连续比较的全年申报"))
    return views


def _taxed_operating_result(inputs):
    operating, operating_method = _operating_income(inputs)
    pretax, pretax_tag = inputs.first(PRETAX_INCOME)
    taxes = inputs.read(TAX_EXPENSE)
    if pretax <= 0 or not 0 <= taxes < pretax:
        raise _Unavailable("税前利得与税费无法形成可比有效税率", status="noncomparable", code="invalid_effective_tax_rate")
    tax_rate = taxes / pretax
    return operating, tax_rate, {
        "effective_tax_rate_pct": _serial(100 * tax_rate, "%"), "pretax_income_tag": pretax_tag,
        "operating_income_method": operating_method,
    }


def _closing_capital_earnings(inputs):
    net_debt, funding = _net_debt_at(inputs, inputs.end)
    equity, equity_tag = inputs.first(EQUITY, instant=inputs.end)
    _, _, tax_details = _taxed_operating_result(inputs)
    capital = net_debt + equity
    return capital, "closing_equity_plus_funded_debt_minus_cash_equivalents", {
        **tax_details, "closing": _serial(capital, "USD"), "equity_tag": equity_tag,
        "closing_net_debt_details": funding,
    }


def _prior_end(end, start, candidates):
    ending = date.fromisoformat(end)
    target = date.fromisoformat(start) - timedelta(days=1) if start else ending - timedelta(days=365)
    recent = [date.fromisoformat(candidate) for candidate in candidates if candidate < end
              and 350 <= (ending - date.fromisoformat(candidate)).days <= 385]
    if target in recent:
        return target.isoformat(), True
    if not start and len(recent) == 1:
        return recent[0].isoformat(), True
    return target.isoformat(), False


def _year(evidence, end, *, linked):
    start = evidence.start(end) if evidence else None
    fact_context = {"start": start, "end": end, "days": (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
                    if start else None, "cik": evidence.cik if evidence else None, "consecutive": linked}
    if not evidence:
        gap = "没有可与前一财年连续比较的全年申报" if end else "截至筛选日未找到全年申报"
        return {**fact_context, "fcf": _unavailable("USD", gap), "ebitda": _unavailable("USD", gap),
                "invested_capital": _unavailable("USD", gap), "roic_pct": _unavailable("%", gap),
                "revenue": _unavailable("USD", gap)}
    return {
        **fact_context, "fcf": _measure(evidence, end, "USD", _fcf, {CFO, *CAPEX_FORMULAS}),
        "ebitda": _measure(evidence, end, "USD", _ebitda, {*OPERATING_TAGS, *DEPRECIATION}),
        "invested_capital": _measure(evidence, end, "USD", _capital, DURATION_TAGS),
        "roic_pct": _measure(evidence, end, "%", _roic, {*OPERATING_TAGS, *PRETAX_INCOME, TAX_EXPENSE}),
        "revenue": _measure(evidence, end, "USD", _revenue, REVENUE),
    }


def extract_metrics(connection, cik, as_of, *, years=3, predecessor=None):
    """Return decimal strings, fiscal coverage and filing-level audit records for one issuer."""
    if years not in (3, 4, 5):
        raise ValueError("筛选财年数应为 3 至 5")
    cik, cutoff = cik_number(cik), cutoff_time(as_of)
    current = _AnnualEvidence(connection, cik, cutoff)
    by_end = {end: current for end in current.years}
    current_end = max(current.years, default=None)
    relationship = None
    if predecessor is not None:
        related = cik_number(predecessor.cik)
        through = date.fromisoformat(predecessor.through)
        if related == cik or not predecessor.source.strip() or through > _date_in_new_york(cutoff):
            raise ValueError("前身历史需要不同 CIK、可见的截止财年和核验来源")
        previous = _AnnualEvidence(connection, related, cutoff, through=through.isoformat())
        relationship = {**asdict(predecessor), "cik": related, "history_only": current_end is None}
        for end in previous.years:
            if current_end is None or end < current_end:
                by_end.setdefault(end, previous)

    latest_end = max(by_end, default=None)
    with localcontext() as context:
        context.prec = 220
        end, linked = latest_end, bool(latest_end)
        year_records = []
        for _ in range(years):
            year = _year(by_end.get(end) if linked else None, end, linked=linked)
            year_records.append(year)
            if end:
                end, linked = _prior_end(end, year["start"], by_end)
        if current_end is None and latest_end:
            reason = "仅有前身历史财年，当前发行人的完整财年尚不可得"
            metrics = {key: _unavailable(unit, reason, code="predecessor_history_only")
                       for key, unit in (("roic_pct", "%"), ("ebitda", "USD"),
                                         ("net_debt", "USD"), ("net_debt_to_ebitda", "x"))}
        else:
            metrics = {
                "roic_pct": year_records[0]["roic_pct"], "ebitda": year_records[0]["ebitda"],
                "net_debt": _measure(current, current_end, "USD", _net_debt, DURATION_TAGS),
                "net_debt_to_ebitda": _measure(current, current_end, "x", _leverage, {*OPERATING_TAGS, *DEPRECIATION}),
            }

        supplementary = _supplementary(current if current_end else None, current_end, year_records, years)

    primary = by_end[latest_end].annual_filing(latest_end) if latest_end else None
    sources = [source for year in year_records for key in ("fcf", "ebitda", "invested_capital", "roic_pct", "revenue")
               for source in year[key]["sources"]] + [source for metric in metrics.values() for source in metric["sources"]]
    available = max((source["available_at"] for source in sources + ([primary] if primary else [])), default=None)
    flat = dict(metrics)
    for index, year in enumerate(year_records, 1):
        flat.update({f"fcf_y{index}": year["fcf"], f"roic_y{index}_pct": year["roic_pct"], f"revenue_y{index}": year["revenue"],
                     f"invested_capital_y{index}": year["invested_capital"], f"ebitda_y{index}": year["ebitda"]})
    noncomparable = {key: item["reason"] for key, item in flat.items() if item["status"] == "noncomparable"}
    fcf_methods = {year["fcf"]["method"] for year in year_records[:3] if year["fcf"]["status"] == "ok"}
    if len(fcf_methods) > 1:
        noncomparable.update({f"fcf_y{index}": "三个财年的现金购置口径不一致，需从原文确认是否可比"
                              for index, year in enumerate(year_records[:3], 1) if year["fcf"]["status"] == "ok"})
    equity_scopes = {year["roic_pct"]["details"]["equity_tag"] for year in year_records if year["roic_pct"]["status"] == "ok"}
    if len(equity_scopes) > 1:
        noncomparable.update({f"roic_y{index}_pct": "跨财年的投入资本权益归属口径不同"
                              for index, year in enumerate(year_records, 1) if year["roic_pct"]["status"] == "ok"})
    return {
        "cik": cik, "as_of": cutoff, "fiscal_year_end": latest_end,
        "source": primary["source"] if primary else None,
        "data_as_of": _date_in_new_york(available).isoformat() if available else None, "data_available_at": available,
        "fiscal_years": year_records, "predecessor": relationship, "metrics": metrics,
        **{key: item["value"] for key, item in flat.items()},
        "noncomparable": noncomparable, "supplementary": supplementary,
    }


def extract_incremental_history(connection, cik, as_of):
    """Collect six consecutive fiscal periods with matched annual earnings and closing capital."""
    cik, cutoff = cik_number(cik), cutoff_time(as_of)
    evidence = _AnnualEvidence(connection, cik, cutoff)
    end = max(evidence.years, default=None)
    linked = bool(end)
    periods = []
    with localcontext() as context:
        context.prec = 220
        for _ in range(6):
            start = evidence.start(end) if linked else None
            days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1 if start else None
            record = {"start": start, "end": end, "days": days, "cik": cik, "consecutive": linked}
            if linked:
                measure = _measure(evidence, end, "USD", _closing_capital_earnings,
                                   {*OPERATING_TAGS, *PRETAX_INCOME, TAX_EXPENSE})
                record["capital_earnings"] = measure
                record["revenue"] = _incremental_revenue(evidence, start, end, measure)
            else:
                for key in ("capital_earnings", "revenue"):
                    record[key] = _unavailable("USD", "没有可与其他财年连续比较的全年申报")
            periods.append(record)
            if end is not None:
                end, linked = _prior_end(end, start, evidence.years)
    return {"cik": cik, "as_of": cutoff, "fiscal_years": periods}


def _incremental_revenue(evidence, start, end, measure):
    if measure["status"] != "ok":
        return _unavailable("USD", "缺少已匹配资本和盈利的年报。")
    accession = measure["sources"][0]["accession"]
    inputs = _Inputs(start, end, evidence.rows[accession])
    try:
        value, method, details = _revenue(inputs)
    except _Unavailable as error:
        return _unavailable("USD", str(error), status=error.status, code=error.code, sources=inputs.sources)
    return _result("USD", value=value, method=method, sources=inputs.sources, details=details)
