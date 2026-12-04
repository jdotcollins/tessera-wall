"""Looks (V). TAKES OVER MOUSE, KEYBOARD AND SCREEN for ~45 seconds.
Run: python tests/looks_test.py     Saves %TEMP%\\tesserawall-look-panel.png for a visual check.

Uses its own settings file (--config) with a shader in the shaders folder beside it: a copy of hookdial's
integration shader, which multiplies the picture by //!PARAM gain (0..2). With real keys and clicks it opens
the panel with V, picks the shader from the list, clicks its slider at a quarter, crashes one player and checks
the restarted one gets the value, resets, picks None and the shader again, and closes with Esc. After each step
it reads every player's glsl-shaders and glsl-shader-opts over IPC, and state.json at the end.
"""
import keyguard  # noqa: F401  (keys go only to Tessera Wall; see tests/keyguard.py)
import ctypes
import json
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
import looks
from ipc import MpvIpc
from twpipes import player_pipe

LOG = os.path.join(tempfile.gettempdir(), "tesserawall.log")
APP = os.path.join(ROOT, "tesserawall.pyw")
V = "av://lavfi:testsrc2=s=1280x720:r=30"
GAIN = """//!PARAM gain
//!DESC Output gain
//!TYPE float
//!MINIMUM 0.0
//!MAXIMUM 2.0
1.0

//!HOOK MAIN
//!BIND HOOKED
//!DESC looks_test gain
vec4 hook() {
    vec4 c = HOOKED_tex(HOOKED_pos);
    return vec4(c.rgb * gain, c.a);
}
"""
user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
user32.GetForegroundWindow.restype = wintypes.HWND
KEYUP = 0x0002
VK = {"v": 0x56, "down": 0x28, "enter": 0x0D, "esc": 0x1B, "space": 0x20, "q": 0x51}


def log_text():
    try:
        return open(LOG, encoding="utf-8", errors="replace").read()
    except FileNotFoundError:
        return ""


def wait_for(pattern, count=1, seconds=8.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = re.findall(pattern, log_text())
        if len(found) >= count:
            return found
        time.sleep(0.1)
    return re.findall(pattern, log_text())


def wait_until(fn, seconds=6.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.1)
    return fn()


def click_at(x, y):
    user32.SetCursorPos(x - 1, y)
    time.sleep(0.05)
    user32.SetCursorPos(x, y)
    time.sleep(0.2)
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    user32.mouse_event(0x0004, 0, 0, 0, 0)
    time.sleep(0.3)


def click(rect):
    x, y, w, h = rect
    click_at(x + w // 2, y + h // 2)


def key(name, pause=0.4):
    user32.keybd_event(VK[name], 0, 0, 0)
    user32.keybd_event(VK[name], 0, KEYUP, 0)
    time.sleep(pause)


def layout():
    line = re.findall(r"look panel layout: (.*)", log_text())[-1]
    return {k: tuple(map(int, v.split(","))) for k, v in (item.rsplit("=", 1) for item in line.split())}


def player_pid(wall_pid, n):
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          f"Get-CimInstance Win32_Process -Filter \"ParentProcessId={wall_pid} and Name='mpv.exe'\" | "
                          "ForEach-Object { \"$($_.ProcessId) $($_.CommandLine)\" }"],
                         capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    for line in out.splitlines():
        if re.search(rf"tesserawall-{wall_pid}-[0-9a-f]+-{n}( |$)", line):
            return int(line.split()[0])
    return None


def crash(pid):
    h = kernel32.OpenProcess(0x0001, False, pid)
    kernel32.TerminateProcess(wintypes.HANDLE(h), 1)
    kernel32.CloseHandle(wintypes.HANDLE(h))


def gain_of(ipc):
    opts = ipc.get("glsl-shader-opts") or {}
    return float(opts["gain/gain"]) if "gain/gain" in opts else None


def pick_from_list(index):
    """Open the shader list and pick entry `index` (0 = None) with the keyboard, as a user could."""
    click(layout()["chooser"])
    time.sleep(0.5)
    for _ in range(index + 1):
        key("down", 0.15)
    key("enter", 0.6)


def main():
    print("WARNING: this test controls mouse, keyboard and screen for ~75 seconds.")
    sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    home = tempfile.mkdtemp(prefix="tesserawall-looks-")
    cfg = os.path.join(home, "config.toml")
    open(cfg, "w", encoding="utf-8").close()
    shader = os.path.join(home, "shaders", "gain.glsl")
    os.makedirs(os.path.dirname(shader))
    with open(shader, "w", encoding="utf-8") as f:
        f.write(GAIN)
    listed = looks.list_shaders(looks.shader_folders(cfg))
    gain_entry = 1 + [p for _, p in listed].index(shader)      # entry 0 is None
    orig = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(orig))
    r = {}
    code = None
    wall = subprocess.Popen([sys.executable, APP, "--exit-after", "70", "--config", cfg, V, V, V, V],
                            env=dict(os.environ, TESSERAWALL_NO_DIALOGS="1"))
    try:
        time.sleep(3.5)
        ipc = {n: MpvIpc(player_pipe(wall.pid, n), timeout=3) for n in (1, 2, 3, 4)}
        r["hookdial_loaded"] = wait_until(lambda: all(c.get("user-data/hookdial/api_version") == 1
                                                      for c in ipc.values()))
        r["no_shader_at_start"] = all(not c.get("glsl-shaders") for c in ipc.values())
        click_at(sw // 4, sh // 4)                              # the wall has the keys
        time.sleep(0.5)

        key("v")
        r["v_opens"] = bool(wait_for(r"look panel shown"))
        time.sleep(0.4)
        wait_for(r"look panel layout: chooser=[1-9]")
        pick_from_list(gain_entry)
        chosen_at = time.monotonic()
        r["shader_on_every_player"] = wait_until(lambda: all(
            [os.path.normcase(p) for p in (c.get("glsl-shaders") or [])] == [os.path.normcase(shader)]
            for c in ipc.values()))
        r["panel_built"] = bool(wait_for(r"look panel: gain, 1 slider\(s\)"))
        time.sleep(0.5)
        x, y, w, h = layout()["slider:gain"]
        unit = int(re.findall(r"look panel text unit (\d+)", log_text())[-1])
        pad = unit // 2
        click_at(x + pad + round((w - 2 * pad) / 4), y + h // 2)   # a quarter of 0..2: 0.5
        r["slider_on_every_player"] = wait_until(lambda: all(
            (g := gain_of(c)) is not None and abs(g - 0.5) <= 0.04 for c in ipc.values()))
        r["gains"] = [gain_of(c) for c in ipc.values()]
        out = os.path.join(tempfile.gettempdir(), "tesserawall-look-panel.png")
        x0, y0 = layout()["chooser"][0] - 420, layout()["chooser"][1] - 160
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"Add-Type -AssemblyName System.Drawing;$bmp=New-Object System.Drawing.Bitmap 1000,600;"
                        f"$g=[System.Drawing.Graphics]::FromImage($bmp);$g.CopyFromScreen({max(0, x0)},{max(0, y0)},0,0,"
                        f"$bmp.Size);$bmp.Save('{out}')"], creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)

        key("space")                                            # typed in the panel: must not pause the wall
        r["no_pause_from_panel"] = [c.get("pause") for c in ipc.values()] == [False] * 4

        # A crash within Wall.LOOK_FRESH_S (30 s) of choosing a look switches it off (a shader too heavy for the
        # card: look_crashed, unit-tested in test_looks.py). This checks the ordinary case, a later crash.
        time.sleep(max(0.0, 31 - (time.monotonic() - chosen_at)))
        crash(player_pid(wall.pid, 2))                          # a crash restart gets the look back
        restarted = wait_for(r"tile restarted \(mpv exited with 1\) at [\d.]+s pipe=\S+-(\d+):", 1, 10)
        r["restarted"] = bool(restarted)
        if restarted:
            new = MpvIpc(player_pipe(wall.pid, int(restarted[-1])), timeout=5)
            r["restart_keeps_look"] = wait_until(lambda: (g := gain_of(new)) is not None and abs(g - 0.5) <= 0.04,
                                                 10)
            ipc[2] = new

        click(layout()["reset"])
        r["reset_on_every_player"] = wait_until(lambda: all(gain_of(c) is None for c in ipc.values()))

        pick_from_list(0)                                       # None
        r["none_clears"] = wait_until(lambda: all(not c.get("glsl-shaders") for c in ipc.values()))
        pick_from_list(gain_entry)                              # and back
        r["back_on"] = wait_until(lambda: all(c.get("glsl-shaders") for c in ipc.values()))
        wait_for(r"look panel: gain, 1 slider\(s\)", 2)
        time.sleep(0.6)
        x, y, w, h = layout()["slider:gain"]
        click_at(x + pad + round((w - 2 * pad) * 3 / 4), y + h // 2)   # 1.5, then quit at once: must be saved

        key("esc", 0.15)
        r["esc_closes"] = bool(wait_for(r"look panel hidden")) and wall.poll() is None
        r["look_stays"] = all(c.get("glsl-shaders") for c in ipc.values())
        key("q", 0.1)                                           # well within the 500 ms the save waits
        code = wall.wait(30)
    finally:
        user32.SetCursorPos(orig.x, orig.y)
        if wall.poll() is None:
            wall.kill()
    try:
        r["state_look"] = json.load(open(os.path.join(home, "state.json"), encoding="utf-8")).get("look")
    except (OSError, ValueError) as e:
        r["state_look"] = f"unreadable: {e}"
    for k, v in r.items():
        print(f"{k:24} {v}")
    log = log_text()
    assert code == 0 and "callback error" not in log and "Traceback" not in log
    assert r["hookdial_loaded"] and r["no_shader_at_start"]
    assert r["v_opens"] and r["shader_on_every_player"] and r["panel_built"]
    assert r["slider_on_every_player"], "the slider should reach every player"
    assert r["no_pause_from_panel"], "keys typed in the panel must not reach the wall"
    assert r["restarted"] and r["restart_keeps_look"], "a restarted player should get the look's values"
    assert r["reset_on_every_player"] and r["none_clears"] and r["back_on"]
    assert r["esc_closes"] and r["look_stays"]
    assert os.path.normcase(r["state_look"]["shader"]) == os.path.normcase(shader)
    saved = next(iter(r["state_look"]["values"].values()), {}).get("gain")
    assert saved is not None and abs(saved - 1.5) <= 0.04, "a value set just before quitting must be saved"
    print("LOOKS TEST PASSED")


if __name__ == "__main__":
    main()
