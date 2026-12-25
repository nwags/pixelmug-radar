"""Register this app with PixelMug Companion (PMC), or remove it.

    python3 install_app.py --publisher "Your Name"
    python3 install_app.py --remove

PMC then shows the app under "New apps on this computer". Nothing runs until you
allow it there, and PMC asks again whenever the app's details change. On Linux,
PMC runs apps from other developers in a sandbox (bubblewrap).
"""
import argparse
from pathlib import Path
import subprocess
import sys

PROJECT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT))
from verify_sdk import verify_sdk
sys.path.insert(0, str(verify_sdk(PROJECT)))
import app_descriptor
from provider import create_provider

PERMISSIONS = ["network"]  # "network" lets the app reach the internet inside the sandbox.

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--publisher", help="your name or organization, shown to people when they allow the app")
    group.add_argument("--remove", action="store_true", help="unregister this app")
    args = parser.parse_args()
    try:
        if args.remove:
            app_id = create_provider().get_manifest()["id"]
            removed = app_descriptor.remove(app_id, project=PROJECT)
            print("APP=REMOVED" if removed else "APP=NOT_INSTALLED")
        else:
            subprocess.run([sys.executable, "-I", "-B", str(PROJECT / "write_manifest.py")],
                           check=True, stdout=subprocess.DEVNULL)
            target = app_descriptor.install(PROJECT, publisher=args.publisher, permissions=PERMISSIONS,
                                            protect_existing=True)
            print("APP=REGISTERED|%s|Open PMC and allow it under New apps on this computer." % target)
    except (ValueError, OSError) as error:
        parser.error(str(error))
