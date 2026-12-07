"""docs/COMPREHENSION_TEST.md cites, for every question, the e2e check or awaited text that shows
the answer on screen. This keeps those citations true: each must exist verbatim in the journey
script that scripts/e2e_mobile.sh runs."""

from __future__ import annotations

import re

from axiom.paths import repo_root

DOC = repo_root() / "docs" / "COMPREHENSION_TEST.md"
JOURNEY = repo_root() / "apps" / "mobile" / "e2e" / "journey.cjs"
CRITICAL = {1, 10, 11, 14}


def _rows() -> list[tuple[int, str, list[str]]]:
    rows = []
    for line in DOC.read_text().splitlines():
        m = re.match(r"^\| (\d+) \| (.+) \|$", line)
        if m:
            cells = [c.strip() for c in m.group(2).split(" | ")]
            rows.append((int(m.group(1)), cells[1], re.findall(r"`([^`]+)`", cells[-1])))
    return rows


def test_every_question_cites_on_screen_evidence_that_the_journey_checks() -> None:
    rows = _rows()
    assert [n for n, _, _ in rows] == list(range(1, len(rows) + 1)), "questions are numbered 1..n"
    assert len(rows) >= 14
    journey = JOURNEY.read_text()
    for n, question, cited in rows:
        assert cited, f"question {n} ({question}) cites no on-screen evidence"
        for text in cited:
            assert text in journey, f"question {n}: {text!r} is not in {JOURNEY.name}"


def test_the_critical_questions_are_named_and_cover_money_orders_pause_and_live() -> None:
    doc = DOC.read_text()
    assert "Questions 1, 10, 11 and 14 are **critical**" in doc
    questions = {n: q.lower() for n, q, _ in _rows()}
    assert {n for n in CRITICAL} <= set(questions)
    assert "real" in questions[1] and "real orders" in questions[10]
    assert "stop" in questions[11] and "live" in questions[14]
