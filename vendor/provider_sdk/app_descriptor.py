"""Register an app with PixelMug Companion (PMC) by installing its descriptor.

A descriptor is a small JSON file in a per-user folder that PMC watches. PMC
asks the owner before it runs anything, and asks again if the descriptor or the
app's manifest changes. Installing a descriptor grants nothing by itself.

    python3 install_app.py --publisher "Your Name"            # register
    python3 install_app.py --remove                           # unregister
"""
import json
import os
from pathlib import Path
import re
import sys
import tempfile

from provider_contract import (
    MAX_MANIFEST_BYTES, ValidationError, decode_json, validate_manifest, validate_provider_id,
)

FORMAT = 1
PERMISSIONS = ("network",)
_VERSION = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,4}\Z")
_MAX_BYTES = 16384


def apps_folder(platform=None, environ=None):
    """The per-user folder PMC watches for descriptors."""
    platform = platform or sys.platform
    environ = os.environ if environ is None else environ
    if environ.get("PIXELMUG_APPS_DIR"):
        return Path(environ["PIXELMUG_APPS_DIR"])
    home = Path(environ.get("HOME") or Path.home())
    if platform == "darwin":
        return home / "Library" / "Application Support" / "PixelMug" / "apps"
    if platform.startswith("win"):
        return Path(environ.get("APPDATA") or home / "AppData" / "Roaming") / "PixelMug" / "apps"
    return Path(environ.get("XDG_DATA_HOME") or home / ".local" / "share") / "pixelmug" / "apps"


def data_folder(app_id, environ=None):
    """Where the app may keep its own files. PMC sets PIXELMUG_DATA_DIR to the same
    folder when it starts the app, and on Linux it is the only folder the app can
    write to. Setup scripts that run outside PMC use the same function."""
    environ = os.environ if environ is None else environ
    validate_provider_id(app_id)
    if environ.get("PIXELMUG_DATA_DIR"):
        return Path(environ["PIXELMUG_DATA_DIR"])
    home = Path(environ.get("HOME") or Path.home())
    return Path(environ.get("XDG_DATA_HOME") or home / ".local" / "share") / "pixelmug" / "data" / app_id


def build(project, *, publisher, permissions=(), command=None, manifest_name="provider-manifest.json"):
    """Describe the app in `project` from its manifest file. Nothing is written."""
    project = Path(project).resolve()
    if (type(manifest_name) is not str or not 1 <= len(manifest_name) <= 255
            or not manifest_name.isprintable() or Path(manifest_name).is_absolute()
            or ".." in Path(manifest_name).parts):
        raise ValidationError("use a relative manifest file in the app folder")
    path = project / manifest_name
    if path.is_symlink() or project not in path.resolve().parents:
        raise ValidationError("use a manifest file in the app folder")
    with path.open("rb") as source:
        manifest = validate_manifest(decode_json(source.read(MAX_MANIFEST_BYTES + 1), MAX_MANIFEST_BYTES))
    if not 1 <= len(manifest["display_name"]) <= 40 or not manifest["display_name"].isprintable():
        raise ValidationError("installed display names need 1 to 40 printable characters")
    if type(publisher) is not str or not 1 <= len(publisher.strip()) <= 80 or not publisher.strip().isprintable():
        raise ValidationError("give a publisher name of 1 to 80 characters")
    permissions = sorted(set(permissions))
    if any(p not in PERMISSIONS for p in permissions):
        raise ValidationError("permissions can only be: " + ", ".join(PERMISSIONS))
    if not _VERSION.fullmatch(manifest["version"]):
        raise ValidationError("the manifest version must look like 1.2.3")
    command = list(command or [sys.executable, "-I", "-B", str(project / "launch_provider.py"), "--pipe"])
    if not command or not Path(command[0]).is_absolute():
        raise ValidationError("the command must start with an absolute path")
    return {"format": FORMAT, "id": manifest["id"], "name": manifest["display_name"],
            "publisher": publisher.strip(), "version": manifest["version"], "app_dir": str(project),
            "command": command, "manifest": manifest_name, "permissions": permissions}


def _belongs_to(target, app_id, project):
    """Prevent accidental collisions between checkouts that share a template ID."""
    if target.is_symlink():
        raise ValidationError("the existing registration is a link")
    try:
        with target.open("rb") as source:
            saved = decode_json(source.read(_MAX_BYTES + 1), _MAX_BYTES)
    except FileNotFoundError:
        return False
    if (type(saved) is not dict or saved.get("format") != FORMAT or saved.get("id") != app_id
            or saved.get("app_dir") != str(Path(project).resolve())):
        raise ValidationError("another project uses this ID. Give your copy a new manifest ID first")
    return True


def install(project, *, folder=None, protect_existing=False, **options):
    """Install atomically. Opt into protecting registrations from other folders."""
    descriptor = build(project, **options)
    folder = Path(folder or apps_folder())
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = folder / (descriptor["id"] + ".json")
    first_install = protect_existing and not _belongs_to(target, descriptor["id"], project)
    handle, temporary = tempfile.mkstemp(prefix=".install-", dir=folder)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(descriptor, stream, indent=2)
            stream.write("\n")
        os.chmod(temporary, 0o644)
        if first_install:
            # Publish the finished file only if no other first install won.
            try:
                os.link(temporary, target)
            except FileExistsError:
                raise ValidationError("the registration changed, please retry") from None
            os.unlink(temporary)
        else:
            os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return target


def remove(app_id, *, folder=None, project=None):
    """With a project, remove only its own registration. Existing callers may omit it."""
    target = Path(folder or apps_folder()) / (validate_provider_id(app_id) + ".json")
    if project is not None and not _belongs_to(target, app_id, project):
        return False
    try:
        target.unlink()
        return True
    except FileNotFoundError:
        return False
