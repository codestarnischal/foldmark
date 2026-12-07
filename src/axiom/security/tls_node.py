"""One TLS endpoint (server or client) for the loopback key-establishment checks.

Run as a child process: ``python -m axiom.security.tls_node server|client ...``. The parent sets
``OPENSSL_CONF`` so OpenSSL's documented ``Groups`` setting decides which key-exchange groups this
process may use; Python 3.13's ``ssl`` module has no API for TLS 1.3 groups. The negotiated group is
observed by parsing the ServerHello key_share extension through CPython's diagnostic
``_msg_callback`` hook. That observation is evidence only; enforcement never depends on it.

Every line printed is one JSON object.
"""

from __future__ import annotations

import argparse
import json
import socket
import ssl
import sys
from typing import Any

# IANA TLS Supported Groups registry codepoints used in this project.
GROUP_NAMES = {
    0x0017: "secp256r1",
    0x0018: "secp384r1",
    0x0019: "secp521r1",
    0x001D: "X25519",
    0x001E: "X448",
    0x0200: "MLKEM512",
    0x0201: "MLKEM768",
    0x0202: "MLKEM1024",
    0x11EB: "SecP256r1MLKEM768",
    0x11EC: "X25519MLKEM768",
    0x11ED: "SecP384r1MLKEM1024",
}
# RFC 8446 section 4.1.3: a ServerHello with this random is a HelloRetryRequest.
HRR_RANDOM = bytes.fromhex("CF21AD74E59A6111BE1D8C021E65B891C2A211167ABB8C5E079E09E2C8A8339C")
_SERVER_HELLO = 2
_KEY_SHARE = 51


def parse_server_hello(msg: bytes) -> dict[str, Any] | None:
    """Return the selected key-share group of a ServerHello handshake message, or None.

    Accepts the message with or without its 4-byte handshake header.
    """
    if len(msg) >= 4 and msg[0] == _SERVER_HELLO and int.from_bytes(msg[1:4]) == len(msg) - 4:
        msg = msg[4:]
    try:
        pos = 2  # legacy_version
        random = msg[pos : pos + 32]
        pos += 32
        pos += 1 + msg[pos]  # legacy_session_id_echo
        pos += 2 + 1  # cipher_suite, legacy_compression_method
        ext_end = pos + 2 + int.from_bytes(msg[pos : pos + 2])
        pos += 2
        while pos + 4 <= ext_end:
            etype = int.from_bytes(msg[pos : pos + 2])
            elen = int.from_bytes(msg[pos + 2 : pos + 4])
            body = msg[pos + 4 : pos + 4 + elen]
            if etype == _KEY_SHARE and len(body) >= 2:
                code = int.from_bytes(body[:2])
                return {
                    "group_code": code,
                    "group": GROUP_NAMES.get(code, f"0x{code:04X}"),
                    "hello_retry_request": random == HRR_RANDOM,
                    "server_share_bytes": int.from_bytes(body[2:4]) if len(body) >= 4 else 0,
                }
            pos += 4 + elen
    except (IndexError, ValueError):
        return None
    return None


def _watch(ctx: ssl.SSLContext, direction: str, seen: list[dict[str, Any]]) -> None:
    def callback(
        conn: Any, dir_: str, version: Any, content_type: Any, msg_type: Any, data: bytes
    ) -> None:
        if dir_ == direction and getattr(msg_type, "value", msg_type) == _SERVER_HELLO:
            parsed = parse_server_hello(bytes(data))
            if parsed:
                seen.append(parsed)

    if hasattr(ctx, "_msg_callback"):
        ctx._msg_callback = callback


def _final_group(seen: list[dict[str, Any]]) -> dict[str, Any]:
    finals = [s for s in seen if not s["hello_retry_request"]]
    out: dict[str, Any] = {"hello_retry_request": any(s["hello_retry_request"] for s in seen)}
    if finals:
        out.update(group=finals[-1]["group"], group_code=finals[-1]["group_code"])
    else:
        out.update(group=None, group_code=None)
    return out


def _emit(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, sort_keys=True) + "\n")
    sys.stdout.flush()


def serve(cert: str, key: str, connections: int, timeout: float) -> int:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_cert_chain(cert, key)
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(timeout)
        _emit(
            {
                "event": "listening",
                "port": listener.getsockname()[1],
                "openssl": ssl.OPENSSL_VERSION,
            }
        )
        for _ in range(connections):
            try:
                raw, _addr = listener.accept()
            except TimeoutError:
                _emit({"event": "accept_timeout"})
                return 1
            seen: list[dict[str, Any]] = []
            _watch(ctx, "write", seen)
            raw.settimeout(timeout)
            try:
                with ctx.wrap_socket(raw, server_side=True) as tls:
                    tls.recv(4096)
                    tls.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: text/plain\r\n\r\nloopback\n")
                    _emit(
                        {
                            "event": "handshake",
                            "ok": True,
                            "version": tls.version(),
                            "cipher": (tls.cipher() or ("",))[0],
                            **_final_group(seen),
                        }
                    )
            except (ssl.SSLError, OSError) as exc:
                raw.close()
                _emit({"event": "handshake", "ok": False, "error": str(exc), **_final_group(seen)})
    return 0


def connect(port: int, cafile: str, hostname: str, crl: str | None, timeout: float) -> int:
    ctx = ssl.create_default_context(cafile=cafile)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    if crl:
        ctx.load_verify_locations(cafile=crl)
        ctx.verify_flags |= ssl.VERIFY_CRL_CHECK_LEAF
    seen: list[dict[str, Any]] = []
    _watch(ctx, "read", seen)
    result: dict[str, Any] = {"event": "client", "openssl": ssl.OPENSSL_VERSION}
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as raw:
            with ctx.wrap_socket(raw, server_hostname=hostname) as tls:
                tls.sendall(b"GET / HTTP/1.0\r\nHost: localhost\r\n\r\n")
                reply = tls.recv(4096)
                result.update(
                    ok=True,
                    version=tls.version(),
                    cipher=(tls.cipher() or ("",))[0],
                    status_line=reply.split(b"\r\n", 1)[0].decode(errors="replace"),
                )
    except ssl.SSLCertVerificationError as exc:
        result.update(
            ok=False,
            error=f"certificate verification failed: {exc.verify_message}",
            verify_code=exc.verify_code,
        )
    except (ssl.SSLError, OSError) as exc:
        result.update(ok=False, error=str(exc))
    result.update(_final_group(seen))
    _emit(result)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="tls_node")
    sub = p.add_subparsers(dest="role", required=True)
    s = sub.add_parser("server")
    s.add_argument("--cert", required=True)
    s.add_argument("--key", required=True)
    s.add_argument("--connections", type=int, default=1)
    s.add_argument("--timeout", type=float, default=10.0)
    c = sub.add_parser("client")
    c.add_argument("--port", type=int, required=True)
    c.add_argument("--cafile", required=True)
    c.add_argument("--hostname", default="localhost")
    c.add_argument("--crl")
    c.add_argument("--timeout", type=float, default=10.0)
    a = p.parse_args(argv)
    if a.role == "server":
        return serve(a.cert, a.key, a.connections, a.timeout)
    return connect(a.port, a.cafile, a.hostname, a.crl, a.timeout)


if __name__ == "__main__":
    raise SystemExit(main())
