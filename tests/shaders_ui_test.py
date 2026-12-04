"""Get more shaders, end to end, with real clicks and keys. TAKES OVER MOUSE, KEYBOARD AND SCREEN for ~2 minutes
when run on this PC; tests\\sandbox\\ui_run.ps1 runs it inside Windows Sandbox instead, where it touches
nothing outside the Sandbox window. NEEDS INTERNET (downloads a shader and streams a preview from GitHub).

Uses its own settings file (--config, with its own log_path) and two generated test videos. Steps, each checked
through the log, the files and state.json, with a screenshot after each in --out:
  1. V, the shader list, "Get more shaders…": the window opens, with Install, Preview and Done positions logged.
  2. Install the first shader that has a preview: the file and its .licence.txt appear, the button says Remove.
  3. Preview: mpv opens the clip from hookdial's release.
  4. Remove: both files go. Install again, Done.
  5. The shader is in the Look panel's list and goes on the wall.
  6. With a problem record for it, choosing it asks first: Cancel keeps the look off, "Use it" puts it on.
  7. The app is killed while the look is on; at the next start it holds the look back and asks; "Turn it back
     on" restores it. A clean quit (q) then clears the in-use note.
Run: python tests/shaders_ui_test.py [--out DIR] [--mpv PATH]
"""
import keyguard  # noqa: F401  (keys go only to Tessera Wall; see tests/keyguard.py)
import argparse
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes

ctypes.windll.shcore.SetProcessDpiAwareness(2)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import looks                       # noqa: E402
import shader_downloads as D       # noqa: E402

APP = os.path.join(ROOT, "tesserawall.pyw")
V = "av://lavfi:testsrc2=s=640x360:r=30"
user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
KEYUP = 0x0002
VK = {"v": 0x56, "down": 0x28, "enter": 0x0D, "esc": 0x1B, "q": 0x51}
NOW = {"log": "", "mark": 0}       # the app's log (its own, from the settings file) and where this step began


def log_text(since_mark=True):
    try:
        text = open(NOW["log"], encoding="utf-8", errors="replace").read()
    except FileNotFoundError:
        return ""
    return text[NOW["mark"]:] if since_mark else text


def mark():
    NOW["mark"] = len(log_text(False))


def wait_for(pattern, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = re.findall(pattern, log_text())
        if found:
            return found
        time.sleep(0.1)
    return []


def click_at(x, y):
    user32.SetCursorPos(x - 1, y)
    time.sleep(0.05)
    user32.SetCursorPos(x, y)
    time.sleep(0.2)
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    user32.mouse_event(0x0004, 0, 0, 0, 0)
    time.sleep(0.4)


def click(rect):
    x, y, w, h = rect
    click_at(x + w // 2, y + h // 2)


def key(name, pause=0.3):
    user32.keybd_event(VK[name], 0, 0, 0)
    user32.keybd_event(VK[name], 0, KEYUP, 0)
    time.sleep(pause)


def layout(kind):
    """The last logged positions of one window: {"key": (x, y, w, h)}."""
    lines = re.findall(rf"{kind} layout: (.*)", log_text(False))
    if not lines:
        return {}
    return {k: tuple(map(int, v.split(","))) for k, v in (i.rsplit("=", 1) for i in lines[-1].split())}


def shot(out, name):
    path = os.path.join(out, name + ".png")
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
                    "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds;"
                    "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
                    "$g=[System.Drawing.Graphics]::FromImage($bmp);$g.CopyFromScreen(0,0,0,0,$bmp.Size);"
                    f"$bmp.Save('{path}')"], creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)


def children(pid, name="mpv.exe"):
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          f"Get-CimInstance Win32_Process -Filter \"ParentProcessId={pid} and Name='{name}'\" | "
                          "ForEach-Object { \"$($_.ProcessId) $($_.CommandLine)\" }"],
                         capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    return [(int(line.split()[0]), line) for line in out.splitlines() if line.strip()]


def kill(pid):
    h = kernel32.OpenProcess(0x0001, False, pid)
    kernel32.TerminateProcess(wintypes.HANDLE(h), 1)
    kernel32.CloseHandle(wintypes.HANDLE(h))


def start(cfg, out, run):
    """Start the wall; its log starts afresh (the previous run's is kept in --out)."""
    if os.path.exists(NOW["log"]):
        shutil.copy(NOW["log"], os.path.join(out, f"tesserawall-run{run - 1}.log"))
        os.remove(NOW["log"])
    NOW["mark"] = 0
    return subprocess.Popen([sys.executable, APP, "--exit-after", "300", "--config", cfg, V, V],
                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
                                     TESSERAWALL_MPV_LOG_DIR=os.path.join(out, "mpv-logs")))


def list_index(cfg, path=None):
    """Position in the Look panel's list: of `path`, or of "Get more shaders…" (0 = None)."""
    listed = [p for _, p in looks.list_shaders(looks.shader_folders(cfg))]
    if path is None:
        return 1 + len(listed)
    return 1 + [os.path.normcase(p) for p in listed].index(os.path.normcase(path))


def pick_from_list(index):
    """Open the Look panel's shader list and pick entry `index` (0 = None) with the keyboard."""
    click(layout("look panel")["chooser"])
    time.sleep(0.5)
    for _ in range(index + 1):
        key("down", 0.15)
    key("enter", 0.6)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(tempfile.gettempdir(), "tesserawall-shaders-ui"))
    ap.add_argument("--mpv", default="")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    print("WARNING: this test controls mouse, keyboard and screen for ~2 minutes.")
    sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    home = tempfile.mkdtemp(prefix="tesserawall-shaders-")
    cfg = os.path.join(home, "config.toml")
    NOW["log"] = os.path.join(home, "tesserawall.log")
    with open(cfg, "w", encoding="utf-8") as f:
        f.write("update_check = false\n")
        f.write(f"log_path = '{NOW['log']}'\n")
        if a.mpv:
            f.write(f"mpv_path = '{a.mpv}'\n")
    folder = D.shaders_folder(cfg)
    orig = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(orig))
    r, wall = {}, None
    try:
        wall = start(cfg, a.out, 1)
        r["wall_started"] = len(wait_for(r"aspect known", 30)) > 0
        time.sleep(1.5)
        click_at(sw // 4, sh // 4)                                       # the wall has the keys

        # 1. the window
        key("v")
        r["panel_opened"] = bool(wait_for(r"look panel layout: chooser=[1-9]"))
        mark()
        pick_from_list(list_index(cfg))                                  # Get more shaders…
        r["window_opened"] = bool(wait_for(r"shaders window shown: 26 shader"))
        r["window_layout"] = bool(wait_for(r"shaders window layout: done=\d+"))
        time.sleep(0.6)
        shot(a.out, "1-window")
        lay = layout("shaders window")
        name = next(k.split(":", 1)[1] for k in lay if k.startswith("wall:"))
        r["shader"] = name

        # 2. install
        mark()
        click(lay["action:" + name])
        r["install_logged"] = bool(wait_for(r"shader installed: ", 90))
        r["installed_files"] = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
        r["licence_written"] = os.path.exists(os.path.join(folder, D.notice_name(name)))
        r["recorded"] = name in D.installed(cfg)
        time.sleep(0.6)
        shot(a.out, "2-installed")

        # 3. preview
        mark()
        click(layout("shaders window")["wall:" + name])
        r["preview_logged"] = bool(wait_for(r"shader preview \(wall\): https://github.com/jdotcollins/mpv-hookdial/"))
        r["preview_downloaded_and_playing"] = bool(wait_for(r"shader preview playing: .*\.wall\.mp4", 60))
        time.sleep(4)
        shot(a.out, "3-preview")
        previews = [p for p, line in children(wall.pid) if "preview)" in line]
        r["preview_player"] = len(previews) == 1
        for p in previews:
            kill(p)
        time.sleep(0.5)

        # 4. remove, install again, Done
        mark()
        click(layout("shaders window")["action:" + name])
        r["remove_logged"] = bool(wait_for(r"shader removed: "))
        r["files_after_remove"] = sorted(os.listdir(folder))
        r["remove_left_nothing"] = r["files_after_remove"] == []
        mark()
        click(layout("shaders window")["action:" + name])
        r["reinstalled"] = bool(wait_for(r"shader installed: ", 90))
        click(layout("shaders window")["done"])
        time.sleep(0.6)

        # 5. on the wall
        path = looks.norm_path(os.path.join(folder, name))
        mark()
        pick_from_list(list_index(cfg, path))
        r["look_on"] = bool(wait_for(re.escape(f"look: {path}")))
        time.sleep(1.0)
        shot(a.out, "5-look-on")

        # 6. a problem record: asks first
        problems = {looks.file_sha256(path): {"name": looks.shader_name(path), "what": "went black",
                                              "date": time.strftime("%Y-%m-%d")}}
        looks.write_state(cfg, look_problems=problems)
        mark()
        pick_from_list(0)
        r["look_off_again"] = bool(wait_for(r"look: none"))
        mark()
        pick_from_list(list_index(cfg, path))
        r["confirm_shown"] = bool(wait_for(r"confirm dialog layout: ok=\d+"))
        time.sleep(0.4)
        shot(a.out, "6-confirm")
        click(layout("confirm dialog")["cancel"])
        r["cancel_kept_off"] = bool(wait_for(r"problem record .*: not used")) and not wait_for(r"look: [A-Z]", 1)
        mark()
        pick_from_list(list_index(cfg, path))
        wait_for(r"confirm dialog layout: ok=\d+")
        time.sleep(0.4)
        click(layout("confirm dialog")["ok"])
        r["use_it_puts_it_on"] = bool(wait_for(r"problem record .*: used")) and \
            bool(wait_for(re.escape(f"look: {path}")))

        # 7. unclean exit, then a clean one
        time.sleep(1.0)
        r["note_while_on"] = looks.read_state(cfg).get("look_in_use") == path
        players = [p for p, _ in children(wall.pid)]
        kill(wall.pid)
        for p in players:
            kill(p)
        wall.wait(10)
        wall = start(cfg, a.out, 2)
        r["held_back"] = bool(wait_for(r"look held back", 30))
        r["offer_shown"] = bool(wait_for(r"confirm dialog layout: ok=\d+", 30))
        time.sleep(0.4)
        shot(a.out, "7-held-back")
        click(layout("confirm dialog")["ok"])
        r["turned_back_on"] = bool(wait_for(r"held-back look .*: turned back on")) and \
            bool(wait_for(re.escape(f"look: {path}")))
        time.sleep(1.0)
        click_at(sw // 4, sh // 4)
        key("q")
        wall.wait(15)
        r["clean_quit_clears_note"] = looks.read_state(cfg).get("look_in_use") == ""
    except Exception as e:                                               # report what got done, and why it stopped
        r["error"] = f"{type(e).__name__}: {e}"
    finally:
        if wall and wall.poll() is None:
            for p, _ in children(wall.pid):
                kill(p)
            kill(wall.pid)
        user32.SetCursorPos(orig.x, orig.y)
        if os.path.exists(NOW["log"]):
            shutil.copy(NOW["log"], os.path.join(a.out, "tesserawall-last.log"))
    checks = {k: v for k, v in r.items() if isinstance(v, bool)}
    failed = [k for k, v in checks.items() if not v] + (["error"] if "error" in r else [])
    report = {"passed": not failed, "failed": failed, "results": r}
    with open(os.path.join(a.out, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)
    print(json.dumps(report, indent=1))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
