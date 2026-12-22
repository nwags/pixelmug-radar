"""Finite, single-interface TLS transport for the experimental provider contract.

Only an authored launcher supplies a trusted provider factory. Metadata and
connection receipts never select a Python module, command, executable or path.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import re
import secrets
import socket
import socketserver
import ssl
import stat
import subprocess
import threading
import time

from provider_contract import (
    MAX_MESSAGE_BYTES, ValidationError, decode_json, encode_json,
    validate_ip, validate_receipt,
)
from provider_runtime import ProviderRefused, ProviderRuntime

IO_TIMEOUT = 3.0
REQUEST_DEADLINE_SECONDS = 5.0
MAX_HEADER_BYTES = 8192
MAX_CONNECTIONS = 4
MAX_LIFETIME_SECONDS = 600
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_\x60|~0-9A-Za-z-]+\Z")
_STATUS = {200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden",
           404: "Not Found", 405: "Method Not Allowed", 409: "Conflict",
           413: "Payload Too Large", 415: "Unsupported Media Type",
           422: "Unprocessable Content", 503: "Service Unavailable", 507: "Insufficient Storage"}


class RequestRefused(Exception):
    def __init__(self, status):
        self.status = status


class _TimedConnection:
    def __init__(self, connection, deadline):
        self.connection, self.deadline = connection, deadline

    def _remaining(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("request deadline")
        self.connection.settimeout(min(IO_TIMEOUT, remaining))

    def recv(self, size):
        self._remaining()
        return self.connection.recv(size)

    def sendall(self, data):
        self._remaining()
        return self.connection.sendall(data)


def _read_head(connection):
    data = bytearray()
    while b"\r\n\r\n" not in data:
        part = connection.recv(2048)
        if not part:
            raise RequestRefused(400)
        data.extend(part)
        end = data.find(b"\r\n\r\n")
        if (end < 0 and len(data) > MAX_HEADER_BYTES) or end > MAX_HEADER_BYTES - 4:
            raise RequestRefused(413)
    end = data.index(b"\r\n\r\n") + 4
    try:
        lines = bytes(data[:end - 4]).decode("ascii").split("\r\n")
    except UnicodeError:
        raise RequestRefused(400) from None
    if not lines or len(lines[0]) > 1024 or len(lines) > 33:
        raise RequestRefused(400)
    pieces = lines[0].split(" ")
    if len(pieces) != 3 or pieces[2] != "HTTP/1.1":
        raise RequestRefused(400)
    method, path, _ = pieces
    if method not in ("GET", "POST"):
        raise RequestRefused(405)
    if not path.startswith("/") or "?" in path or "#" in path or "%" in path:
        raise RequestRefused(404)
    headers = {}
    for line in lines[1:]:
        if not line or line[0].isspace() or ":" not in line:
            raise RequestRefused(400)
        key, value = line.split(":", 1)
        if _HEADER_NAME.fullmatch(key) is None:
            raise RequestRefused(400)
        key = key.lower()
        if key in headers or any((ord(char) < 32 and char != "\t") or ord(char) == 127 for char in value):
            raise RequestRefused(400)
        headers[key] = value.strip(" \t")
    if "host" not in headers or not headers["host"]:
        raise RequestRefused(400)
    if any(name in headers for name in ("transfer-encoding", "expect", "upgrade", "cookie")):
        raise RequestRefused(400)
    length_text = headers.get("content-length", "0" if method == "GET" else "")
    if re.fullmatch(r"0|[1-9][0-9]{0,5}", length_text) is None:
        raise RequestRefused(400)
    length = int(length_text)
    if length + end > MAX_MESSAGE_BYTES:
        raise RequestRefused(413)
    if method == "GET" and length != 0:
        raise RequestRefused(400)
    if method == "POST" and headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise RequestRefused(415)
    return method, path, headers, bytes(data[end:]), length


def _read_body(connection, initial, length):
    if len(initial) > length:
        raise RequestRefused(400)  # Pipelined or undeclared bytes are not accepted.
    body = bytearray(initial)
    while len(body) < length:
        part = connection.recv(min(4096, length - len(body)))
        if not part:
            raise RequestRefused(400)
        body.extend(part)
    return bytes(body)


def _send(connection, status, value):
    payload = encode_json(value)
    head = ("HTTP/1.1 {} {}\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            "Content-Length: {}\r\n"
            "Cache-Control: no-store\r\n"
            "X-Content-Type-Options: nosniff\r\n"
            "Connection: close\r\n\r\n").format(status, _STATUS[status], len(payload)).encode("ascii")
    connection.sendall(head + payload)


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        deadline = time.monotonic() + REQUEST_DEADLINE_SECONDS
        self.request.settimeout(IO_TIMEOUT)
        try:
            with self.server.tls_context.wrap_socket(self.request, server_side=True) as tls_connection:
                connection = _TimedConnection(tls_connection, deadline)
                try:
                    method, path, headers, initial, length = _read_head(connection)
                    if "origin" in headers:
                        raise RequestRefused(403)
                    expected = "Bearer " + self.server.capability
                    supplied = headers.get("authorization", "")
                    if not secrets.compare_digest(supplied, expected):
                        raise RequestRefused(401)
                    if time.monotonic() >= self.server.deadline:
                        raise RequestRefused(503)
                    self.server.authenticated_requests += 1
                    raw = _read_body(connection, initial, length)
                    body = decode_json(raw) if method == "POST" else None
                    result = self.server.runtime.dispatch(method, path, body, self.client_address[0])
                    _send(connection, 200, result)
                except (RequestRefused, ProviderRefused) as error:
                    _send(connection, error.status, {"error": "provider request refused"})
                except ValidationError:
                    _send(connection, 400, {"error": "provider request refused"})
        except (OSError, ssl.SSLError, TimeoutError):
            pass  # No request, header, body, certificate, or token is logged.


class ProviderTLSServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = False
    request_queue_size = MAX_CONNECTIONS

    def __init__(self, address, tls_context, runtime, capability, seconds):
        self.tls_context = tls_context
        self.runtime = runtime
        self.capability = capability
        self.authenticated_requests = 0
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self._stop_requested = threading.Event()
        self.deadline = time.monotonic() + seconds
        super().__init__(address, _Handler, bind_and_activate=True)
        self.timeout = 0.1

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            request.close()
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address):
        # Refuse without dumping application exceptions, requests or secret data.
        pass

    def serve_finite(self):
        try:
            while not self._stop_requested.is_set() and time.monotonic() < self.deadline:
                self.runtime.expire_if_due()
                if time.monotonic() >= self.deadline:
                    break
                self.timeout = max(0.001, min(0.1, self.deadline - time.monotonic()))
                self.handle_request()
        finally:
            self.server_close()
            self.runtime.close()

    def request_stop(self):
        self._stop_requested.set()


def _write_private(path, content):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as target:
        target.write(content)
    os.chmod(path, 0o600)


def create_server(factory, *, listen_ip="127.0.0.1", port=0, seconds=600, output_dir):
    """Prepare a fresh private capability directory and one explicit listener.

    Starts no application session. Tests and launchers call serve_finite()
    separately. No existing directory or receipt is reused or overwritten.
    """
    listen_ip = validate_ip(listen_ip)
    if type(port) is not int or not 0 <= port <= 65535:
        raise ValueError("invalid provider port")
    if type(seconds) is not int or not 1 <= seconds <= MAX_LIFETIME_SECONDS:
        raise ValueError("provider lifetime must be 1..600 seconds")
    if os.name != "posix":
        raise ValueError("this preview requires POSIX private-file permissions")
    root = Path(output_dir).absolute()
    root.mkdir(mode=0o700, parents=False, exist_ok=False)
    os.chmod(root, 0o700)
    if root.is_symlink() or stat.S_IMODE(root.stat().st_mode) != 0o700:
        raise ValueError("private output directory required")
    key_path, cert_path = root / "provider-key.pem", root / "provider-cert.pem"
    previous_umask = os.umask(0o077)
    try:
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "ec",
             "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-sha256",
             "-days", "1", "-subj", "/CN=PixelMug local provider preview",
             "-addext", "subjectAltName=IP:" + listen_ip,
             "-keyout", str(key_path), "-out", str(cert_path)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10,
        )
    finally:
        os.umask(previous_umask)
    os.chmod(key_path, 0o600)
    os.chmod(cert_path, 0o600)
    certificate_der = ssl.PEM_cert_to_DER_cert(cert_path.read_text(encoding="ascii"))
    fingerprint = hashlib.sha256(certificate_der).hexdigest()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.options |= ssl.OP_NO_COMPRESSION
    context.set_alpn_protocols(["http/1.1"])
    context.load_cert_chain(certfile=cert_path, keyfile=key_path)
    runtime = ProviderRuntime(factory())
    capability = secrets.token_hex(32)
    try:
        server = ProviderTLSServer((listen_ip, port), context, runtime, capability, seconds)
        receipt = validate_receipt({
            "schema": "pixelmug.provider-connection.v1",
            "manifest": runtime.manifest,
            "endpoint": {"ip": listen_ip, "port": server.server_address[1]},
            "certificate_sha256": fingerprint,
            "token": capability,
        })
        _write_private(root / "provider-connection.json", encode_json(receipt))
    except BaseException:
        if "server" in locals():
            server.server_close()
        runtime.close()
        raise
    return server, root / "provider-connection.json"


def launch(factory, *, description="Experimental external PixelMug provider"):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--listen-ip", default="127.0.0.1",
                        help="one explicit RFC1918 IPv4 or 127.0.0.1; never all interfaces")
    parser.add_argument("--port", type=int, default=0,
                        help="local TCP port; 0 selects an ephemeral port")
    parser.add_argument("--seconds", type=int, default=600, help="finite lifetime, 1..600 seconds")
    parser.add_argument("--output-dir", required=True, help="fresh private directory; must not exist")
    args = parser.parse_args()
    server = None
    try:
        server, receipt_path = create_server(
            factory, listen_ip=args.listen_ip, port=args.port,
            seconds=args.seconds, output_dir=args.output_dir,
        )
        print("Provider ready on {}:{} for at most {} seconds".format(
            server.server_address[0], server.server_address[1], args.seconds), flush=True)
        print("Import private receipt: {}".format(receipt_path), flush=True)
        print("Registration is inactive; explicitly Connect in Companion.", flush=True)
        server.serve_finite()
    except KeyboardInterrupt:
        if server is not None:
            server.request_stop()
            server.server_close()
            server.runtime.close()
    except (OSError, ValueError, subprocess.SubprocessError):
        if server is not None:
            server.request_stop()
            server.server_close()
            server.runtime.close()
        parser.error("provider startup or serving failed; use a fresh private directory and available explicit address")
    finally:
        if server is not None:
            print("Provider stopped; its receipt no longer connects.", flush=True)
