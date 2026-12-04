"""Unit tests for the high-contrast palette in ui.py. Each case imports ui in a fresh Python, because the
palette is chosen once, at import. Run: python test_contrast.py"""
import _root  # noqa: F401  (first: puts the app's folder on sys.path)
import os
import subprocess
import sys

HERE = _root.ROOT                               # the app's folder (subprocesses import from it)
NIGHT_SKY = "#000000,#FFFFFF,#8EE3F0,#263B50,#A6A6A6,#75E9FC"   # window, text, highlight, on it, disabled, link
NAMES = ("HIGH_CONTRAST", "BG", "CARD", "WELL", "CARD_HOT", "FG", "DIM", "TITLE", "EDGE", "CTL_EDGE", "TRACK",
         "ACCENT", "HOT", "DANGER", "ON_ACCENT", "ON_HOT", "KNOB_DARK", "FAINT")


def palette(theme=None) -> dict:
    env = {k: v for k, v in os.environ.items() if k != "TESSERAWALL_TEST_HIGH_CONTRAST"}
    if theme:
        env["TESSERAWALL_TEST_HIGH_CONTRAST"] = theme
    code = "import ui; print(repr({n: getattr(ui, n) for n in %r}))" % (NAMES,)
    out = subprocess.run([sys.executable, "-c", code], cwd=HERE, env=env, capture_output=True, text=True,
                         check=True).stdout
    return eval(out.strip().splitlines()[-1])


def test_normal_palette_is_unchanged():
    p = palette()
    if p["HIGH_CONTRAST"]:          # this PC has a contrast theme on: the normal palette can't be seen here
        print("skipped: a contrast theme is on")
        return
    assert (p["BG"], p["FG"], p["ACCENT"], p["HOT"]) == ("#141115", "#E8E5E8", "#FFB547", "#312933")
    assert p["CTL_EDGE"] == "#352F36" and p["ON_HOT"] == p["FG"] and p["CARD_HOT"] == p["HOT"]


def test_contrast_theme_colours():
    p = palette(NIGHT_SKY)
    assert p["HIGH_CONTRAST"] is True
    assert {p[n] for n in ("BG", "CARD", "WELL", "CARD_HOT")} == {"#000000"}          # one background
    assert {p[n] for n in ("FG", "DIM", "TITLE", "EDGE", "CTL_EDGE", "TRACK")} == {"#FFFFFF"}  # text, outlines
    assert {p[n] for n in ("ACCENT", "HOT", "DANGER")} == {"#8EE3F0"}
    assert {p[n] for n in ("ON_ACCENT", "ON_HOT", "KNOB_DARK")} == {"#263B50"}
    assert p["FAINT"] == "#A6A6A6"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
