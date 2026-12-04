"""Conditions on the evidence of one research.

A master may require some of them before joining the default committee (Master.requires), and research loads
resources on them: market-expectations joins once a reverse DCF is solved. Later steps add conditions such as a
company class and resources each master loads on them.
"""

from types import MappingProxyType

from . import market


def _verified_quote(evidence):
    return market.verified_quote(evidence) is not None


def _reverse_dcf(evidence):
    return any(row["status"] == "ok" for row in evidence.get("expectations", ()))


# Name: (what is missing when the condition fails, how to supply it, test on the evidence).
CONDITIONS = MappingProxyType({
    "verified_quote": ("已核实报价", "在情景文件顶层写 quote，记录数据授权，且早于研究截止不超过 7 天", _verified_quote),
    "reverse_dcf": ("反向 DCF", "有已核实报价，并在情景文件加 expectations", _reverse_dcf),
})


def met(evidence):
    """The conditions this evidence meets."""
    return frozenset(name for name, (_, _, test) in CONDITIONS.items() if test(evidence))


def explain(names):
    """What is missing and how to supply it, for conditions that are not met."""
    return "；".join(f"缺少{CONDITIONS[name][0]}（{CONDITIONS[name][1]}）" for name in names)
