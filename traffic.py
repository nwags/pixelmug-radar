"""Aircraft near one place: simulated traffic, or live positions from adsb.lol.

Live mode sends the configured place, rounded to about a kilometer, to
api.adsb.lol every 15 seconds, and only while the radar is open. Nothing else is
sent and nothing is stored. Data: adsb.lol contributors, ODbL 1.0.
"""
from __future__ import annotations

import json
import math
import threading
import time
import urllib.error
import urllib.request

API = "https://api.adsb.lol/v2/point/{:.2f}/{:.2f}/{:d}"
POLL_S, TIMEOUT_S, MAX_BYTES, MAX_PLANES = 15.0, 8.0, 2_000_000, 40
STALE_S, GONE_S = 45.0, 90.0


def number(value, low, high):
    """A finite number in range, or None. The service may send strings or nulls."""
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        return None
    return float(value)


def name_of(item):
    for key in ("flight", "r", "hex"):
        value = item.get(key)
        if type(value) is str:
            text = "".join(c for c in value.upper() if c.isascii() and c.isalnum())[:8]
            if text:
                return text
    return None


def parse(payload, latitude, longitude):
    """Keep only airborne aircraft with a believable, recent position."""
    if type(payload) is not dict or type(payload.get("ac")) is not list:
        raise ValueError("unexpected aircraft response")
    planes, east = [], math.cos(math.radians(latitude))
    for item in payload["ac"][:2000]:
        if type(item) is not dict or item.get("alt_baro") == "ground":
            continue
        lat, lon = number(item.get("lat"), -90, 90), number(item.get("lon"), -180, 180)
        altitude = number(item.get("alt_baro"), -2000, 100000)
        age = number(item.get("seen_pos"), 0, 1e6)
        name = name_of(item)
        if None in (lat, lon, altitude, name) or (age or 0) > 60:
            continue
        planes.append({
            "name": name, "x": ((lon - longitude + 540) % 360 - 180) * 60 * east, "y": (lat - latitude) * 60,
            "altitude": altitude, "speed": number(item.get("gs"), 0, 3000) or 0.0,
            "track": number(item.get("track"), 0, 360) or 0.0,
        })
    planes.sort(key=lambda p: math.hypot(p["x"], p["y"]))
    return planes[:MAX_PLANES]


def moved(plane, seconds):
    """Carry a plane along its track between updates. Distances are nautical miles."""
    distance, angle = plane["speed"] * seconds / 3600, math.radians(plane["track"])
    return dict(plane, x=plane["x"] + distance * math.sin(angle), y=plane["y"] + distance * math.cos(angle))


class Simulated:
    """Made-up aircraft crossing the screen; the names are not real flights."""
    live = False
    # name, start east, start north, altitude, speed, track
    PLANES = (("SIM101", -22, 9, 35000, 460, 95), ("SIM202", 14, 21, 31000, 430, 200), ("SIM303", 10, -8, 4500, 160, 320),
              ("SIM404", -12, -18, 39000, 480, 40), ("SIM505", 19, 5, 12000, 280, 250), ("SIM606", -9, 11, 2500, 110, 130),
              ("SIM707", 3, -20, 28000, 410, 300))
    SPEEDUP, SPAN = 4.0, 26.0

    def start(self):
        self.began = time.monotonic()

    def stop(self):
        pass

    def read(self):
        elapsed, planes = (time.monotonic() - self.began) * self.SPEEDUP, []
        for name, x, y, altitude, speed, track in self.PLANES:
            plane = moved({"name": name, "x": x, "y": y, "altitude": float(altitude),
                           "speed": float(speed), "track": float(track)}, elapsed)
            # Leaving one edge brings a plane back on the other.
            plane["x"] = (plane["x"] + self.SPAN) % (2 * self.SPAN) - self.SPAN
            plane["y"] = (plane["y"] + self.SPAN) % (2 * self.SPAN) - self.SPAN
            planes.append(plane)
        return planes, 0.0


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args):
        return None


class Live:
    live = True

    def __init__(self, latitude, longitude, fetch=None):
        self.latitude, self.longitude = round(latitude, 2), round(longitude, 2)
        self.fetch = fetch or self._fetch
        self.lock, self.stopping, self.thread = threading.Lock(), threading.Event(), None
        self.planes, self.at, self.radius = [], None, 60

    def _fetch(self, url):
        opener = urllib.request.build_opener(NoRedirect)
        request = urllib.request.Request(url, headers={"User-Agent": "pixelmug-radar/0.1 (+https://github.com/nwags/pixelmug-radar)", "Accept": "application/json"})
        with opener.open(request, timeout=TIMEOUT_S) as response:
            raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("aircraft response is too large")
        return json.loads(raw)

    def _run(self, stopping):
        while not stopping.is_set():
            wait = POLL_S
            try:
                planes = parse(self.fetch(API.format(self.latitude, self.longitude, self.radius)),
                               self.latitude, self.longitude)
                if stopping.is_set():
                    return
                with self.lock:
                    self.planes, self.at = planes, time.monotonic()
            except urllib.error.HTTPError as error:
                wait = 300.0 if error.code == 429 else 60.0  # Be a polite guest.
            except (OSError, ValueError, RecursionError):
                wait = 30.0
            stopping.wait(wait)

    def start(self):
        self.planes, self.at, self.stopping = [], None, threading.Event()
        self.thread = threading.Thread(target=self._run, args=(self.stopping,), daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()  # A request already under way ends by itself within its timeout.

    def read(self):
        """Return planes moved to now and the age of the data, or (None, None) without any."""
        with self.lock:
            planes, at = self.planes, self.at
        if at is None or time.monotonic() - at > GONE_S:
            return None, None
        age = time.monotonic() - at
        return [moved(p, age) for p in planes], age
