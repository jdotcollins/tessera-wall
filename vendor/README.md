# Vendored code

## hookdial/

[hookdial](https://github.com/jdotcollins/mpv-hookdial) v0.1.2, MIT (`hookdial/LICENSE`), unmodified. It is
the mpv script every player loads for the Look panel (`looks.py`, `look_panel.py`); Tessera Wall talks to it
through its API (api_version 1, `docs/api.md` in that repository).

To update: unzip `hookdial-<version>.zip` from hookdial's releases over `vendor/hookdial/`, set
`$HookdialVersion` in `build.ps1`, check that `looks.API_VERSION` still matches the release's `api_version`,
and run `python test_looks.py`.
