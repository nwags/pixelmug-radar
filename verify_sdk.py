"""Verify the exact vendored canonical provider SDK before importing its code."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

PACKAGE = "pixelmug-provider-kit"
VERSION = "0.11.1"
CORE_FILES = ("provider_contract.py", "provider_runtime.py", "provider_server.py", "provider_pipe.py", "app_descriptor.py", "provider_settings.py")
_FIELDS = {"schema", "package", "version", "experimental", "canonical_path", "files"}


def validate_record(record, schema):
    if (type(record) is not dict or set(record) != _FIELDS
            or record["schema"] != schema or record["package"] != PACKAGE
            or record["version"] != VERSION or record["experimental"] is not True
            or record["canonical_path"] != "packages/provider-kit"
            or type(record["files"]) is not dict or set(record["files"]) != set(CORE_FILES)):
        raise ValueError("unsupported SDK pin")
    for entry in record["files"].values():
        if (type(entry) is not dict or set(entry) != {"sha256", "size_bytes"}
                or type(entry["sha256"]) is not str
                or re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]) is None
                or type(entry["size_bytes"]) is not int
                or not 1 <= entry["size_bytes"] <= 262144):
            raise ValueError("invalid SDK file pin")
    return record


def verify_files(directory, record):
    directory = Path(directory)
    if not directory.is_dir() or directory.is_symlink():
        raise ValueError("missing or unsafe SDK directory")
    for name in CORE_FILES:
        path = directory / name
        entry = record["files"][name]
        if not path.is_file() or path.is_symlink():
            raise ValueError("missing or unsafe SDK file")
        payload = path.read_bytes()
        if (len(payload) != entry["size_bytes"]
                or hashlib.sha256(payload).hexdigest() != entry["sha256"]):
            raise ValueError("vendored SDK differs from its release pin")
    return directory


def verify_sdk(project_root):
    root = Path(project_root)
    pin_path = root / "SDK_PIN.json"
    if not pin_path.is_file() or pin_path.is_symlink() or pin_path.stat().st_size > 8192:
        raise ValueError("missing or unsafe SDK pin")
    try:
        record = json.loads(pin_path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError):
        raise ValueError("invalid SDK pin") from None
    validate_record(record, "pixelmug.provider-sdk-pin.v1")
    vendor = root / "vendor"
    directory = vendor / "provider_sdk"
    if vendor.is_symlink():
        raise ValueError("unexpected SDK directory link")
    verify_files(directory, record)
    for item in directory.iterdir():
        if item.name == "__pycache__" and item.is_dir() and not item.is_symlink():
            continue
        if item.name not in CORE_FILES:
            raise ValueError("unexpected file or package in vendored SDK")
    return directory


if __name__ == "__main__":
    try:
        verify_sdk(Path(__file__).resolve().parent)
    except (OSError, ValueError):
        raise SystemExit("SDK verification failed; restore the exact reviewed release")
    print("Verified pixelmug-provider-kit %s experimental" % VERSION)
