"""Exercise both generations of the v1 pipe handshake in a fresh process."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent


class Compatibility(unittest.TestCase):
    def test_old_and_new_clients_open_act_stop_and_reopen(self):
        manifest = json.loads((ROOT / "provider-manifest.json").read_text())
        button = manifest["controls"][0]
        action = {"name": button["name"], "data": button.get("options", [button])[0]["data"]}
        for negotiated in (False, True):
            with self.subTest(negotiated=negotiated), tempfile.TemporaryDirectory() as temp:
                env = dict(os.environ, HOME=temp, PIXELMUG_DATA_DIR=temp)
                env.pop("PIXELMUG_LIVE_V1", None)
                start = {"session_id": "1" * 32, "surface": manifest["output"]}
                expected = {"ok": True, "body": manifest}
                if negotiated:
                    env["PIXELMUG_LIVE_V1"] = "1"
                    expected["max_live_seconds"] = 3600
                    start["live_seconds"] = 1800
                session = {"session_id": start["session_id"]}
                requests = [
                    {"path": "/v1/manifest"},
                    {"path": "/v1/start", "body": start},
                    {"path": "/v1/event", "body": dict(session, event=action)},
                    {"path": "/v1/stop", "body": session},
                    {"path": "/v1/start", "body": dict(start, session_id="2" * 32)},
                ]
                commands = "".join(json.dumps(q) + "\n" for q in requests)
                result = subprocess.run([sys.executable, "-I", "-B", "launch_provider.py", "--pipe"],
                                        cwd=ROOT, env=env, text=True, input=commands,
                                        capture_output=True, timeout=15, check=True)
                replies = [json.loads(line) for line in result.stdout.splitlines()]
                self.assertEqual(len(replies), len(requests))
                self.assertEqual(replies[0], expected)
                self.assertTrue(all(reply["ok"] for reply in replies))
                self.assertGreater(replies[2]["body"]["sequence"], replies[1]["body"]["sequence"])
                self.assertEqual(replies[4]["body"]["session_id"], "2" * 32)
                self.assertEqual(len(replies[4]["body"]["content"]["pixels"]), 512)
