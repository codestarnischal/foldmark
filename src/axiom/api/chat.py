"""Deterministic local parser for Ask Foldmark (no language model, no network).

A message becomes one intent: a read-only query, a versioned rule *draft*, a Practice-run *draft*,
or a request to surface a control (approve a proposal, pause). Nothing here changes account state:
every change needs an explicit, separately confirmed command through the API. Unrecognised
requests get an honest "not supported" answer listing what the parser can do. An optional language
model (``axiom.api.llm``) is consulted only for messages this parser cannot place, and its output
is mapped back through ``mix_intent`` and the same validation as typed text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

SUPPORTED = [
    "What changed today?",
    "What would you do with the cash?",
    "Keep my portfolio close to 60% US and 40% Canada.",
    "Run it in Practice and show me next week.",
    "Why didn't you trade?",
    "Approve this live trade.",
    "Pause the agent.",
    "Why did my mix drift?",
    "What do you see in the market?",
    "Show my portfolio and cash.",
    "Turn $2,000 into $100,000 in a year.",
]

# Intent kinds. DRAFT_DRIFT_RULE is the "keep my portfolio close to this mix" flow (KEEP_MIX).
KINDS = (
    "WHAT_CHANGED", "CASH_IDEAS", "DRAFT_DRIFT_RULE", "PRACTICE_RUN", "WHY_NO_TRADE",
    "APPROVE_TRADE", "PAUSE", "DRIFT_EXPLAIN", "SCAN", "PORTFOLIO", "GOAL_ARITHMETIC",
    "UNSUPPORTED",
)

US = r"(?:us|u\.s\.|usa|american|sample-us|us-broad)"
CA = r"(?:canada|canadian|ca|sample-ca|ca-broad)"
US_WORDS = rf"\b{US}(?:\s+fund)?\b"
CA_WORDS = rf"\b{CA}(?:\s+fund)?\b"
PCT = r"(\d{1,3}(?:\.\d+)?)\s*%"
KEEP = r"\b(keep|rebalance|target|hold|stay|maintain|close to|near|stick)\b"
DEFAULT_BAND = Decimal("0.05")
WEEK_SESSIONS = 5

APPROVE_RE = re.compile(r"\bapprov\w*\b|\bgo live\b|\blive (trade|order)s?\b|"
                        r"\b(place|submit|send|execute)\b.*\b(order|trade)s?\b")
WHY_NOT_RE = re.compile(
    r"\bwhy no (trades?|orders?|rebalanc\w*)\b|"
    r"\bwhy\b[^?]*\b(didn't|didnt|did not|no|not|nothing|wasn't|haven't|hasn't)\b[^?]*"
    r"\b(trade[sd]?|trading|order(ed|s)?|rebalanc\w*|buy|bought|sell|sold|happen\w*|act\w*)\b"
)
PAUSE_RE = re.compile(r"\b(pause|halt|freeze|stop|resume|unpause)\b")
RUN_RE = re.compile(r"\b(run|simulate|play)\b.*\b(practice|week|sessions?|days?|it|rule)\b|"
                    r"\bnext week\b")
CHANGED_RE = re.compile(r"\bwhat('s| has| have| is)?\b.*\b(chang\w*|happen\w*|moved?|new)\b|"
                        r"\bchanges? today\b|\bhow did (i|my portfolio|we) do\b")
CASH_RE = re.compile(r"\bcash\b")
CASH_ASK_RE = re.compile(r"\b(what|would|invest|use|deploy|spend|put|idle|best|buy)\b")
DECISION_ID_RE = re.compile(r"\bdec-[0-9a-f]{12}\b")


@dataclass(frozen=True)
class Intent:
    kind: str  # one of KINDS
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


def _norm(message: str) -> str:
    return " ".join(message.replace("’", "'").strip().lower().split())


def parse(message: str) -> Intent:
    m = _norm(message)
    if not m:
        return Intent("UNSUPPORTED", {"supported": SUPPORTED})
    goal = re.search(r"\$?\s*([\d][\d,]*(?:\.\d+)?)\s*(k|m|mm)?\b.*?\b(?:into|to|reach|become)\s+\$?\s*"
                     r"([\d][\d,]*(?:\.\d+)?)\s*(k|m|mm)?\b", m)
    if goal and re.search(r"\b(turn|grow|make|get|double|reach|become)\b", m):
        start, target = _amount(goal.group(1), goal.group(2)), _amount(goal.group(3), goal.group(4))
        if start and target and start > 0:
            return Intent("GOAL_ARITHMETIC", {"start": str(start), "target": str(target)})
    dec = DECISION_ID_RE.search(m)
    if APPROVE_RE.search(m):
        return Intent("APPROVE_TRADE", {"live": bool(re.search(r"\b(live|real)\b", m)),
                                        "decision_id": dec.group(0) if dec else None})
    if WHY_NOT_RE.search(m):
        return Intent("WHY_NO_TRADE", {"decision_id": dec.group(0) if dec else None})
    if PAUSE_RE.search(m):
        return Intent("PAUSE", {"question": bool(re.search(r"\bhow\b|\?$", m))})
    if RUN_RE.search(m):
        return Intent("PRACTICE_RUN", _sessions(m))
    mix = _mix(m)
    if mix is not None:
        return mix
    if CHANGED_RE.search(m):
        return Intent("WHAT_CHANGED")
    if CASH_RE.search(m) and CASH_ASK_RE.search(m):
        return Intent("CASH_IDEAS")
    if re.search(r"\b(drift|drifted|mix|why did|why is)\b", m):
        return Intent("DRIFT_EXPLAIN")
    if re.search(r"\b(see|scan|market|candidate|candidates|opportunit\w*|buy)\b", m):
        return Intent("SCAN")
    if re.search(r"\b(portfolio|holdings?|cash|balance|worth|positions?)\b", m):
        return Intent("PORTFOLIO")
    return Intent("UNSUPPORTED", {"supported": SUPPORTED})


def _sessions(m: str) -> dict[str, Any]:
    n = re.search(r"\b(\d{1,2})\s*(sessions?|days?|trading days?)\b", m)
    if n:
        return {"sessions": int(n.group(1)), "sessions_from": "your message"}
    if re.search(r"\bweek\b", m):
        return {"sessions": WEEK_SESSIONS, "sessions_from": "a week of trading sessions"}
    return {"sessions": WEEK_SESSIONS, "sessions_from": "default"}


def _mix(m: str) -> Intent | None:
    """'Keep my portfolio close to this mix' in its typed forms, or None if the message is not one."""
    if not re.search(KEEP, m):
        return None
    pcts = [Decimal(x) for x in re.findall(PCT, m)]
    split = re.search(r"\b(\d{1,2})\s*/\s*(\d{1,2})\b", m)
    current = re.search(r"\b(this|current|my current|today's|my)\s+(mix|allocation|split|weights?)\b",
                        m)
    if not (pcts or split or current):
        return None
    upper_m = re.search(r"(?:above|over|beyond|exceeds?|past)\s*" + PCT, m)
    band_m = re.search(r"(?:within|band of|band|more than|by more than|drifts? (?:by )?)\s*"
                       r"(\d{1,2}(?:\.\d+)?)\s*(?:%|points?|percentage points?)", m)
    us = re.search(US_WORDS + r"\s*(?:at|to|=|:|of)?\s*" + PCT, m) or re.search(
        PCT + r"\s*(?:in\s+|of\s+)?(?:the\s+|my\s+)?" + US_WORDS, m)
    ca = re.search(CA_WORDS + r"\s*(?:at|to|=|:|of)?\s*" + PCT, m) or re.search(
        PCT + r"\s*(?:in\s+|of\s+)?(?:the\s+|my\s+)?" + CA_WORDS, m)
    us_pct = Decimal(us.group(1)) if us else None
    ca_pct = Decimal(ca.group(1)) if ca else None
    problems: list[str] = []
    if us_pct is None and ca_pct is None and split:
        a, b = Decimal(split.group(1)), Decimal(split.group(2))
        tail = m[split.end():split.end() + 24]
        head = m[max(0, split.start() - 24):split.start()]
        if re.search(rf"{US}\s*/\s*{CA}", tail + " " + head):
            us_pct, ca_pct = a, b
        elif re.search(rf"{CA}\s*/\s*{US}", tail + " " + head):
            us_pct, ca_pct = b, a
        else:
            return Intent("DRAFT_DRIFT_RULE", {}, [
                f"say which fund gets which share, for example '{a}% US and {b}% Canada'"])
    if us_pct is None and ca_pct is None and pcts and not current:
        if re.search(CA_WORDS, m) and not re.search(US_WORDS, m):
            problems.append("the sample rule targets the US fund; say the US share you want")
        else:  # "keep US at 50%", or "rebalance above 55%, back to 50%"
            us_pct = pcts[0]
            if upper_m and len(pcts) >= 2 and pcts[0] == Decimal(upper_m.group(1)):
                us_pct = pcts[1]
    if us_pct is None and ca_pct is not None:
        problems.append("the sample rule targets the US fund; say the US share you want")
    if problems:
        return Intent("DRAFT_DRIFT_RULE", {}, problems)
    upper = Decimal(upper_m.group(1)) if upper_m else None
    band = Decimal(band_m.group(1)) if band_m else None
    return mix_intent(us_pct, ca_pct, band_points=band, upper_percent=upper,
                      use_current_mix=us_pct is None and bool(current))


def mix_intent(
    us_percent: Decimal | None,
    ca_percent: Decimal | None,
    *,
    band_points: Decimal | None = None,
    upper_percent: Decimal | None = None,
    use_current_mix: bool = False,
) -> Intent:
    """Validate a target mix (percent units) into a drift-rule draft intent. The same checks apply
    whether the numbers came from typed text or from an optional language model's translation."""
    problems: list[str] = []
    params: dict[str, Any] = {"instrument_id": "syn:us-broad"}
    band = (band_points / 100) if band_points is not None else None
    if band is not None and not Decimal("0.01") <= band <= Decimal("0.20"):
        problems.append("choose a drift band between 1 and 20 percentage points")
    if use_current_mix:
        params.update(use_current_mix=True, band=_weight(band or DEFAULT_BAND),
                      band_from="your message" if band is not None else "default")
        return Intent("DRAFT_DRIFT_RULE", params, problems)
    if us_percent is None:
        return Intent("DRAFT_DRIFT_RULE", {}, ["say the US share you want, for example 60%"])
    target = us_percent / 100
    if ca_percent is not None and abs(us_percent + ca_percent - 100) > Decimal("0.5"):
        problems.append("the US and Canadian shares should add up to 100%")
    if upper_percent is not None:
        upper = upper_percent / 100
        band_from = "your message"
    else:
        upper = target + (band if band is not None else DEFAULT_BAND)
        band_from = "your message" if band is not None else "default"
    if not Decimal("0.05") <= target <= Decimal("0.95"):
        problems.append("choose a target between 5% and 95%")
    if upper <= target or upper > 1:
        problems.append("the rebalance point must be above the target and at most 100%")
    params.update(target_weight=_weight(target), upper_band=_weight(upper), band_from=band_from)
    if ca_percent is not None:
        params["ca_weight"] = _weight(ca_percent / 100)
    return Intent("DRAFT_DRIFT_RULE", params, problems)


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
        "multiple_display": f"{multiple.quantize(Decimal('0.1'))}x",
        "gain_before_costs_pct": f"{gain.quantize(Decimal('0.1')):,}",
        "gain_display": f"{gain.quantize(Decimal('1')):,}%",
        "text": (
            f"Going from ${start:,.0f} to ${target:,.0f} is a {multiple.quantize(Decimal('0.1'))}x outcome, "
            f"a {gain.quantize(Decimal('1')):,}% gain before costs. Foldmark will not pursue it with leverage, "
            "larger position sizes or more trading: those raise the chance of large losses, and no method "
            "here has shown an edge. In Practice you can explore a diversified mix, a rebalancing rule, "
            "and what costs do to compounding. What would you like to try?"
        ),
    }
