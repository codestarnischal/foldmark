"""Loopback acceptance checks for hybrid TLS 1.3 key establishment (X25519MLKEM768).

What this covers: one loopback link between two processes of this interpreter, using its linked
OpenSSL (3.5 or later is required for X25519MLKEM768). Server identity uses a temporary, classical
ECDSA P-256 certificate from a temporary test CA, so authentication here is NOT post-quantum. Each
scenario runs a server and a client in separate processes, each with its own OpenSSL ``Groups``
configuration, and checks both the outcome and the group seen in the ServerHello.

The scenarios are the transport rows of the security acceptance matrix (docs/SECURITY.md):
hybrid negotiation, a refused classical-only client, allowed fallback on a public-viewer endpoint,
refused fallback on a hybrid-only internal link, wrong hostname, revoked, expired and untrusted
certificates, a refused TLS 1.2 downgrade, and mutual TLS for an internal workload (accepted,
missing certificate, revoked certificate).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import ssl
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

HYBRID = "X25519MLKEM768"
CLASSICAL = "X25519"
CIPHER = "TLS_AES_256_GCM_SHA384"
# Group policies, as OpenSSL `Groups` lists.
HYBRID_ONLY = HYBRID  # confidential internal links: no classical fallback
PUBLIC_VIEWER = f"{HYBRID}:{CLASSICAL}:secp256r1"  # prefer hybrid, keep old clients working
CLASSICAL_ONLY = CLASSICAL  # stands in for a legacy peer

_CONF = """\
openssl_conf = openssl_init
[openssl_init]
ssl_conf = ssl_sect
[ssl_sect]
system_default = system_default_sect
[system_default_sect]
Groups = {groups}
Ciphersuites = {cipher}
"""


def openssl_supports_hybrid() -> bool:
    """True when this interpreter's OpenSSL is 3.5 or later (first release with X25519MLKEM768)."""
    return ssl.OPENSSL_VERSION_INFO[:2] >= (3, 5)


@dataclass
class Pki:
    ca: Path
    good_cert: Path
    good_key: Path
    expired_cert: Path
    expired_key: Path
    revoked_cert: Path
    revoked_key: Path
    crl: Path
    other_ca: Path
    worker_cert: Path
    worker_key: Path
    worker_revoked_cert: Path
    worker_revoked_key: Path


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _write_key(path: Path, key: ec.EllipticCurvePrivateKey) -> None:
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    path.chmod(0o600)


def _ca(cn: str, now: dt.datetime) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    key = ec.generate_private_key(ec.SECP256R1())
    ski = x509.SubjectKeyIdentifier.from_public_key(key.public_key())
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name(cn))
        .issuer_name(_name(cn))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(ski, critical=False)
        .sign(key, hashes.SHA256())
    )
    return cert, key


def _leaf(
    ca: x509.Certificate,
    ca_key: ec.EllipticCurvePrivateKey,
    not_before: dt.datetime,
    not_after: dt.datetime,
) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name("localhost"))
        .issuer_name(ca.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before)
        .not_valid_after(not_after)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    return cert, key


WORKER_NAME = "worker.foldmark.internal"


def _client_leaf(
    ca: x509.Certificate, ca_key: ec.EllipticCurvePrivateKey, now: dt.datetime
) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    """A workload (client) certificate for mutual TLS on an internal link."""
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name(WORKER_NAME))
        .issuer_name(ca.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(hours=12))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(WORKER_NAME)]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    return cert, key


def make_test_pki(directory: Path) -> Pki:
    """A temporary CA, a valid, an expired and a revoked leaf for `localhost`, a CRL, a second CA."""
    now = dt.datetime.now(dt.UTC)
    ca, ca_key = _ca("Foldmark loopback test CA", now)
    other, _ = _ca("Unrelated test CA", now)
    good, good_key = _leaf(ca, ca_key, now - dt.timedelta(minutes=5), now + dt.timedelta(days=1))
    expired, expired_key = _leaf(ca, ca_key, now - dt.timedelta(days=3), now - dt.timedelta(days=1))
    revoked, revoked_key = _leaf(
        ca, ca_key, now - dt.timedelta(minutes=5), now + dt.timedelta(days=1)
    )
    worker, worker_key = _client_leaf(ca, ca_key, now)
    worker_revoked, worker_revoked_key = _client_leaf(ca, ca_key, now)
    crl = (
        x509.CertificateRevocationListBuilder()
        .issuer_name(ca.subject)
        .last_update(now - dt.timedelta(minutes=1))
        .next_update(now + dt.timedelta(days=1))
        .add_revoked_certificate(
            x509.RevokedCertificateBuilder()
            .serial_number(revoked.serial_number)
            .revocation_date(now - dt.timedelta(minutes=1))
            .build()
        )
        .add_revoked_certificate(
            x509.RevokedCertificateBuilder()
            .serial_number(worker_revoked.serial_number)
            .revocation_date(now - dt.timedelta(minutes=1))
            .build()
        )
        .add_extension(x509.CRLNumber(1), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    paths = Pki(
        ca=directory / "ca.pem",
        good_cert=directory / "good.pem",
        good_key=directory / "good.key",
        expired_cert=directory / "expired.pem",
        expired_key=directory / "expired.key",
        revoked_cert=directory / "revoked.pem",
        revoked_key=directory / "revoked.key",
        crl=directory / "crl.pem",
        other_ca=directory / "other-ca.pem",
        worker_cert=directory / "worker.pem",
        worker_key=directory / "worker.key",
        worker_revoked_cert=directory / "worker-revoked.pem",
        worker_revoked_key=directory / "worker-revoked.key",
    )
    paths.ca.write_bytes(ca.public_bytes(pem))
    paths.other_ca.write_bytes(other.public_bytes(pem))
    paths.good_cert.write_bytes(good.public_bytes(pem))
    paths.expired_cert.write_bytes(expired.public_bytes(pem))
    paths.revoked_cert.write_bytes(revoked.public_bytes(pem))
    paths.crl.write_bytes(crl.public_bytes(pem))
    _write_key(paths.good_key, good_key)
    _write_key(paths.expired_key, expired_key)
    _write_key(paths.revoked_key, revoked_key)
    paths.worker_cert.write_bytes(worker.public_bytes(pem))
    paths.worker_revoked_cert.write_bytes(worker_revoked.public_bytes(pem))
    _write_key(paths.worker_key, worker_key)
    _write_key(paths.worker_revoked_key, worker_revoked_key)
    return paths


def _conf(directory: Path, groups: str) -> Path:
    path = directory / f"openssl-{groups.replace(':', '_')}.cnf"
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".cnf.tmp")
    with os.fdopen(fd, "w") as fh:
        fh.write(_CONF.format(groups=groups, cipher=CIPHER))
    # Atomic: a child that starts while another run rewrites this file never reads it half
    # written, which would leave OpenSSL on its default groups (all of them).
    os.replace(tmp, path)
    return path


def _child(args: list[str], conf: Path) -> subprocess.Popen[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("SSLKEYLOG")}
    env["OPENSSL_CONF"] = str(conf)
    return subprocess.Popen(
        [sys.executable, "-m", "axiom.security.tls_node", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )


@dataclass
class Scenario:
    name: str
    server_groups: str
    client_groups: str
    expect_ok: bool
    expect_group: str | None = None
    server_cert: str = "good"
    client_ca: str = "ca"
    hostname: str = "localhost"
    check_crl: bool = False
    expect_error: str | None = None
    covers: str = ""
    require_client_cert: bool = False  # server demands a workload certificate (mutual TLS)
    client_cert: str | None = None  # "worker" or "worker_revoked"
    tls12_client: bool = False
    expect_client: str | None = None  # client subject the server must report


@dataclass
class ScenarioResult:
    name: str
    passed: bool
    covers: str
    expected: str
    observed: dict[str, Any] = field(default_factory=dict)
    server: dict[str, Any] = field(default_factory=dict)


SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        "hybrid negotiated",
        HYBRID_ONLY,
        PUBLIC_VIEWER,
        True,
        HYBRID,
        covers="hybrid key establishment with a modern client",
    ),
    Scenario(
        "classical-only client refused by hybrid-only server",
        HYBRID_ONLY,
        CLASSICAL_ONLY,
        False,
        covers="forbidden fallback, enforced by the server",
    ),
    Scenario(
        "public viewer prefers hybrid",
        PUBLIC_VIEWER,
        PUBLIC_VIEWER,
        True,
        HYBRID,
        covers="viewer compatibility policy, modern client",
    ),
    Scenario(
        "public viewer allows classical fallback",
        PUBLIC_VIEWER,
        CLASSICAL_ONLY,
        True,
        CLASSICAL,
        covers="allowed fallback (recorded) for an old client",
    ),
    Scenario(
        "hybrid-required client refuses classical-only server",
        CLASSICAL_ONLY,
        HYBRID_ONLY,
        False,
        covers="forbidden fallback, enforced by the client on an internal link",
    ),
    Scenario(
        "wrong hostname refused",
        HYBRID_ONLY,
        PUBLIC_VIEWER,
        False,
        hostname="wrong.invalid",
        expect_error="hostname",
        covers="certificate name check",
    ),
    Scenario(
        "revoked certificate refused",
        HYBRID_ONLY,
        PUBLIC_VIEWER,
        False,
        server_cert="revoked",
        check_crl=True,
        expect_error="revoked",
        covers="certificate revocation (CRL) check",
    ),
    Scenario(
        "expired certificate refused",
        HYBRID_ONLY,
        PUBLIC_VIEWER,
        False,
        server_cert="expired",
        expect_error="expired",
        covers="certificate validity period",
    ),
    Scenario(
        "untrusted issuer refused",
        HYBRID_ONLY,
        PUBLIC_VIEWER,
        False,
        client_ca="other_ca",
        expect_error="unable to get local issuer",
        covers="trust anchor check",
    ),
    Scenario(
        "TLS 1.2-only client refused on a hybrid-only link",
        HYBRID_ONLY,
        PUBLIC_VIEWER,
        False,
        tls12_client=True,
        expect_error="protocol version",
        covers="forbidden downgrade to TLS 1.2 (no hybrid group exists there)",
    ),
    Scenario(
        "internal mTLS: workload certificate accepted",
        HYBRID_ONLY,
        HYBRID_ONLY,
        True,
        HYBRID,
        require_client_cert=True,
        client_cert="worker",
        expect_client=WORKER_NAME,
        covers="workload authentication on a hybrid-only internal link",
    ),
    Scenario(
        "internal mTLS: missing workload certificate refused",
        HYBRID_ONLY,
        HYBRID_ONLY,
        False,
        require_client_cert=True,
        expect_error="certificate required",
        covers="unauthenticated workload refused",
    ),
    Scenario(
        "internal mTLS: revoked workload certificate refused",
        HYBRID_ONLY,
        HYBRID_ONLY,
        False,
        require_client_cert=True,
        client_cert="worker_revoked",
        expect_error="revoked",
        covers="revoked workload credential (CRL) refused by the server",
    ),
)


def _read_json(line: str) -> dict[str, Any]:
    try:
        return dict(json.loads(line))
    except (ValueError, TypeError):
        return {"unparsed": line.strip()[-300:]}


def run_scenario(sc: Scenario, pki: Pki, directory: Path, timeout: float = 15.0) -> ScenarioResult:
    cert = getattr(pki, f"{sc.server_cert}_cert")
    key = getattr(pki, f"{sc.server_cert}_key")
    server_args = ["server", "--cert", str(cert), "--key", str(key), "--timeout", str(timeout)]
    if sc.require_client_cert:
        server_args += ["--client-ca", str(pki.ca), "--client-crl", str(pki.crl)]
    server = _child(server_args, _conf(directory, sc.server_groups))
    try:
        assert server.stdout is not None
        hello = _read_json(server.stdout.readline())
        if "port" not in hello:
            err = server.stderr.read() if server.stderr else ""
            return ScenarioResult(
                sc.name,
                False,
                sc.covers,
                "server start",
                {"error": f"server did not start: {hello} {err[-300:]}"},
            )
        args = [
            "client",
            "--port",
            str(hello["port"]),
            "--cafile",
            str(getattr(pki, sc.client_ca)),
            "--hostname",
            sc.hostname,
            "--timeout",
            str(timeout),
        ]
        if sc.check_crl:
            args += ["--crl", str(pki.crl)]
        if sc.client_cert:
            args += [
                "--cert",
                str(getattr(pki, f"{sc.client_cert}_cert")),
                "--key",
                str(getattr(pki, f"{sc.client_cert}_key")),
            ]
        if sc.tls12_client:
            args += ["--tls12-only"]
        client = _child(args, _conf(directory, sc.client_groups))
        out, err = client.communicate(timeout=timeout)
        observed = _read_json(out.splitlines()[-1]) if out.strip() else {"error": err[-300:]}
        server_line = _read_json(server.stdout.readline())
    finally:
        server.kill()
        server.wait(timeout=5)
    if sc.expect_ok:
        expected = f"handshake succeeds with {sc.expect_group}"
        passed = bool(observed.get("ok")) and observed.get("group") == sc.expect_group
        passed = (
            passed and observed.get("version") == "TLSv1.3" and observed.get("cipher") == CIPHER
        )
        passed = passed and str(observed.get("status_line", "")).startswith("HTTP/1.0 200")
        if sc.expect_client:
            expected += f", client authenticated as {sc.expect_client}"
            passed = passed and server_line.get("client_subject") == sc.expect_client
    else:
        expected = "handshake refused" + (f" ({sc.expect_error})" if sc.expect_error else "")
        passed = observed.get("ok") is False and not str(observed.get("status_line", ""))
        if sc.expect_error:
            passed = passed and sc.expect_error in str(observed.get("error", "")).lower()
    return ScenarioResult(sc.name, passed, sc.covers, expected, observed, server_line)


def run_suite(scenarios: tuple[Scenario, ...] = SCENARIOS) -> list[ScenarioResult]:
    if not openssl_supports_hybrid():
        raise RuntimeError(
            f"{ssl.OPENSSL_VERSION} cannot negotiate {HYBRID}; OpenSSL 3.5 or later is required"
        )
    with tempfile.TemporaryDirectory(prefix="foldmark-pqtls-") as temp:
        directory = Path(temp)
        pki = make_test_pki(directory)
        return [run_scenario(sc, pki, directory) for sc in scenarios]


def probe(
    host: str, port: int = 443, policy: str = "viewer", timeout: float = 10.0
) -> dict[str, Any]:
    """Measure one real endpoint: TLS version, cipher and the key-exchange group in its ServerHello.

    ``policy`` is ``viewer`` (offer hybrid first, accept classical) or ``hybrid-only``. The
    certificate is checked against the system trust store and the host name. Run it from the
    network whose path you mean to measure: behind an intercepting proxy the result describes the
    proxy, not the endpoint.
    """
    groups = PUBLIC_VIEWER if policy == "viewer" else HYBRID_ONLY
    with tempfile.TemporaryDirectory(prefix="foldmark-probe-") as temp:
        args = [
            "client",
            "--host",
            host,
            "--hostname",
            host,
            "--port",
            str(port),
            "--timeout",
            str(timeout),
        ]
        client = _child(args, _conf(Path(temp), groups))
        out, err = client.communicate(timeout=timeout + 5)
    observed = _read_json(out.splitlines()[-1]) if out.strip() else {"error": err[-300:]}
    proxied = any(os.environ.get(k) for k in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY"))
    return {
        "host": host,
        "port": port,
        "policy": policy,
        "offered": groups,
        "interpreter_openssl": ssl.OPENSSL_VERSION,
        "proxy_variables_set": proxied,
        **observed,
    }


def render(results: list[ScenarioResult]) -> str:
    lines = [f"interpreter OpenSSL: {ssl.OPENSSL_VERSION}"]
    for r in results:
        o = r.observed
        seen = (
            f"ok {o.get('version')} {o.get('cipher')} group={o.get('group')}"
            if o.get("ok")
            else f"refused: {str(o.get('error', ''))[:110]}"
        )
        lines.append(f"{'PASS' if r.passed else 'FAIL'}  {r.name}: expected {r.expected}; {seen}")
    return "\n".join(lines)


def as_json(results: list[ScenarioResult]) -> str:
    return json.dumps([asdict(r) for r in results], indent=2, sort_keys=True)


if __name__ == "__main__":  # pragma: no cover
    res = run_suite()
    print(render(res))
    raise SystemExit(0 if all(r.passed for r in res) else 1)


__all__ = [
    "SCENARIOS",
    "Scenario",
    "ScenarioResult",
    "make_test_pki",
    "probe",
    "render",
    "run_suite",
]
