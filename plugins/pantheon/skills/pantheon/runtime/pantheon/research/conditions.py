"""Conditions on the evidence of one research.

A master may require some of them before joining the default committee (Master.requires), and research loads
resources on them (masters.ADDITIONS and Master.additions): market-expectations joins once a reverse DCF is solved,
and each company class (class:<key>, from the K- record) adds the specialist methods and evidence it calls for, as does
a K- notice that cyclicality is unconfirmed (cycle_unconfirmed).
"""

from types import MappingProxyType

from ..finance.classification import CLASSES, CYCLE_UNCONFIRMED
from . import market


def _verified_quote(evidence):
    return market.verified_quote(evidence) is not None


def _reverse_dcf(evidence):
    return any(row["status"] == "ok" for row in evidence.get("expectations", ()))


def _cycle_unconfirmed(evidence):
    return any(CYCLE_UNCONFIRMED in (row.get("notices") or {}) for row in evidence.get("classification", ()))


def _classed(key):
    def test(evidence):
        return any(key in (row.get("value") or ()) for row in evidence.get("classification", ()))
    return test


# Name: (what is missing when the condition fails, how to supply it, test on the evidence).
CONDITIONS = MappingProxyType({
    "verified_quote": ("已核实报价", "在情景文件顶层写 quote，记录数据授权，且早于研究截止不超过 7 天", _verified_quote),
    "reverse_dcf": ("反向 DCF", "有已核实报价，并在情景文件加 expectations", _reverse_dcf),
    **{f"class:{key}": (f"{label}类别", f"公司类别（K-）含{label}", _classed(key)) for key, label in CLASSES.items()},
    CYCLE_UNCONFIRMED: ("周期性未确认的提示", "公司类别（K-）的利润率波幅达到提示线而收入降幅未达周期型门槛", _cycle_unconfirmed),
})


def met(evidence):
    """The conditions this evidence meets."""
    return frozenset(name for name, (_, _, test) in CONDITIONS.items() if test(evidence))


def explain(names):
    """What is missing and how to supply it, for conditions that are not met."""
    return "；".join(f"缺少{CONDITIONS[name][0]}（{CONDITIONS[name][1]}）" for name in names)
