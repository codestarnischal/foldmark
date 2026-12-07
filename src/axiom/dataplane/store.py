"""Append-only, versioned event store (SQLite here; the schema maps directly to PostgreSQL).

* Rows are never updated or deleted: triggers abort any UPDATE or DELETE.
* A fact (``natural_key``) can have several versions. Re-sending an identical event is a no-op;
  sending different content under an existing (natural_key, version) is a ``RevisionConflict``.
* Ingest-time checks add quality flags without changing the event's identity: ``OUT_OF_ORDER``
  (an older fact for an entity arrives after a newer one), ``SEQUENCE_GAP`` (provider sequence
  skipped numbers), ``REVISION`` (version > 1).
* Reads are point in time. ``basis="available"`` answers "what could the market know at T";
  ``basis="ingested"`` answers "what did this system know at T" for audit replay.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from axiom.dataplane.events import Event, EventKind, Quality, utc

Basis = Literal["available", "ingested"]

DDL = """
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    natural_key TEXT NOT NULL,
    version INTEGER NOT NULL,
    entity_id TEXT NOT NULL,
    venue TEXT NOT NULL,
    currency TEXT,
    observed_at TEXT NOT NULL,
    available_at TEXT NOT NULL,
    ingested_at TEXT NOT NULL,
    source TEXT NOT NULL,
    source_version TEXT NOT NULL,
    sequence INTEGER,
    origin TEXT NOT NULL,
    feed_mode TEXT NOT NULL,
    quality TEXT NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE (natural_key, version)
);
CREATE INDEX IF NOT EXISTS ix_events_pit ON events (kind, entity_id, available_at);
CREATE INDEX IF NOT EXISTS ix_events_seq ON events (source, entity_id, kind, sequence);
CREATE TRIGGER IF NOT EXISTS events_append_only_u BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_append_only_d BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
"""

COLUMNS = (
    "event_id",
    "kind",
    "natural_key",
    "version",
    "entity_id",
    "venue",
    "currency",
    "observed_at",
    "available_at",
    "ingested_at",
    "source",
    "source_version",
    "sequence",
    "origin",
    "feed_mode",
    "quality",
    "payload",
)


class RevisionConflict(RuntimeError):
    """Different content was sent under an existing (natural_key, version)."""


@dataclass(frozen=True)
class AppendResult:
    event_id: str
    inserted: bool
    flags: frozenset[Quality]


class EventStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path) if str(path) != ":memory:" else path
        if isinstance(self.path, Path):
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(DDL)

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield self.conn
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise

    def append(self, event: Event) -> AppendResult:
        row = event.to_row()
        with self._tx() as c:
            same = c.execute(
                "SELECT event_id, quality FROM events WHERE natural_key=? AND version=?",
                (event.natural_key, event.version),
            ).fetchone()
            if same is not None:
                if same[0] != row["event_id"]:
                    raise RevisionConflict(
                        f"{event.natural_key} v{event.version} already stored with other content; "
                        "send a correction as a higher version"
                    )
                flags = frozenset(Quality(q) for q in same[1].split(",") if q)
                return AppendResult(row["event_id"], False, flags)
            new_flags: set[Quality] = set(event.quality)
            if event.version > 1:
                new_flags.add(Quality.REVISION)
            newer = c.execute(
                "SELECT 1 FROM events WHERE kind=? AND entity_id=? AND source=? AND observed_at>? "
                "LIMIT 1",
                (row["kind"], event.entity_id, event.source, row["observed_at"]),
            ).fetchone()
            if newer is not None and event.version == 1:
                new_flags.add(Quality.OUT_OF_ORDER)
            if event.sequence is not None:
                prev = c.execute(
                    "SELECT MAX(sequence) FROM events WHERE source=? AND entity_id=? AND kind=? "
                    "AND sequence < ?",
                    (event.source, event.entity_id, row["kind"], event.sequence),
                ).fetchone()[0]
                if prev is not None and event.sequence - prev > 1:
                    new_flags.add(Quality.SEQUENCE_GAP)
            row["quality"] = ",".join(sorted(q.value for q in new_flags))
            c.execute(
                f"INSERT INTO events ({','.join(COLUMNS)}) VALUES ({','.join('?' * len(COLUMNS))})",
                tuple(row[k] for k in COLUMNS),
            )
            return AppendResult(row["event_id"], True, frozenset(new_flags))

    def extend(self, events: Iterable[Event]) -> list[AppendResult]:
        return [self.append(e) for e in events]

    def _select(self, where: str, args: tuple[object, ...]) -> list[Event]:
        cur = self.conn.execute(f"SELECT {','.join(COLUMNS)} FROM events WHERE {where}", args)
        return [Event.from_row(dict(zip(COLUMNS, r, strict=True))) for r in cur.fetchall()]

    def visible(
        self,
        kind: EventKind,
        as_of: datetime,
        basis: Basis = "available",
        entity_id: str | None = None,
    ) -> list[Event]:
        """Latest version of every fact of `kind` visible at `as_of`, ordered by observed time."""
        col = "available_at" if basis == "available" else "ingested_at"
        cutoff = utc(as_of).isoformat()
        where = f"kind=? AND {col}<=?"
        args: tuple[object, ...] = (kind.value, cutoff)
        if entity_id is not None:
            where += " AND entity_id=?"
            args += (entity_id,)
        if basis == "ingested":
            # what the system knew: also require that the fact was public by then
            where += " AND available_at<=?"
            args += (cutoff,)
        best: dict[str, Event] = {}
        for ev in self._select(where, args):
            cur = best.get(ev.natural_key)
            if cur is None or ev.version > cur.version:
                best[ev.natural_key] = ev
        return sorted(best.values(), key=lambda e: (e.observed_at, e.natural_key))

    def versions(self, natural_key: str) -> list[Event]:
        return sorted(self._select("natural_key=?", (natural_key,)), key=lambda e: e.version)

    def count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0])

    def flags(self, event_id: str) -> frozenset[Quality]:
        row = self.conn.execute(
            "SELECT quality FROM events WHERE event_id=?", (event_id,)
        ).fetchone()
        return frozenset() if row is None else frozenset(Quality(q) for q in row[0].split(",") if q)
