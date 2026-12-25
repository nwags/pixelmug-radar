"""The browser preview: local only, same rules as PMC, and clear about mistakes."""
import contextlib
import http.client
import io
import json
from pathlib import Path
import sys
import threading
import unittest

PROJECT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT))
import preview
from provider import create_provider


class Broken:
    """Wraps the real app and breaks one thing."""

    def __init__(self, update):
        self.app, self.change = create_provider(), update

    def __getattr__(self, name):
        return getattr(self.app, name)

    def update(self, now_ms):
        return self.change(self.app.update(now_ms))


def first_press(manifest):
    control = manifest["controls"][0]
    return {"name": control["name"], "data": control.get("options", [control])[0]["data"]}


class PreviewTests(unittest.TestCase):
    def test_default_preview_ignores_saved_live_settings_and_leaves_them_untouched(self):
        import os
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, PIXELMUG_DATA_DIR=temp):
            path = Path(temp) / "settings.json"
            saved = json.dumps({"format": 1, "values": {"source": "live", "latitude": 2200, "longitude": 200}})
            path.write_text(saved)
            with patch("traffic.Live.start", side_effect=AssertionError("unexpected live traffic")):
                app = preview.Preview(create_provider)
                try:
                    for _ in range(2):
                        self.assertEqual(app.frame()["frame"]["data_classification"], "synthetic")
                        app.restart()
                finally:
                    app.close()
            self.assertEqual(path.read_text(), saved)

    def test_every_control_works_and_a_session_renews_itself(self):
        app = preview.Preview(create_provider)
        self.addCleanup(app.close)
        self.assertEqual(len(app.frame()["frame"]["content"]["pixels"]), 512)
        for control in app.manifest["controls"]:
            for choice in control.get("options", [control]):
                self.assertIn("frame", app.press({"name": control["name"], "data": choice["data"]}))
        self.assertIn("refused", app.press({"name": "not.declared", "data": {}})["problem"])
        self.assertIn("frame", app.frame())
        old = app.session
        app.runtime._started -= 601
        self.assertIn("frame", app.press(first_press(app.manifest)))
        self.assertNotEqual(app.session, old)

    def test_mistakes_are_explained_and_a_restart_recovers(self):
        def crash(_frame):
            raise KeyError("colour")

        def short(frame):
            frame["content"]["pixels"].pop()
            return frame
        for change, words in ((crash, "update() failed. KeyError: 'colour'"), (short, "invalid pixel count")):
            app = preview.Preview(lambda: Broken(change))
            self.addCleanup(app.close)
            with contextlib.redirect_stderr(io.StringIO()) as terminal:
                self.assertIn(words, app.frame()["problem"])
                self.assertIn(words, app.frame()["problem"])
            self.assertTrue(terminal.getvalue())
            app.factory = create_provider
            app.restart()
            self.assertIn("frame", app.frame())

    def test_only_this_page_on_this_computer_is_answered(self):
        app = preview.Preview(create_provider)
        server, token = preview.make_server(app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(app.close)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.assertEqual(server.server_address[0], "127.0.0.1")
        port = server.server_address[1]

        def ask(method, path, body=None, **headers):
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                connection.request(method, path, body, headers)
                answer = connection.getresponse()
                return answer.status, answer.read().decode()
            finally:
                connection.close()
        good = {"X-Preview-Token": token}
        status, html = ask("GET", "/")
        self.assertEqual(status, 200)
        self.assertNotIn("PREVIEW_DATA", html)
        self.assertEqual(ask("GET", "/", Host="other.example:%d" % port)[0], 404)
        self.assertEqual(ask("GET", "/provider.py")[0], 404)
        self.assertEqual(ask("POST", "/frame", "{}")[0], 403)
        self.assertEqual(ask("POST", "/frame", "{}", **good, Host="other.example")[0], 403)
        self.assertEqual(ask("POST", "/frame", "{}", **good, Origin="https://other.example")[0], 403)
        self.assertEqual(ask("POST", "/frame", "{}", **good, Origin="http://127.0.0.1:%d" % port)[0], 200)
        self.assertEqual(ask("POST", "/press", "not json", **good)[0], 400)
        status, body = ask("POST", "/press", json.dumps(first_press(app.manifest)), **good)
        self.assertEqual((status, len(json.loads(body)["frame"]["content"]["pixels"])), (200, 512))


if __name__ == "__main__":
    unittest.main()
