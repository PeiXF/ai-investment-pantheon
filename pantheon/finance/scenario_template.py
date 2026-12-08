"""Draft a valuation scenario file from point-in-time evidence, leaving every judgment to the operator."""

import json
from decimal import Decimal

from ..common import missing_company, now
from ..edgar.facts import facts_at
from ..edgar.sec import cik_number, cutoff_time
from ..research import runway
from .metrics import extract_metrics
from .price_priority import OPTIONAL_QUOTE_FIELDS, QUOTE_FIELDS, rules as price_rules

BASIS_KEYS = ("accession", "taxonomy", "tag", "unit", "start", "end", "value")
SHARE_TAGS = (("dei", "EntityCommonStockSharesOutstanding"), ("us-gaap", "CommonStockSharesOutstanding"))
SCENARIOS = ("审慎情景", "基准情景")
GROWTH_CASES = {"审慎情景": "low", "基准情景": "mid"}
MAX_BASIS = 12
NOTES = (
    "basis 由程序按截止时点证据预填，每行对应一条已入库的 SEC 财务观察；改动或补充时须保持字段与原始观察一致。",
    "annual_cash_flows（预测期现金流，长度即预测年数）、discount_rate、terminal 的终值假设和 assumptions 需要操作方填写，程序不代填。",
    "discount_rate 须等于研究截止时点的 10 年期国债收益率（先运行 treasury-sync，准备研究时程序会核对）加 discount_rate_basis 中声明的风险溢价，"
    "source 写明风险溢价的来源。删去 discount_rate_basis 时估值照算，但底稿完成度按证据有限计。",
    "需要反向 DCF 时在顶层加 expectations：{scenario, base_cash_flow, rationale}，scenario 取一个永续终值情景，"
    "base_cash_flow 是基期正常化现金，rationale 说明其来源；还需要记录了数据授权的报价。",
    "growth_basis 指向已保存底稿的增长区间（growth-runway 的交付）：程序已预填最近一份底稿的 memo_id，审慎情景取 low、基准情景取 mid，"
    "可按需改档；base_cash_flow 填预测期第一年之前的基期现金，程序核对现金路径隐含的年增速落在所选一档的区间内（容差 0.05 个百分点），"
    "超出时准备研究失败。没有可用的增长区间时 growth_basis 为 null，估值照算，但底稿完成度按证据有限计。",
    "share_count 取最近可见的流通股数。cash_flow_type 默认 FCFE；改用 FCFF 时请填写 equity_adjustments，例如负的净债务。",
    "需要价格排序时，补一个下行情景，把 priority 写成 {conservative_scenario, downside_scenario, quote}，quote 按 quote_template 填写。",
    "只需要报价时，把 quote_template 填好后放在顶层 quote。第三方行情须在 license 写明数据授权，报价才作为 Q- 证据进入证据包；"
    "license 留空时报价只用于价格排序。",
)


def _basis(row, role):
    return {**{key: row[key] for key in BASIS_KEYS}, "role": role, "evidence_id": "O-" + row["id"][:16]}


class _Visible:
    """Map a metric source to the version a valuation run resolves: the latest visible, unambiguous one."""

    def __init__(self, connection, cik, cutoff):
        self.connection, self.cik, self.cutoff, self.cache = connection, cik, cutoff, {}

    def __call__(self, row):
        key = (row["tag"], row["unit"])
        if key not in self.cache:
            self.cache[key] = facts_at(self.connection, self.cik, self.cutoff, tag=row["tag"], unit=row["unit"])
        matches = [item for item in self.cache[key] if all(item[field] == row[field]
                                                           for field in ("taxonomy", "start", "end"))]
        if len(matches) == 1 and not matches[0]["ambiguous"] and matches[0]["value"] == row["value"]:
            return matches[0]
        return None


def _shares(connection, cik, cutoff):
    for taxonomy, tag in SHARE_TAGS:
        rows = [row for row in facts_at(connection, cik, cutoff, tag=tag, unit="shares")
                if row["taxonomy"] == taxonomy and not row["start"] and not row["ambiguous"]]
        if rows:
            return max(rows, key=lambda row: (row["end"], row["available_at"]))
    return None


def _owner_earnings(connection, cik, cutoff):
    """The latest checked normal-case owner earnings in a memo visible at the cutoff, if any."""
    for row in connection.execute(
        """SELECT id, mode, backend, as_of, document FROM memo
           WHERE cik = ? AND as_of <= ? AND backend != 'offline' ORDER BY as_of DESC, id DESC""", (cik, cutoff),
    ):
        cash = json.loads(row["document"]).get("owner_earnings") or {}
        normal = (cash.get("scenarios") or {}).get("normal")
        if normal and not cash.get("missing"):
            return {"source": "owner_earnings", "memo_id": row["id"], "mode": row["mode"], "backend": row["backend"],
                    "memo_as_of": row["as_of"], "value": normal["owner_earnings"],
                    "earnings_period_end": normal.get("earnings_period_end"),
                    "evidence_ids": cash.get("evidence_ids", []),
                    "note": "已核对底稿的正常情形股东盈余，可作为基准情景现金流的参考起点，是否采用由操作方决定。"}
    return None


def _growth(connection, cik, cutoff):
    """The latest checked growth range (growth_runway) in a memo visible at the cutoff, if any."""
    for row in connection.execute(
        """SELECT id, mode, backend, as_of, document FROM memo
           WHERE cik = ? AND as_of <= ? AND backend != 'offline' ORDER BY as_of DESC, id DESC""", (cik, cutoff),
    ):
        if span := runway.ranges(json.loads(row["document"])):
            return {"source": "growth_runway", "memo_id": row["id"], "mode": row["mode"], "backend": row["backend"],
                    "memo_as_of": row["as_of"], "range": span,
                    "note": "已核对底稿的增长区间，各情景的预测期现金增速须落在所选一档的区间内。"}
    return None


def _skeleton(name, share_count, candidates, growth):
    calc = {"status": "仅限指定情景", "cash_flow_type": "FCFE", "annual_cash_flows": None, "discount_rate": None,
            "terminal": {"type": "perpetuity", "base_cash_flow": None, "growth_rate": None},
            "share_count": share_count}
    item = {"name": name, "assumptions": [], "calc": calc,
            "discount_rate_basis": {"equity_risk_premium": None, "source": None},
            "growth_basis": {"memo_id": growth["memo_id"], "case": GROWTH_CASES[name], "base_cash_flow": None}
            if growth else None}
    if candidates:
        item["cash_flow_candidates"] = candidates
    return item


def build(connection, cik, as_of):
    """Return a scenario file whose basis rows resolve against the evidence visible at the cutoff."""
    cik, cutoff = cik_number(cik), cutoff_time(as_of)
    company = connection.execute("SELECT name, tickers FROM company WHERE cik = ?", (cik,)).fetchone()
    if not company:
        raise missing_company(connection, cik)
    metrics = extract_metrics(connection, cik, cutoff, years=3)
    latest = metrics["fiscal_years"][0]
    basis, gaps = [], []
    visible = _Visible(connection, cik, cutoff)

    def add(row, role, **details):
        if (current := visible(row)) is None:
            gaps.append(f"{row['tag']} {row['end']} 已有更新或冲突的版本，未预填")
        else:
            basis.append({**_basis(current, role), **details})

    fcf = latest["fcf"]
    if fcf["status"] == "ok":
        for row in fcf["sources"]:
            add(row, "operating_cash_flow" if row["tag"] == "NetCashProvidedByUsedInOperatingActivities"
                else "capital_expenditure")
    else:
        gaps.append(f"最近财年经营现金流与资本开支：{fcf['reason']}")
    shares = _shares(connection, cik, cutoff)
    share_count = Decimal(shares["value"]) if shares else None
    if share_count is not None and share_count == share_count.to_integral_value() and share_count > 0:
        basis.append(_basis(shares, "shares_outstanding"))
        share_count = int(share_count)
    else:
        gaps.append("截止时点没有可用的整数流通股数")
        share_count = None
    net_debt = metrics["metrics"]["net_debt"]
    if net_debt["status"] == "ok":
        components = {tag: (role, sign) for role in ("debt", "cash")
                      for tag, sign in net_debt["details"][f"{role}_components"].items()}
        for row in net_debt["sources"]:
            if not row["start"] and row["end"] == latest["end"] and row["tag"] in components:
                role, sign = components[row["tag"]]
                add(row, f"{role}_component", component_sign=sign)
    else:
        gaps.append(f"保守口径净债务：{net_debt['reason']}")
    basis = list({tuple(row[key] for key in BASIS_KEYS): row for row in basis}.values())
    if len(basis) > MAX_BASIS:
        gaps.append(f"basis 只保留前 {MAX_BASIS} 条，其余净债务组成请按需替换")
        basis = basis[:MAX_BASIS]
    if not basis:
        raise ValueError("截止时点没有可预填的财务证据：" + "；".join(gaps))
    candidate = _owner_earnings(connection, cik, cutoff)
    growth = _growth(connection, cik, cutoff)
    if growth is None:
        gaps.append("截止时点没有带增长区间（growth_runway）的已保存底稿，growth_basis 留空，估值完成度按证据有限计")
    tickers = json.loads(company["tickers"])
    scenarios = [_skeleton(name, share_count, [candidate] if candidate and name == "基准情景" else [], growth)
                 for name in SCENARIOS]
    quote = dict.fromkeys(sorted(QUOTE_FIELDS | OPTIONAL_QUOTE_FIELDS))
    quote.update(cik=cik, ticker=tickers[0] if tickers else None, currency="USD", kind="close")
    return {
        "currency": "USD", "basis": basis, "scenarios": scenarios,
        "template": {"generated_at": now(), "cik": cik, "company": company["name"], "as_of": cutoff,
                     "fiscal_year_end": metrics["fiscal_year_end"],
                     "net_debt": {key: net_debt[key] for key in ("status", "value", "method", "reason")},
                     "growth_range": growth, "gaps": gaps, "notes": list(NOTES)},
        "quote_template": quote, "quote_rules": price_rules(),
    }


def missing_fields(spec):
    """List unfilled template fields so a valuation run names every gap instead of guessing."""
    gaps = []
    for index, item in enumerate(spec.get("scenarios") or (), 1):
        if not isinstance(item, dict):
            continue
        label = item.get("name") if isinstance(item.get("name"), str) and item.get("name").strip() else f"第 {index} 个情景"
        fields = []
        if not item.get("assumptions"):
            fields.append("assumptions（现金流、股数与净义务的假设说明）")
        calc = item.get("calc") if isinstance(item.get("calc"), dict) else {}
        flows = calc.get("annual_cash_flows")
        if flows is None or (isinstance(flows, list) and (not flows or any(value is None for value in flows))):
            fields.append("calc.annual_cash_flows（预测期各年现金流）")
        for key, text in (("cash_flow_type", "现金流口径"), ("discount_rate", "折现率"), ("share_count", "股数")):
            if key in calc and calc[key] is None:
                fields.append(f"calc.{key}（{text}）")
        basis = item.get("discount_rate_basis")
        if isinstance(basis, dict):
            fields.extend(f"discount_rate_basis.{key}（{text}）" for key, text in (
                ("equity_risk_premium", "风险溢价"), ("source", "风险溢价来源")) if basis.get(key) is None)
        terminal = calc.get("terminal")
        if terminal is None and "terminal" in calc:
            fields.append("calc.terminal（终值假设）")
        elif isinstance(terminal, dict):
            needed = {"perpetuity": (("base_cash_flow", "终值基数"), ("growth_rate", "永续增长率")),
                      "finite": (("net_proceeds", "期末净回收"),)}.get(terminal.get("type"), ())
            fields.extend(f"calc.terminal.{key}（{text}）" for key, text in needed if terminal.get(key) is None)
        growth = item.get("growth_basis")
        if isinstance(growth, dict):
            fields.extend(f"growth_basis.{key}（{text}）" for key, text in (
                ("memo_id", "增长区间所在底稿"), ("case", "增长档位"), ("base_cash_flow", "基期现金")) if growth.get(key) is None)
        if fields:
            gaps.append(f"「{label}」" + "、".join(fields))
    priority = spec.get("priority")
    if isinstance(priority, dict):
        fields = [key for key in ("conservative_scenario", "downside_scenario") if priority.get(key) is None]
        quote = priority.get("quote")
        if isinstance(quote, dict):
            fields.extend(f"quote.{key}" for key in sorted(QUOTE_FIELDS) if quote.get(key) is None)
        if fields:
            gaps.append("「priority」" + "、".join(fields))
    if isinstance(quote := spec.get("quote"), dict):
        if fields := [f"quote.{key}" for key in sorted(QUOTE_FIELDS) if quote.get(key) is None]:
            gaps.append("「quote」" + "、".join(fields))
    return gaps
