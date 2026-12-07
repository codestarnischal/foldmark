"""Signed checkpoints for the Practice ledger's hash chain.

The ledger (``axiom.execution.ledger``) chains every event hash to the one before it, which detects
an edited or reordered event but not a deleted tail: whoever can write the file can drop the newest
events and rewrite the snapshot to match. A checkpoint signed with ML-DSA-65 and stored outside the
ledger file records the chain head at a sequence number. Verification then fails if any event a
checkpoint covers is missing or different.

Where checkpoints live matters. Here they are a JSON-lines file chosen by the caller. In the AWS
design (docs/CLOUD.md) they go to a separate, versioned audit bucket; Object Lock retention there is
pending an approved retention, deletion and legal-hold policy.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict
from pathlib import Path

from axiom.security.signing import (
    Checkpoint,
    KeyRegistry,
    Signer,
    make_checkpoint,
    verify_checkpoints,
)


def _connect(path: Path) -> sqlite3.Connection:
    if not Path(path).exists():
        raise FileNotFoundError(path)
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def ledger_head(path: Path) -> tuple[int, str] | None:
    with _connect(path) as conn:
        row = conn.execute("SELECT seq, hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
    return None if row is None else (int(row[0]), str(row[1]))


def hash_lookup(path: Path):  # type: ignore[no-untyped-def]
    conn = _connect(path)

    def at(seq: int) -> str | None:
        row = conn.execute("SELECT hash FROM events WHERE seq = ?", (seq,)).fetchone()
        return None if row is None else str(row[0])

    return at, conn


class CheckpointStore:
    """Append-only JSON lines. Production writes to a separate audit bucket (see module doc)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def all(self) -> list[Checkpoint]:
        if not self.path.exists():
            return []
        return [
            Checkpoint(**json.loads(line)) for line in self.path.read_text().splitlines() if line
        ]

    def append(self, cp: Checkpoint) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as fh:
            fh.write(json.dumps(asdict(cp), sort_keys=True) + "\n")


def checkpoint_ledger(
    ledger: Path, store: CheckpointStore, signer: Signer, ledger_name: str, created_at: str
) -> Checkpoint | None:
    """Sign the current chain head. Returns None when there is nothing new to cover."""
    head = ledger_head(ledger)
    if head is None:
        return None
    existing = store.all()
    previous = existing[-1] if existing else None
    if previous is not None and previous.last_seq == head[0]:
        return None
    cp = make_checkpoint(signer, ledger_name, head[0], head[1], created_at, previous)
    store.append(cp)
    return cp


def verify_ledger(
    ledger: Path, store: CheckpointStore, registry: KeyRegistry, pinned_root: str, ledger_name: str
) -> int:
    at, conn = hash_lookup(ledger)
    try:
        return verify_checkpoints(store.all(), registry, pinned_root, at, ledger_name)
    finally:
        conn.close()
