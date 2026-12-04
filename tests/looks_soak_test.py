"""Overnight soak for Looks: a 12-video wall with shaders on, changed and tuned for hours.

TAKES OVER THE MOUSE, KEYBOARD AND SCREEN for the whole run (default 420 minutes = 7 hours).
Run: python tests/looks_soak_test.py [--minutes 420] [--heavy PATH ...]
Stop early: press Q on the wall (or Ctrl+C here); the summary is still written.

What it looks for, the slow problems a short test can't see: memory, handles or GDI objects growing in the wall;
memory growing in the players as shaders are swapped and #define copies recompiled (each copy is a new shader
source for mpv and libplacebo); hookdial's shader copies piling up in %TEMP%; players drifting apart (not all on
the same shader and values); frame drops; crash restarts; graphics driver resets (System event 4101).

The run: twelve generated H.264 clips (1080p30, 1080p60, 720p, 360p, made once with mpv and cached in %TEMP%)
with "when finished: next video", so files change on their own. Every 20 s one ordinary viewer action (as in
soak_test.py: point, N, Page Down, + and -, clean mode, help, right-click menu). Every 3 minutes a look cycle
with real keys and mouse: V, pick the next shader from the list, drag sliders back and forth for about 15
seconds, Esc. Once an hour: no look for 5 minutes (does memory come back?), then each --heavy shader for 3
minutes. Every 50 minutes one player is killed, to check that the restarted one gets the look back.

Shaders: two written here (gain: a //!PARAM; soak-tint: #defines only, so every slider move writes a copy),
plus crt-hyllian, CAS, adaptive-sharpen and gizmo-crt from %APPDATA%\\mpv\\shaders when present.

Every 60 s it samples the wall (private bytes, handles, GDI, USER, threads), the players (count, private bytes
total and largest, handles, dedicated GPU memory), GPU 3D load, hookdial copies in %TEMP%, frame drops and
delayed frames (IPC), whether every player shows the same look, crash restarts and resent look commands.
Results go to %TEMP%\\tesserawall-looks-soak-<time>\\: samples.csv, events.txt, summary.txt, the wall's log
and a screenshot every two hours. At the end it compares the first and last half-hour after a 20-minute
warm-up, fits a per-hour slope, and fails on growth beyond the limits below or on errors.
"""
import keyguard  # noqa: F401  (keys go only to Tessera Wall; see tests/keyguard.py)
import argparse
import csv
import ctypes
import json
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import traceback
from ctypes import wintypes

ctypes.windll.shcore.SetProcessDpiAwareness(2)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import config as C        # noqa: E402
import looks              # noqa: E402
from ipc import MpvIpc    # noqa: E402

LOG = os.path.join(tempfile.gettempdir(), "tesserawall.log")
APP = os.path.join(ROOT, "tesserawall.pyw")
user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
kernel32.OpenProcess.restype = wintypes.HANDLE
KEYUP, EXT = 0x0002, 0x0001
VK = {"N": 0x4E, "Next": 0x22, "Plus": 0xBB, "Minus": 0xBD, "I": 0x49, "H": 0x48, "Esc": 0x1B, "Q": 0x51,
      "V": 0x56, "Down": 0x28, "Enter": 0x0D, "0": 0x30}
EXTENDED = {"Next", "Down"}
TILES = 12
# Growth allowed between the first and last half-hour (medians), for seven hours; scaled for other lengths.
LIMITS = {"wall_private_mb": 60, "wall_handles": 200, "wall_gdi": 80, "wall_user": 80, "wall_threads": 10,
          "mpv_private_mb": 600, "mpv_handles": 400, "gpu_mem_mb": 400, "temp_copies": 30}
GAIN = """//!PARAM gain
//!DESC Output gain
//!TYPE float
//!MINIMUM 0.0
//!MAXIMUM 2.0
1.0

//!HOOK MAIN
//!BIND HOOKED
//!DESC soak gain
vec4 hook() {
    vec4 c = HOOKED_tex(HOOKED_pos);
    return vec4(c.rgb * gain, c.a);
}
"""
TINT = """//!HOOK MAIN
//!BIND HOOKED
//!DESC soak tint (#defines only: each change is a new copy)
#define RED 1.0 // [0, 2]
#define GREEN 1.0 // [0, 2]
#define BLUE 1.0 // [0, 2]
#define LIFT 0.0 // [0, 0.3]
vec4 hook() {
    vec4 c = HOOKED_tex(HOOKED_pos);
    return vec4(c.rgb * vec3(RED, GREEN, BLUE) + LIFT, c.a);
}
"""
FROM_MPV = ("crt-hyllian.glsl", "CAS.glsl", "adaptive-sharpen.glsl", "gizmo-crt.glsl")
CLIPS = (("1080p30-a", 1920, 1080, 30), ("1080p30-b", 1920, 1080, 30), ("1080p30-c", 1920, 1080, 30),
         ("1080p60-a", 1920, 1080, 60), ("1080p60-b", 1920, 1080, 60), ("720p30-a", 1280, 720, 30),
         ("720p30-b", 1280, 720, 30), ("360p30-a", 640, 360, 30), ("360p30-b", 640, 360, 30),
         # More files than tiles, so + always has one to add and "when finished: next" one to move on to.
         ("1080p30-d", 1920, 1080, 30), ("1080p60-c", 1920, 1080, 60), ("720p30-c", 1280, 720, 30),
         ("720p30-d", 1280, 720, 30), ("360p30-c", 640, 360, 30), ("360p30-d", 640, 360, 30))
# Seconds between events: the overnight schedule, and --dry-run's, which runs every part in about 8 minutes.
FULL = {"look": 180, "first_hour": 1800, "hour": 3600, "none": 300, "heavy": 180, "kill": 3000, "shot": 7200}
DRY = {"look": 50, "first_hour": 200, "hour": 150, "none": 60, "heavy": 60, "kill": 150, "shot": 300}
COPY_RE = re.compile(r"\.hd\d+x[0-9a-f]+$")       # hookdial copies: x<counter> before v0.1.1, x<hash> after


# ---- the wall's log, read as it grows (it reaches tens of MB overnight) -------------------------------------

class LogTail:
    PATTERNS = {"callback error": r"callback error", "Traceback": r"Traceback", "crashed": r"\bcrashed\b",
                "thread failed": r"thread \S+ failed", "tile restarted": r"tile restarted",
                "tile failed": r"tile failed", "not restarting": r"not restarting again",
                "resend": r"look: resending", "memory guard": r"memory guard", "tile removed": r"tile removed"}

    def __init__(self, path):
        self.path, self.pos = path, 0
        self.recent, self.total = "", 0        # the last 400 000 characters, and how many were ever read
        self.counts = {k: 0 for k in self.PATTERNS}
        self.pipes = []

    def poll(self):
        try:
            with open(self.path, "rb") as f:
                f.seek(0, os.SEEK_END)
                if f.tell() < self.pos:            # a new log: the wall was started again
                    self.pos = 0
                f.seek(self.pos)
                data = f.read()
                self.pos = f.tell()
        except OSError:
            return
        if not data:
            return
        text = data.decode("utf-8", "replace")
        for k, pat in self.PATTERNS.items():
            self.counts[k] += len(re.findall(pat, text))
        for p in re.findall(r"pipe=(\\\\\.\\pipe\\tesserawall-\d+-[0-9a-f]+-\d+)", text):
            if p not in self.pipes:
                self.pipes.append(p)
        self.recent = (self.recent + text)[-400_000:]
        self.total += len(text)

    def mark(self):
        self.poll()
        return self.total

    def after(self, mark):
        return self.recent[max(0, len(self.recent) - (self.total - mark)):]

    def last(self, pattern):
        found = re.findall(pattern, self.recent)
        return found[-1] if found else None

    def wait(self, mark, pattern, seconds=8.0):
        """The last match of pattern in what was written after mark, waiting up to `seconds` for one."""
        end = time.monotonic() + seconds
        while True:
            self.poll()
            found = re.findall(pattern, self.after(mark))
            if found:
                return found[-1]
            if time.monotonic() > end:
                return None
            time.sleep(0.15)


# ---- input --------------------------------------------------------------------------------------------------

def press(name, pause=0.6):
    flag = EXT if name in EXTENDED else 0
    user32.keybd_event(VK[name], 0, flag, 0)
    user32.keybd_event(VK[name], 0, KEYUP | flag, 0)
    time.sleep(pause)


def move(x, y, pause=0.5):
    user32.SetCursorPos(x - 1, y)
    time.sleep(0.05)
    user32.SetCursorPos(x, y)
    time.sleep(pause)


def click(x, y, pause=0.4):
    move(x, y, 0.15)
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    user32.mouse_event(0x0004, 0, 0, 0, 0)
    time.sleep(pause)


def drag(x0, x1, y, steps=30, dt=0.02):
    move(x0, y, 0.1)
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    for i in range(1, steps + 1):
        user32.SetCursorPos(round(x0 + (x1 - x0) * i / steps), y)
        time.sleep(dt)
    user32.mouse_event(0x0004, 0, 0, 0, 0)
    time.sleep(0.2)


# ---- processes, GPU, players ---------------------------------------------------------------------------------

def powershell(script, timeout=60):
    try:
        return subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                              creationflags=subprocess.CREATE_NO_WINDOW, timeout=timeout).stdout.strip()
    except subprocess.TimeoutExpired:
        return ""


def processes(wall_pid):
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -eq %d -or $_.ParentProcessId -eq %d } | "
          "ForEach-Object { @{pid=$_.ProcessId; name=$_.Name; priv=[int64]$_.PrivatePageCount; "
          "handles=$_.HandleCount; threads=$_.ThreadCount} } | ConvertTo-Json -Compress" % (wall_pid, wall_pid))
    out = powershell(ps)
    try:
        rows = json.loads(out) if out else []
    except ValueError:
        return {}
    rows = [rows] if isinstance(rows, dict) else rows
    return {r["pid"]: (r["name"], r["priv"], r["handles"], r["threads"]) for r in rows}


def gpu(pids):
    """(3D engine load %, dedicated GPU memory of these processes in MB)."""
    ps = ("$c = Get-Counter '\\GPU Engine(*engtype_3D)\\Utilization Percentage','\\GPU Process Memory(*)\\Dedicated Usage'"
          " -ErrorAction SilentlyContinue; $c.CounterSamples | ForEach-Object { \"$($_.Path)`t$($_.CookedValue)\" }")
    load, mem = 0.0, 0.0
    for line in powershell(ps).splitlines():
        path, _, value = line.rpartition("\t")
        try:
            v = float(value)
        except ValueError:
            continue
        if "utilization percentage" in path.lower():
            load += v
        else:
            m = re.search(r"pid_(\d+)_", path)
            if m and int(m.group(1)) in pids:
                mem += v
    return round(load, 1), round(mem / 2**20, 1)


def gui_objects(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return 0, 0
    try:
        return user32.GetGuiResources(h, 0), user32.GetGuiResources(h, 1)
    finally:
        kernel32.CloseHandle(h)


def driver_resets(since_epoch):
    """System log events 4101 (display driver stopped responding and recovered) since the given time."""
    start = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(since_epoch))
    out = powershell("(Get-WinEvent -FilterHashtable @{LogName='System'; Id=4101; StartTime=[datetime]'%s'} "
                     "-ErrorAction SilentlyContinue | Measure-Object).Count" % start)
    try:
        return int(out or 0)
    except ValueError:
        return -1


def temp_copies(since):
    """hookdial shader copies in %TEMP% written since the run began (older ones are other runs' and hookdial
    deletes them on its own once a day old, which would move the count for no reason of this run's)."""
    try:
        with os.scandir(tempfile.gettempdir()) as it:
            return sum(1 for e in it if COPY_RE.search(e.name) and e.stat().st_mtime >= since)
    except OSError:
        return -1


class Players:
    """IPC connections to every live player of the wall, found from the pipes in its log."""

    def __init__(self, tail):
        self.tail, self.conn, self.frames, self.retry = tail, {}, {}, {}

    def live(self):
        out = {}
        for p in self.tail.pipes:
            c = self.conn.get(p)
            if c is not None:
                try:
                    if c.get("pid"):
                        out[p] = c
                        continue
                except Exception:
                    pass
                self.conn.pop(p, None)
                try:
                    c.close()
                except Exception:
                    pass
            if time.monotonic() < self.retry.get(p, 0):
                continue
            try:
                c = MpvIpc(p, timeout=0.5)
                if c.get("pid"):
                    self.conn[p] = out[p] = c
                    continue
            except Exception:
                pass
            self.retry[p] = time.monotonic() + 60        # gone (or not up yet): look again in a minute
        return out

    def drops(self):
        """Dropped and delayed frames since the last call, summed over players. A counter that went down (a new
        file) counts from zero."""
        dropped = delayed = 0
        for p, c in self.live().items():
            try:
                now = (c.get("frame-drop-count") or 0, c.get("vo-delayed-frame-count") or 0)
            except Exception:
                continue
            before = self.frames.get(p, (0, 0))
            dropped += now[0] - before[0] if now[0] >= before[0] else now[0]
            delayed += now[1] - before[1] if now[1] >= before[1] else now[1]
            self.frames[p] = now
        return dropped, delayed

    def look_state(self):
        """'none', the shader name every player shows, or a description of the disagreement. A hookdial copy
        (name.hd123x4) counts as its shader."""
        names, opts = [], []
        for c in self.live().values():
            try:
                files = c.get("glsl-shaders") or []
                o = c.get("glsl-shader-opts") or {}
            except Exception:
                continue
            names.append(tuple(os.path.splitext(os.path.basename(f))[0] for f in files))
            opts.append(tuple(sorted(o.items())) if isinstance(o, dict) else ())
        if not names:
            return "no players"
        if len(set(names)) > 1:
            return "MISMATCH shaders " + "; ".join(f"{n}x{names.count(n)}" for n in set(names))
        if len(set(opts)) > 1:
            return f"MISMATCH values on {names[0] or 'no shader'}"
        return names[0][0] if names[0] else "none"


# ---- setup --------------------------------------------------------------------------------------------------

def make_clips(mpv):
    folder = os.path.join(tempfile.gettempdir(), "tesserawall-looks-soak-clips")
    os.makedirs(folder, exist_ok=True)
    paths = []
    for name, w, h, fps in CLIPS:
        path = os.path.join(folder, name + ".mkv")
        if not os.path.isfile(path):
            print(f"making {name}...", flush=True)
            part = path + ".part.mkv"             # renamed when done, so an interrupted run leaves no bad clip
            # --no-terminal and no stdin: with a console attached, mpv can wait on it after encoding.
            subprocess.run([mpv, "--no-config", "--no-terminal", f"av://lavfi:testsrc2=s={w}x{h}:r={fps}",
                            "--length=30", f"--o={part}", "--ovc=libx264", "--ovcopts=preset=veryfast,crf=23"],
                           check=True, timeout=600, stdin=subprocess.DEVNULL)
            os.replace(part, path)
        paths.append(path)
    return paths


def setup_shaders(home, heavy):
    folder = os.path.join(home, "shaders")
    os.makedirs(folder)
    for name, text in (("gain.glsl", GAIN), ("soak-tint.glsl", TINT)):
        with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
            f.write(text)
    mpv_shaders = os.path.join(os.environ.get("APPDATA", ""), "mpv", "shaders")
    cycle = ["gain", "soak-tint"]
    for name in FROM_MPV:
        if os.path.isfile(os.path.join(mpv_shaders, name)):
            cycle.append(looks.shader_name(name))
    heavy_names = []
    for path in heavy:
        shutil.copy(path, folder)
        heavy_names.append(looks.shader_name(path))
    return cycle, heavy_names


# ---- the run ------------------------------------------------------------------------------------------------

class Run:
    def __init__(self, args):
        self.args = args
        self.out = os.path.join(tempfile.gettempdir(), f"tesserawall-looks-soak-{time.strftime('%Y%m%d-%H%M%S')}")
        os.makedirs(self.out)
        self.events = open(os.path.join(self.out, "events.txt"), "w", encoding="utf-8", buffering=1)
        self.rows, self.problems = [], []
        self.mismatch_samples = 0
        self.look = "start"                 # the shader name every player should show; "none" for no look
        self.last_change = 0.0
        self.start = time.monotonic()

    def event(self, text):
        line = f"{time.strftime('%H:%M:%S')} {(time.monotonic() - self.start) / 60:7.1f}m  {text}"
        self.events.write(line + "\n")
        print(line, flush=True)

    # -- looks, through the panel with real input --
    def panel_open(self):
        return (self.tail.last(r"look panel (shown|hidden)") or "hidden") == "shown"

    def ensure_panel(self, want):
        self.tail.poll()
        if self.panel_open() == want:
            return True
        m = self.tail.mark()
        press("V" if want else "Esc", 0.6)
        got = self.tail.wait(m, r"look panel (shown|hidden)", 6)
        if want and got == "shown":
            self.tail.wait(m, r"look panel layout: chooser=[1-9]", 6)
        return got == ("shown" if want else "hidden")

    def layout(self):
        line = self.tail.last(r"look panel layout: ([^\n]*)")
        if not line:
            return {}
        try:
            return {k: tuple(map(int, v.split(","))) for k, v in (it.rsplit("=", 1) for it in line.split())}
        except ValueError:
            return {}

    def pick(self, name):
        """Pick a shader by name (None: no look) from the panel's list with the keyboard."""
        index = 0 if name is None else 1 + [n for n, _ in self.entries].index(name)
        lay = self.layout()
        if "chooser" not in lay:
            raise RuntimeError("no panel layout in the log")
        x, y, w, h = lay["chooser"]
        m = self.tail.mark()
        click(x + w // 2, y + h // 2, 0.6)
        for _ in range(index + 1):
            press("Down", 0.06)
        press("Enter", 0.8)
        if name is not None:
            wait = 45 if name in self.heavy else 15
            if self.tail.wait(m, r"look panel: %s, \d+ slider\(s\)(?! \(Loading)" % re.escape(name), wait) is None:
                self.event(f"the panel did not show {name} within {wait} s")
            # The layout line follows the build by 200 ms; take the one after this build, not the Loading one.
            self.tail.wait(self.tail.mark(), r"look panel layout: chooser=[1-9]", 3)
        self.look = name or "none"
        self.last_change = time.monotonic()

    def tune(self, seconds):
        lay = self.layout()
        sh = user32.GetSystemMetrics(1)
        sliders = [k for k in lay if k.startswith("slider:") and lay[k][1] > 0 and lay[k][1] + lay[k][3] < sh - 10]
        if not sliders:
            return 0
        unit = self.tail.last(r"look panel text unit (\d+)")
        pad = int(unit) // 2 if unit else 8
        end, moves = time.monotonic() + seconds, 0
        while time.monotonic() < end:
            x, y, w, h = lay[self.rng.choice(sliders)]
            a = x + pad + int((w - 2 * pad) * self.rng.random())
            b = x + pad + int((w - 2 * pad) * self.rng.random())
            drag(a, b, y + h // 2, steps=self.rng.randint(10, 40), dt=0.02)
            moves += 1
        self.last_change = time.monotonic()
        return moves

    def look_cycle(self, name, tune_seconds=15):
        if not self.ensure_panel(True):
            self.event("V did not open the panel")
            return
        self.pick(name)
        moves = self.tune(tune_seconds) if name else 0
        if not self.ensure_panel(False):
            self.event("Esc did not close the panel")
        self.event(f"look: {name or 'none'} ({moves} slider drags)")

    # -- ordinary viewer actions, as in soak_test.py --
    def viewer_action(self, what):
        rs = self.tail.last(r"rects=(\[.*?\]) panscan")
        try:
            rects = eval(rs) if rs else []
        except Exception:
            rects = []
        if rects:
            x, y, w, h = self.rng.choice(rects)
            move(x + w // 2, y + h // 2)
        if what == "N":
            press("N")
        elif what == "pagedown":
            press("Next")
        elif what == "plusminus":
            press("Plus", 2.0)
            press("Minus")
        elif what == "clean":
            press("I", 2.0)
            press("I")
        elif what == "help":
            press("H", 2.0)
            press("H")
        elif what == "menu":
            user32.mouse_event(0x0008, 0, 0, 0, 0)
            user32.mouse_event(0x0010, 0, 0, 0, 0)
            time.sleep(1.5)
            press("Esc")

    def kill_player(self):
        players = [pid for pid, v in processes(self.wall.pid).items() if v[0].lower() == "mpv.exe"]
        if not players:
            return
        pid = self.rng.choice(players)
        h = kernel32.OpenProcess(0x0001, False, pid)
        kernel32.TerminateProcess(wintypes.HANDLE(h), 1)
        kernel32.CloseHandle(wintypes.HANDLE(h))
        self.event(f"killed player {pid} (the restarted one should get the look back)")
        self.last_change = time.monotonic()

    def screenshot(self, label):
        sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        path = os.path.join(self.out, f"screen-{label}.png")
        powershell("Add-Type -AssemblyName System.Drawing;$b=New-Object System.Drawing.Bitmap %d,%d;"
                   "$g=[System.Drawing.Graphics]::FromImage($b);$g.CopyFromScreen(0,0,0,0,$b.Size);"
                   "$b.Save('%s')" % (sw, sh, path), 30)

    # -- measuring --
    def sample(self):
        procs = processes(self.wall.pid)
        wall = procs.get(self.wall.pid)
        if not wall:
            return None
        mpvs = {pid: v for pid, v in procs.items() if pid != self.wall.pid and v[0].lower() == "mpv.exe"}
        gdi, usr = gui_objects(self.wall.pid)
        load, gmem = gpu(set(mpvs))
        dropped, delayed = self.players.drops()
        settled = time.monotonic() - self.last_change > 20 and not self.panel_open()
        state = self.players.look_state() if settled else "(changing)"
        if settled and self.look != "start" and state not in ("no players", self.look):
            self.mismatch_samples += 1
            self.event(f"players disagree with the look {self.look}: {state}")
        return {"minute": round((time.monotonic() - self.start) / 60, 2), "look": self.look,
                "wall_private_mb": round(wall[1] / 2**20, 1), "wall_handles": wall[2], "wall_threads": wall[3],
                "wall_gdi": gdi, "wall_user": usr, "mpv_count": len(mpvs),
                "mpv_private_mb": round(sum(m[1] for m in mpvs.values()) / 2**20, 1),
                "mpv_private_max_mb": round(max((m[1] for m in mpvs.values()), default=0) / 2**20, 1),
                "mpv_handles": sum(m[2] for m in mpvs.values()), "gpu_3d": load, "gpu_mem_mb": gmem,
                "temp_copies": temp_copies(self.wall_clock_start), "dropped": dropped, "delayed": delayed, "players_agree": state,
                "restarts": self.tail.counts["tile restarted"], "resends": self.tail.counts["resend"],
                "log_kb": self.tail.pos // 1024}

    # -- main loop --
    def run(self):
        args = self.args
        mpv = C.find_mpv()
        if not mpv:
            sys.exit("mpv not found")
        clips = make_clips(mpv)
        home = tempfile.mkdtemp(prefix="tesserawall-looks-soak-home-")
        conf = os.path.join(home, "config.toml")
        with open(conf, "w") as f:
            f.write('show_help_hint = false\nwhen_finished = "next"\nupdate_check = false\n')
        self.cycle, self.heavy = setup_shaders(home, args.heavy)
        self.entries = looks.list_shaders(looks.shader_folders(conf))
        missing = [n for n in self.cycle + self.heavy if n not in [e for e, _ in self.entries]]
        if missing:
            sys.exit(f"not in the panel's list: {missing}")
        self.rng = random.Random(7)
        self.schedule = DRY if args.dry_run else FULL
        # Heavy shaders leave each player holding their memory until it restarts (libplacebo keeps its
        # high-water mark), which would hide a slow leak: they run only in the last part of the run, and memory
        # growth is judged on the samples before that.
        self.heavy_from = args.heavy_after if args.heavy_after is not None else minutes_of(args) * 0.7
        minutes = args.minutes
        print(f"WARNING: this test controls mouse, keyboard and screen for {minutes:g} minutes.\n"
              f"Shaders: {self.cycle}, heavy: {self.heavy}\nResults: {self.out}", flush=True)
        if os.path.exists(LOG):
            os.remove(LOG)
        self.tail = LogTail(LOG)
        self.players = Players(self.tail)
        kernel32.SetThreadExecutionState(0x80000000 | 0x00000001 | 0x00000002)   # stay awake, display on
        sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        orig = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(orig))
        move(sw // 2, sh // 2)
        files = [clips[i % len(clips)] for i in range(TILES)]
        self.wall = subprocess.Popen([sys.executable, APP, "--exit-after", str(int(minutes * 60 + 600)),
                                      "--config", conf, *files], env=dict(os.environ, TESSERAWALL_NO_DIALOGS="1"))
        self.start = time.monotonic()
        self.wall_clock_start = time.time()
        self.epoch = time.time()
        actions = ["point", "N", "pagedown", "plusminus", "clean", "help", "menu"]
        step = cyc = 0
        next_action, next_look, next_sample = self.start + 30, self.start + 60, self.start + 45
        S = self.schedule
        next_hour, next_kill, next_shot = self.start + S['first_hour'], self.start + S['kill'], self.start + 5 * 60
        none_until = heavy_until = 0.0
        heavy_queue = []
        exit_code, left, resets = None, [], 0
        try:
            with open(os.path.join(self.out, "samples.csv"), "w", newline="") as f:
                writer = None
                time.sleep(6)
                self.tail.poll()
                click(sw // 4, sh // 2)                       # the wall has the keys
                press("0")
                while time.monotonic() - self.start < minutes * 60:
                    if self.wall.poll() is not None:
                        self.event(f"the wall exited with {self.wall.returncode}")
                        if self.wall.returncode != 0:
                            self.problems.append(f"the wall exited early with {self.wall.returncode}")
                        break
                    self.tail.poll()
                    now = time.monotonic()
                    try:
                        if now >= next_sample:
                            s = self.sample()
                            if s:
                                self.rows.append(s)
                                if writer is None:
                                    writer = csv.DictWriter(f, fieldnames=list(s))
                                    writer.writeheader()
                                writer.writerow(s)
                                f.flush()
                                if len(self.rows) % 15 == 0:
                                    print({k: s[k] for k in ("minute", "look", "wall_private_mb", "mpv_private_mb",
                                                             "gpu_mem_mb", "gpu_3d", "temp_copies", "dropped")},
                                          flush=True)
                            next_sample += 60
                        elif now >= next_shot:
                            self.screenshot(f"{int((now - self.start) // 60):04d}m")
                            next_shot += S['shot']
                        elif now >= next_hour and now >= none_until and now >= heavy_until:
                            self.look_cycle(None)
                            none_until = time.monotonic() + S['none']
                            if now - self.start >= self.heavy_from * 60:
                                heavy_queue = list(self.heavy)
                            next_hour += S['hour']
                            next_look = none_until
                        elif heavy_queue and now >= none_until and now >= heavy_until:
                            self.look_cycle(heavy_queue.pop(0), tune_seconds=5)
                            heavy_until = time.monotonic() + S['heavy']
                            next_look = heavy_until
                        elif now >= next_kill and now >= none_until and now >= heavy_until:
                            self.kill_player()
                            next_kill += S['kill']
                        elif now >= next_look:
                            self.look_cycle(self.cycle[cyc % len(self.cycle)])
                            cyc += 1
                            next_look = time.monotonic() + S['look']
                        elif now >= next_action:
                            if not self.panel_open():
                                self.viewer_action(actions[step % len(actions)])
                                step += 1
                            next_action = time.monotonic() + 20
                    except Exception as e:
                        self.event(f"harness error (continuing): {type(e).__name__}: {e}")
                        traceback.print_exc()
                        try:
                            self.ensure_panel(False)
                        except Exception:
                            pass
                    time.sleep(0.5)
            resets = driver_resets(self.epoch)
            self.screenshot("end")
            if self.wall.poll() is None:
                self.ensure_panel(False)
                press("Q")
            try:
                exit_code = self.wall.wait(60)
            except subprocess.TimeoutExpired:
                exit_code = None
            time.sleep(3)
            left = [pid for pid, v in processes(self.wall.pid).items() if v[0].lower() == "mpv.exe"]
        except KeyboardInterrupt:
            self.event("stopped with Ctrl+C")
            resets = driver_resets(self.epoch)
        finally:
            if self.wall.poll() is None:
                self.wall.kill()
            user32.SetCursorPos(orig.x, orig.y)
            kernel32.SetThreadExecutionState(0x80000000)
            try:
                shutil.copy(LOG, os.path.join(self.out, "tesserawall.log"))
            except OSError:
                pass
        self.summarise(exit_code, left, resets)

    def summarise(self, exit_code, left, resets):
        self.tail.poll()
        rows, failures = self.rows, list(self.problems)
        lines = [f"Looks soak, {time.strftime('%Y-%m-%d %H:%M')}: {len(rows)} samples over "
                 f"{rows[-1]['minute'] if rows else 0:.0f} minutes", ""]
        if rows:
            warm, window = min(20.0, rows[-1]["minute"] / 4), min(30.0, rows[-1]["minute"] / 4)
            early = [r for r in rows if warm <= r["minute"] < warm + window]
            late = [r for r in rows if r["minute"] >= rows[-1]["minute"] - window]
            if self.heavy:
                before = [r for r in rows if r["minute"] < self.heavy_from]
                if len(before) >= 8:
                    lines.append(f"growth is judged on the {len(before)} samples before the heavy shaders "
                                 f"(minute {self.heavy_from:g}); the rest of the run shows their memory")
                    rows = before
                    window = min(window, rows[-1]["minute"] / 4)
                    early = [r for r in rows if warm <= r["minute"] < warm + window]
                    late = [r for r in rows if r["minute"] >= rows[-1]["minute"] - window]
            body = [r for r in rows if r["minute"] >= warm]
            if early and late and len(body) > 3:
                span = max(1.0, late[-1]["minute"] - early[0]["minute"])
                scale = max(0.25, span / (420 - warm))
                lines.append(f"{'':18}{'first':>10}{'last':>10}{'growth':>10}{'per hour':>10}  limit")
                xs = [r["minute"] / 60 for r in body]
                mx = statistics.fmean(xs)
                den = sum((x - mx) ** 2 for x in xs) or 1
                for key, limit in LIMITS.items():
                    a = statistics.median(r[key] for r in early)
                    b = statistics.median(r[key] for r in late)
                    ys = [r[key] for r in body]
                    my = statistics.fmean(ys)
                    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
                    ok = b - a <= limit * scale
                    lines.append(f"{key:18}{a:>10.1f}{b:>10.1f}{b - a:>+10.1f}{slope:>+10.2f}  {limit * scale:g}"
                                 f"{'' if ok else '  TOO MUCH'}")
                    if not ok:
                        failures.append(f"{key} grew by {b - a:g}")
            else:
                failures.append("not enough samples to compare")
            rows = self.rows                      # everything below covers the whole run
            lines.append("")
            lines.append(f"mpv private bytes: peak {max(r['mpv_private_mb'] for r in rows):.0f} MB in all, "
                         f"largest player {max(r['mpv_private_max_mb'] for r in rows):.0f} MB")
            lines.append(f"GPU 3D load: median {statistics.median(r['gpu_3d'] for r in rows):.0f}%, "
                         f"peak {max(r['gpu_3d'] for r in rows):.0f}%")
            by_look = {}
            for r in rows:
                by_look.setdefault(str(r["look"]), []).append(r)
            lines.append("frames dropped / delayed per minute, by look:")
            for look, rs in sorted(by_look.items()):
                lines.append(f"  {look:26} {sum(r['dropped'] for r in rs) / len(rs):8.1f} "
                             f"{sum(r['delayed'] for r in rs) / len(rs):8.1f}   ({len(rs)} min)")
        lines.append("")
        lines.append(f"samples where the players disagreed with the look: {self.mismatch_samples}")
        lines.append(f"graphics driver resets (event 4101): {resets}")
        lines.append(f"log counts: {self.tail.counts}")
        lines.append(f"exit code {exit_code}; players left running: {left}")
        if self.mismatch_samples:
            failures.append(f"players disagreed in {self.mismatch_samples} sample(s)")
        if resets:
            failures.append(f"{resets} driver reset(s)")
        if exit_code != 0:
            failures.append(f"exit code {exit_code}")
        if left:
            failures.append(f"{len(left)} player(s) left running")
        if self.tail.counts["callback error"] or self.tail.counts["Traceback"] or self.tail.counts["thread failed"]:
            failures.append("errors in the log")
        lines.append("")
        lines.append(("LOOKS SOAK FAILED: " + "; ".join(failures)) if failures else "LOOKS SOAK PASSED")
        text = "\n".join(lines)
        with open(os.path.join(self.out, "summary.txt"), "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print("\n" + text + f"\n\nresults: {self.out}")
        sys.exit(1 if failures else 0)


def minutes_of(args):
    return args.minutes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=420)
    ap.add_argument("--dry-run", action="store_true", help="every part on a compressed schedule (use ~10 minutes)")
    ap.add_argument("--heavy", action="append", default=[], help="a costly shader to run 3 minutes an hour")
    ap.add_argument("--heavy-after", type=float, help="minute from which --heavy shaders run (default: 70%% in)")
    Run(ap.parse_args()).run()


if __name__ == "__main__":
    main()
