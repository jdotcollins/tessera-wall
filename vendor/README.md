# Vendored code

## hookdial/

[hookdial](https://github.com/jdotcollins/mpv-hookdial) v0.1.3, MIT (`hookdial/LICENSE`), unmodified. It is
the mpv script every player loads for the Look panel (`looks.py`, `look_panel.py`); Tessera Wall talks to it
through its API (api_version 1, `docs/api.md` in that repository).

To update: unzip `hookdial-<version>.zip` from hookdial's releases over `vendor/hookdial/`, set
`$HookdialVersion` in `build.ps1`, check that `looks.API_VERSION` still matches the release's `api_version`,
and run `python tests/unit/test_looks.py`.

## hookdial's shader data (`data/`)

Two files come from hookdial's shader catalogue, unmodified (MIT). hookdial measures and curates them; Tessera
Wall only reads them, so nothing here regenerates them.

| File | Used by | Now |
| --- | --- | --- |
| `data/shader-catalogue.json` | Get more shaders (`shader_downloads.py`) | catalogue 2026.12.02.2 |
| `data/shader-costs.json` | The Look panel's GPU cost line and the cost class in its list (`looks.py`); 228 shaders, found by content | same hookdial commit, 792b3df |

To update, take both from the same hookdial catalogue tag `catalogue-<version>`: `shader-catalogue.json` from
that release, and `catalogue/shader-costs.json` from the tagged commit
(`https://raw.githubusercontent.com/jdotcollins/mpv-hookdial/catalogue-<version>/catalogue/shader-costs.json`).
Then run `python tests/unit/test_shader_downloads.py` (it checks that the two agree) and, with `TESSERAWALL_LIVE=1`,
`python tests/unit/test_catalogue_live.py`.
