import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(data):
    return hashlib.sha256(canonical(data).encode()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def reject_constant(value):
    raise ValueError(f"无效 JSON 数字 {value}")


def load_json(path, *, decimals=False):
    return json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal if decimals else float,
                      parse_constant=reject_constant)


def missing_company(connection, cik):
    """The error for a company with no synced filings, naming the research library that was searched."""
    path = next((row[2] for row in connection.execute("PRAGMA database_list") if row[1] == "main"), "")
    if not path:
        return ValueError(f"没有这家公司的申报，请先运行 pantheon sync {cik}")
    return ValueError(f"研究库 {path} 里没有这家公司的申报。请先运行 pantheon sync {cik}；"
                      "申报保存在其他研究库时，用 --data-dir 或 --db 指定")
