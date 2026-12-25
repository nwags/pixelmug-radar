"""One foreground provider session with a bounded, serialized application worker."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import os
from pathlib import Path
from queue import Queue, Full
import tempfile
import threading
import time

from provider_contract import (
    ValidationError, decode_json, default_setting_values, encode_json, exact_keys, setting_value_ok,
    validate_event, validate_frame, validate_manifest, validate_session_id, validate_setting_values,
    validate_surface,
)

SESSION_LIMIT_SECONDS = 600
MAX_LIVE_SECONDS = 3600
IDLE_LIMIT_SECONDS = 5.0
OPERATION_TIMEOUT_SECONDS = 2.0


class ProviderRefused(Exception):
    def __init__(self, status=409):
        self.status = status
        super().__init__("provider request refused")


@dataclass
class _Call:
    function: object
    args: tuple
    done: threading.Event = field(default_factory=threading.Event)
    value: object = None
    error: bool = False
    refused: bool = False


class ProviderRuntime:
    """Metadata is inert; only explicit start invokes application work.

    The worker is a daemon owned by this finite external process. A blocked
    adapter is quarantined after the deadline: its late result is discarded,
    cleanup is queued, and new sessions are refused. Python threads are not a
    sandbox; an uncooperative adapter must be terminated with its owned process.
    """

    def __init__(self, provider, *, wall_ms=None, monotonic=None,
                 operation_timeout=OPERATION_TIMEOUT_SECONDS, settings_path=None):
        self.provider = provider
        self.manifest = validate_manifest(provider.get_manifest())
        self._wall_ms = wall_ms or (lambda: time.time_ns() // 1_000_000)
        self._monotonic = monotonic or time.monotonic
        self._operation_timeout = min(float(operation_timeout), OPERATION_TIMEOUT_SECONDS)
        if self._operation_timeout <= 0:
            raise ValueError("invalid operation timeout")
        self._lock = threading.Lock()
        self._queue = Queue(maxsize=1)
        self._worker = threading.Thread(target=self._work, name="provider-application", daemon=True)
        self._worker.start()
        self._session_id = None
        self._owner_ip = None
        self._started = None
        self._session_limit = SESSION_LIMIT_SECONDS
        self._last_activity = None
        self._sequence = 0
        self._observed = -1
        self._faulted = False
        self._closed = False
        self._fields = self.manifest.get("settings")
        self._settings = None
        if self._fields is not None:
            if settings_path is None:
                from app_descriptor import data_folder
                settings_path = data_folder(self.manifest["id"]) / "settings.json"
            self._settings_path = Path(settings_path)
            self._settings = self._load_settings()
            try:
                self._apply(self._settings)
            except ProviderRefused:
                if self._faulted:
                    raise
                self._settings = default_setting_values(self._fields)  # Saved values the app now refuses.
                self._apply(self._settings)

    def _work(self):
        while True:
            task = self._queue.get()
            if task is None:
                return
            try:
                task.value = task.function(*task.args)
            except ValueError:
                task.error = task.refused = True
            except BaseException:
                task.error = True
            finally:
                task.done.set()

    def _invoke(self, function, *args, refusable=False):
        call = _Call(function, args)
        try:
            self._queue.put_nowait(call)
        except Full:
            self._faulted = True
            raise ProviderRefused(503) from None
        if call.done.wait(self._operation_timeout) and call.refused and refusable:
            raise ProviderRefused(422)  # The app turned down these settings; it is still healthy.
        if not call.done.is_set() or call.error:
            self._faulted = True
            raise ProviderRefused(503)
        return call.value

    def _apply(self, values):
        apply = getattr(self.provider, "apply_settings", None)
        if apply is not None:
            from provider_settings import readable
            self._invoke(apply, readable(values, self._fields), refusable=True)

    def _load_settings(self):
        """Saved values that still fit the declaration; defaults for the rest."""
        values = default_setting_values(self._fields)
        try:
            with open(self._settings_path, "rb") as stream:
                saved = decode_json(stream.read(16385), 16384)
            exact_keys(saved, ("format", "values"))
            if saved["format"] != 1 or type(saved["values"]) is not dict:
                raise ValidationError("unsupported settings file")
        except (OSError, ValidationError):
            return values
        for field in self._fields:
            name = field["name"]
            if name in saved["values"] and setting_value_ok(field, saved["values"][name]):
                values[name] = saved["values"][name]
        return values

    def _save_settings(self, values):
        folder = self._settings_path.parent
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=folder, prefix=".settings-", suffix=".tmp")
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(encode_json({"format": 1, "values": values}, 16384))
            os.chmod(temporary, 0o600)
            os.replace(temporary, self._settings_path)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

    def _settings_request(self, method, body):
        if self._fields is None:
            raise ProviderRefused(404)
        if method == "GET":
            if self._closed:
                raise ProviderRefused(503)
            return {"values": deepcopy(self._settings)}
        if method != "POST":
            raise ProviderRefused(404)
        if not self._lock.acquire(timeout=1.0):
            raise ProviderRefused(409)
        try:
            if self._closed or self._faulted:
                raise ProviderRefused(503)
            exact_keys(body, ("values",))
            values = validate_setting_values(body["values"], self._fields)
            self._apply(values)
            try:
                self._save_settings(values)
            except OSError:
                raise ProviderRefused(507) from None
            self._settings = values
            return {"values": deepcopy(values)}
        finally:
            self._lock.release()

    def _clear_session(self):
        self._session_id = self._owner_ip = None
        self._started = self._last_activity = None
        self._sequence, self._observed = 0, -1

    def _retire(self, reason):
        had_session = self._session_id is not None
        self._clear_session()  # Retire authority before awaiting application cleanup.
        if had_session:
            if self._faulted:
                try:
                    self._queue.put_nowait(_Call(self.provider.stop, (reason,)))
                except Full:
                    pass
            else:
                self._invoke(self.provider.stop, reason)

    def _expire_locked(self):
        if self._session_id is not None:
            now = self._monotonic()
            if (now - self._started >= self._session_limit
                    or now - self._last_activity >= IDLE_LIMIT_SECONDS):
                self._retire("provider session expired")

    def expire_if_due(self):
        if not self._lock.acquire(blocking=False):
            return
        try:
            self._expire_locked()
        except ProviderRefused:
            pass
        finally:
            self._lock.release()

    def _frame(self):
        now_ms = self._wall_ms()
        try:
            frame = self._invoke(self.provider.update, now_ms)
            frame = validate_frame(
                frame, self.manifest, self._session_id, self._wall_ms(),
                previous_sequence=self._sequence, previous_observed=self._observed,
            )
        except (ValidationError, ProviderRefused):
            self._faulted = True
            self._retire("provider output refused")
            raise ProviderRefused(503) from None
        self._sequence = frame["sequence"]
        self._observed = frame["observed_at_ms"]
        self._last_activity = self._monotonic()
        return frame

    def dispatch(self, method, path, body, owner_ip):
        if path == "/v1/settings":
            return self._settings_request(method, body)
        if path == "/v1/secrets":
            # Only over the pipe PMC started the app with (D73); the app keeps them in memory only.
            if owner_ip != "pipe" or method != "POST" or "secrets" not in self.manifest:
                raise ProviderRefused(404)
            from provider_contract import validate_secret_values
            exact_keys(body, ("values",))
            values = validate_secret_values(body["values"], self.manifest["secrets"])
            apply = getattr(self.provider, "apply_secrets", None)
            if apply is not None:
                if not self._lock.acquire(timeout=1.0):
                    raise ProviderRefused(409)
                try:
                    self._invoke(apply, values)
                finally:
                    self._lock.release()
            return {"set": sorted(name for name, value in values.items() if value is not None)}
        if path == "/v1/relay":
            # D80: only over the pipe, only for apps that declare contacts; the key is for this app alone.
            if owner_ip != "pipe" or method != "POST" or "contacts" not in self.manifest.get("capabilities", []):
                raise ProviderRefused(404)
            from provider_contract import validate_relay_values
            exact_keys(body, ("relay",))
            values = validate_relay_values(body["relay"])
            apply = getattr(self.provider, "apply_relay", None)
            if apply is not None:
                if not self._lock.acquire(timeout=1.0):
                    raise ProviderRefused(409)
                try:
                    self._invoke(apply, values)
                finally:
                    self._lock.release()
            return {"set": values is not None}
        if method == "GET" and path == "/v1/manifest":
            if self._closed:
                raise ProviderRefused(503)
            return self.manifest
        if method != "POST" or path not in ("/v1/start", "/v1/frame", "/v1/event", "/v1/stop"):
            raise ProviderRefused(404)
        # Motion arrives about ten times a second, between picture requests: wait briefly rather than refuse.
        motion = path == "/v1/event" and type(body) is dict and type(body.get("event")) is dict \
            and body["event"].get("name") == "motion"
        if not (self._lock.acquire(timeout=0.25) if motion else self._lock.acquire(blocking=False)):
            raise ProviderRefused(409)
        try:
            if self._closed or self._faulted:
                raise ProviderRefused(503)
            self._expire_locked()
            if path == "/v1/start":
                # Only the private pipe can carry an explicit live-app budget.
                optional = ("live_seconds",) if owner_ip == "pipe" else ()
                exact_keys(body, ("session_id", "surface"), optional)
                limit = body.get("live_seconds", SESSION_LIMIT_SECONDS)
                if type(limit) is not int or not 1 <= limit <= MAX_LIVE_SECONDS:
                    raise ValidationError("Invalid live session duration")
                validate_session_id(body["session_id"])
                validate_surface(body["surface"])
                if self._session_id is not None:
                    raise ProviderRefused(409)
                self._session_limit = limit
                self._session_id = body["session_id"]
                self._owner_ip = owner_ip
                self._started = self._last_activity = self._monotonic()
                try:
                    self._invoke(self.provider.start, {key: body[key] for key in ("session_id", "surface")})
                except ProviderRefused:
                    self._retire("provider start failed")
                    raise
                return self._frame()
            exact_keys(body, ("session_id", "event") if path == "/v1/event" else ("session_id",))
            validate_session_id(body["session_id"])
            if (self._session_id is None or body["session_id"] != self._session_id
                    or owner_ip != self._owner_ip):
                raise ProviderRefused(409)
            if path == "/v1/stop":
                self._retire("client disconnected")
                return {"stopped": True}
            if path == "/v1/event":
                event = validate_event(body["event"], self.manifest)
                handle_motion = getattr(self.provider, "handle_motion", None) if event["name"] == "motion" else None
                handle_motion = handle_motion if callable(handle_motion) else None
                handle_pointer = getattr(self.provider, "handle_pointer", None) if event["name"] == "pointer" else None
                handle_pointer = handle_pointer if callable(handle_pointer) else None
                handle_speech = getattr(self.provider, "handle_speech", None) if event["name"] == "speech" else None
                handle_speech = handle_speech if callable(handle_speech) else None
                try:
                    if handle_motion is not None:
                        data = event["data"]
                        self._invoke(handle_motion, data["x"], data["y"], data["z"])
                    elif handle_pointer is not None:
                        self._invoke(handle_pointer, event["data"]["x"], event["data"]["y"])
                    elif handle_speech is not None:
                        self._invoke(handle_speech, list(event["data"]["words"]))
                    else:
                        self._invoke(self.provider.handle_event, event)
                except ProviderRefused:
                    self._retire("provider event failed")
                    raise
            return self._frame()
        finally:
            self._lock.release()

    def close(self):
        self._closed = True
        if self._lock.acquire(timeout=0.1):
            try:
                self._retire("provider server stopped")
            except ProviderRefused:
                pass
            finally:
                self._lock.release()
        try:
            self._queue.put_nowait(None)
        except Full:
            pass
