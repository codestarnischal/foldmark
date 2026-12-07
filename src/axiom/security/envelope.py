"""Envelope encryption: AES-256-GCM (NIST SP 800-38D) data keys wrapped by a key-encryption key.

* Every sealed record gets a fresh 256-bit data key, so each data key encrypts exactly one message
  under one random 96-bit nonce; nonce reuse under a key cannot happen by construction.
* The encryption context (tenant, environment, purpose, record) is authenticated as GCM associated
  data and, with KMS, bound to the wrapped key as the KMS encryption context. A record sealed for
  one tenant or environment does not open under another.
* ``LocalKeyProvider`` is for tests and the local demo only (its key-encryption key is a local
  secret). ``KmsKeyProvider`` is the production path: GenerateDataKey/Decrypt with an
  EncryptionContext against a customer-managed KMS key per environment and purpose.
* Rotation re-wraps data keys under a new key-encryption key without touching ciphertext.
* Key loss: a record whose key-encryption key is destroyed cannot be opened. Recovery depends on
  KMS key policy and deletion windows, not on this module.
"""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass
from typing import Any, Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from axiom.security.signing import canonical_json

REQUIRED_CONTEXT = ("tenant", "environment", "purpose")
_WRAP_PREFIX = b"foldmark/data-key-wrap/v1\n"


class EnvelopeError(RuntimeError):
    """Decryption or context check failed (fail closed; no partial plaintext is returned)."""


def _context_bytes(context: dict[str, str]) -> bytes:
    missing = [k for k in REQUIRED_CONTEXT if not context.get(k)]
    if missing:
        raise EnvelopeError(f"encryption context lacks {missing}")
    if any(not isinstance(v, str) for v in context.values()):
        raise EnvelopeError("encryption context values must be strings")
    return canonical_json(context)


class KeyProvider(Protocol):
    kek_id: str

    def generate_data_key(self, context: dict[str, str]) -> tuple[bytes, bytes]: ...

    def unwrap(self, wrapped: bytes, context: dict[str, str]) -> bytes: ...


class LocalKeyProvider:
    """Wraps data keys with AES-256-GCM under a local key-encryption key (tests/demo only)."""

    def __init__(self, kek: bytes, kek_id: str) -> None:
        if len(kek) != 32:
            raise EnvelopeError("key-encryption key must be 32 bytes")
        self._aead = AESGCM(kek)
        self.kek_id = kek_id

    @classmethod
    def generate(cls, kek_id: str) -> LocalKeyProvider:
        return cls(AESGCM.generate_key(bit_length=256), kek_id)

    def generate_data_key(self, context: dict[str, str]) -> tuple[bytes, bytes]:
        key = AESGCM.generate_key(bit_length=256)
        return key, self._wrap(key, context)

    def _wrap(self, key: bytes, context: dict[str, str]) -> bytes:
        nonce = os.urandom(12)
        aad = _WRAP_PREFIX + self.kek_id.encode() + b"\n" + _context_bytes(context)
        return nonce + self._aead.encrypt(nonce, key, aad)

    def unwrap(self, wrapped: bytes, context: dict[str, str]) -> bytes:
        aad = _WRAP_PREFIX + self.kek_id.encode() + b"\n" + _context_bytes(context)
        try:
            return self._aead.decrypt(wrapped[:12], wrapped[12:], aad)
        except InvalidTag as exc:
            raise EnvelopeError("data key does not unwrap under this key and context") from exc


class KmsKeyProvider:
    """AWS KMS symmetric customer-managed key. ``client`` is a boto3 KMS client (stub in tests)."""

    def __init__(self, client: Any, key_arn: str) -> None:
        self._client = client
        self.kek_id = key_arn

    def generate_data_key(self, context: dict[str, str]) -> tuple[bytes, bytes]:
        _context_bytes(context)
        resp = self._client.generate_data_key(
            KeyId=self.kek_id, KeySpec="AES_256", EncryptionContext=dict(context)
        )
        return bytes(resp["Plaintext"]), bytes(resp["CiphertextBlob"])

    def unwrap(self, wrapped: bytes, context: dict[str, str]) -> bytes:
        _context_bytes(context)
        try:
            resp = self._client.decrypt(
                KeyId=self.kek_id, CiphertextBlob=wrapped, EncryptionContext=dict(context)
            )
        except Exception as exc:  # botocore ClientError (InvalidCiphertextException, AccessDenied)
            raise EnvelopeError(
                f"KMS refused to unwrap the data key: {type(exc).__name__}"
            ) from exc
        return bytes(resp["Plaintext"])


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


@dataclass(frozen=True)
class Envelope:
    version: int
    kek_id: str
    wrapped_key: str
    nonce: str
    ciphertext: str
    context: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "v": self.version,
            "kek_id": self.kek_id,
            "wrapped_key": self.wrapped_key,
            "nonce": self.nonce,
            "ciphertext": self.ciphertext,
            "context": dict(self.context),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Envelope:
        return cls(
            int(d["v"]),
            d["kek_id"],
            d["wrapped_key"],
            d["nonce"],
            d["ciphertext"],
            dict(d["context"]),
        )


def seal(provider: KeyProvider, plaintext: bytes, context: dict[str, str]) -> Envelope:
    aad = _context_bytes(context)
    key, wrapped = provider.generate_data_key(context)
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plaintext, aad)
    return Envelope(1, provider.kek_id, _b64(wrapped), _b64(nonce), _b64(ct), dict(context))


def open_envelope(provider: KeyProvider, env: Envelope, expected: dict[str, str]) -> bytes:
    """Decrypt only if the stored context equals what the caller expects (tenant, environment,
    purpose and record), the key-encryption key matches, and every tag verifies."""
    if env.context != expected:
        raise EnvelopeError("encryption context does not match the caller's tenant/environment")
    if env.kek_id != provider.kek_id:
        raise EnvelopeError(f"sealed under {env.kek_id}, not {provider.kek_id}")
    key = provider.unwrap(base64.b64decode(env.wrapped_key), env.context)
    try:
        return AESGCM(key).decrypt(
            base64.b64decode(env.nonce),
            base64.b64decode(env.ciphertext),
            _context_bytes(env.context),
        )
    except InvalidTag as exc:
        raise EnvelopeError("ciphertext or context was modified") from exc


def rewrap(old: KeyProvider, new: KeyProvider, env: Envelope) -> Envelope:
    """Rotate the key-encryption key: unwrap with the old one, wrap the same data key with the
    new one. The ciphertext is unchanged."""
    key = old.unwrap(base64.b64decode(env.wrapped_key), env.context)
    if isinstance(new, LocalKeyProvider):
        wrapped = new._wrap(key, env.context)
    else:  # KMS re-encrypt keeps plaintext keys inside KMS in production (ReEncrypt API)
        raise EnvelopeError("use KMS ReEncrypt for KMS-to-KMS rotation")
    return Envelope(env.version, new.kek_id, _b64(wrapped), env.nonce, env.ciphertext, env.context)
