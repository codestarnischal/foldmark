"""Deterministic local parser for Ask Foldmark (no language model, no network).

A message becomes either a read-only query or a versioned rule *draft*. Nothing here changes
account state: drafts need an explicit confirmation through the rules API before they bind.
Unrecognised requests get an honest "not supported" answer listing what the parser can do.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

SUPPORTED = [
    "Why did my mix drift?",
    "What do you see in the market?",
    "Show my portfolio and cash.",
    "Keep my US fund at 50% and rebalance above 55%.",
    "Turn $2,000 into $100,000 in a year.",
    "How do I pause?",
]

US_WORDS = r"\b(us|u\.s\.|usa|american|sample-us|us fund|us-broad)\b"
CA_WORDS = r"\b(canada|canadian|ca|sample-ca|ca-broad)\b"


@dataclass(frozen=True)
class Intent:
    kind: str  # DRIFT_EXPLAIN | SCAN | PORTFOLIO | DRAFT_DRIFT_RULE | GOAL_ARITHMETIC | PAUSE_HELP | UNSUPPORTED
    params: dict[str, Any] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


def _amount(num: str, suffix: str | None) -> Decimal | None:
    try:
        v = Decimal(num.replace(",", ""))
    except InvalidOperation:
        return None
    if suffix and suffix.lower() == "k":
        v *= 1000
    elif suffix and suffix.lower() in ("m", "mm"):
        v *= 1_000_000
    return v


def parse(message: str) -> Intent:
    m = message.strip().lower()
    if not m:
        return Intent("UNSUPPORTED", {"supported": SUPPORTED})
    goal = re.search(r"\$?\s*([\d][\d,]*(?:\.\d+)?)\s*(k|m|mm)?\b.*?\b(?:into|to|reach|become)\s+\$?\s*"
                     r"([\d][\d,]*(?:\.\d+)?)\s*(k|m|mm)?\b", m)
    if goal and re.search(r"\b(turn|grow|make|get|double|reach|become)\b", m):
        start, target = _amount(goal.group(1), goal.group(2)), _amount(goal.group(3), goal.group(4))
        if start and target and start > 0:
            return Intent("GOAL_ARITHMETIC", {"start": str(start), "target": str(target)})
    pcts = [Decimal(x) for x in re.findall(r"(\d{1,3}(?:\.\d+)?)\s*%", m)]
    if pcts and re.search(r"\b(keep|rebalance|target|hold|stay|maintain)\b", m):
        problems: list[str] = []
        if re.search(CA_WORDS, m) and not re.search(US_WORDS, m):
            problems.append("the sample rule targets the US fund; say the US share you want")
        target = pcts[0] / 100
        band_m = re.search(r"(?:above|over|beyond|exceeds?|past)\s*(\d{1,3}(?:\.\d+)?)\s*%", m)
        upper = Decimal(band_m.group(1)) / 100 if band_m else target + Decimal("0.05")
        if band_m and len(pcts) >= 2 and pcts[0] == Decimal(band_m.group(1)):
            target = pcts[1] / 100  # "rebalance above 55%, back to 50%"
        if not Decimal("0.05") <= target <= Decimal("0.95"):
            problems.append("choose a target between 5% and 95%")
        if upper <= target or upper > 1:
            problems.append("the rebalance point must be above the target and at most 100%")
        return Intent("DRAFT_DRIFT_RULE", {"instrument_id": "syn:us-broad", "target_weight": _weight(target),
                                           "upper_band": _weight(upper)}, problems)
    if re.search(r"\b(pause|stop|halt|freeze)\b", m):
        return Intent("PAUSE_HELP")
    if re.search(r"\b(drift|drifted|mix|why did|why is)\b", m):
        return Intent("DRIFT_EXPLAIN")
    if re.search(r"\b(see|scan|market|candidate|candidates|opportunit\w*|buy)\b", m):
        return Intent("SCAN")
    if re.search(r"\b(portfolio|holdings?|cash|balance|worth|positions?)\b", m):
        return Intent("PORTFOLIO")
    return Intent("UNSUPPORTED", {"supported": SUPPORTED})


def _weight(x: Decimal) -> str:
    """Canonical weight text: two decimals for whole percents (0.50), four otherwise (0.5250)."""
    return f"{x:.2f}" if x == x.quantize(Decimal("0.01")) else f"{x:.4f}"


def goal_arithmetic(start: Decimal, target: Decimal) -> dict[str, str]:
    multiple = target / start
    gain = (multiple - 1) * 100
    return {
        "start": f"{start:,.2f}",
        "target": f"{target:,.2f}",
        "multiple": f"{multiple.quantize(Decimal('0.01'))}",
        "gain_before_costs_pct": f"{gain.quantize(Decimal('0.1')):,}",
        "text": (
            f"Going from ${start:,.0f} to ${target:,.0f} is a {multiple.quantize(Decimal('0.1'))}x outcome, "
            f"a {gain.quantize(Decimal('1')):,}% gain before costs. Foldmark will not pursue it with leverage, "
            "larger position sizes or more trading: those raise the chance of large losses, and no method "
            "here has shown an edge. In Practice you can explore a diversified mix, a rebalancing rule, "
            "and what costs do to compounding. What would you like to try?"
        ),
    }
