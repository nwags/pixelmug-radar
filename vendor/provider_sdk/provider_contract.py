"""CLIENTS-02 experimental data contracts. No code or endpoint is loaded from metadata."""
from __future__ import annotations

from copy import deepcopy
import ipaddress
import json
import re

SAFE_INT = 2 ** 53 - 1
MAX_MANIFEST_BYTES = 8192
MAX_MESSAGE_BYTES = 32768
MAX_FRAME_LEASE_MS = 3000
CLOCK_TOLERANCE_MS = 3000
SURFACE = {"kind": "rgb888", "width": 32, "height": 16}
_EVENT = re.compile(r"[a-z][a-z0-9._-]{0,31}\Z")
_ID = re.compile(r"[a-z][a-z0-9.-]{2,63}\Z")
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_SESSION = re.compile(r"[0-9a-f]{32}\Z")
MAX_SETTINGS = 8
CAPABILITIES = ("motion",)  # Motion: the mug's tilt while the app is open on it (D64).
MOTION_LIMIT = 8000         # Thousandths of g; the sensor's range is +-8 g.
NUMBER_LIMIT = 10 ** 12
_NETWORKS = tuple(ipaddress.IPv4Network(value) for value in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
))


class ValidationError(ValueError):
    """A static, non-sensitive validation error."""


def encode_json(value, limit=MAX_MESSAGE_BYTES):
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False,
                             separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, OverflowError, RecursionError):
        raise ValidationError("invalid JSON data") from None
    if len(encoded) > limit:
        raise ValidationError("JSON data exceeds the byte limit")
    return encoded


def decode_json(raw, limit=MAX_MESSAGE_BYTES):
    if type(raw) is not bytes or len(raw) > limit:
        raise ValidationError("invalid JSON input size")
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValidationError("duplicate JSON field")
            result[key] = value
        return result
    def no_constant(_value):
        raise ValidationError("nonfinite JSON number")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs,
                          parse_constant=no_constant)
    except (UnicodeError, ValueError, RecursionError):
        raise ValidationError("invalid JSON document") from None


def exact_keys(value, required, optional=()):
    if type(value) is not dict:
        raise ValidationError("expected a JSON object")
    keys = set(value)
    if not set(required) <= keys or keys - set(required) - set(optional):
        raise ValidationError("unexpected JSON object fields")


def bounded_text(value, limit, *, minimum=0):
    if type(value) is not str or not minimum <= len(value) <= limit:
        raise ValidationError("invalid text field")
    if (any(ord(char) < 32 and char not in "\n\t" for char in value)
            or any(0xD800 <= ord(char) <= 0xDFFF for char in value)):
        raise ValidationError("invalid text field")


def safe_int(value, minimum=0, maximum=SAFE_INT):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValidationError("invalid integer field")


def validate_ip(value):
    if type(value) is not str:
        raise ValidationError("invalid listen address")
    try:
        address = ipaddress.IPv4Address(value)
    except ipaddress.AddressValueError:
        raise ValidationError("invalid listen address") from None
    if str(address) != value or not (
        value == "127.0.0.1" or any(address in network for network in _NETWORKS)
    ):
        raise ValidationError("address must be canonical RFC1918 IPv4 or 127.0.0.1")
    return value


def validate_session_id(value):
    if type(value) is not str or _SESSION.fullmatch(value) is None:
        raise ValidationError("invalid session identifier")
    return value


def validate_surface(value):
    exact_keys(value, ("kind", "width", "height"))
    if (value["kind"] != "rgb888" or type(value["kind"]) is not str
            or type(value["width"]) is not int or value["width"] != 32
            or type(value["height"]) is not int or value["height"] != 16):
        raise ValidationError("unsupported output surface")


def validate_action_data(data):
    if (type(data) is not dict or len(data) > 8
            or any(type(key) is not str or _EVENT.fullmatch(key) is None for key in data)):
        raise ValidationError("invalid action data")
    for value in data.values():
        if type(value) is str:
            bounded_text(value, 80)
        elif type(value) is bool:
            pass
        elif type(value) is int:
            safe_int(value, -SAFE_INT, SAFE_INT)
        else:
            raise ValidationError("invalid action data value")
    encode_json(data, 1024)


def _canonical(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False,
                      sort_keys=True, separators=(",", ":"))


def validate_manifest(manifest):
    required = ("schema", "id", "display_name", "version", "data_classification",
                "output", "input_events", "capabilities", "default_enabled")
    exact_keys(manifest, required, ("description", "category", "controls", "settings"))
    if manifest["schema"] != "pixelmug.provider.v1":
        raise ValidationError("unsupported manifest schema")
    if type(manifest["id"]) is not str or _ID.fullmatch(manifest["id"]) is None:
        raise ValidationError("invalid provider identifier")
    bounded_text(manifest["display_name"], 80, minimum=1)
    version = manifest["version"]
    if (type(version) is not str
            or re.fullmatch(r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})", version) is None):
        raise ValidationError("invalid provider version")
    if manifest["data_classification"] not in ("public", "synthetic"):
        raise ValidationError("unsupported data classification")
    validate_surface(manifest["output"])
    events = manifest["input_events"]
    if (type(events) is not list or len(events) > 12
            or any(type(name) is not str or _EVENT.fullmatch(name) is None for name in events)
            or len(set(events)) != len(events)):
        raise ValidationError("invalid input event names")
    if "motion" in events:
        raise ValidationError("motion is a capability, not an input event")
    capabilities = manifest["capabilities"]
    if (type(capabilities) is not list or len(set(map(str, capabilities))) != len(capabilities)
            or any(type(name) is not str or name not in CAPABILITIES for name in capabilities)):
        raise ValidationError("unsupported requested capability")
    if manifest["default_enabled"] is not False:
        raise ValidationError("manifest cannot grant activation")
    for name, size in (("description", 240), ("category", 40)):
        if name in manifest:
            bounded_text(manifest[name], size, minimum=1)
    controls = manifest.get("controls", [])
    if type(controls) is not list or len(controls) > 12:
        raise ValidationError("invalid controls")
    seen = set()
    for control in controls:
        if type(control) is not dict:
            raise ValidationError("invalid control")
        kind = control.get("kind")
        if kind == "button":
            exact_keys(control, ("name", "label", "kind", "data"))
            validate_action_data(control["data"])
        elif kind == "select":
            exact_keys(control, ("name", "label", "kind", "options"))
            options = control["options"]
            if type(options) is not list or not 1 <= len(options) <= 12:
                raise ValidationError("invalid control options")
            for option in options:
                exact_keys(option, ("label", "data"))
                bounded_text(option["label"], 80, minimum=1)
                validate_action_data(option["data"])
        else:
            raise ValidationError("unsupported control kind")
        name = control["name"]
        if type(name) is not str or name not in events or name in seen:
            raise ValidationError("invalid control event binding")
        seen.add(name)
        bounded_text(control["label"], 80, minimum=1)
    if "settings" in manifest:
        validate_settings(manifest["settings"])
    encode_json(manifest, MAX_MANIFEST_BYTES)
    return deepcopy(manifest)


def validate_settings(settings):
    """Settings an app asks the owner for. PMC draws the form; the app keeps the values.

    Numbers travel as whole numbers scaled by 10 ** decimals, so 40.63 with two
    decimals is 4063. provider_settings.number() does the scaling for you.
    """
    if type(settings) is not list or not 1 <= len(settings) <= MAX_SETTINGS:
        raise ValidationError("invalid settings")
    names = set()
    for field in settings:
        if type(field) is not dict:
            raise ValidationError("invalid setting")
        kind, common = field.get("kind"), ("name", "label", "kind")
        if kind == "toggle":
            exact_keys(field, common + ("default",), ("help",))
            if type(field["default"]) is not bool:
                raise ValidationError("invalid setting default")
        elif kind == "number":
            exact_keys(field, common + ("min", "max", "decimals"), ("default", "help"))
            safe_int(field["decimals"], 0, 6)
            safe_int(field["min"], -NUMBER_LIMIT, NUMBER_LIMIT)
            safe_int(field["max"], -NUMBER_LIMIT, NUMBER_LIMIT)
            if field["min"] >= field["max"]:
                raise ValidationError("invalid setting range")
        elif kind == "text":
            exact_keys(field, common + ("max_length",), ("default", "help"))
            safe_int(field["max_length"], 1, 200)
        elif kind == "choice":
            exact_keys(field, common + ("options", "default"), ("help",))
            options = field["options"]
            if type(options) is not list or not 2 <= len(options) <= 12:
                raise ValidationError("invalid setting options")
            for option in options:
                exact_keys(option, ("value", "label"))
                bounded_text(option["label"], 80, minimum=1)
                if type(option["value"]) is not str or _EVENT.fullmatch(option["value"]) is None:
                    raise ValidationError("invalid setting option")
            if len({option["value"] for option in options}) != len(options):
                raise ValidationError("duplicate setting option")
        else:
            raise ValidationError("unsupported setting kind")
        if type(field["name"]) is not str or _EVENT.fullmatch(field["name"]) is None or field["name"] in names:
            raise ValidationError("invalid setting name")
        names.add(field["name"])
        bounded_text(field["label"], 80, minimum=1)
        if "help" in field:
            bounded_text(field["help"], 160, minimum=1)
        if "default" in field and not setting_value_ok(field, field["default"]):
            raise ValidationError("invalid setting default")
    return deepcopy(settings)


def setting_value_ok(field, value):
    """One value for one declared setting. None means not set, allowed only without a default."""
    if value is None:
        return field["kind"] in ("number", "text") and "default" not in field
    kind = field["kind"]
    if kind == "toggle":
        return type(value) is bool
    if kind == "number":
        return type(value) is int and field["min"] <= value <= field["max"]
    if kind == "text":
        try:
            bounded_text(value, field["max_length"])
        except ValidationError:
            return False
        return "\n" not in value
    return type(value) is str and value in [option["value"] for option in field["options"]]


def default_setting_values(settings):
    return {field["name"]: field.get("default") for field in settings}


def validate_setting_values(values, settings):
    exact_keys(values, [field["name"] for field in settings])
    if not all(setting_value_ok(field, values[field["name"]]) for field in settings):
        raise ValidationError("invalid setting value")
    return deepcopy(values)


def validate_event(event, manifest):
    exact_keys(event, ("name", "data"))
    if event["name"] == "motion":
        # Acceleration in thousandths of g, in the display's frame: x toward the display's right,
        # y toward the rim, z out of the display toward the viewer. Upright and still: y is about 1000.
        if "motion" not in manifest["capabilities"]:
            raise ValidationError("this app did not ask for motion")
        exact_keys(event["data"], ("x", "y", "z"))
        for axis in ("x", "y", "z"):
            safe_int(event["data"][axis], -MOTION_LIMIT, MOTION_LIMIT)
        return deepcopy(event)
    if type(event["name"]) is not str or event["name"] not in manifest["input_events"]:
        raise ValidationError("unsupported provider event")
    validate_action_data(event["data"])
    wanted = _canonical(event["data"])
    for control in manifest.get("controls", []):
        if control["name"] != event["name"]:
            continue
        choices = [control["data"]] if control["kind"] == "button" else [
            option["data"] for option in control["options"]
        ]
        if any(_canonical(choice) == wanted for choice in choices):
            return deepcopy(event)
    raise ValidationError("event data does not match a declared choice")


def validate_frame(frame, manifest, session_id, now_ms, *,
                   previous_sequence=0, previous_observed=-1):
    exact_keys(frame, ("schema", "provider_id", "session_id", "sequence",
                      "observed_at_ms", "expires_at_ms", "data_classification",
                      "content", "status"), ("text",))
    if (frame["schema"] != "pixelmug.provider-frame.v1"
            or frame["provider_id"] != manifest["id"]
            or frame["session_id"] != session_id
            # An app that shows public data may also show made-up data, never the reverse.
            or frame["data_classification"] not in (manifest["data_classification"], "synthetic")):
        raise ValidationError("frame identity mismatch")
    validate_session_id(frame["session_id"])
    safe_int(frame["sequence"], 1)
    safe_int(frame["observed_at_ms"])
    safe_int(frame["expires_at_ms"])
    safe_int(now_ms)
    observed, expires = frame["observed_at_ms"], frame["expires_at_ms"]
    if (frame["sequence"] <= previous_sequence or observed < previous_observed
            or abs(observed - now_ms) > CLOCK_TOLERANCE_MS
            or not observed < expires <= observed + MAX_FRAME_LEASE_MS
            or expires <= now_ms):
        raise ValidationError("frame sequence or lease is invalid")
    exact_keys(frame["content"], ("kind", "width", "height", "pixels"))
    validate_surface({key: frame["content"][key] for key in ("kind", "width", "height")})
    pixels = frame["content"]["pixels"]
    if type(pixels) is not list or len(pixels) != 512:
        raise ValidationError("invalid pixel count")
    for pixel in pixels:
        safe_int(pixel, 0, 0xFFFFFF)
    exact_keys(frame["status"], ("state", "summary"))
    if frame["status"]["state"] not in ("fresh", "stale", "no-data", "clock-unknown"):
        raise ValidationError("invalid frame state")
    bounded_text(frame["status"]["summary"], 160)
    if "text" in frame:
        exact_keys(frame["text"], ("title", "body"))
        bounded_text(frame["text"]["title"], 96)
        bounded_text(frame["text"]["body"], 2000)
    encode_json(frame)
    return deepcopy(frame)


def validate_receipt(receipt):
    exact_keys(receipt, ("schema", "manifest", "endpoint", "certificate_sha256", "token"))
    if receipt["schema"] != "pixelmug.provider-connection.v1":
        raise ValidationError("unsupported connection schema")
    validate_manifest(receipt["manifest"])
    exact_keys(receipt["endpoint"], ("ip", "port"))
    validate_ip(receipt["endpoint"]["ip"])
    safe_int(receipt["endpoint"]["port"], 1, 65535)
    for key in ("certificate_sha256", "token"):
        if type(receipt[key]) is not str or _HEX64.fullmatch(receipt[key]) is None:
            raise ValidationError("invalid private connection field")
    encode_json(receipt)
    return deepcopy(receipt)
