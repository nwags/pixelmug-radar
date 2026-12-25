# Radar for PixelMug Companion

Aircraft around you on a small radar screen, made for the PixelMug's 32×16 display.

![Radar in the browser preview, with simulated aircraft](docs/preview.png)

The left half is the radar, with you at the center and north at the top. The right half describes the yellow aircraft: callsign, altitude in feet, speed in knots and distance in miles.

> **Not for navigation or safety use.** This is an early, independent project, not an official PixelMug product.

[Compatibility and upgrades](COMPATIBILITY.md) · [Safe use and reporting](SECURITY.md)

## Try it

This example includes provider SDK 0.11.1. Open a terminal in this app’s folder after downloading the project. Review the Python code before running it. The preview runs under your account.

You need Python 3.10 or newer on Linux or macOS. You can try it without PMC or a mug.

**Command 1**

```bash
python3 -I -B preview.py
```

The default preview ignores saved live settings. Stop it with Ctrl+C. It starts with **made-up** aircraft named SIM101, SIM202 and so on.

| Button, tap or voice | What it does |
| --- | --- |
| **Another plane** (also a tap) | Describes the next aircraft, nearest first |
| **Nearest plane** | Returns to the closest one |
| **Zoom in**, **Zoom out** | 5, 10, 25 or 50 nautical miles |

## See real aircraft

In PMC, select **Settings** on Radar's card, choose **Live aircraft near you** and enter your latitude and longitude. City-level coordinates are enough; two decimal places is about a kilometer.

The command below opts into live data and saves your settings for future runs with your normal profile. The temporary preview above stays separate. Both `--set` and `--saved-settings` opt in to saved settings. Use the example location below to avoid putting a personal location in shell history.

**Command 2**

```bash
python3 -I -B preview.py --set source=live --set latitude=51.47 --set longitude=-0.45
```

Go back to made-up aircraft with `--set source=simulated`, or choose **Made-up aircraft** in PMC.

## Live data and privacy

- **Sharing a picture or video of live radar can show roughly where you are**, because anyone can look up the callsigns. Use simulated aircraft for anything you post.
- The place has two decimal places, about a kilometer. It is kept in `settings.json` in the app's own data folder (on Linux, `~/.local/share/pixelmug/data/radar.flights/`), readable only by you. PMC keeps no copy, and the place is never shown on the mug or in the preview.
- In live mode while the radar is open, the rounded place goes to [adsb.lol](https://www.adsb.lol) every 15 seconds. Like any website, it also sees your internet address. Nothing is requested while the radar is closed.
- adsb.lol is a free community service and needs no account today. Its authors say an API key may be needed later. If it asks the app to slow down, the app waits five minutes.
- Aircraft data comes from adsb.lol under the [Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/). Keep that credit if you share the data.
- Between updates, each aircraft is moved along its last direction. Data older than 45 seconds is dimmed, and after 90 seconds it is removed.

## Use it on a mug

**PixelMug Companion (PMC)** shows apps like this one on the mug and adds touch and voice. It isn't public yet. If you have it, register Radar once, then allow it in PMC under **New apps on this computer**.

**Command 3**

```bash
python3 -I -B install_app.py --publisher "Your Name"
```

Radar asks for internet access, which it needs only for live aircraft. The local preview and setup scripts run under your account.

Remove the registration from this folder with `python3 -I -B install_app.py --remove`.

## Check it

**Command 4**

```bash
python3 -I -B -m unittest discover -s . -p 'test_*.py'
```

The tests don't use the internet. Don't edit `vendor/provider_sdk`; it is shared by all apps.

If registration reports an ID conflict, choose a new ID for a fork or unregister the old copy from its original folder.

## License

Keep the [SDK license](vendor/LICENSE) with the bundled SDK.

The code is [MIT](LICENSE). The aircraft data has its own license, described above.
