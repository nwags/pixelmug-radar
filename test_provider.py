"""Offline tests: contract, drawing, live-data parsing and privacy. No network is used."""
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import urllib.error

PROJECT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT))
from verify_sdk import verify_sdk
sys.path.insert(0, str(verify_sdk(PROJECT)))
from provider_contract import validate_event, validate_frame, validate_manifest
from check_voice import review
from provider import RANGES, RadarProvider, feet, halves
import provider
from provider_runtime import ProviderRuntime
import traffic

NOW, SESSION = 1_800_000_000_000, "1" * 32
PLANE = {"hex": "a1b2c3", "flight": "UAL1310 ", "lat": 51.4, "lon": -0.4, "alt_baro": 35000, "gs": 450.0,
         "track": 90.0, "seen_pos": 1.0}


def started(source=None, clock=time.monotonic):
    radar = RadarProvider(source or traffic.Simulated(), clock)
    radar.start({"session_id": SESSION, "surface": radar.get_manifest()["output"]})
    return radar


class RadarTests(unittest.TestCase):
    def test_every_button_and_a_full_minute_stay_within_the_contract(self):
        radar, clock = None, [0.0]
        radar = started(clock=lambda: clock[0])
        manifest = validate_manifest(radar.get_manifest())
        self.assertEqual(manifest, json.loads((PROJECT / "provider-manifest.json").read_text()))
        sequence = 0
        for step in range(240):
            clock[0] += 0.25
            control = manifest["controls"][step % len(manifest["controls"])]
            radar.handle_event(validate_event({"name": control["name"], "data": control["data"]}, manifest))
            frame = validate_frame(radar.update(NOW + step), manifest, SESSION, NOW + step, previous_sequence=sequence)
            sequence = frame["sequence"]
            self.assertLessEqual(len(set(frame["content"]["pixels"])), 15)  # Leaves room for the mug's red light.
        self.assertIn("not real flights", frame["text"]["body"])
        radar.stop("done")
        with self.assertRaises(RuntimeError):
            radar.update(NOW)

    def test_voice_labels_are_clear(self):
        self.assertEqual(review(started().get_manifest())[1], [])

    def test_short_names_and_altitudes(self):
        self.assertEqual([halves(n) for n in ("UAL1310", "N731BP", "A1B2C3")], [("UAL", "1310"), ("N", "731B"), ("A", "1B2C")])
        self.assertEqual([feet(a) for a in (-75, 2480, 9960, 35025)], ["0", "2500", "10K", "35K"])

    def test_zoom_stops_at_both_ends_and_pick_cycles(self):
        radar = started()
        for name, end in (("radar.wider", RANGES[-1]), ("radar.closer", RANGES[0])):
            for _ in range(6):
                radar.handle_event({"name": name, "data": {}})
            self.assertEqual(radar._view()[2], end)
        for _ in range(6):
            radar.handle_event({"name": "radar.wider", "data": {}})
        seen = set()
        for _ in range(12):
            radar.handle_event({"name": "radar.pick", "data": {}})
            seen.add(radar._view()[4]["name"])
        self.assertGreater(len(seen), 4)
        with self.assertRaises(ValueError):
            radar.handle_event({"name": "radar.pick", "data": {"x": 1}})


class LiveTests(unittest.TestCase):
    def test_only_believable_airborne_planes_are_kept(self):
        bad = [dict(PLANE, alt_baro="ground"), dict(PLANE, lat=None), dict(PLANE, lat=999), dict(PLANE, seen_pos=400),
               dict(PLANE, alt_baro=True), dict(PLANE, lat=float("nan")), dict(PLANE, flight=None, hex=None), "x", None]
        planes = traffic.parse({"ac": [PLANE, *bad]}, 51.4, -0.5)
        self.assertEqual([p["name"] for p in planes], ["UAL1310"])
        self.assertAlmostEqual(planes[0]["x"], 0.1 * 60 * math.cos(math.radians(51.4)), 3)
        self.assertAlmostEqual(traffic.moved(planes[0], 8)["x"] - planes[0]["x"], 1.0, 3)
        self.assertEqual(traffic.parse({"ac": [dict(PLANE, flight="<b>é 1")]}, 40, -75)[0]["name"], "B1")
        for payload in ({}, {"ac": {}}, []):
            with self.assertRaises(ValueError):
                traffic.parse(payload, 40, -75)

    def test_place_is_rounded_and_asked_for_only_while_open(self):
        asked, came = [], threading.Event()

        def fetch(url):
            asked.append(url)
            came.set()
            return {"ac": [PLANE]}
        source = traffic.Live(51.472345, -0.458765, fetch)
        radar = RadarProvider(source)
        time.sleep(0.05)
        self.assertEqual(asked, [])
        self.assertEqual(radar.get_manifest()["data_classification"], "public")
        radar.start({"session_id": SESSION, "surface": radar.get_manifest()["output"]})
        self.assertTrue(came.wait(2))
        time.sleep(0.05)
        frame = radar.update(NOW)
        self.assertEqual(asked, ["https://api.adsb.lol/v2/point/51.47/-0.46/60"])
        self.assertEqual(frame["status"]["state"], "fresh")
        self.assertIn("UAL1310", frame["text"]["body"])
        self.assertIn("adsb.lol", frame["text"]["body"])
        self.assertNotIn("51.4", json.dumps({k: v for k, v in frame.items() if k != "content"}))
        radar.stop("closed")
        source.thread.join(2)
        self.assertFalse(source.thread.is_alive())

    def test_old_or_missing_data_is_never_shown_as_current(self):
        source = traffic.Live(40, -75, lambda _url: (_ for _ in ()).throw(OSError()))
        radar = started(source)
        self.assertEqual(radar.update(NOW)["status"]["state"], "no-data")
        source.planes, source.at = traffic.parse({"ac": [dict(PLANE, lat=40, lon=-75)]}, 40, -75), time.monotonic() - 50
        self.assertEqual(radar.update(NOW)["status"]["state"], "stale")
        source.at -= 60
        frame = radar.update(NOW)
        self.assertEqual(frame["status"]["state"], "no-data")
        self.assertNotIn("UAL1310", frame["text"]["body"])
        radar.stop("done")

    def test_too_many_requests_backs_off(self):
        waits = []

        class Stop:
            def is_set(self):
                return bool(waits)

            def wait(self, seconds):
                waits.append(seconds)
        source = traffic.Live(40, -75, lambda url: (_ for _ in ()).throw(urllib.error.HTTPError(url, 429, "", {}, None)))
        source._run(Stop())
        self.assertEqual(waits, [300.0])


class SettingsTests(unittest.TestCase):
    """The place is a setting the owner enters in PMC; Radar never stores it itself."""

    class FakeLive:
        live, started = True, 0

        def __init__(self, latitude, longitude):
            self.latitude, self.longitude = round(latitude, 2), round(longitude, 2)

        def start(self):
            self.started += 1

        def stop(self):
            pass

        def read(self):
            return [], 0.0

    def setUp(self):
        self.real_live, provider.Live = provider.Live, self.FakeLive
        self.addCleanup(setattr, provider, "Live", self.real_live)

    def test_the_manifest_is_fixed_and_declares_the_place(self):
        radar = RadarProvider()
        manifest = validate_manifest(radar.get_manifest())
        self.assertEqual(manifest["data_classification"], "public")
        self.assertEqual([f["name"] for f in manifest["settings"]], ["source", "latitude", "longitude"])
        radar.apply_settings({"source": "live", "latitude": 51.47, "longitude": -0.46})
        self.assertEqual(radar.get_manifest(), manifest)  # PMC compares it with what the owner allowed.

    def test_made_up_aircraft_are_labeled_synthetic_and_live_ones_public(self):
        radar = RadarProvider()
        radar.start({"session_id": SESSION, "surface": radar.get_manifest()["output"]})
        manifest = radar.get_manifest()
        frame = validate_frame(radar.update(NOW), manifest, SESSION, NOW)
        self.assertEqual(frame["data_classification"], "synthetic")
        radar.apply_settings({"source": "live", "latitude": 51.47, "longitude": -0.46})
        self.assertEqual((radar._source.latitude, radar._source.started), (51.47, 1))  # Switched while open.
        frame = validate_frame(radar.update(NOW + 100), manifest, SESSION, NOW + 100, previous_sequence=1)
        self.assertEqual(frame["data_classification"], "public")
        self.assertNotIn("51.4", json.dumps({k: v for k, v in frame.items() if k != "content"}))
        radar.stop("done")

    def test_live_without_a_place_explains_where_to_enter_it(self):
        radar = RadarProvider()
        radar.apply_settings({"source": "live", "latitude": None, "longitude": -0.46})
        self.assertFalse(radar._source.live)
        radar.start({"session_id": SESSION, "surface": radar.get_manifest()["output"]})
        frame = radar.update(NOW)
        self.assertEqual(frame["data_classification"], "synthetic")
        self.assertIn("Settings in PMC", frame["text"]["body"])
        radar.stop("done")

    def test_saved_settings_come_back_privately_through_the_sdk(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "radar.flights" / "settings.json"
            runtime = ProviderRuntime(RadarProvider(), settings_path=path)
            values = {"source": "live", "latitude": 5147, "longitude": -46}
            self.assertEqual(runtime.dispatch("POST", "/v1/settings", {"values": values}, "x"), {"values": values})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            radar = RadarProvider()
            ProviderRuntime(radar, settings_path=path)
            self.assertEqual((radar._source.latitude, radar._source.longitude), (51.47, -0.46))


if __name__ == "__main__":
    unittest.main()
