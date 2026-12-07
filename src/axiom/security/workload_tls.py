"""An ephemeral server certificate for the load balancer to task hop (docs/SECURITY.md, hop 4).

An AWS Application Load Balancer encrypts traffic to an HTTPS target but does not validate the
target's certificate, so the task can present a certificate it generates at start-up. This keeps
the hop inside the VPC encrypted without a private CA or a stored key: the key lives only in the
task's temporary directory (mode 0600) and is replaced on every start.

What it does not do: it gives no identity to the task (nothing validates it), and the key exchange
on this hop is whatever the load balancer offers as a client (classical, as far as AWS
documents). The server side, on OpenSSL 3.5, would accept X25519MLKEM768 if it were offered.
"""

from __future__ import annotations

import ipaddress
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

DEFAULT_NAMES = ("localhost", "127.0.0.1")


def ephemeral_server_cert(
    directory: Path, names: tuple[str, ...] = DEFAULT_NAMES, days: int = 30
) -> tuple[Path, Path]:
    """Write a fresh ECDSA P-256 key and a self-signed server certificate; return their paths."""
    if not 1 <= days <= 397:
        raise ValueError("days must be between 1 and 397")
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    sans: list[x509.GeneralName] = []
    for name in names:
        try:
            sans.append(x509.IPAddress(ipaddress.ip_address(name)))
        except ValueError:
            sans.append(x509.DNSName(name))
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "foldmark-task (ephemeral)")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    directory.mkdir(parents=True, exist_ok=True)
    key_path, cert_path = directory / "task-key.pem", directory / "task-cert.pem"
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return key_path, cert_path
