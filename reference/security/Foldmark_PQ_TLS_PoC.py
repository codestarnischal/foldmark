"""Foldmark's local post-quantum key agreement proof of concept.

Run: python3 Foldmark_PQ_TLS_PoC.py
Requires OpenSSL 3.5+ with X25519MLKEM768 and ML-DSA-65 support.
Uses loopback and synthetic data. Temporary keys are removed on exit.

TLS key agreement: RFC 10024 and NIST FIPS 203.
TLS server authentication: a locally trusted, temporary ECDSA certificate.
Audit example: a separate ML-DSA-65 signature under NIST FIPS 204.
"""

from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import time


HYBRID_GROUP = "X25519MLKEM768"
CIPHER = "TLS_AES_256_GCM_SHA384"


def openssl(*args, **kwargs):
    return subprocess.run(
        ["openssl", *map(str, args)],
        capture_output=True,
        text=True,
        timeout=10,
        **kwargs,
    )


def unused_loopback_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def wait_for_server(server, port):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and server.poll() is None:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except ConnectionRefusedError:
            time.sleep(0.05)
    raise RuntimeError("The temporary TLS server did not start.")


def handshake(port, certificate, group, hostname="localhost"):
    return openssl(
        "s_client", "-connect", f"127.0.0.1:{port}",
        "-servername", "localhost", "-verify_hostname", hostname,
        "-verify_return_error", "-CAfile", certificate,
        "-no-CApath", "-no-CAstore", "-tls1_3",
        "-groups", group, "-ciphersuites", CIPHER, "-brief", "-ign_eof",
        input="GET / HTTP/1.0\r\nHost: localhost\r\n\r\n",
    )


def expect(condition, message, observed=""):
    if not condition:
        raise RuntimeError(f"{message}\n{observed}".strip())


def verify_transport(directory):
    key = directory / "tls-key.pem"
    cert = directory / "tls-cert.pem"
    openssl(
        "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
        "-noenc", "-keyout", key, "-out", cert, "-days", "1",
        "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
        check=True,
    )
    port = unused_loopback_port()
    with subprocess.Popen(
        ["openssl", "s_server", "-accept", f"127.0.0.1:{port}",
         "-cert", str(cert), "-key", str(key), "-tls1_3", "-groups",
         HYBRID_GROUP, "-ciphersuites", CIPHER, "-www", "-quiet"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as server:
        try:
            wait_for_server(server, port)
            hybrid = handshake(port, cert, HYBRID_GROUP)
            expect(hybrid.returncode == 0, "Hybrid handshake failed.", hybrid.stderr)
            expected_lines = (
                r"Protocol version: TLSv1\.3",
                rf"Ciphersuite: {CIPHER}",
                r"Verification: OK",
                rf"(?:Negotiated TLS1\.3 group|Peer temp key): {HYBRID_GROUP}\b",
            )
            for line in expected_lines:
                expect(re.search(line, hybrid.stderr), f"Missing TLS evidence for {line}.", hybrid.stderr)
            expect(hybrid.stdout.startswith("HTTP/1.0 200"), "The encrypted request did not succeed.")
            print(f"PASS  TLS 1.3 negotiated {HYBRID_GROUP} with {CIPHER}.")

            classical = handshake(port, cert, "X25519")
            expect(
                classical.returncode != 0 and "alert" in classical.stderr.lower(),
                "Expected the server to reject a classical-only client.",
                classical.stderr,
            )
            print("PASS  A classical-only client failed the handshake.")

            wrong_name = handshake(port, cert, HYBRID_GROUP, hostname="different.invalid")
            expect(
                wrong_name.returncode != 0 and "hostname mismatch" in wrong_name.stderr.lower(),
                "Expected certificate hostname validation to fail.",
                wrong_name.stderr,
            )
            print("PASS  Certificate hostname mismatch was rejected.")
        finally:
            server.terminate()
            try:
                server.wait(timeout=3)
            except subprocess.TimeoutExpired:
                server.kill()


def verify_receipt(directory):
    key = directory / "audit-key.pem"
    public_key = directory / "audit-public.pem"
    receipt = directory / "sample-receipt.json"
    signature = directory / "sample-receipt.sig"
    receipt.write_text('{"environment":"practice","decision":"hold","policy_version":1}\n', encoding="utf-8")
    openssl("genpkey", "-algorithm", "ML-DSA-65", "-out", key, check=True)
    openssl("pkey", "-in", key, "-pubout", "-out", public_key, check=True)
    openssl(
        "pkeyutl", "-sign", "-rawin", "-inkey", key, "-in", receipt,
        "-out", signature, check=True,
    )
    verify = (
        "pkeyutl", "-verify", "-rawin", "-pubin", "-inkey", public_key,
        "-in", receipt, "-sigfile", signature,
    )
    openssl(*verify, check=True)
    receipt.write_text('{"environment":"practice","decision":"changed","policy_version":1}\n', encoding="utf-8")
    tampered = openssl(*verify)
    expect(tampered.returncode != 0, "A modified receipt incorrectly verified.")
    print("PASS  ML-DSA-65 verified the original receipt and rejected a modification.")


if __name__ == "__main__":
    expect(shutil.which("openssl"), "Install OpenSSL 3.5+ with post-quantum support.")
    openssl_version = openssl("version", check=True)
    print(openssl_version.stdout.strip())
    with tempfile.TemporaryDirectory(prefix="foldmark-pq-") as temp:
        directory = Path(temp)
        verify_transport(directory)
        verify_receipt(directory)
