"""Operator tools for a Practice data directory: incident shutdown, signed backups, verified restore
and a restore drill.

These run from the command line (``axiom ops ...``) against a data directory. None of them is
reachable over HTTP.

* **Incident shutdown.** ``open`` revokes every session, voids every unused sign-in code and stops
  every autoplay in one transaction, then refuses sign-in and every command until ``clear``.
  Both events go to an append-only log with the operator's name and reason. The running service
  reads the log on every request, so a shutdown raised here applies at once, and it survives a
  restart.
* **Backup.** Each SQLite database is copied with SQLite's online backup API, so a running
  service can be backed up in place. A manifest lists each file's SHA-256 and the ledger's
  chain head and is signed with ML-DSA-65 by a key kept outside the data directory.
* **Restore.** Refuses a non-empty target, an unknown signing key, a manifest whose signature
  does not verify and any file that does not match the manifest. It then starts the service on
  the restored copy without its worker: start-up replays the ledger hash chain and reconciles
  every account, and the restore is refused (and the copy removed) if that check halts the
  service or the chain head differs from the manifest.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from axiom.api.config import Settings
from axiom.api.llm import LLMBoundary
from axiom.api.store import ProductStore
from axiom.security.audit import ledger_head
from axiom.security.signing import (
    ALGORITHM,
    KeyRegistry,
    LocalMLDSA65Signer,
    SignatureError,
    Signer,
    canonical_json,
    verify_signature,
)

DB_FILES = ("product.sqlite", "ledger.sqlite", "engine.sqlite")
BACKUP_SCHEMA = "foldmark.backup/1"
BACKUP_PREFIX = b"foldmark/backup-manifest/v1\n"


class OpsError(RuntimeError):
    pass


def _utcnow() -> str:
    return datetime.now(UTC).isoformat()


def _settings(data_dir: Path) -> Settings:
    s = Settings(data_dir=Path(data_dir), worker=False)
    s.validate()
    return s


def open_store(data_dir: Path) -> ProductStore:
    s = _settings(data_dir)
    if not s.product_db.exists():
        raise OpsError(f"no product database in {data_dir}")
    return ProductStore(
        s.product_db,
        code_ttl=s.code_ttl_seconds,
        max_attempts=s.code_max_attempts,
        max_sends_per_hour=s.code_max_sends_per_hour,
        session_ttl=s.session_ttl_seconds,
        mailbox=s.mailbox,
    )


# -- incident shutdown ---------------------------------------------------------------------------
def incident(data_dir: Path, action: str, reason: str = "", actor: str = "") -> dict[str, Any]:
    store = open_store(data_dir)
    try:
        if action == "open":
            return store.open_incident(reason, actor)
        if action == "clear":
            return store.clear_incident(reason, actor)
        if action == "status":
            inc = store.incident()
            return {"open": inc is not None, "incident": inc, "log": store.incident_log()}
        raise OpsError(f"unknown incident action {action!r}")
    except ValueError as e:
        raise OpsError(str(e)) from e
    finally:
        store.close()


# -- backup and restore --------------------------------------------------------------------------
def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _message(body: dict[str, Any]) -> bytes:
    return BACKUP_PREFIX + canonical_json(body)


def backup(
    data_dir: Path, out_dir: Path, signer: Signer, created_at: str | None = None
) -> dict[str, Any]:
    """Copy each database with the online backup API and write a signed manifest."""
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()):
        raise OpsError(f"backup directory {out_dir} is not empty")
    out_dir.mkdir(parents=True, exist_ok=True)
    files: dict[str, dict[str, Any]] = {}
    for name in DB_FILES:
        src = data_dir / name
        if not src.exists():
            raise OpsError(f"{src} is missing")
        s_conn, d_conn = sqlite3.connect(src), sqlite3.connect(out_dir / name)
        try:
            s_conn.backup(d_conn)
            d_conn.execute("PRAGMA journal_mode=DELETE")  # one self-contained file per database
        finally:
            d_conn.close()
            s_conn.close()
        files[name] = {"sha256": _sha256(out_dir / name), "bytes": (out_dir / name).stat().st_size}
    head = ledger_head(out_dir / "ledger.sqlite")
    body: dict[str, Any] = {
        "schema": BACKUP_SCHEMA,
        "algorithm": ALGORITHM,
        "key_id": signer.key_id,
        "created_at": created_at or _utcnow(),
        "files": files,
        "ledger_head": None if head is None else {"seq": head[0], "hash": head[1]},
    }
    manifest = {**body, "signature": signer.sign(_message(body)).hex()}
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def verify_backup(backup_dir: Path, registry: KeyRegistry, pinned_root: str) -> dict[str, Any]:
    """Raise OpsError unless the manifest is signed by a key in the pinned lineage and every file
    matches it."""
    backup_dir = Path(backup_dir)
    try:
        manifest = json.loads((backup_dir / "manifest.json").read_text())
    except (OSError, ValueError) as e:
        raise OpsError(f"no readable manifest in {backup_dir}") from e
    sig = manifest.pop("signature", "")
    if manifest.get("schema") != BACKUP_SCHEMA or manifest.get("algorithm") != ALGORITHM:
        raise OpsError("not a Foldmark backup manifest")
    try:
        registry.verify(pinned_root)
        pem = registry.public_pem(str(manifest.get("key_id")))
    except SignatureError as e:
        raise OpsError(f"manifest signing key refused: {e}") from e
    if not re.fullmatch(r"[0-9a-f]+", str(sig)) or not verify_signature(
        pem, _message(manifest), bytes.fromhex(sig)
    ):
        raise OpsError("manifest signature does not verify")
    names = set(manifest["files"])
    if names != set(DB_FILES):
        raise OpsError(f"manifest lists {sorted(names)}, expected {list(DB_FILES)}")
    extra = {p.name for p in backup_dir.iterdir()} - names - {"manifest.json"}
    if extra:
        raise OpsError(f"unexpected files in the backup: {sorted(extra)}")
    for name, meta in manifest["files"].items():
        p = backup_dir / name
        if not p.exists() or _sha256(p) != meta["sha256"]:
            raise OpsError(f"{name} does not match the manifest")
    return manifest


def restore(
    backup_dir: Path, data_dir: Path, registry: KeyRegistry, pinned_root: str
) -> dict[str, Any]:
    """Restore into a new, empty directory, then prove the copy with the service's own start-up
    checks. On any failure the copy is removed and OpsError is raised; the backup is untouched."""
    from axiom.api.service import FoldmarkService  # heavy import; only needed here

    data_dir = Path(data_dir)
    if data_dir.exists() and any(data_dir.iterdir()):
        raise OpsError(f"restore target {data_dir} is not empty; restore into a new directory")
    manifest = verify_backup(backup_dir, registry, pinned_root)
    data_dir.mkdir(parents=True, exist_ok=True)
    try:
        for name in manifest["files"]:
            shutil.copyfile(Path(backup_dir) / name, data_dir / name)
        svc = FoldmarkService(_settings(data_dir), llm=LLMBoundary(None, "message"))
        try:
            if svc.halted:
                raise OpsError(f"restored copy failed the start-up integrity check: {svc.halted}")
            head = ledger_head(data_dir / "ledger.sqlite")
            got = None if head is None else {"seq": head[0], "hash": head[1]}
            if got != manifest["ledger_head"]:
                raise OpsError("restored ledger head differs from the manifest")
            return {
                "status": "RESTORED",
                "data_dir": str(data_dir),
                "ledger_head": got,
                "integrity": svc.integrity["detail"],
                "manifest_created_at": manifest["created_at"],
            }
        finally:
            svc.close()
    except BaseException:
        shutil.rmtree(data_dir, ignore_errors=True)
        raise


# -- restore drill -------------------------------------------------------------------------------
@dataclass
class DrillStep:
    name: str
    passed: bool
    expected: str
    observed: str


def _journey(data_dir: Path) -> tuple[str, str, dict[str, Any], str]:
    """A review-first Practice journey to the CAD 1,999.70 outcome, plus one cash-idea receipt.
    Returns (user, session token, portfolio, receipt id)."""
    from axiom.api.service import FoldmarkService

    svc = FoldmarkService(_settings(data_dir), llm=LLMBoundary(None, "message"))
    try:
        with svc.lock:
            email = "restore-drill@example.com"
            ticket = svc.request_code(email)["demo_ticket"]
            msg = svc.store.mailbox_latest(email, ticket) or {}
            code = re.search(r"\b(\d{6})\b", msg.get("body", ""))
            if code is None:
                raise OpsError("drill: no code in the demo mailbox")
            v = svc.verify_code(email, code.group(1))
            user, token = v["user_id"], v["token"]
            svc.start_sample(user)
            draft = svc.ask(user, "Keep my US fund at 50% and rebalance above 55%")["facts"][
                "draft_id"
            ]
            svc.consent(user, draft, "REVIEW_FIRST", True)
            decision = svc.evaluate(user)["decision"]["decision_id"]
            svc.approve(user, decision, True)
            svc.advance(user, 2)
            cash = svc.ask(user, "What would you do with the cash?")
            rid = str(cash["receipts"][0])
            return user, token, svc.portfolio(user), rid
    finally:
        svc.close()


def _state(data_dir: Path, user: str, token: str, rid: str) -> dict[str, Any]:
    from axiom.api.service import FoldmarkService

    svc = FoldmarkService(_settings(data_dir), llm=LLMBoundary(None, "message"))
    try:
        with svc.lock:
            return {
                "portfolio": svc.portfolio(user),
                "session_user": svc.store.session_user(token),
                "receipt_integrity": svc.receipt(user, rid)["integrity"],
                "halted": svc.halted,
            }
    finally:
        svc.close()


def _expect_refused(fn: Any) -> str:
    try:
        fn()
    except OpsError as e:
        return f"refused: {e}"
    return "accepted"


def restore_drill(work: Path) -> list[DrillStep]:
    """Back up a Practice account, restore it, and show that three kinds of bad backup are refused."""
    work = Path(work)
    keys, src, bk = work / "keys", work / "source", work / "backup"
    keys.mkdir(parents=True)
    signer = LocalMLDSA65Signer()
    signer.save(keys / "backup-signing.key")  # outside every data directory
    registry = KeyRegistry.start(signer, _utcnow())
    root = signer.key_id
    steps: list[DrillStep] = []

    user, token, before, rid = _journey(src)
    manifest = backup(src, bk, signer)
    steps.append(
        DrillStep(
            "signed backup written",
            manifest["ledger_head"] is not None,
            "3 databases copied online; manifest signed with ML-DSA-65",
            f"{len(manifest['files'])} files; ledger head seq {manifest['ledger_head']['seq']}; "
            f"signature {len(manifest['signature']) // 2} bytes",
        )
    )

    out = restore(bk, work / "restored", registry, root)
    after = _state(work / "restored", user, token, rid)
    same = (
        after["portfolio"] == before and after["session_user"] == user and after["halted"] is None
    )
    steps.append(
        DrillStep(
            "restore reproduces the account",
            same and after["receipt_integrity"] == "VERIFIED",
            "same cash, holdings and receipts; start-up check passes",
            f"{out['integrity']}; total {after['portfolio']['valuation']['total_cad']} CAD; "
            f"receipt {after['receipt_integrity']}",
        )
    )

    steps.append(
        DrillStep(
            "restore refuses a non-empty target",
            _expect_refused(lambda: restore(bk, work / "restored", registry, root)).startswith(
                "refused"
            ),
            "refused",
            _expect_refused(lambda: restore(bk, work / "restored", registry, root)),
        )
    )

    bad1 = work / "backup-altered-file"
    shutil.copytree(bk, bad1)
    with (bad1 / "ledger.sqlite").open("r+b") as fh:
        fh.seek(-1, 2)
        last = fh.read(1)
        fh.seek(-1, 2)
        fh.write(bytes([last[0] ^ 0x01]))
    seen = _expect_refused(lambda: restore(bad1, work / "r1", registry, root))
    steps.append(
        DrillStep(
            "altered backup file refused",
            "does not match the manifest" in seen and not (work / "r1").exists(),
            "refused: file hash differs",
            seen,
        )
    )

    bad2 = work / "backup-forged-manifest"
    shutil.copytree(bad1, bad2)
    m = json.loads((bad2 / "manifest.json").read_text())
    m["files"]["ledger.sqlite"]["sha256"] = _sha256(bad2 / "ledger.sqlite")
    (bad2 / "manifest.json").write_text(json.dumps(m, indent=2, sort_keys=True))
    seen = _expect_refused(lambda: restore(bad2, work / "r2", registry, root))
    steps.append(
        DrillStep(
            "manifest edited to match is refused",
            "signature does not verify" in seen,
            "refused: signature",
            seen,
        )
    )

    rogue = LocalMLDSA65Signer()
    body = {k: v for k, v in m.items() if k != "signature"} | {"key_id": rogue.key_id}
    (bad2 / "manifest.json").write_text(
        json.dumps({**body, "signature": rogue.sign(_message(body)).hex()})
    )
    seen = _expect_refused(lambda: restore(bad2, work / "r3", registry, root))
    steps.append(
        DrillStep(
            "manifest re-signed by an unknown key is refused",
            "unknown signing key" in seen,
            "refused: key not in the pinned lineage",
            seen,
        )
    )

    # A source whose ledger was altered before the backup: the signature and hashes are valid,
    # so only the service's own start-up check can catch it.
    compromised = work / "source-compromised"
    shutil.copytree(src, compromised)
    conn = sqlite3.connect(compromised / "ledger.sqlite")
    try:
        seq, payload = conn.execute(
            "SELECT seq, payload FROM events ORDER BY seq LIMIT 1"
        ).fetchone()
        altered = json.loads(payload) | {"altered_after_the_fact": True}  # a change in meaning
        conn.execute("UPDATE events SET payload = ? WHERE seq = ?", (json.dumps(altered), seq))
        conn.commit()
    finally:
        conn.close()
    bk3 = work / "backup-of-compromised"
    backup(compromised, bk3, signer)
    seen = _expect_refused(lambda: restore(bk3, work / "r4", registry, root))
    steps.append(
        DrillStep(
            "restore of an altered ledger is refused at start-up",
            "integrity check" in seen and not (work / "r4").exists(),
            "refused: hash chain broken; copy removed",
            seen,
        )
    )
    return steps


def drill_report(steps: list[DrillStep]) -> str:
    lines = [
        f"{'PASS' if s.passed else 'FAIL'}  {s.name}: expected {s.expected}; {s.observed}"
        for s in steps
    ]
    ok = sum(s.passed for s in steps)
    lines.append(
        f"restore drill: {ok}/{len(steps)} steps passed (SYNTHETIC data, temporary directories)"
    )
    return "\n".join(lines)


def drill_json(steps: list[DrillStep]) -> str:
    return json.dumps([asdict(s) for s in steps], indent=2)
