"""ML-DSA-65 (NIST FIPS 204) signatures over canonical audit records and ledger checkpoints.

Signing and key establishment are separate controls: these signatures say who vouched for a ledger
state and that it has not changed since; they do not protect any network link.

* ``canonical_json`` gives one byte string per record (sorted keys, no whitespace, UTF-8,
  integers and strings only: money travels as decimal strings, never floats).
* A ``Checkpoint`` commits to the ledger's hash-chain head at a sequence number, links to the
  previous checkpoint and names the signing key. Signed checkpoints kept outside the ledger file
  detect what the chain alone cannot: deleting the newest events and rewriting the snapshot.
* ``KeyRegistry`` records key lineage. A new key is admitted only with a signature by the current
  key over the new key's record, so a verifier that pins the first key id can follow rotations.
* ``LocalMLDSA65Signer`` uses pyca/cryptography (OpenSSL's ML-DSA). ``KmsMLDSASigner`` is the
  production path (AWS KMS key spec ML_DSA_65); it is exercised here only with a stub client.

Domain separation is in the message (a fixed prefix per record type) with an empty FIPS 204
context string, so local and KMS signatures are interchangeable for verification.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import mldsa

ALGORITHM = "ML-DSA-65"
CHECKPOINT_PREFIX = b"foldmark/audit-checkpoint/v1\n"
RECEIPT_PREFIX = b"foldmark/decision-receipt/v1\n"
KEY_ROTATION_PREFIX = b"foldmark/key-rotation/v1\n"
SIGNATURE_BYTES = 3309  # FIPS 204, ML-DSA-65


class SignatureError(RuntimeError):
    """A signature, key lineage or checkpoint failed verification (fail closed)."""


def _check_types(obj: Any, path: str = "$") -> None:
    if isinstance(obj, bool) or obj is None or isinstance(obj, (int, str)):
        return
    if isinstance(obj, float):
        raise TypeError(f"{path}: floats are not canonical; encode amounts as decimal strings")
    if isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _check_types(v, f"{path}[{i}]")
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(k, str):
                raise TypeError(f"{path}: object keys must be strings")
            _check_types(v, f"{path}.{k}")
        return
    raise TypeError(f"{path}: {type(obj).__name__} is not canonical JSON")


def canonical_json(obj: Any) -> bytes:
    _check_types(obj)
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def digest(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj)).hexdigest()


class Signer(Protocol):
    key_id: str

    def sign(self, message: bytes) -> bytes: ...

    def public_key_pem(self) -> str: ...


def key_id_for(public_pem: str) -> str:
    """Key id: ``mldsa65:`` + the first 16 hex digits of SHA-256 over the SubjectPublicKeyInfo DER."""
    key = serialization.load_pem_public_key(public_pem.encode())
    der = key.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return "mldsa65:" + hashlib.sha256(der).hexdigest()[:16]


def _public(pem: str) -> mldsa.MLDSA65PublicKey:
    key = serialization.load_pem_public_key(pem.encode())
    if not isinstance(key, mldsa.MLDSA65PublicKey):
        raise SignatureError(f"not an {ALGORITHM} public key")
    return key


def verify_signature(public_pem: str, message: bytes, signature: bytes) -> bool:
    try:
        _public(public_pem).verify(signature, message)
    except InvalidSignature:
        return False
    return True


class LocalMLDSA65Signer:
    """An ML-DSA-65 key held in process (tests, local demo). Production uses KMS."""

    def __init__(self, private_key: mldsa.MLDSA65PrivateKey | None = None) -> None:
        self._key = private_key or mldsa.MLDSA65PrivateKey.generate()
        self.key_id = key_id_for(self.public_key_pem())

    @classmethod
    def load(cls, path: Path) -> LocalMLDSA65Signer:
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
        if not isinstance(key, mldsa.MLDSA65PrivateKey):
            raise SignatureError(f"{path} is not an {ALGORITHM} private key")
        return cls(key)

    def save(self, path: Path) -> None:
        path.write_bytes(
            self._key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        path.chmod(0o600)

    def sign(self, message: bytes) -> bytes:
        return self._key.sign(message)

    def public_key_pem(self) -> str:
        return (
            self._key.public_key()
            .public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
            )
            .decode()
        )


class KmsMLDSASigner:
    """AWS KMS asymmetric key with key spec ML_DSA_65 (SIGN_VERIFY), signing algorithm
    ML_DSA_SHAKE_256, message type RAW. The private key never leaves KMS.

    ``client`` is a boto3 KMS client in production. Tests pass a stub with the same two methods.
    """

    def __init__(self, client: Any, kms_key_arn: str) -> None:
        self._client = client
        self._arn = kms_key_arn
        self._pem = self._fetch_public_pem()
        self.key_id = key_id_for(self._pem)

    def _fetch_public_pem(self) -> str:
        resp = self._client.get_public_key(KeyId=self._arn)
        if resp.get("KeySpec") != "ML_DSA_65" or resp.get("KeyUsage") != "SIGN_VERIFY":
            raise SignatureError("KMS key is not an ML_DSA_65 SIGN_VERIFY key")
        der = resp["PublicKey"]
        key = serialization.load_der_public_key(der)
        return key.public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        ).decode()

    def sign(self, message: bytes) -> bytes:
        if len(message) > 4096:
            raise SignatureError("KMS RAW messages are limited to 4096 bytes; sign a digest record")
        resp = self._client.sign(
            KeyId=self._arn,
            Message=message,
            MessageType="RAW",
            SigningAlgorithm="ML_DSA_SHAKE_256",
        )
        return bytes(resp["Signature"])

    def public_key_pem(self) -> str:
        return self._pem


# --- key lineage ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class KeyRecord:
    key_id: str
    algorithm: str
    public_key_pem: str
    activated_at: str
    predecessor: str | None = None
    rotation_signature: str | None = None  # hex; predecessor's signature over this record's body

    def body(self) -> dict[str, Any]:
        return {
            "algorithm": self.algorithm,
            "activated_at": self.activated_at,
            "key_id": self.key_id,
            "predecessor": self.predecessor,
            "public_key_pem": self.public_key_pem,
        }


@dataclass
class KeyRegistry:
    """Ordered key lineage. The first record is the pinned root; each later one is signed by the
    key before it."""

    records: list[KeyRecord] = field(default_factory=list)

    @classmethod
    def start(cls, signer: Signer, activated_at: str) -> KeyRegistry:
        rec = KeyRecord(signer.key_id, ALGORITHM, signer.public_key_pem(), activated_at)
        return cls([rec])

    def current(self) -> KeyRecord:
        return self.records[-1]

    def rotate(self, old: Signer, new: Signer, activated_at: str) -> KeyRecord:
        if old.key_id != self.current().key_id:
            raise SignatureError("rotation must be signed by the current key")
        rec = KeyRecord(new.key_id, ALGORITHM, new.public_key_pem(), activated_at, old.key_id)
        sig = old.sign(KEY_ROTATION_PREFIX + canonical_json(rec.body()))
        rec = KeyRecord(**{**asdict(rec), "rotation_signature": sig.hex()})
        self.records.append(rec)
        return rec

    def verify(self, pinned_root: str) -> None:
        if not self.records or self.records[0].key_id != pinned_root:
            raise SignatureError("key lineage does not start at the pinned root key")
        for prev, rec in zip(self.records, self.records[1:], strict=False):
            if rec.predecessor != prev.key_id or rec.rotation_signature is None:
                raise SignatureError(f"key {rec.key_id} has no valid predecessor link")
            msg = KEY_ROTATION_PREFIX + canonical_json(rec.body())
            if not verify_signature(
                prev.public_key_pem, msg, bytes.fromhex(rec.rotation_signature)
            ):
                raise SignatureError(f"rotation signature for {rec.key_id} does not verify")
        for rec in self.records:
            if key_id_for(rec.public_key_pem) != rec.key_id:
                raise SignatureError(f"key id {rec.key_id} does not match its public key")

    def public_pem(self, key_id: str) -> str:
        for rec in self.records:
            if rec.key_id == key_id:
                return rec.public_key_pem
        raise SignatureError(f"unknown signing key {key_id}")

    def to_json(self) -> str:
        return json.dumps([asdict(r) for r in self.records], indent=2, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> KeyRegistry:
        return cls([KeyRecord(**r) for r in json.loads(text)])


# --- checkpoints ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Checkpoint:
    ledger: str
    number: int
    last_seq: int
    head_hash: str
    previous: str | None  # digest of the previous checkpoint body
    created_at: str
    key_id: str
    signature: str = ""  # hex

    def body(self) -> dict[str, Any]:
        return {
            "schema": "foldmark.audit-checkpoint/1",
            "ledger": self.ledger,
            "number": self.number,
            "last_seq": self.last_seq,
            "head_hash": self.head_hash,
            "previous": self.previous,
            "created_at": self.created_at,
            "key_id": self.key_id,
        }

    def message(self) -> bytes:
        return CHECKPOINT_PREFIX + canonical_json(self.body())


def make_checkpoint(
    signer: Signer,
    ledger: str,
    last_seq: int,
    head_hash: str,
    created_at: str,
    previous: Checkpoint | None,
) -> Checkpoint:
    if previous is not None and last_seq < previous.last_seq:
        raise SignatureError("a checkpoint cannot move backwards")
    cp = Checkpoint(
        ledger,
        0 if previous is None else previous.number + 1,
        last_seq,
        head_hash,
        None if previous is None else digest(previous.body()),
        created_at,
        signer.key_id,
    )
    return Checkpoint(**{**asdict(cp), "signature": signer.sign(cp.message()).hex()})


def verify_checkpoints(
    checkpoints: Iterable[Checkpoint],
    registry: KeyRegistry,
    pinned_root: str,
    chain_hash_at: Callable[[int], str | None],
    ledger: str,
) -> int:
    """Verify signatures, ordering and links of a checkpoint sequence against a ledger.

    ``chain_hash_at(seq)`` returns the ledger's hash at ``seq`` (None if that event is missing).
    Returns the number of checkpoints verified; raises SignatureError on the first problem.
    """
    registry.verify(pinned_root)
    prev: Checkpoint | None = None
    count = 0
    for cp in checkpoints:
        if cp.ledger != ledger:
            raise SignatureError(f"checkpoint {cp.number} belongs to ledger {cp.ledger}")
        expected_number = 0 if prev is None else prev.number + 1
        if cp.number != expected_number:
            raise SignatureError(
                f"checkpoint {cp.number} out of order (expected {expected_number})"
            )
        if cp.previous != (None if prev is None else digest(prev.body())):
            raise SignatureError(f"checkpoint {cp.number} does not link to its predecessor")
        if prev is not None and cp.last_seq < prev.last_seq:
            raise SignatureError(f"checkpoint {cp.number} moves backwards")
        pem = registry.public_pem(cp.key_id)
        if not verify_signature(pem, cp.message(), bytes.fromhex(cp.signature)):
            raise SignatureError(f"checkpoint {cp.number} signature does not verify")
        observed = chain_hash_at(cp.last_seq)
        if observed is None:
            raise SignatureError(
                f"ledger is missing event {cp.last_seq} covered by checkpoint {cp.number} "
                "(truncated or rewritten)"
            )
        if observed != cp.head_hash:
            raise SignatureError(
                f"ledger hash at seq {cp.last_seq} differs from checkpoint {cp.number}"
            )
        prev = cp
        count += 1
    return count


def sign_receipt(signer: Signer, receipt: dict[str, Any]) -> dict[str, Any]:
    """Return a detached signature envelope for one decision receipt."""
    body = canonical_json(receipt)
    return {
        "algorithm": ALGORITHM,
        "key_id": signer.key_id,
        "digest": hashlib.sha256(body).hexdigest(),
        "signature": signer.sign(RECEIPT_PREFIX + body).hex(),
    }


def verify_receipt(
    registry: KeyRegistry, receipt: dict[str, Any], envelope: dict[str, Any]
) -> bool:
    body = canonical_json(receipt)
    if hashlib.sha256(body).hexdigest() != envelope.get("digest"):
        return False
    try:
        pem = registry.public_pem(str(envelope.get("key_id")))
    except SignatureError:
        return False
    return verify_signature(pem, RECEIPT_PREFIX + body, bytes.fromhex(str(envelope["signature"])))
