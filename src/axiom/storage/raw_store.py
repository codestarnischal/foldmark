"""Immutable, content-addressed store for raw provider responses.

Raw bytes are written once to ``<root>/<source>/<dataset>/<sha256>.<ext>`` with a JSON
manifest alongside. Re-ingesting identical bytes is idempotent; files are never modified.
``verify`` recomputes digests so silent corruption or tampering is detected.
"""

from __future__ import annotations

import builtins
import hashlib
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from axiom.data.schemas import RawSnapshotManifest


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class IntegrityError(RuntimeError):
    """Raised when stored bytes do not match their content address."""


@dataclass(frozen=True)
class StoredSnapshot:
    manifest: RawSnapshotManifest
    path: Path

    def read_bytes(self) -> bytes:
        data = self.path.read_bytes()
        if sha256_bytes(data) != self.manifest.snapshot_id:
            raise IntegrityError(f"digest mismatch for {self.path}")
        return data


class RawStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _dir(self, source: str, dataset: str) -> Path:
        safe = lambda s: "".join(c if c.isalnum() or c in "-_." else "_" for c in s)  # noqa: E731
        return self.root / safe(source) / safe(dataset)

    def put(
        self,
        data: bytes,
        *,
        source: str,
        dataset: str,
        url: str,
        http_status: int,
        extension: str,
        content_type: str | None = None,
        last_modified: str | None = None,
        etag: str | None = None,
        retrieved_at_utc: datetime | None = None,
        notes: str | None = None,
    ) -> StoredSnapshot:
        digest = sha256_bytes(data)
        d = self._dir(source, dataset)
        d.mkdir(parents=True, exist_ok=True)
        data_path = d / f"{digest}.{extension.lstrip('.')}"
        manifest_path = d / f"{digest}.manifest.json"
        if data_path.exists() and manifest_path.exists():
            existing = RawSnapshotManifest.model_validate_json(manifest_path.read_text())
            snap = StoredSnapshot(existing, data_path)
            snap.read_bytes()  # integrity check
            return snap
        manifest = RawSnapshotManifest(
            snapshot_id=digest,
            source=source,
            dataset=dataset,
            url=url,
            retrieved_at_utc=retrieved_at_utc or datetime.now(UTC),
            size_bytes=len(data),
            http_status=http_status,
            content_type=content_type,
            last_modified=last_modified,
            etag=etag,
            filename=data_path.name,
            notes=notes,
        )
        tmp = data_path.with_suffix(data_path.suffix + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, data_path)
        os.chmod(data_path, 0o444)
        manifest_path.write_text(manifest.model_dump_json(indent=2))
        os.chmod(manifest_path, 0o444)
        return StoredSnapshot(manifest, data_path)

    def get(self, source: str, dataset: str, snapshot_id: str) -> StoredSnapshot:
        d = self._dir(source, dataset)
        manifest_path = d / f"{snapshot_id}.manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"no snapshot {snapshot_id} for {source}/{dataset}")
        manifest = RawSnapshotManifest.model_validate_json(manifest_path.read_text())
        return StoredSnapshot(manifest, d / manifest.filename)

    def list(self, source: str, dataset: str) -> list[StoredSnapshot]:
        d = self._dir(source, dataset)
        if not d.exists():
            return []
        out = []
        for mp in sorted(d.glob("*.manifest.json")):
            m = RawSnapshotManifest.model_validate_json(mp.read_text())
            out.append(StoredSnapshot(m, d / m.filename))
        out.sort(key=lambda s: s.manifest.retrieved_at_utc)
        return out

    def latest(self, source: str, dataset: str) -> StoredSnapshot:
        snaps = self.list(source, dataset)
        if not snaps:
            raise FileNotFoundError(f"no snapshots for {source}/{dataset}; run `axiom ingest`")
        return snaps[-1]

    def verify_all(self) -> builtins.list[str]:
        """Return a list of problems (empty if every stored file matches its digest)."""
        problems: list[str] = []
        for mp in self.root.rglob("*.manifest.json"):
            m = RawSnapshotManifest.model_validate_json(mp.read_text())
            p = mp.parent / m.filename
            if not p.exists():
                problems.append(f"missing data file {p}")
            elif sha256_file(p) != m.snapshot_id:
                problems.append(f"digest mismatch {p}")
        return problems
