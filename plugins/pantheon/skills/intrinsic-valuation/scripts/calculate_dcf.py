#!/usr/bin/env python3
"""Recalculate one documented DCF scenario from JSON on standard input."""

import json
import sys
from decimal import Decimal


def number(value, field):
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise ValueError(f"{field} must be a JSON number")
    amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError(f"{field} must be finite")
    return amount


def numbers(value, field, *, allow_empty=False):
    if not isinstance(value, list):
        raise ValueError(f"{field} must be an array of numbers")
    if not value and not allow_empty:
        raise ValueError(f"{field} needs at least one entry")
    return [number(item, field) for item in value]


def present_values(cash_flows, discount_rate, terminal_proceeds):
    discount = 1 + discount_rate
    forecast_pv = sum(
        cash_flow / discount**year
        for year, cash_flow in enumerate(cash_flows, start=1)
    )
    terminal_pv = terminal_proceeds / discount**len(cash_flows)
    return forecast_pv, terminal_pv


def perpetuity_value(base_cash_flow, discount_rate, growth_rate):
    if discount_rate <= growth_rate:
        raise ValueError("discount_rate must exceed terminal.growth_rate")
    return base_cash_flow * (1 + growth_rate) / (discount_rate - growth_rate)


def value_metrics(total_pv, cash_flow_type, equity_adjustments, share_count):
    if cash_flow_type == "FCFE":
        metrics = {"equity_value": total_pv}
    else:
        metrics = {"enterprise_value": total_pv}
        if equity_adjustments is not None:
            metrics["equity_value"] = total_pv + sum(equity_adjustments)
    if share_count is not None and "equity_value" in metrics:
        equity_value = metrics["equity_value"]
        metrics["value_per_share"] = equity_value / share_count if equity_value > 0 else None
    return metrics


def sensitivity_table(spec, cash_flows, terminal_base, cash_flow_type, equity_adjustments, share_count, metric):
    if not isinstance(spec, dict) or terminal_base is None:
        raise ValueError("sensitivity requires a perpetual terminal value and a sensitivity object")
    rates = numbers(spec.get("discount_rates"), "sensitivity.discount_rates")
    growth_rates = numbers(spec.get("growth_rates"), "sensitivity.growth_rates")
    if min(rates) <= -1 or min(growth_rates) <= -1:
        raise ValueError("sensitivity rates must exceed -1")

    rows = []
    for rate in rates:
        values = []
        for growth_rate in growth_rates:
            if rate <= growth_rate:
                values.append(None)
                continue
            proceeds = perpetuity_value(terminal_base, rate, growth_rate)
            total_pv = sum(present_values(cash_flows, rate, proceeds))
            values.append(value_metrics(total_pv, cash_flow_type, equity_adjustments, share_count)[metric])
        rows.append({"discount_rate": rate, "values": values})
    return {"metric": metric, "growth_rates": growth_rates, "rows": rows}


def calculate(data):
    if not isinstance(data, dict):
        raise ValueError("expected one JSON scenario object")
    status = data.get("status")
    if status == "关键输入待补":
        raise ValueError("关键输入待补：缺口解决后再计算价值")
    if status not in ("可用于估值", "仅限指定情景"):
        raise ValueError("status must be 可用于估值 or 仅限指定情景")

    cash_flow_type = data.get("cash_flow_type")
    if cash_flow_type not in ("FCFF", "FCFE"):
        raise ValueError("cash_flow_type must be FCFF or FCFE")
    cash_flows = numbers(data.get("annual_cash_flows"), "annual_cash_flows")
    discount_rate = number(data.get("discount_rate"), "discount_rate")
    if discount_rate <= -1:
        raise ValueError("discount_rate must exceed -1")

    terminal = data.get("terminal")
    if not isinstance(terminal, dict):
        raise ValueError("terminal must be an object")
    terminal_base = None
    if terminal.get("type") == "perpetuity":
        terminal_base = number(terminal.get("base_cash_flow"), "terminal.base_cash_flow")
        growth_rate = number(terminal.get("growth_rate"), "terminal.growth_rate")
        if terminal_base <= 0 or growth_rate <= -1:
            raise ValueError("perpetuity needs a positive cash flow base and growth above -1")
        terminal_proceeds = perpetuity_value(terminal_base, discount_rate, growth_rate)
    elif terminal.get("type") == "finite":
        terminal_proceeds = number(terminal.get("net_proceeds"), "terminal.net_proceeds")
    else:
        raise ValueError("terminal.type must be perpetuity or finite")

    equity_adjustments = None
    if "equity_adjustments" in data:
        if cash_flow_type == "FCFE":
            raise ValueError("equity_adjustments are only used for FCFF")
        equity_adjustments = numbers(data["equity_adjustments"], "equity_adjustments", allow_empty=True)

    share_count = None
    if "share_count" in data:
        share_count = number(data["share_count"], "share_count")
        if share_count <= 0:
            raise ValueError("share_count must be positive")

    forecast_pv, terminal_pv = present_values(cash_flows, discount_rate, terminal_proceeds)
    total_pv = forecast_pv + terminal_pv
    metrics = value_metrics(total_pv, cash_flow_type, equity_adjustments, share_count)
    result = {
        "status": status,
        "cash_flow_type": cash_flow_type,
        "forecast_pv": forecast_pv,
        "terminal_pv": terminal_pv,
        "terminal_pv_fraction": terminal_pv / total_pv if total_pv > 0 else None,
        **metrics,
    }
    if "comparison_price" in data:
        price = number(data["comparison_price"], "comparison_price")
        if price <= 0 or "value_per_share" not in metrics:
            raise ValueError("comparison_price requires a positive price and an available per-share value")
        share_value = metrics["value_per_share"]
        result["discount_to_scenario_value"] = (share_value - price) / share_value if share_value is not None else None

    if "sensitivity" in data:
        metric = next(field for field in ("value_per_share", "equity_value", "enterprise_value") if field in metrics)
        result["sensitivity"] = sensitivity_table(
            data["sensitivity"], cash_flows, terminal_base, cash_flow_type, equity_adjustments, share_count, metric
        )
    return result


def main():
    try:
        data = json.load(sys.stdin, parse_float=Decimal, parse_constant=Decimal)
        result = calculate(data)
    except (ValueError, ArithmeticError) as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(result, default=lambda value: format(value, ".6f"), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
