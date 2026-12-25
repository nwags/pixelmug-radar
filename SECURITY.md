# Trying this example safely

Read the source before running it. The preview, tests and installer execute Python under your account. Use a trusted copy, an ordinary user and a separate test account or disposable environment for third-party edits. Python isolated mode does not sandbox code.

The preview listens on loopback. Keep its URL private, avoid forwarding the port and stop it with Ctrl+C. By default the preview uses temporary settings. Both `--saved-settings` and `--set` opt in to the app's normal profile. Settings can include a location. Keep credentials and private data out of the example, screenshots, app folder, Git and issue reports.

The SDK verifier compares six sources to the bundled pin. It detects accidental changes. Someone able to replace the archive can also change its verifier. Check the download against a digest from a trusted source.

Registration writes a descriptor. PMC checks the descriptor and manifest before launching the app. The publisher name is self-reported. Approval does not authenticate the source or cover every Python file. Review updates even if PMC does not ask again. Linux isolation for PMC-launched apps depends on the host and bubblewrap. Leave network permission off unless necessary.

## Reporting a problem

Use the repository's Security tab to report privately if enabled. Otherwise contact the maintainer privately before disclosing details. Include the app version, SDK pin version, platform and minimal steps with synthetic data. Omit tokens, connection files, message contents, personal locations and device identifiers.
