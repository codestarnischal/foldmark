"""Security controls: hybrid TLS on loopback, ML-DSA-65 receipts and checkpoints, envelope
encryption. Synthetic data only; no network beyond 127.0.0.1."""

from __future__ import annotations

import sqlite3
import ssl
from datetime import timedelta
from decimal import Decimal

import pytest
from cryptography.hazmat.primitives import serialization

from axiom.execution.acceptance import build_engine
from axiom.execution.fixtures import decision_time
from axiom.security import envelope as env
from axiom.security import pqtls
from axiom.security.audit import CheckpointStore, checkpoint_ledger, verify_ledger
from axiom.security.signing import (
    SIGNATURE_BYTES,
    KeyRegistry,
    KmsMLDSASigner,
    LocalMLDSA65Signer,
    SignatureError,
    canonical_json,
    sign_receipt,
    verify_receipt,
)
from axiom.security.tls_node import parse_server_hello

needs_hybrid = pytest.mark.skipif(
    not pqtls.openssl_supports_hybrid(), reason=f"{ssl.OPENSSL_VERSION} lacks X25519MLKEM768"
)


# --- transport -------------------------------------------------------------------------------


@needs_hybrid
def test_loopback_transport_matrix_all_scenarios_pass():
    results = pqtls.run_suite()
    failures = [(r.name, r.observed) for r in results if not r.passed]
    assert not failures, failures
    by_name = {r.name: r for r in results}
    assert by_name["hybrid negotiated"].observed["group"] == "X25519MLKEM768"
    assert by_name["hybrid negotiated"].server["group"] == "X25519MLKEM768"
    assert by_name["public viewer allows classical fallback"].observed["group"] == "X25519"
    assert by_name["classical-only client refused by hybrid-only server"].observed["ok"] is False


def test_server_hello_parser_reads_selected_group_and_hrr():
    def hello(random: bytes, group: int, share_len: int) -> bytes:
        ext = (51).to_bytes(2, "big") + (4 + share_len).to_bytes(2, "big")
        ext += group.to_bytes(2, "big") + share_len.to_bytes(2, "big") + b"\x00" * share_len
        body = b"\x03\x03" + random + b"\x00" + b"\x13\x02" + b"\x00"
        body += len(ext).to_bytes(2, "big") + ext
        return b"\x02" + len(body).to_bytes(3, "big") + body

    final = parse_server_hello(hello(b"\x11" * 32, 0x11EC, 1120))
    assert final == {
        "group_code": 0x11EC,
        "group": "X25519MLKEM768",
        "hello_retry_request": False,
        "server_share_bytes": 1120,
    }
    from axiom.security.tls_node import HRR_RANDOM

    hrr = parse_server_hello(hello(HRR_RANDOM, 0x001D, 0)[4:])  # header stripped also works
    assert hrr is not None and hrr["hello_retry_request"] and hrr["group"] == "X25519"
    assert parse_server_hello(b"\x02\x00") is None


# --- signatures ------------------------------------------------------------------------------


def test_canonical_json_is_stable_and_refuses_floats():
    assert canonical_json({"b": 1, "a": "x"}) == b'{"a":"x","b":1}'
    with pytest.raises(TypeError):
        canonical_json({"amount": 1.5})
    with pytest.raises(TypeError):
        canonical_json({"amount": Decimal("1.5")})


def test_receipt_signature_verifies_and_rejects_modification_and_unknown_keys():
    signer = LocalMLDSA65Signer()
    reg = KeyRegistry.start(signer, "2026-12-07T00:00:00Z")
    receipt = {
        "environment": "practice",
        "decision": "hold",
        "policy_version": 1,
        "cash_cad": "1999.70",
    }
    envlp = sign_receipt(signer, receipt)
    assert len(bytes.fromhex(envlp["signature"])) == SIGNATURE_BYTES
    assert verify_receipt(reg, receipt, envlp)
    assert not verify_receipt(reg, {**receipt, "decision": "changed"}, envlp)
    stranger = KeyRegistry.start(LocalMLDSA65Signer(), "2026-12-07T00:00:00Z")
    assert not verify_receipt(stranger, receipt, envlp)


def test_key_rotation_lineage_and_forged_rotation():
    k1, k2, k3, mallory = (LocalMLDSA65Signer() for _ in range(4))
    reg = KeyRegistry.start(k1, "2026-01-01T00:00:00Z")
    reg.rotate(k1, k2, "2026-06-01T00:00:00Z")
    reg.rotate(k2, k3, "2026-12-01T00:00:00Z")
    reg.verify(k1.key_id)
    copy = KeyRegistry.from_json(reg.to_json())
    copy.verify(k1.key_id)
    with pytest.raises(SignatureError):
        copy.verify(k2.key_id)  # wrong pinned root
    with pytest.raises(SignatureError):
        reg.rotate(k1, mallory, "2026-12-02T00:00:00Z")  # k1 is no longer current
    forged = KeyRegistry.from_json(reg.to_json())
    rec = forged.records[-1]
    forged.records[-1] = type(rec)(
        **{**rec.__dict__, "public_key_pem": mallory.public_key_pem(), "key_id": mallory.key_id}
    )
    with pytest.raises(SignatureError):
        forged.verify(k1.key_id)


def _ledger_with_events(tmp_path):
    eng = build_engine(tmp_path / "ledger.sqlite")
    t0 = decision_time(eng.market.session_dates[0])
    eng.open_account("t1", "a1", "PRACTICE", t0)
    eng.deposit("t1", "a1", "CAD", Decimal("1000"), t0, "dep:1")
    return eng, t0


def test_checkpoints_detect_tail_truncation_that_the_chain_cannot(tmp_path):
    eng, t0 = _ledger_with_events(tmp_path)
    path = tmp_path / "ledger.sqlite"
    store = CheckpointStore(tmp_path / "audit" / "checkpoints.jsonl")
    signer = LocalMLDSA65Signer()
    reg = KeyRegistry.start(signer, "2026-12-07T00:00:00Z")
    assert checkpoint_ledger(path, store, signer, "practice", "2026-12-07T00:00:01Z") is not None
    assert checkpoint_ledger(path, store, signer, "practice", "2026-12-07T00:00:02Z") is None
    eng.deposit("t1", "a1", "CAD", Decimal("5"), t0 + timedelta(minutes=1), "dep:2")
    cp = checkpoint_ledger(path, store, signer, "practice", "2026-12-07T00:00:03Z")
    assert cp is not None and cp.number == 1
    assert verify_ledger(path, store, reg, signer.key_id, "practice") == 2
    eng.ledger.close()

    # An attacker with file access drops the newest event; the remaining chain still verifies.
    with sqlite3.connect(path) as conn:
        conn.execute("DELETE FROM events WHERE seq = (SELECT MAX(seq) FROM events)")
    from axiom.execution.ledger import Ledger

    truncated = Ledger(path)
    truncated.verify_chain()  # the hash chain alone does not notice
    truncated.close()
    with pytest.raises(SignatureError, match="missing event"):
        verify_ledger(path, store, reg, signer.key_id, "practice")


def test_checkpoint_tampering_reordering_and_wrong_key_are_rejected(tmp_path):
    eng, t0 = _ledger_with_events(tmp_path)
    path = tmp_path / "ledger.sqlite"
    signer, other = LocalMLDSA65Signer(), LocalMLDSA65Signer()
    reg = KeyRegistry.start(signer, "2026-12-07T00:00:00Z")
    store = CheckpointStore(tmp_path / "cp.jsonl")
    checkpoint_ledger(path, store, signer, "practice", "2026-12-07T00:00:01Z")
    eng.deposit("t1", "a1", "CAD", Decimal("5"), t0 + timedelta(minutes=1), "dep:2")
    checkpoint_ledger(path, store, signer, "practice", "2026-12-07T00:00:02Z")
    eng.ledger.close()
    lines = store.path.read_text().splitlines()

    swapped = CheckpointStore(tmp_path / "swapped.jsonl")
    swapped.path.write_text("\n".join(reversed(lines)) + "\n")
    with pytest.raises(SignatureError, match="out of order"):
        verify_ledger(path, swapped, reg, signer.key_id, "practice")

    edited = CheckpointStore(tmp_path / "edited.jsonl")
    edited.path.write_text(lines[0].replace('"last_seq": ', '"last_seq": 1') + "\n")
    with pytest.raises(SignatureError):
        verify_ledger(path, edited, reg, signer.key_id, "practice")

    foreign = CheckpointStore(tmp_path / "foreign.jsonl")
    checkpoint_ledger(path, foreign, other, "practice", "2026-12-07T00:00:03Z")
    with pytest.raises(SignatureError, match="unknown signing key"):
        verify_ledger(path, foreign, reg, signer.key_id, "practice")


class _StubKms:
    """Stands in for boto3's KMS client: same call shapes, backed by a local ML-DSA-65 key."""

    def __init__(self) -> None:
        self.key = LocalMLDSA65Signer()
        self.calls: list[dict] = []

    def get_public_key(self, KeyId: str) -> dict:
        pub = serialization.load_pem_public_key(self.key.public_key_pem().encode())
        der = pub.public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        return {"KeySpec": "ML_DSA_65", "KeyUsage": "SIGN_VERIFY", "PublicKey": der}

    def sign(self, **kw) -> dict:
        self.calls.append(kw)
        return {"Signature": self.key.sign(kw["Message"])}


def test_kms_signer_contract_with_stub_client():
    kms = _StubKms()
    signer = KmsMLDSASigner(kms, "arn:aws:kms:ca-central-1:000000000000:key/example")
    assert signer.key_id == kms.key.key_id
    reg = KeyRegistry.start(signer, "2026-12-07T00:00:00Z")
    envlp = sign_receipt(signer, {"decision": "hold"})
    assert verify_receipt(reg, {"decision": "hold"}, envlp)
    assert kms.calls[0]["SigningAlgorithm"] == "ML_DSA_SHAKE_256"
    assert kms.calls[0]["MessageType"] == "RAW"
    with pytest.raises(SignatureError):
        signer.sign(b"x" * 5000)


# --- envelope encryption --------------------------------------------------------------------


CTX = {"tenant": "t1", "environment": "staging", "purpose": "broker-token", "record": "conn-1"}


def test_envelope_round_trip_and_context_binding():
    kek = env.LocalKeyProvider.generate("local:kek-1")
    sealed = env.seal(kek, b"secret-token", CTX)
    assert env.open_envelope(kek, sealed, CTX) == b"secret-token"
    for other in ({**CTX, "tenant": "t2"}, {**CTX, "environment": "production"}):
        with pytest.raises(env.EnvelopeError):
            env.open_envelope(kek, sealed, other)
    forged = env.Envelope.from_dict({**sealed.to_dict(), "context": {**CTX, "tenant": "t2"}})
    with pytest.raises(env.EnvelopeError):
        env.open_envelope(kek, forged, {**CTX, "tenant": "t2"})  # AAD binds the original tenant
    with pytest.raises(env.EnvelopeError):
        env.seal(kek, b"x", {"tenant": "t1"})


def test_envelope_tamper_wrong_key_rotation_and_unique_nonces():
    kek1, kek2 = env.LocalKeyProvider.generate("local:kek-1"), env.LocalKeyProvider.generate("k2")
    sealed = env.seal(kek1, b"payload", CTX)
    ct = bytearray(env.base64.b64decode(sealed.ciphertext))
    ct[0] ^= 1
    bad = env.Envelope.from_dict({**sealed.to_dict(), "ciphertext": env._b64(bytes(ct))})
    with pytest.raises(env.EnvelopeError, match="modified"):
        env.open_envelope(kek1, bad, CTX)
    with pytest.raises(env.EnvelopeError):
        env.open_envelope(kek2, sealed, CTX)
    rotated = env.rewrap(kek1, kek2, sealed)
    assert rotated.ciphertext == sealed.ciphertext and rotated.kek_id == "k2"
    assert env.open_envelope(kek2, rotated, CTX) == b"payload"
    seals = [env.seal(kek1, b"x", CTX) for _ in range(300)]
    assert len({s.nonce for s in seals}) == 300 and len({s.wrapped_key for s in seals}) == 300


def test_kms_key_provider_contract_with_stub_client():
    class Kms:
        def __init__(self) -> None:
            self.inner = env.LocalKeyProvider.generate("kms-inner")

        def generate_data_key(self, KeyId, KeySpec, EncryptionContext):
            assert KeySpec == "AES_256"
            pt, blob = self.inner.generate_data_key(EncryptionContext)
            return {"Plaintext": pt, "CiphertextBlob": blob}

        def decrypt(self, KeyId, CiphertextBlob, EncryptionContext):
            return {"Plaintext": self.inner.unwrap(CiphertextBlob, EncryptionContext)}

    p = env.KmsKeyProvider(Kms(), "arn:aws:kms:ca-central-1:000000000000:key/data")
    sealed = env.seal(p, b"hello", CTX)
    assert env.open_envelope(p, sealed, CTX) == b"hello"
    forged = env.Envelope.from_dict({**sealed.to_dict(), "context": {**CTX, "tenant": "t9"}})
    with pytest.raises(env.EnvelopeError):
        env.open_envelope(p, forged, {**CTX, "tenant": "t9"})
