"""Verify figures that a memo quotes verbatim from SEC filing text.

Standardized facts (O-) and program calculations (C-) remain the only recomputed numbers.
Text figures carry what Company Facts cannot: customer concentration, segment commentary,
backlog, headcount and similar disclosures that appear only in filing prose. The program
checks that the quote occurs in the cited SEC passage and that the stated value, unit and
scale occur inside that quote. It does not reconcile the figure with other filings.
"""

import re
from decimal import Decimal, localcontext
from unicodedata import normalize

from .business_check import BOILERPLATE, _sec_passage
from .claims import validate_qualitative_text
from .draft import DraftValidationError, draft_issue, evidence_ids, issues_at


FIELDS = {"evidence_id", "quote", "subject", "value", "unit", "scale"}
UNITS = ("percent", "percentage_points", "basis_points", "USD", "shares", "count")
SCALES = {"": 1, "thousand": 10**3, "million": 10**6, "billion": 10**9, "trillion": 10**12}
MAX_FIGURES = 12
MIN_QUOTE, MAX_QUOTE = 20, 300
VALUE = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")
TYPOGRAPHY = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"',
                            "−": "-", " ": " "})
CURRENCY = r"us\$|\$|usd\b"
SIGN = r"[+-]\s*|negative\s+"
SCALE = r"thousand|million|billion|trillion"
SUFFIX = r"%|percent(?:age points?)?\b|basis points?\b|shares?\b|dollars?\b"
QUALIFIERS = rf"(?:\s?(?P<scale>{SCALE})s?\b)?(?:\s?(?P<suffix>{SUFFIX}))?"
TOKEN = re.compile(
    rf"(?<![\w.,])(?P<sign>{SIGN})?(?:(?P<currency>{CURRENCY})\s*)?(?P<inner_sign>{SIGN})?"
    r"(?<![\w.,])(?P<number>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?!\d|[.,]\d|-?[a-z])"
    + QUALIFIERS,
)
ACCOUNTING_QUALIFIERS = re.compile(QUALIFIERS)
RANGE_LINK = r"[-–—]|\b(?:to|through)\b"
QUANTITY_END = rf"\d(?:\s*(?:{SCALE})s?\b)?(?:\s*(?:{SUFFIX}))?"
RANGE_BEGIN = re.compile(rf"{QUANTITY_END}\s*(?:{RANGE_LINK})$")
RANGE_END = re.compile(rf"\s*(?:{RANGE_LINK})\s*(?:(?:{CURRENCY})\s*)?[+-]?\s*\d")
ACCOUNTING_PREFIX = re.compile(
    r"(?:\b(?:was|were|is|are|of|at|totaled|totalled|amounted to|equaled|reported|recorded|recognized)\b|[=:])$"
)
DISPLAY = {"percent": "{value}%", "percentage_points": "{value} 个百分点", "basis_points": "{value} 个基点",
           "USD": "{amount} 美元", "shares": "{amount} 股", "count": "{amount}"}


def comparable(text):
    """Normalize width, typography, whitespace and case before verbatim matching."""
    return " ".join(normalize("NFKC", text).translate(TYPOGRAPHY).split()).casefold()


def _unit(currency, suffix):
    suffix = suffix or ""
    if suffix in {"%", "percent"}:
        return "percent"
    if suffix.startswith("percentage point"):
        return "percentage_points"
    if suffix.startswith("basis point"):
        return "basis_points"
    if currency or suffix.startswith("dollar"):
        return "USD"
    if suffix.startswith("share"):
        return "shares"
    return "count"


def _located_tokens(text):
    """Yield complete figures and their spans in normalized text."""
    for match in TOKEN.finditer(text):
        start, end = match.span()
        before, after = text[:start].rstrip(), text[end:].lstrip()
        if (match["sign"] and match["inner_sign"]) or RANGE_END.match(after):
            continue
        sign = (match["sign"] or match["inner_sign"] or "").strip()
        # The matcher may consume the dash as a sign or start immediately after it.
        if before.endswith("-") or RANGE_BEGIN.search(before + ("-" if sign == "-" else "")):
            continue
        raw = match["number"]
        value = Decimal(raw.replace(",", ""))
        scale, suffix = match["scale"], match["suffix"]
        unit = _unit(match["currency"], suffix)
        negative = sign in {"-", "negative"}
        if before.endswith("(") and after.startswith(")"):
            tail = ACCOUNTING_QUALIFIERS.match(after, 1)
            if (scale and tail["scale"]) or (suffix and tail["suffix"]):
                continue
            scale = scale or tail["scale"]
            unit = _unit(match["currency"], suffix or tail["suffix"])
            # A parenthetical aside or footnote is not a signed amount. Require an explicit unit
            # or scale and a value position when parentheses are the only sign.
            if not sign and (unit == "count" and not scale or not ACCOUNTING_PREFIX.search(before[:-1].rstrip())):
                continue
            negative = negative or not sign
            start, end = len(before) - 1, len(text) - len(after) + tail.end()
        if not sign and unit == "count" and not scale and "," not in raw and "." not in raw and 1900 <= value <= 2100:
            continue  # A bare year or fiscal-year label is a date, not a disclosed quantity.
        yield (value.copy_negate() if negative else value, unit, scale or ""), (start, end)


def tokens(quote):
    """Return the (value, unit, scale) triples written in a quote."""
    return {figure for figure, _ in _located_tokens(comparable(quote))}


def _excerpt_tokens(quote, passage):
    text, excerpt = comparable(passage), comparable(quote)
    spans = [match.span() for match in re.finditer(re.escape(excerpt), text)]
    if not spans:
        return None
    return {figure for figure, (start, end) in _located_tokens(text)
            if any(left <= start and end <= right for left, right in spans)}


def _plain(value):
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _passages(snapshot):
    return {row["id"]: row for row in snapshot.get("passages", ())
            if row["id"].startswith("T-") and not row.get("ambiguous")}


def _verified(item, passages, seen):
    if not isinstance(item, dict) or item.keys() != FIELDS:
        raise DraftValidationError.at("", "原文数字需要 evidence_id、quote、subject、value、unit 和 scale")
    passage = passages.get(item["evidence_id"]) if isinstance(item["evidence_id"], str) else None
    if passage is None or not _sec_passage(passage):
        raise DraftValidationError.at("evidence_id", "原文数字须引用本次可用的 SEC 正文段落")
    if fields := [key for key in sorted(FIELDS - {"evidence_id"}) if not isinstance(item[key], str)]:
        raise DraftValidationError([draft_issue(key, "原文数字的各字段须为字符串") for key in fields])
    subject = item["subject"].strip()
    if not 2 <= len(subject) <= 40:
        raise DraftValidationError.at("subject", "原文数字的 subject 需用二至四十个字说明它衡量什么")
    try:
        validate_qualitative_text(subject)
    except ValueError as error:
        raise DraftValidationError.at("subject", str(error)) from None
    if not VALUE.fullmatch(item["value"]) or len(item["value"]) > 40:
        raise DraftValidationError.at("value", "原文数字的 value 须照抄原文数字，去掉千分位并保留明确的负号")
    if fields := [key for key, allowed in (("unit", UNITS), ("scale", SCALES)) if item[key] not in allowed]:
        raise DraftValidationError([draft_issue(key, "原文数字的 unit 或 scale 不在支持范围内") for key in fields])

    quote = " ".join(item["quote"].split())
    if not MIN_QUOTE <= len(quote) <= MAX_QUOTE:
        raise DraftValidationError.at("quote", f"原文数字的摘录应为 {MIN_QUOTE}–{MAX_QUOTE} 个字符的一句或半句")
    if "|" in quote:
        raise DraftValidationError.at("quote", "表格行中的数字无法确认行列口径，请改用标准化财务事实")
    figures = _excerpt_tokens(quote, passage["text"])
    if figures is None:
        raise DraftValidationError.at("quote", "原文数字的摘录无法在所引 SEC 正文中逐字定位")
    if BOILERPLATE.search(quote):
        raise DraftValidationError.at("quote", "前瞻性声明等套话不能作为数字依据")
    value = Decimal(item["value"])
    expected = value, item["unit"], item["scale"]
    if expected not in figures:
        possible_fields = {
            field for index, field in enumerate(("value", "unit", "scale"))
            if any(figure[:index] + figure[index + 1:] == expected[:index] + expected[index + 1:]
                   for figure in figures)
        }
        path = min(possible_fields) if len(possible_fields) == 1 else ""
        raise DraftValidationError.at(path, "原文数字的数值、符号、单位或量级与摘录不符")
    key = (item["evidence_id"], comparable(quote), *expected)
    if key in seen:
        raise DraftValidationError.at("", "原文数字存在重复项")
    seen.add(key)

    with localcontext() as context:
        context.prec = 60
        amount = value if item["unit"] in {"percent", "percentage_points", "basis_points"} else value * SCALES[item["scale"]]
    return {
        "evidence_id": item["evidence_id"], "quote": quote, "subject": subject,
        "value": item["value"], "unit": item["unit"], "scale": item["scale"], "normalized_value": _plain(amount),
        **{key: passage.get(key) for key in ("accession", "form", "label", "locator", "source", "filed", "period_end")},
    }


def validate(figures, snapshot):
    """Return verified figures, or raise when any quote, number or source cannot be confirmed."""
    if not isinstance(figures, list) or len(figures) > MAX_FIGURES:
        raise ValueError(f"原文数字应为最多{MAX_FIGURES}项的列表")
    passages, seen = _passages(snapshot), set()
    verified, issues = [], []
    for index, item in enumerate(figures):
        try:
            verified.append(_verified(item, passages, seen))
        except ValueError as error:
            issues.extend(issues_at(error, f"[{index}]", evidence_ids(item, "evidence_id")))
    if issues:
        raise DraftValidationError(issues)
    return verified


def render_figure(item, passage=None):
    """Render the program-checked figure next to the exact quote it came from."""
    quoted_value = Decimal(item["value"])
    if passage and (quoted_value, item["unit"], item["scale"]) not in (
        _excerpt_tokens(item["quote"], passage["text"]) or ()
    ):
        return f"{item['subject']}：原文数字待复核。原文：“{item['quote']}”"
    amount = Decimal(item["normalized_value"])
    value = DISPLAY[item["unit"]].format(value=_plain(quoted_value), amount=f"{amount:,f}")
    return f"{item['subject']}：{value}。原文：“{item['quote']}”"
