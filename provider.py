"""A radar screen for the mug: nearby aircraft around a turning sweep. Not for navigation."""
from __future__ import annotations

from copy import deepcopy
import math
import re
import time

from provider_settings import choice, number
from traffic import Live, STALE_S, Simulated

RANGES = (5, 10, 25, 50)
SWEEP_S, PAGE_S = 4.0, 1.6
OFF, RING, SWEEP = 0x000000, 0x0A4A22, (0x1E9E4A, 0x14702F, 0x0E4F22)
HOME, PICK, TEXT, LABEL, DIM = 0x2E6B4A, 0xFFD75E, 0xF2F6F3, 0x6FC7D9, 0x8A8F95
BLIP = (0x8CFFB0, 0x4CCB74, 0x2E8B4D)

MANIFEST = {
    "schema": "pixelmug.provider.v1",
    "id": "radar.flights",
    "display_name": "Radar flight tracker",
    "version": "0.2.1",
    "data_classification": "public",
    "output": {"kind": "rgb888", "width": 32, "height": 16},
    "input_events": ["radar.pick", "radar.nearest", "radar.closer", "radar.wider"],
    "capabilities": [],
    "default_enabled": False,
    "description": "Aircraft around you on a small radar screen. Not for navigation.",
    "category": "Live information",
    "controls": [
        {"name": "radar.pick", "label": "Another plane", "kind": "button", "data": {}},
        {"name": "radar.nearest", "label": "Nearest plane", "kind": "button", "data": {}},
        {"name": "radar.closer", "label": "Zoom in", "kind": "button", "data": {}},
        {"name": "radar.wider", "label": "Zoom out", "kind": "button", "data": {}},
    ],
    # PMC shows these on Radar's card. The values stay in Radar's own data folder.
    "settings": [
        choice("source", "Aircraft", [("simulated", "Made-up aircraft"), ("live", "Live aircraft near you")],
               help="Live aircraft come from adsb.lol and need your place."),
        number("latitude", "Latitude", minimum=-90, maximum=90, decimals=2,
               help="Two decimal places, about 1 km. Sent to adsb.lol only while Radar is open."),
        number("longitude", "Longitude", minimum=-180, maximum=180, decimals=2),
    ],
}

# Original 3x5 letters and digits, one row per number, three bits per row.
FONT = dict(zip("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ-", (
    (7, 5, 5, 5, 7), (2, 6, 2, 2, 7), (7, 1, 7, 4, 7), (7, 1, 3, 1, 7), (5, 5, 7, 1, 1), (7, 4, 7, 1, 7), (7, 4, 7, 5, 7),
    (7, 1, 2, 2, 2), (7, 5, 7, 5, 7), (7, 5, 7, 1, 7), (2, 5, 7, 5, 5), (6, 5, 6, 5, 6), (3, 4, 4, 4, 3), (6, 5, 5, 5, 6),
    (7, 4, 6, 4, 7), (7, 4, 6, 4, 4), (3, 4, 5, 5, 3), (5, 5, 7, 5, 5), (7, 2, 2, 2, 7), (1, 1, 1, 5, 2), (5, 5, 6, 5, 5),
    (4, 4, 4, 4, 7), (5, 7, 7, 5, 5), (6, 5, 5, 5, 5), (2, 5, 5, 5, 2), (6, 5, 6, 4, 4), (2, 5, 5, 6, 3), (6, 5, 6, 5, 5),
    (3, 4, 2, 1, 6), (7, 2, 2, 2, 2), (5, 5, 5, 5, 7), (5, 5, 5, 5, 2), (5, 5, 7, 7, 5), (5, 5, 2, 5, 5), (5, 5, 2, 2, 2),
    (7, 1, 2, 4, 7), (0, 0, 7, 0, 0))))


def write(pixels, text, y, color):
    """Up to four characters, centered in the right half of the screen."""
    text = text[:4]
    left = 17 + (15 - (len(text) * 4 - 1)) // 2
    for position, char in enumerate(text):
        for row, bits in enumerate(FONT.get(char, (0,) * 5)):
            for column in range(3):
                if bits >> (2 - column) & 1:
                    pixels[(y + row) * 32 + left + position * 4 + column] = color


def feet(altitude):
    """2500 stays 2500; 35000 becomes 35K."""
    altitude = max(0, round(altitude / 100) * 100)
    return str(altitude) if altitude < 10000 else "%dK" % round(altitude / 1000)


def halves(name):
    """UAL1310 becomes UAL and 1310, so a callsign fits on two short lines."""
    letters = re.match(r"[A-Z]{1,4}(?=\d)", name)
    cut = letters.end() if letters else min(4, (len(name) + 1) // 2)
    return name[:cut], name[cut:cut + 4]


class RadarProvider:
    def __init__(self, source=None, clock=time.monotonic):
        self._fixed = source is not None  # Tests choose the source themselves.
        self._source = source or Simulated()
        self._wants_live = False
        self._clock = clock
        self._manifest = deepcopy(MANIFEST)
        self._session = None
        self._reset()

    def apply_settings(self, values):
        """Called by the SDK at start and whenever the owner saves Radar's settings in PMC."""
        if self._fixed:
            return
        latitude, longitude = values["latitude"], values["longitude"]
        self._wants_live = values["source"] == "live"
        place = (latitude, longitude) if self._wants_live and None not in (latitude, longitude) else None
        current = (self._source.latitude, self._source.longitude) if self._source.live else None
        if place == current:
            return
        self._source.stop()
        self._source = Live(*place) if place else Simulated()
        if self._session is not None:
            self._source.start()

    def _reset(self):
        self._sequence, self._range, self._picked, self._began = 0, 2, None, 0.0

    def get_manifest(self):
        return deepcopy(self._manifest)

    def start(self, context):
        if self._session is not None:
            raise RuntimeError("radar already active")
        if (type(context) is not dict or set(context) != {"session_id", "surface"}
                or type(context["session_id"]) is not str
                or re.fullmatch(r"[0-9a-f]{32}", context["session_id"]) is None
                or context["surface"] != MANIFEST["output"]):
            raise ValueError("invalid radar context")
        self._reset()
        self._session, self._began = context["session_id"], self._clock()
        self._source.start()

    def _view(self):
        planes, age = self._source.read()
        reach = RANGES[self._range]
        near = sorted((p for p in planes or () if math.hypot(p["x"], p["y"]) <= reach),
                      key=lambda p: math.hypot(p["x"], p["y"]))
        picked = next((p for p in near if p["name"] == self._picked), near[0] if near else None)
        return planes, age, reach, near, picked

    def _draw(self, near, picked, reach, elapsed, dim, waiting):
        pixels, sweep = [OFF] * 512, elapsed / SWEEP_S % 1.0
        for y in range(16):
            for x in range(16):
                dx, dy = x - 7.5, 7.5 - y
                radius = math.hypot(dx, dy)
                if radius > 8:
                    continue
                behind = (sweep - math.atan2(dx, dy) / math.tau) % 1.0  # 0 is on the sweep line.
                color = OFF
                if behind < 0.12:
                    color = SWEEP[int(behind / 0.04)]
                if radius > 7:
                    color = color or RING
                pixels[y * 32 + x] = color
        for x, y in ((7, 7), (8, 7), (7, 8), (8, 8)):
            pixels[y * 32 + x] = HOME
        for plane in reversed(near):
            px = max(0, min(15, round(7.5 + plane["x"] / reach * 7)))
            py = max(0, min(15, round(7.5 - plane["y"] / reach * 7)))
            behind = (sweep - math.atan2(plane["x"], plane["y"]) / math.tau) % 1.0
            # Like a real scope, a plane is brightest just after the sweep passes it.
            pixels[py * 32 + px] = PICK if plane is picked else BLIP[min(2, int(behind * 3))]
        if picked is None:
            write(pixels, "WAIT" if waiting else "NO", 1, LABEL)
            write(pixels, "" if waiting else "JETS", 9, DIM)
            return pixels
        first, second = halves(picked["name"])
        distance = math.hypot(picked["x"], picked["y"])
        pages = ((first, second), ("FT", feet(picked["altitude"])),
                 ("KTS", str(round(picked["speed"]))), ("MI", str(round(distance * 1.151))))
        top, bottom = pages[int(elapsed / PAGE_S) % len(pages)]
        write(pixels, top, 1, LABEL)
        write(pixels, bottom, 9, DIM if dim else TEXT)
        return pixels

    def update(self, now_ms):
        if self._session is None:
            raise RuntimeError("radar is inactive")
        if type(now_ms) is not int or not 0 <= now_ms <= 2 ** 53 - 3001:
            raise ValueError("invalid radar clock")
        self._sequence += 1
        planes, age, reach, near, picked = self._view()
        state = "no-data" if planes is None else "stale" if age > STALE_S else "fresh"
        kind = "Live" if self._source.live else "Simulated"
        lines = ["%s traffic within %d nautical miles: %d aircraft." % (kind, reach, len(near))]
        if planes is None:
            lines = ["Waiting for live traffic from adsb.lol."]
        if self._wants_live and not self._source.live:
            lines.insert(0, "For live aircraft, enter your latitude and longitude in Radar's Settings in PMC.")
        for plane in near[:8]:
            lines.append("%s%s  %d ft  %d kt  %.1f nm" % ("> " if plane is picked else "", plane["name"],
                         plane["altitude"], plane["speed"], math.hypot(plane["x"], plane["y"])))
        lines.append("Aircraft data: adsb.lol, ODbL 1.0." if self._source.live else "These are not real flights.")
        lines.append("Not for navigation or safety use.")
        return {
            "schema": "pixelmug.provider-frame.v1",
            "provider_id": MANIFEST["id"],
            "session_id": self._session,
            "sequence": self._sequence,
            "observed_at_ms": now_ms,
            "expires_at_ms": now_ms + 3000,
            "data_classification": "public" if self._source.live else "synthetic",
            "content": {"kind": "rgb888", "width": 32, "height": 16, "pixels": self._draw(
                near, picked, reach, self._clock() - self._began, state != "fresh", planes is None)},
            "status": {"state": state, "summary": "%s: %s" % (kind, "waiting for data" if planes is None else "%d aircraft within %d nm%s"
                       % (len(near), reach, ", showing " + picked["name"] if picked else ""))},
            "text": {"title": "Radar" if self._source.live else "Radar (simulated)", "body": "\n".join(lines)},
        }

    def handle_event(self, event):
        if self._session is None:
            raise RuntimeError("radar is inactive")
        if type(event) is not dict or set(event) != {"name", "data"} or type(event["data"]) is not dict:
            raise ValueError("invalid radar event")
        name, data = event["name"], event["data"]
        if name == "radar.pick" and data == {}:
            _, _, _, near, picked = self._view()
            if near:
                self._picked = near[(near.index(picked) + 1) % len(near)]["name"]
        elif name == "radar.nearest" and data == {}:
            self._picked = None
        elif name in ("radar.closer", "radar.wider") and data == {}:
            self._range = max(0, min(len(RANGES) - 1, self._range + (1 if name == "radar.wider" else -1)))
        else:
            raise ValueError("unsupported radar action")

    def stop(self, reason):
        self._source.stop()
        self._session = None
        self._reset()


def create_provider():
    return RadarProvider()
