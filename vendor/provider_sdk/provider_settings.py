"""Ask the owner for settings, such as a place, and get them back in your app.

Declare settings in your manifest with these helpers. PixelMug Companion (PMC)
draws a Settings form on your app's card, checks what the owner types against
your declaration, and sends it to your app. The SDK saves the values privately in
your app's data folder and calls your provider's apply_settings(values) once at
start and again after each change, with numbers as ordinary numbers:

    MANIFEST["settings"] = [
        provider_settings.choice("source", "Aircraft", [("simulated", "Made-up"), ("live", "Live nearby")]),
        provider_settings.number("latitude", "Latitude", minimum=-90, maximum=90, decimals=2),
    ]

    def apply_settings(self, values):
        self.latitude = values["latitude"]   # 40.63, or None until the owner sets it

Raise ValueError in apply_settings to refuse a combination; PMC tells the owner
and nothing is saved. Settings are not for passwords or keys.
"""
from decimal import Decimal, InvalidOperation

from provider_contract import ValidationError, validate_settings


def _scaled(value, decimals):
    try:
        exact = Decimal(str(value)).scaleb(decimals)
    except (InvalidOperation, ValueError):
        raise ValidationError("invalid number") from None
    if type(value) is bool or exact != exact.to_integral_value():
        raise ValidationError("number has more decimals than declared")
    return int(exact)


def _field(kind, name, label, help_text, **rest):
    field = {"name": name, "label": label, "kind": kind, **{k: v for k, v in rest.items() if v is not None}}
    if help_text is not None:
        field["help"] = help_text
    validate_settings([field])
    return field


def toggle(name, label, *, default=False, help=None):
    return _field("toggle", name, label, help, default=default)


def number(name, label, *, minimum, maximum, decimals=0, default=None, help=None):
    """A number from minimum to maximum, typed with up to `decimals` decimal places."""
    return _field("number", name, label, help, min=_scaled(minimum, decimals), max=_scaled(maximum, decimals),
                  decimals=decimals, default=None if default is None else _scaled(default, decimals))


def text(name, label, *, max_length=80, default=None, help=None):
    """One line of text, up to max_length characters."""
    return _field("text", name, label, help, max_length=max_length, default=default)


def choice(name, label, options, *, default=None, help=None):
    """One of several options, given as (value, label) pairs. The first is the default."""
    options = [{"value": value, "label": text_} for value, text_ in options]
    return _field("choice", name, label, help, options=options,
                  default=options[0]["value"] if default is None and options else default)


def secret(name, label, *, help=None):
    """A secret for the manifest's "secrets" list, such as a bot token (D73). Not a setting: PMC keeps it in
    the computer's keyring and the app receives it in apply_secrets(values) each time it starts."""
    field = {"name": name, "label": label}
    if help is not None:
        field["help"] = help
    return field


def readable(values, settings):
    """Stored values as your app sees them: scaled numbers become ordinary numbers."""
    result = {}
    for field in settings:
        value = values[field["name"]]
        if field["kind"] == "number" and value is not None and field["decimals"]:
            value = float(Decimal(value).scaleb(-field["decimals"]))
        result[field["name"]] = value
    return result
