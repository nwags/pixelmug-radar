"""Registering with PMC, and answering it over a pipe as PMC would start the app."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parent
PERMISSIONS = ["network"]


def run(args, env, data=None):
    return subprocess.run([sys.executable, "-I", "-B", *args], cwd=PROJECT, env=env, input=data,
                          capture_output=True, timeout=30)


class InstallTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.apps = Path(folder.name) / "apps"
        self.env = {**os.environ, "HOME": folder.name, "PIXELMUG_APPS_DIR": str(self.apps),
                    "PIXELMUG_DATA_DIR": str(Path(folder.name) / "data")}
        self.env.pop("PIXELMUG_LIVE_V1", None)

    def test_another_checkout_cannot_replace_or_remove_a_registration(self):
        self.apps.mkdir()
        ident = json.loads((PROJECT / "provider-manifest.json").read_text())["id"]
        path = self.apps / (ident + ".json")
        before = json.dumps({"format": 1, "id": ident, "app_dir": str(self.apps / "other")})
        path.write_text(before)
        for args in (["--publisher", "Test"], ["--remove"]):
            result = run(["install_app.py", *args], self.env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"another project", result.stderr)
            self.assertEqual(path.read_text(), before)

    def test_the_voice_check_runs_as_a_script(self):
        result = run(["check_voice.py"], self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"People can say:", result.stdout)

    def test_install_writes_a_descriptor_pmc_can_start_and_remove_takes_it_away(self):
        result = run(["install_app.py", "--publisher", "Test Publisher"], self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        [path] = self.apps.iterdir()
        descriptor = json.loads(path.read_text())
        manifest = json.loads((PROJECT / descriptor["manifest"]).read_text())
        self.assertEqual((path.name, descriptor["publisher"], descriptor["version"]),
                         (manifest["id"] + ".json", "Test Publisher", manifest["version"]))
        self.assertEqual(descriptor["permissions"], PERMISSIONS)
        start = json.dumps({"path": "/v1/start", "body": {"session_id": "1" * 32,
                                                          "surface": {"kind": "rgb888", "width": 32, "height": 16}}})
        answer = run(descriptor["command"][1:], self.env, b'{"path": "/v1/manifest"}\n' + start.encode() + b"\n")
        replies = [json.loads(line) for line in answer.stdout.splitlines() if line.startswith(b"{")]
        self.assertEqual(replies[0], {"ok": True, "body": manifest})
        self.assertEqual(len(replies[1]["body"]["content"]["pixels"]), 512)
        self.assertEqual(run(["install_app.py", "--remove"], self.env).stdout.strip(), b"APP=REMOVED")
        self.assertEqual(list(self.apps.iterdir()), [])

    def test_settings_are_kept_in_the_folder_pmc_shares_with_the_app(self):
        data = Path(self.env["HOME"]) / "data"
        env = {**self.env, "PIXELMUG_DATA_DIR": str(data)}
        values = {"source": "simulated", "latitude": 5147, "longitude": -46}
        change = json.dumps({"path": "/v1/settings", "body": {"values": values}}).encode() + b"\n"
        answer = run(["launch_provider.py", "--pipe"], env, b'{"path": "/v1/settings"}\n' + change)
        replies = [json.loads(line) for line in answer.stdout.splitlines() if line.startswith(b"{")]
        self.assertEqual(replies[0]["body"]["values"], {"source": "simulated", "latitude": None, "longitude": None})
        self.assertEqual(replies[1], {"ok": True, "body": {"values": values}})
        self.assertEqual(json.loads((data / "settings.json").read_text())["values"], values)
        self.assertEqual(oct((data / "settings.json").stat().st_mode & 0o777), "0o600")

    def test_the_preview_changes_settings_the_same_way(self):
        data = Path(self.env["HOME"]) / "data"
        env = {**self.env, "PIXELMUG_DATA_DIR": str(data)}
        done = run(["preview.py", "--no-browser", "--port", "1", "--set", "latitude=51.4712"], env)
        self.assertIn(b"at most 2 decimal places", done.stderr)
        self.assertFalse((data / "settings.json").exists())


if __name__ == "__main__":
    unittest.main()
