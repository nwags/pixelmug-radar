"""Start this app for PMC. It checks the SDK files first.

  --pipe   PMC started this app and talks to it over standard input and output.
           Installed apps are started this way; see install_app.py.
  (other)  Run a local TLS server and write a connection file, for apps that PMC
           doesn't start itself. See --help.
"""
from pathlib import Path
import sys

PROJECT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT))
from verify_sdk import verify_sdk

try:
    SDK = verify_sdk(PROJECT)
except (OSError, ValueError):
    raise SystemExit("SDK verification failed; restore the exact reviewed release")
sys.path.insert(0, str(SDK))
from provider import create_provider

if __name__ == "__main__":
    if sys.argv[1:] == ["--pipe"]:
        from provider_pipe import serve
        raise SystemExit(serve(create_provider()))
    from provider_server import launch
    launch(create_provider, description="Start this app for PMC")
