"""See this app on a 32x16 screen in your browser. No mug or PMC is needed.

The app runs inside the same session code that PMC connects to, so a picture
or button that works here follows the same rules there. The page is served to
this computer only and stops with Ctrl+C.
"""
import argparse
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import time
import traceback
import webbrowser

PROJECT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT))
from verify_sdk import verify_sdk
sys.path.insert(0, str(verify_sdk(PROJECT)))
from provider_contract import ValidationError, decode_json, validate_frame, validate_manifest
from provider_runtime import ProviderRefused, ProviderRuntime
from check_voice import review

OWNER = "127.0.0.1"
SLOW_MS = 100  # The mug shows about ten pictures a second.


class Watched:
    """Passes every call to the app and remembers, in plain words, what went wrong."""

    def __init__(self, app):
        self.app, self.problem, self.slowest_ms = app, None, 0.0
        self.session, self.sequence, self.observed = None, 0, -1
        self.manifest = validate_manifest(app.get_manifest())

    def _call(self, name, *args):
        try:
            return getattr(self.app, name)(*args)
        except Exception as error:
            traceback.print_exc()
            self.problem = "%s() failed. %s: %s" % (name, type(error).__name__, error)
            raise

    def get_manifest(self):
        return self._call("get_manifest")

    def start(self, context):
        self.session, self.sequence, self.observed = context["session_id"], 0, -1
        self._call("start", context)

    def update(self, now_ms):
        began = time.perf_counter()
        frame = self._call("update", now_ms)
        self.slowest_ms = max(self.slowest_ms * 0.98, (time.perf_counter() - began) * 1000)
        try:
            validate_frame(frame, self.manifest, self.session, now_ms,
                           previous_sequence=self.sequence, previous_observed=self.observed)
        except ValidationError as error:
            self.problem = "update() returned a picture that PMC would refuse: %s." % error
            print("PREVIEW|" + self.problem, file=sys.stderr, flush=True)
            raise
        self.sequence, self.observed = frame["sequence"], frame["observed_at_ms"]
        return frame

    def handle_event(self, event):
        self._call("handle_event", event)

    def stop(self, reason):
        self._call("stop", reason)

    def apply_settings(self, values):
        if hasattr(self.app, "apply_settings"):
            self._call("apply_settings", values)

    def handle_motion(self, x, y, z):
        if hasattr(self.app, "handle_motion"):
            self._call("handle_motion", x, y, z)
        else:
            self._call("handle_event", {"name": "motion", "data": {"x": x, "y": y, "z": z}})


def setting_value(field, raw):
    """One typed value, as the owner would enter it in PMC."""
    if field["kind"] == "toggle":
        if raw.lower() not in ("on", "off", "yes", "no", "true", "false"):
            raise ValueError("%s takes on or off." % field["name"])
        return raw.lower() in ("on", "yes", "true")
    if field["kind"] == "choice":
        allowed = [option["value"] for option in field["options"]]
        if raw not in allowed:
            raise ValueError("%s takes one of: %s." % (field["name"], ", ".join(allowed)))
        return raw
    if raw == "" and "default" not in field:
        return None
    if field["kind"] == "text":
        return raw
    try:
        scaled = Decimal(raw).scaleb(field["decimals"])
    except InvalidOperation:
        raise ValueError("%s takes a number." % field["name"]) from None
    if scaled != scaled.to_integral_value():
        raise ValueError("%s takes at most %d decimal places." % (field["name"], field["decimals"]))
    return int(scaled)


class Preview:
    """One app session at a time, renewed when it reaches its ten-minute limit."""

    def __init__(self, factory, *, saved_settings=False):
        self.factory, self.lock, self.runtime = factory, threading.Lock(), None
        # A first preview must not inherit a live data source from an installed app.
        self._temporary = None if saved_settings else tempfile.TemporaryDirectory(prefix="pmc-preview-")
        try:
            self.restart()
        except BaseException:
            self.close()
            raise

    def restart(self):
        with self.lock:
            if self.runtime is not None:
                self.runtime.close()
            self.app, self.session = Watched(self.factory()), None
            settings = Path(self._temporary.name) / "settings.json" if self._temporary else None
            self.runtime = ProviderRuntime(self.app, settings_path=settings)
            self.manifest = self.app.manifest

    def change_settings(self, pairs):
        """Change settings as PMC's Settings form would: checked, then kept by the app."""
        fields = {field["name"]: field for field in self.manifest.get("settings", [])}
        if not fields:
            raise ValueError("This app has no settings.")
        with self.lock:
            values = self.runtime.dispatch("GET", "/v1/settings", None, OWNER)["values"]
            for pair in pairs:
                name, _, raw = pair.partition("=")
                if name not in fields:
                    raise ValueError("Unknown setting %r. This app has: %s." % (name, ", ".join(fields)))
                values[name] = setting_value(fields[name], raw.strip())
            try:
                return self.runtime.dispatch("POST", "/v1/settings", {"values": values}, OWNER)["values"]
            except ValidationError:
                raise ValueError("Those settings do not fit what provider.py declares.") from None
            except ProviderRefused:
                raise ValueError(self.app.problem or "The app did not accept these settings.") from None

    def _send(self, path, **body):
        return self.runtime.dispatch("POST", path, {"session_id": self.session, **body}, OWNER)

    def _begin(self):
        self.session = secrets.token_hex(16)
        return self._send("/v1/start", surface=self.manifest["output"])

    def _answer(self, action):
        with self.lock:
            try:
                if self.session is None:
                    frame = self._begin()
                    if action is None:
                        return self._good(frame)
                try:
                    return self._good(action() if action else self._send("/v1/frame"))
                except ProviderRefused as refused:
                    if refused.status != 409:
                        raise
                    frame = self._begin()  # The last session ended by itself.
                    return self._good(action() if action else frame)
            except ValidationError as error:
                return {"problem": "That button was refused: %s." % error}
            except ProviderRefused:
                return {"problem": self.app.problem or "The app took more than two seconds to answer, so it was stopped."}

    def _good(self, frame):
        slow = self.app.slowest_ms
        return {"frame": frame, "slow": round(slow) if slow > SLOW_MS else 0}

    def frame(self):
        return self._answer(None)

    def press(self, event):
        return self._answer(lambda: self._send("/v1/event", event=event))

    def close(self):
        with self.lock:
            if self.runtime is not None:
                self.runtime.close()
                self.runtime = None
            if self._temporary is not None:
                self._temporary.cleanup()


def page(preview, token):
    phrases, warnings = review(preview.manifest)
    data = json.dumps({"token": token, "manifest": preview.manifest, "phrases": phrases, "warnings": warnings})
    data = data.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return (PROJECT / "preview.html").read_text(encoding="utf-8").replace("NONCE", token).replace('"PREVIEW_DATA"', data)


def make_server(preview, port=0):
    token = secrets.token_urlsafe(24)

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def reply(self, status, content, kind="application/json"):
            payload = content.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; connect-src 'self'; img-src data:; frame-ancestors 'none'; "
                             "base-uri 'none'; form-action 'none'; "
                             "script-src 'nonce-%s'; style-src 'nonce-%s'" % (token, token))
            self.end_headers()
            self.wfile.write(payload)

        def local(self):
            """Other websites must not be able to reach this page through the browser."""
            address = "127.0.0.1:%d" % self.server.server_address[1]
            origins = self.headers.get_all("Origin", [])
            return (self.headers.get_all("Host", []) == [address]
                    and (not origins or origins == ["http://" + address]))

        def do_GET(self):
            if not self.local() or self.path != "/":
                return self.reply(404, "Not found", "text/plain")
            self.reply(200, page(preview, token), "text/html")

        def do_POST(self):
            length = self.headers.get("Content-Length", "")
            if (not self.local() or "Transfer-Encoding" in self.headers
                    or len(self.headers.get_all("Content-Length", [])) != 1
                    or len(self.headers.get_all("X-Preview-Token", [])) != 1
                    or len(length) > 4 or not length.isascii() or not length.isdecimal() or int(length) > 4096
                    or not secrets.compare_digest(self.headers.get("X-Preview-Token", "").encode(), token.encode())):
                self.close_connection = True
                return self.reply(403, "{}")
            try:
                body = decode_json(self.rfile.read(int(length)))
            except ValidationError:
                return self.reply(400, "{}")
            if self.path == "/frame":
                result = preview.frame()
            elif self.path == "/press":
                result = preview.press(body)
            elif self.path == "/restart":
                preview.restart()
                result = preview.frame()
            else:
                return self.reply(404, "{}")
            self.reply(200, json.dumps(result))

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server, token


def main(factory):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0, help="a fixed port; by default any free one")
    parser.add_argument("--no-browser", action="store_true", help="print the address without opening it")
    parser.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                        help="change one of the app's settings and keep it, as PMC's Settings form would; repeat for more")
    parser.add_argument("--saved-settings", action="store_true",
                        help="use installed settings, which can enable live data. --set also uses and saves them")
    args = parser.parse_args()
    try:
        preview = Preview(factory, saved_settings=args.saved_settings or bool(args.set))
    except ValidationError as error:
        raise SystemExit("The manifest in provider.py is not valid: %s." % error)
    if args.set:
        try:
            print("SETTINGS=SAVED|%s" % json.dumps(preview.change_settings(args.set), sort_keys=True), flush=True)
        except ValueError as error:
            preview.close()
            parser.error(str(error))
    server, _ = make_server(preview, args.port)
    address = "http://127.0.0.1:%d/" % server.server_address[1]
    print("PREVIEW=READY|%s|Ctrl+C stops it" % address, flush=True)
    if not args.no_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        preview.close()


if __name__ == "__main__":
    from provider import create_provider
    main(create_provider)
