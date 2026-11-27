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
