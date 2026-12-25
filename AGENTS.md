# Instructions for AI coding assistants

- This repository is one app. Keep its logic, data and drawing here. PMC shows any app through the same
  manifest, picture and buttons, so never ask for a change to PMC to make this app work.
- Do not edit `vendor/provider_sdk`. `verify_sdk.py` refuses changed files.
- Use a unique app ID before registering a copy. After changing the manifest, run `python3 write_manifest.py`, `python3 check_voice.py` and the tests:
  `python3 -m unittest discover -s . -p 'test_*.py'`.
- `install_app.py` registers the app with PMC; PMC starts it with `launch_provider.py --pipe`. Keep files the app
  writes in `app_descriptor.data_folder(app_id)`: on Linux it is the only folder the sandbox lets it write.
- Use `python3 preview.py` to see the result. Working in the preview is not proof that it works on a mug.
- `data_classification` must be true: `public` for real public information, `synthetic` for made-up data.
  A `public` app may label individual pictures `synthetic` when it shows made-up data. Private, health or
  account data is not supported.
- The manifest never changes at run time: PMC compares it with the version the owner allowed. Anything the
  owner chooses, such as a place, is a setting declared with `provider_settings` and received in
  `apply_settings(values)`. Settings are not for passwords or keys.
- Never commit connection files, keys, tokens or logs. Keep license notices with any code you adapt.
