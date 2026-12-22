"""Regenerate public application metadata from this repository's reviewed factory."""
from pathlib import Path
import json
import sys

PROJECT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT))
from verify_sdk import verify_sdk
sys.path.insert(0, str(verify_sdk(PROJECT)))
from provider_contract import validate_manifest
from provider import RadarProvider
from traffic import Simulated

if __name__ == "__main__":
    manifest = validate_manifest(RadarProvider(Simulated()).get_manifest())
    (PROJECT / "provider-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print("Wrote data-only provider manifest; no session started")
