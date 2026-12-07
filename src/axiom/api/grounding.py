"""Grounding for Ask Foldmark: every number an answer shows carries its source and record id.

A ``Claim`` is one number or date in an answer, with the data source it came from, its evidence
class, the time it is as of, and a reference to the record behind it (a decision, forecast, order,
valuation, rule draft or receipt). Answers are rendered from claims (``Claims`` returns each
claim's display text for the template), and ``unsupported`` lists every number, date or record id
in a text that no claim supports, so a template that prints a raw value fails its tests.

Optional language-model phrasing is held to a stricter rule (``substitute``): the model may not
write digits or record ids at all. It refers to claims by marker (``[c3]``) and the server puts
the claim's own display text in its place, so a phrased answer cannot carry a number, date or id
that the engine did not produce.

Evidence classes: ``SYNTHETIC`` (fixture market data), ``SIMULATED`` (the Practice ledger and its
simulated fills), ``MODEL`` (an illustrative model's output on SYNTHETIC data), ``USER_INPUT``
(numbers the user typed), ``CONFIG`` (rule drafts, policy limits and deployment settings).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from decimal import Decimal

ID_RE = re.compile(r"\b(?:dec|ord|plan|draft|rcpt|run|fc|rd|fm)-[0-9a-z]+(?:-f\d+)?\b", re.IGNORECASE)
DATETIME_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?\b"
)
TIME_RE = re.compile(r"\b\d{1,2}:\d{2}\b")
NUM_RE = re.compile(r"(?<![\w.])\d+(?:,\d{3})*(?:\.\d+)?(?:%|x\b)?(?!\w)")
MARKER_RE = re.compile(r"\[(c\d{1,3})\]")

EMAIL_RE = re.compile(r"[^\s@<>()]+@[^\s@<>()]+\.[^\s@<>()]+")
URL_RE = re.compile(r"\bhttps?://\S+", re.IGNORECASE)
LONG_DIGITS_RE = re.compile(r"\d(?:[\s.-]?\d){6,}")  # phone, account, card or SIN-like runs


@dataclass(frozen=True)
class Claim:
    id: str  # "c1", "c2", ... within one answer
    label: str  # what the number is, in plain words
    value: str  # exact machine value (a Decimal string, an ISO date, an integer)
    unit: str  # CAD | USD | weight | return | units | sessions | days | count | date | multiple
    display: str  # the text shown in the answer for this value
    source: str  # exact data source, e.g. "fixture:synthetic_market_v1", "ledger:practice"
    evidence: str  # SYNTHETIC | SIMULATED | MODEL | USER_INPUT | CONFIG
    as_of: str  # ISO time the value is as of
    ref_kind: str  # valuation | decision | forecast | model | order | rule | draft | receipt | ...
    ref_id: str  # id of that record (decision id, forecast id, model id and version, ...)

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def money(amount: Decimal, ccy: str, *, signed: bool = False) -> str:
    a = Decimal(amount).quantize(Decimal("0.01"))
    if signed:
        return f"{ccy} {'+' if a >= 0 else '-'}{abs(a):,.2f}"
    return f"{ccy} {a:,.2f}"


def percent(frac: Decimal, *, dp: int = 1, signed: bool = False) -> str:
    p = Decimal(frac) * 100
    return f"{p:+.{dp}f}%" if signed else f"{p:.{dp}f}%"


class Claims:
    """Collects the claims of one answer. Each helper registers a claim and returns its display."""

    def __init__(self, *, source: str, evidence: str, as_of: str) -> None:
        self.items: list[Claim] = []
        self.source, self.evidence, self.as_of = source, evidence, as_of

    def add(
        self,
        label: str,
        value: object,
        unit: str,
        display: str,
        ref_kind: str,
        ref_id: str,
        *,
        source: str | None = None,
        evidence: str | None = None,
        as_of: str | None = None,
    ) -> str:
        c = Claim(
            id=f"c{len(self.items) + 1}",
            label=label,
            value=str(value),
            unit=unit,
            display=display,
            source=source or self.source,
            evidence=evidence or self.evidence,
            as_of=as_of or self.as_of,
            ref_kind=ref_kind,
            ref_id=ref_id,
        )
        for prior in self.items:  # the same fact twice in one answer is one claim
            if (prior.label, prior.value, prior.display, prior.ref_id) == (
                c.label,
                c.value,
                c.display,
                c.ref_id,
            ):
                return prior.display
        self.items.append(c)
        return display

    def money(
        self, label: str, amount: Decimal | str, ccy: str, ref_kind: str, ref_id: str, *,
        signed: bool = False, **kw: str,
    ) -> str:
        a = Decimal(amount)
        return self.add(label, a.quantize(Decimal("0.01")), ccy, money(a, ccy, signed=signed),
                        ref_kind, ref_id, **kw)

    def pct(
        self, label: str, frac: Decimal | str, ref_kind: str, ref_id: str, *, unit: str = "weight",
        dp: int = 1, signed: bool = False, **kw: str,
    ) -> str:
        f = Decimal(frac)
        return self.add(label, f, unit, percent(f, dp=dp, signed=signed), ref_kind, ref_id, **kw)

    def num(
        self, label: str, n: Decimal | int | str, unit: str, ref_kind: str, ref_id: str, *,
        suffix: str = "", **kw: str,
    ) -> str:
        disp = f"{n}{(' ' + suffix) if suffix else ''}"
        return self.add(label, n, unit, disp, ref_kind, ref_id, **kw)

    def date(self, label: str, iso: str, ref_kind: str, ref_id: str, **kw: str) -> str:
        return self.add(label, iso, "date", iso, ref_kind, ref_id, **kw)

    def ident(self, label: str, record_id: str, ref_kind: str, **kw: str) -> str:
        """A record id shown in text (a decision or order id) is a claim about that record."""
        return self.add(label, record_id, "id", record_id, ref_kind, record_id, **kw)

    def to_list(self) -> list[dict[str, str]]:
        return [c.to_dict() for c in self.items]


def tokens(text: str) -> set[str]:
    """Record ids, dates/times and numbers in ``text``, normalized for comparison."""
    out: set[str] = set()
    rest = text
    for rx, tag in ((ID_RE, "id"), (DATETIME_RE, "dt"), (TIME_RE, "tm")):
        for m in rx.finditer(rest):
            out.add(f"{tag}:{m.group(0).lower()}")
        rest = rx.sub(" ", rest)
    for m in NUM_RE.finditer(rest):
        out.add("n:" + m.group(0).replace(",", ""))
    return out


def unsupported(text: str, claims: list[Claim]) -> list[str]:
    """Tokens in ``text`` that no claim's display supports (empty when the text is grounded)."""
    allowed: set[str] = set()
    for c in claims:
        allowed |= tokens(c.display)
    return sorted(tokens(text) - allowed)


def substitute(phrased: str, claims: list[Claim], *, max_chars: int = 1200) -> str | None:
    """Accept language-model text only if it writes no digits or record ids of its own and every
    marker names a claim; return it with each marker replaced by that claim's display text."""
    if not phrased.strip() or len(phrased) > max_chars:
        return None
    by_id = {c.id: c for c in claims}
    if any(m not in by_id for m in MARKER_RE.findall(phrased)):
        return None
    bare = MARKER_RE.sub(" ", phrased)
    if re.search(r"\d", bare) or ID_RE.search(bare) or URL_RE.search(bare):
        return None
    return MARKER_RE.sub(lambda m: by_id[m.group(1)].display, phrased)


def redact(text: str) -> str:
    """Remove contact details and long digit runs before text can leave the service."""
    t = URL_RE.sub("[link]", text)
    t = EMAIL_RE.sub("[email]", t)
    return LONG_DIGITS_RE.sub("[number]", t)
