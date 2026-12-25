# Provider SDK 0.11.1 • compatibility

This independent, experimental Python SDK runs on the computer. It communicates with PixelMug Companion (PMC). Your app supplies a 32×16 picture and controls. PMC and Companion Home handle the device connection.

## What works together

| Environment | Expected behavior |
| --- | --- |
| Local browser preview | Python 3.10 or newer. No PMC, firmware, account or credentials needed for the supplied demos. |
| PMC desktop 0.7.1 | v1 manifest and start messages. Expect a session limit of 600 seconds. |
| PMC desktop 0.7.2 candidate with a legacy provider | Same 600-second ceiling, possibly shorter if the connection ends. |
| 0.7.2 candidate and negotiating SDK 0.11.x | The live app can use the remaining mug time up to 3,600 seconds. The earliest applicable limit wins. |
| TLS and desktop preview sessions | Keep their existing limits. Extended live sessions apply only to the negotiated pipe. |

The host opts in via `PIXELMUG_LIVE_V1`. The SDK can then advertise `max_live_seconds` beside the manifest. A host that sees it may send `live_seconds` at start. Leave both to the SDK and PMC. The manifest and event format stay at v1. Handle stop and a fresh start. Treat a lost connection as a possible end of the session. Do not assume a provider process survives it.

## Updating an existing app

Keep a working copy of the old version. Keep its ID, setting names, units and control payloads stable for the same app. A fork needs its own ID. Review manifest and permission changes before registering again. New metadata can require fresh owner approval. If an ID belongs to a different folder, use the original folder to unregister that copy before moving it.

Keep all six SDK modules, their license, the pin and the verifier together. Upgrade them as a matched set. Run the app tests including `test_compatibility.py`, which checks both start formats, an event, stop and reopen without hardware. An incompatible feature needs an explicit capability or a new contract with a migration path. Do not infer capabilities from a firmware number.

## Firmware scope

The browser examples do not install a mug app, change startup preferences or require a firmware update. The [official 0143 notes](https://github.com/bubble-pixelmug/pixelmug-docs/blob/a447f7102d7d4521a71e242f2291663bc55c28a9/en/changelog/index.md) describe changes to the device runtime. Device auto-start belongs to the Home installation flow. Physical operation on 0143 is unverified here.
