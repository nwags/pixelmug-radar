"""Serve one app to PixelMug Companion (PMC) over standard input and output.

PMC starts the app itself and sends one JSON request per line; the app answers
each with one line. There is no port, token or certificate, so only the process
that started the app can reach its session. The same ProviderRuntime as the TLS
server enforces the contract: one session, declared controls, picture checks and
the two-second deadline. Ending input stops the app. PMC skips a few non-JSON lines printed before
the first answer.

Request:  {"path": "/v1/manifest"} or {"path": "/v1/start", "body": {...}}
          {"path": "/v1/settings"} reads settings; with a body it changes them
          {"path": "/v1/secrets", "body": {"values": {...}}} hands the app its secrets (never stored)
          {"path": "/v1/relay", "body": {"relay": {"url", "key"} or null}} hands a contacts app its relay key (D80)
Answer:   {"ok": true, "body": {...}} or {"ok": false, "status": 409}
"""
import os
import sys
import threading

from provider_contract import MAX_MESSAGE_BYTES, ValidationError, decode_json, encode_json, exact_keys
from provider_runtime import MAX_LIVE_SECONDS, ProviderRefused, ProviderRuntime

PATHS = ("/v1/manifest", "/v1/start", "/v1/frame", "/v1/event", "/v1/stop", "/v1/settings", "/v1/secrets", "/v1/relay")
OWNER = "pipe"  # The only owner a piped session can have.


def _answer(stream, value):
    stream.write(encode_json(value) + b"\n")
    stream.flush()


def serve(provider, *, source=None, sink=None):
    """Answer requests until input ends. Returns 0 on a clean end, 1 otherwise."""
    source = source or sys.stdin.buffer
    if sink is None:
        # Keep the real output for answers, then point output at the error stream, so a
        # stray print() in the app or a library cannot corrupt the protocol.
        sys.stdout.flush()
        sink = os.fdopen(os.dup(1), "wb")
        os.dup2(2, 1)
    sys.stdout = sys.stderr
    runtime = ProviderRuntime(provider)
    ended = threading.Event()

    def expire():
        while not ended.wait(0.5):
            runtime.expire_if_due()

    threading.Thread(target=expire, name="provider-expiry", daemon=True).start()
    try:
        while True:
            line = source.readline(MAX_MESSAGE_BYTES + 2)
            if not line:
                return 0
            if len(line) > MAX_MESSAGE_BYTES + 1 or not line.endswith(b"\n"):
                _answer(sink, {"ok": False, "status": 413})
                return 1
            try:
                request = decode_json(line[:-1])
                exact_keys(request, ("path",), ("body",))
                path = request["path"]
                if path not in PATHS:
                    raise ProviderRefused(404)
                if path == "/v1/manifest":
                    if "body" in request:
                        raise ValidationError("manifest takes no body")
                    body = runtime.dispatch("GET", path, None, OWNER)
                elif path == "/v1/settings":
                    body = runtime.dispatch("POST" if "body" in request else "GET", path, request.get("body"), OWNER)
                else:
                    body = runtime.dispatch("POST", path, request.get("body"), OWNER)
                answer = {"ok": True, "body": body}
                # An older launcher requires the original exact two-key envelope.
                if path == "/v1/manifest" and os.environ.get("PIXELMUG_LIVE_V1") == "1":
                    answer["max_live_seconds"] = MAX_LIVE_SECONDS
                _answer(sink, answer)
            except ProviderRefused as refused:
                _answer(sink, {"ok": False, "status": refused.status})
            except ValidationError:
                _answer(sink, {"ok": False, "status": 400})
    except (BrokenPipeError, OSError):
        return 1
    finally:
        ended.set()
        runtime.close()
