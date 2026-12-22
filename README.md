# Radar for PixelMug Companion

Aircraft around you on a small radar screen, made for the PixelMug's 32×16 display.

![Radar in the browser preview, with simulated aircraft](docs/preview.png)

The left half is the radar, with you at the center and north at the top. The right half describes the yellow aircraft: callsign, altitude in feet, speed in knots and distance in miles.

> **Not for navigation or safety use.** This is an early, independent project, not an official PixelMug product.

## Try it

You need Python 3.10 or newer on Linux or macOS. There is nothing else to install, and you don't need a mug.

```bash
git clone https://github.com/nwags/pixelmug-radar.git
cd pixelmug-radar
python3 preview.py
```

It starts with **made-up** aircraft named SIM101, SIM202 and so on.

| Button, tap or voice | What it does |
| --- | --- |
| **Another plane** (also a tap) | Describes the next aircraft, nearest first |
| **Nearest plane** | Returns to the closest one |
| **Zoom in**, **Zoom out** | 5, 10, 25 or 50 nautical miles |

## See real aircraft

In PMC, select **Settings** on Radar's card, choose **Live aircraft near you** and enter your latitude and longitude. City-level coordinates are enough; two decimal places is about a kilometer.

Without PMC, set the same values for the preview:

```bash
python3 preview.py --set source=live --set latitude=51.47 --set longitude=-0.45
```

Go back to made-up aircraft with `--set source=simulated`, or choose **Made-up aircraft** in PMC.

## Live data and privacy

- **Sharing a picture or video of live radar can show roughly where you are**, because anyone can look up the callsigns. Use simulated aircraft for anything you post.
- The place has two decimal places, about a kilometer. It is kept in `settings.json` in the app's own data folder (on Linux, `~/.local/share/pixelmug/data/radar.flights/`), readable only by you. PMC keeps no copy, and the place is never shown on the mug or in the preview.
- While the radar is open, the rounded place goes to [adsb.lol](https://www.adsb.lol) every 15 seconds. Like any website, it also sees your internet address. Nothing is requested while the radar is closed.
- adsb.lol is a free community service and needs no account today. Its authors say an API key may be needed later. If it asks the app to slow down, the app waits five minutes.
- Aircraft data comes from adsb.lol under the [Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/). Keep that credit if you share the data.
- Between updates, each aircraft is moved along its last direction. Data older than 45 seconds is dimmed, and after 90 seconds it is removed.

## Use it on a mug

**PixelMug Companion (PMC)** shows apps like this one on the mug and adds touch and voice. It isn't public yet. If you have it, register Radar once, then allow it in PMC under **New apps on this computer**:

```bash
python3 install_app.py --publisher "Your Name"
```

Radar asks for internet access, which it needs only for live aircraft. On Linux, PMC runs it in a sandbox where that is all it gets: it can't read your other files.

To make your own app, start from the [app template](https://github.com/nwags/pixelmug-app-template).

## Check it

```bash
python3 -m unittest discover -s . -p 'test_*.py'
```

The tests don't use the internet. Don't edit `vendor/provider_sdk`; it is shared by all apps.

## License

The code is [MIT](LICENSE). The aircraft data has its own license, described above.
