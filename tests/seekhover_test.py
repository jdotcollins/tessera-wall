"""Batch 3: the time under the pointer on the seek bar.

TAKES OVER THE MOUSE AND SCREEN for ~20 seconds. Run: python tests/seekhover_test.py
Reads the wall's log, not screen pixels, so it also works with the monitor off (the label itself is drawn
by mpv and only checked by eye; see docs/DEVELOPMENT.md). Uses generated clips; no network.

  1. the pointer on a paused video's seek zone at 25 % and 75 % logs the time there (about a quarter and
     three quarters of the clip), at the pointer's x
  2. near the right edge it still logs a time (the label is kept inside the tile)
  3. moving off the zone logs that the hover time is gone, and clean mode (I) does not show it
  4. pressing on the zone still seeks to where the label said
"""
import keyguard  # noqa: F401  (keys go only to Tessera Wall; see tests/keyguard.py)
import ctypes
import os
import re
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes

ctypes.windll.shcore.SetProcessDpiAwareness(2)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ipc import MpvIpc  # noqa: E402
from twpipes import player_pipe

LOG = os.path.join(tempfile.gettempdir(), "tesserawall.log")
APP = os.path.join(ROOT, "tesserawall.pyw")
user32 = ctypes.windll.user32
LENGTH, ZONE = 40, 28
VK = {"Shift": 0x10, "Space": 0x20, "I": 0x49}


def make_clip(path, seconds=LENGTH, fps=10, w=320, h=180):
    with open(path, "wb") as f:
        f.write(f"YUV4MPEG2 W{w} H{h} F{fps}:1 Ip A1:1 C420jpeg\n".encode())
        chroma = bytes([128]) * (w * h // 2)
        for i in range(seconds * fps):
            bar = w * i // (seconds * fps)
            f.write(b"FRAME\n" + (bytes([235]) * bar + bytes([60]) * (w - bar)) * h + chroma)


def log_text():
    try:
        return open(LOG, encoding="utf-8", errors="replace").read()
    except OSError:
        return ""


def wait_for(pattern, seconds=4.0, after=0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        m = re.search(pattern, log_text()[after:])
        if m:
            return m
        time.sleep(0.1)
    return None


def press(*names, pause=0.5):
    for n in names:
        user32.keybd_event(VK[n], 0, 0, 0)
    for n in reversed(names):
        user32.keybd_event(VK[n], 0, 2, 0)
    time.sleep(pause)


def move(x, y, settle=0.4):
    user32.SetCursorPos(x - 1, y)
    time.sleep(0.05)
    user32.SetCursorPos(x, y)
    time.sleep(settle)


def seconds_of(text):
    m, s = text.split(":")[-2:]
    return int(m) * 60 + int(s)


def last_rect(i):
    return eval(re.findall(r"rects=(\[.*?\]) panscan", log_text())[-1])[i]


def main():
    print("WARNING: this test controls mouse and screen for ~20 seconds.")
    folder = tempfile.mkdtemp(prefix="tesserawall-seekhover-")
    clips = [os.path.join(folder, f"clip {i}.y4m") for i in range(2)]
    for c in clips:
        make_clip(c)
    conf = os.path.join(folder, "config.toml")
    with open(conf, "w") as f:
        f.write(f'layout_mode = "flat"\nshow_help_hint = false\nseekbar_zone = {ZONE}\nwhen_finished = "loop"\n')
    if os.path.exists(LOG):
        os.remove(LOG)
    sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    orig = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(orig))
    move(sw // 2, sh // 2)
    r, ipc = {}, None
    wall = subprocess.Popen([sys.executable, APP, "--exit-after", "45", "--config", conf, *clips])
    try:
        assert wait_for(r"aspect known", 15) and wait_for(r"relayout", 5), "the wall did not start"
        time.sleep(1.0)
        press("Shift", "Space")                                   # pause all: the times stay put
        x, y, w, h = last_rect(0)
        move(x + w // 2, y + h // 2, 1.0)                          # focus video 0
        x, y, w, h = last_rect(0)
        ipc = MpvIpc(player_pipe(wall.pid, 1), timeout=3)

        for frac in (0.25, 0.75):                                  # 1.
            mark = len(log_text())
            move(x + int(w * frac), y + h - ZONE // 2, 0.2)
            m = wait_for(r"seek bar hover (\S+) at x=(\d+) of (\d+)", 3, mark)
            r[f"hover_{frac}"] = (m.group(1), int(m.group(2)), int(m.group(3))) if m else None

        mark = len(log_text())                                     # 2.
        move(x + w - 3, y + h - ZONE // 2, 0.2)
        m = wait_for(r"seek bar hover (\S+) at x=(\d+)", 3, mark)
        r["hover_edge"] = m.group(1) if m else None

        mark = len(log_text())                                     # 3.
        move(x + w // 2, y + h // 2, 0.2)
        r["off_when_away"] = bool(wait_for(r"seek bar hover off", 3, mark))
        press("I", pause=0.8)                                      # clean mode, then onto the zone
        mark = len(log_text())
        move(x + w // 2, y + h - ZONE // 2, 0.8)
        r["none_in_clean_mode"] = "seek bar hover 0" not in log_text()[mark:] and \
            not re.search(r"seek bar hover \d", log_text()[mark:])
        press("I", pause=0.8)

        mark = len(log_text())                                     # 4.
        move(x + int(w * 0.6), y + h - ZONE // 2, 0.3)
        m = wait_for(r"seek bar hover (\S+) at", 3, mark)
        r["label_before_click"] = m.group(1) if m else None
        user32.mouse_event(0x0002, 0, 0, 0, 0)
        user32.mouse_event(0x0004, 0, 0, 0, 0)
        time.sleep(0.8)
        r["pos_after_click"] = ipc.get("time-pos")
    finally:
        if ipc:
            ipc.close()
        user32.SetCursorPos(orig.x, orig.y)
        wall.kill()

    for k, v in r.items():
        print(f"{k:22} {v}")
    q, t = r["hover_0.25"], r["hover_0.75"]
    assert q and t, "no hover time logged on the seek zone"
    assert abs(seconds_of(q[0]) - LENGTH * 0.25) <= 2 and abs(seconds_of(t[0]) - LENGTH * 0.75) <= 2, \
        "hover times should be about a quarter and three quarters of the clip"
    assert abs(q[1] - q[2] * 0.25) <= 4 and abs(t[1] - t[2] * 0.75) <= 4, "the label should be at the pointer"
    assert r["hover_edge"] and seconds_of(r["hover_edge"]) >= LENGTH - 2, "near the right edge: the end"
    assert r["off_when_away"], "moving off the zone should take the hover time down"
    assert r["none_in_clean_mode"], "clean mode should not show the hover time"
    assert r["label_before_click"] and r["pos_after_click"] is not None
    assert abs(r["pos_after_click"] - seconds_of(r["label_before_click"])) <= 1.5, \
        "a click should seek to the time the label showed"
    print("SEEK-BAR HOVER TEST PASSED")


if __name__ == "__main__":
    main()
