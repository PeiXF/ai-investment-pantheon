#!/usr/bin/env python3
"""Rank a supplied US equity universe for further research using a normalized CSV."""

import argparse
import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile


TICKER_PATTERN = re.compile(r"[A-Z0-9][A-Z0-9.\-]{0,19}\Z")
INPUT_FIELDS = (
    "ticker", "company", "scope", "data_as_of", "fiscal_year_end", "source",
    "fcf_y1", "fcf_y2", "fcf_y3", "roic_pct", "net_debt", "ebitda", "pe",
)
METRICS = ("fcf_y1", "fcf_y2", "fcf_y3", "roic_pct", "net_debt", "ebitda")
SCOPES = {"us_non_financial", "specialized", "outside_scope"}
OUTPUT_FIELDS = (
    "rank", "ticker", "company", "status", "next_step", "reason",
    "positive_fcf_years", "roic_pct", "net_debt_to_ebitda", "pe",
    "scope", "data_as_of", "fiscal_year_end", "source",
)


@dataclass(frozen=True)
class Rules:
    as_of: date
    limit: int = 30
    min_positive_fcf_years: int = 2
    min_roic_pct: Decimal = Decimal("10")
    max_leverage: Decimal = Decimal("3")
    max_fiscal_age_days: int = 550


def ticker(text):
    value = text.strip().upper()
    if not TICKER_PATTERN.fullmatch(value):
        raise ValueError(f"无效证券代码 {text!r}")
    return value


def iso_date(text):
    parsed = date.fromisoformat(text)
    if text != parsed.isoformat():
        raise ValueError("日期须为 YYYY-MM-DD")
    return parsed


def number(text):
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        raise ValueError("须为点号小数或整数") from None
    if not value.is_finite() or abs(value.adjusted()) > 100:
        raise ValueError("须为有限数值并使用通常的财务单位")
    return value


def read_data(path):
    rows = {}
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, strict=True)
        headers = [header.strip().lower() for header in reader.fieldnames or ()]
        if "ticker" not in headers or len(set(headers)) != len(headers):
            raise ValueError("财务表须为 CSV，包含 ticker 列，且列名须唯一")
        reader.fieldnames = headers
        for data in reader:
            if None in data:
                raise ValueError(f"CSV 第 {reader.line_num} 行多于表头列数")
            row = {key: (data.get(key) or "").strip() for key in INPUT_FIELDS}
            if not any(row.values()):
                continue
            try:
                symbol = ticker(row["ticker"])
            except ValueError as error:
                raise ValueError(f"CSV 第 {reader.line_num} 行：{error}") from None
            row["ticker"] = symbol
            if symbol not in rows:
                rows[symbol] = []
            if row not in rows[symbol]:
                rows[symbol].append(row)
    return rows


def read_universe(path):
    content = path.read_text(encoding="utf-8-sig")
    tokens = re.split(r"[\s,]+", content.strip())
    if tokens and tokens[0].lower() == "ticker":
        tokens.pop(0)
    return list(dict.fromkeys(ticker(token) for token in tokens if token))


def reject(row, status, reason):
    row.update(status=status, next_step="", reason=reason)
    return row


def require_inputs(data, rules):
    missing = []
    for field in ("scope", "data_as_of", "fiscal_year_end", "source", *METRICS):
        if not data[field]:
            missing.append(field)
    if missing:
        raise ValueError("缺少 " + "、".join(missing))
    if data["scope"] not in SCOPES:
        raise ValueError("scope 无法识别")
    try:
        snapshot = iso_date(data["data_as_of"])
        fiscal_end = iso_date(data["fiscal_year_end"])
    except ValueError:
        raise ValueError("数据截至日或财年末格式无效") from None
    if not fiscal_end <= snapshot <= rules.as_of:
        raise ValueError("财年末、数据截至日与研究日顺序不符")
    if (rules.as_of - fiscal_end).days > rules.max_fiscal_age_days:
        raise ValueError(f"最近财年距研究日超过 {rules.max_fiscal_age_days} 天")

    values = {}
    for key in METRICS:
        try:
            values[key] = number(data[key])
        except ValueError:
            raise ValueError(f"{key} 无法按统一口径读取") from None
    return values


def screen_company(symbol, matches, rules):
    row = {key: "" for key in OUTPUT_FIELDS}
    row["ticker"] = symbol
    if not matches:
        return reject(row, "资料不足", "没有匹配的财务记录")
    if len(matches) > 1:
        return reject(row, "资料不足", "同一代码有冲突记录，需先核对证券和数据版本")

    data = matches[0]
    for field in ("company", "scope", "data_as_of", "fiscal_year_end", "source"):
        row[field] = data[field]
    if data["scope"] in {"specialized", "outside_scope"}:
        return reject(row, "暂缓", "需适配行业口径或超出本次研究范围")
    try:
        metrics = require_inputs(data, rules)
    except ValueError as error:
        return reject(row, "资料不足", str(error))

    positive = sum(metrics[key] > 0 for key in METRICS[:3])
    capital_return = metrics["roic_pct"]
    earnings = metrics["ebitda"]
    row.update(positive_fcf_years=positive, roic_pct=capital_return)
    if data["pe"]:
        try:
            pe = number(data["pe"])
        except ValueError:
            pass
        else:
            if pe > 0:
                row["pe"] = pe

    reasons = []
    if positive < rules.min_positive_fcf_years:
        reasons.append(f"3 年仅 {positive} 年 FCF 为正")
    if capital_return < rules.min_roic_pct:
        reasons.append(f"ROIC {decimal_text(capital_return)}% 低于门槛")
    if earnings <= 0:
        reasons.append("EBITDA 非正，常规杠杆倍数不适用")
    else:
        leverage = metrics["net_debt"] / earnings
        row["net_debt_to_ebitda"] = leverage
        if leverage > rules.max_leverage:
            reasons.append(f"净债务 / EBITDA {decimal_text(leverage)} 超过门槛")
    if reasons:
        return reject(row, "暂缓", "；".join(reasons))

    row.update(
        status="值得初筛",
        next_step="候补",
        reason=(
            f"3 年中 {positive} 年 FCF 为正，ROIC {decimal_text(capital_return)}%，"
            f"净债务 / EBITDA {decimal_text(row['net_debt_to_ebitda'])}"
        ),
    )
    return row


def screen(data, universe, rules):
    rows = [screen_company(symbol, data.get(symbol, []), rules) for symbol in universe]
    candidates = sorted(
        (row for row in rows if row["status"] == "值得初筛"),
        key=lambda row: (-row["positive_fcf_years"], -row["roic_pct"], row["net_debt_to_ebitda"], row["ticker"]),
    )
    for rank, row in enumerate(candidates, 1):
        row["rank"] = rank
        if rank <= rules.limit:
            row["next_step"] = "单家公司快速初筛"
    others = [row for row in rows if row["status"] != "值得初筛"]
    return candidates + others


def decimal_text(value):
    if value == 0:
        return "0"
    return format(value.normalize(), "f")


def csv_cell(value):
    if isinstance(value, Decimal):
        return decimal_text(value)
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def write_results(path, rows):
    with NamedTemporaryFile(
        mode="w", encoding="utf-8-sig", newline="", dir=path.parent, delete=False
    ) as file:
        temporary = Path(file.name)
        try:
            writer = csv.DictWriter(file, OUTPUT_FIELDS)
            writer.writeheader()
            writer.writerows({key: csv_cell(value) for key, value in row.items()} for row in rows)
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def summary(rows, rules):
    statuses = ("值得初筛", "暂缓", "资料不足")
    counts = {status: sum(row["status"] == status for row in rows) for status in statuses}
    selected = [row for row in rows if row["next_step"] == "单家公司快速初筛"]
    compact_fields = ("rank", "ticker", "company", "reason", "data_as_of", "fiscal_year_end", "source")
    return {
        "as_of": rules.as_of.isoformat(),
        "rules": {
            "min_positive_fcf_years": rules.min_positive_fcf_years,
            "min_roic_pct": rules.min_roic_pct,
            "max_net_debt_to_ebitda": rules.max_leverage,
            "max_fiscal_age_days": rules.max_fiscal_age_days,
            "quick_screen_limit": rules.limit,
        },
        "counts": counts,
        "reserve_count": counts["值得初筛"] - len(selected),
        "quick_screen": [{key: row[key] for key in compact_fields} for row in selected],
    }


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path, nargs="?", help="normalized financial CSV")
    parser.add_argument("--tickers", type=Path, help="plain ticker list, one per line or comma-separated")
    parser.add_argument("--as-of", required=True, type=iso_date, help="research date, YYYY-MM-DD")
    parser.add_argument("--limit", type=int, default=30, help="maximum number to send to individual quick screens")
    parser.add_argument("--min-fcf-years", type=int, choices=range(1, 4), default=2)
    parser.add_argument("--min-roic", type=number, default=Decimal("10"), help="percentage points")
    parser.add_argument("--max-leverage", type=number, default=Decimal("3"))
    parser.add_argument("--max-fiscal-age", type=int, default=550, help="calendar days")
    parser.add_argument("--results", type=Path, required=True, help="destination CSV for all researched symbols")
    args = parser.parse_args()
    if args.data is None and args.tickers is None:
        parser.error("supply a CSV, a ticker list, or both")
    if args.limit < 0 or args.max_fiscal_age < 0 or args.max_leverage < 0:
        parser.error("limit, max-fiscal-age and max-leverage must be nonnegative")
    if any(path and path.resolve() == args.results.resolve() for path in (args.data, args.tickers)):
        parser.error("results must be a different file from the inputs")
    return args


def main():
    args = parse_args()
    try:
        data = read_data(args.data) if args.data else {}
        universe = read_universe(args.tickers) if args.tickers else list(data)
        if not universe:
            raise ValueError("没有可筛选的证券")
        rules = Rules(args.as_of, args.limit, args.min_fcf_years, args.min_roic, args.max_leverage, args.max_fiscal_age)
        rows = screen(data, universe, rules)
        write_results(args.results, rows)
        print(json.dumps(summary(rows, rules), ensure_ascii=False, indent=2, default=decimal_text))
    except (ArithmeticError, OSError, ValueError, csv.Error) as error:
        print(f"批量初筛失败：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
