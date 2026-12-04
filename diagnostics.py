"""Copy diagnostics: a plain-text report for a bug report, put on the clipboard from the start window.

It holds what most reports need and nobody remembers to say: the app and Windows versions, each graphics
adapter with its driver and the memory it reports (the memory guard reads the same value), each monitor's
size, scaling and refresh rate, RAM, the players' versions, the settings changed from their defaults, and
the end of the log. Nothing is sent anywhere; the person pastes it into an issue themselves.

The log is rewritten each run, so the run before is kept beside it (previous_log) and both ends go in:
someone who hit a problem usually reopens the app to copy this, and the problem is in the previous run.
The Windows user name is taken out of paths (C:\\Users\\<name> becomes %USERPROFILE%), but the log lines
still name the videos and links that were played, which the report's first line says.
"""
from __future__ import annotations

import ctypes
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
import winreg
from ctypes import wintypes

import config as C

LOG_LINES = 200                  # how much of the log's end goes in
LOG_READ_BYTES = 512 * 1024      # read at most this much of the log, from its end


# ---- the parts --------------------------------------------------------------------------------------

def _first_line(args: list[str]) -> str:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace",
                           creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as e:
        return f"could not run ({e})"
    line = next((ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()), "")
    return line or f"no output (exit {r.returncode})"


def app() -> str:
    import updates
    how = "installed" if getattr(sys, "frozen", False) else "from source"
    return f"Tessera Wall {updates.current_version()} ({how}), Python {platform.python_version()}"


def windows() -> str:
    v = sys.getwindowsversion()
    name, release, ubr = ("Windows 11" if v.build >= 22000 else f"Windows {v.major}"), "", None
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
            release = winreg.QueryValueEx(k, "DisplayVersion")[0]
            ubr = winreg.QueryValueEx(k, "UBR")[0]
            edition = winreg.QueryValueEx(k, "EditionID")[0]
            name += f" {edition}"
    except OSError:
        pass
    build = f"{v.build}.{ubr}" if ubr is not None else str(v.build)
    return f"{name} {release}, build {build}, {platform.machine()}".replace("  ", " ")


def graphics() -> list[str]:
    """Each display adapter the driver registry lists: name, driver version and maker, reported memory."""
    out = []
    key = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as cls:
            for i in range(64):
                try:
                    sub = winreg.EnumKey(cls, i)
                except OSError:
                    break
                try:
                    with winreg.OpenKey(cls, sub) as k:
                        def get(name):
                            try:
                                return winreg.QueryValueEx(k, name)[0]
                            except OSError:
                                return None
                        desc = get("DriverDesc")
                        if not desc:
                            continue
                        line = f"{desc}, driver {get('DriverVersion') or '?'}"
                        if get("ProviderName"):
                            line += f" ({get('ProviderName')})"
                        size = get("HardwareInformation.qwMemorySize")
                        if size is not None:
                            size = int.from_bytes(size, "little") if isinstance(size, bytes) else int(size)
                            line += f", {size // 2**20} MB reported"
                        out.append(line)
                except OSError:
                    continue
    except OSError as e:
        return [f"could not read ({e})"]
    return out or ["none found"]


class _MonitorInfoEx(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]


class _DevMode(ctypes.Structure):          # DEVMODEW, display fields
    _fields_ = [("dmDeviceName", wintypes.WCHAR * 32), ("dmSpecVersion", wintypes.WORD),
                ("dmDriverVersion", wintypes.WORD), ("dmSize", wintypes.WORD), ("dmDriverExtra", wintypes.WORD),
                ("dmFields", wintypes.DWORD), ("dmPositionX", wintypes.LONG), ("dmPositionY", wintypes.LONG),
                ("dmDisplayOrientation", wintypes.DWORD), ("dmDisplayFixedOutput", wintypes.DWORD),
                ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
                ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short), ("dmFormName", wintypes.WCHAR * 32),
                ("dmLogPixels", wintypes.WORD), ("dmBitsPerPel", wintypes.DWORD), ("dmPelsWidth", wintypes.DWORD),
                ("dmPelsHeight", wintypes.DWORD), ("dmDisplayFlags", wintypes.DWORD),
                ("dmDisplayFrequency", wintypes.DWORD), ("dmICMMethod", wintypes.DWORD),
                ("dmICMIntent", wintypes.DWORD), ("dmMediaType", wintypes.DWORD), ("dmDitherType", wintypes.DWORD),
                ("dmReserved1", wintypes.DWORD), ("dmReserved2", wintypes.DWORD),
                ("dmPanningWidth", wintypes.DWORD), ("dmPanningHeight", wintypes.DWORD)]


def displays() -> list[str]:
    """Each monitor: size in real pixels, Windows' scale for it, refresh rate, and which is the main one."""
    user32 = ctypes.windll.user32
    handles = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                              wintypes.LPARAM)
    cb = proc(lambda h, dc, r, p: handles.append(h) or True)
    user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, proc, wintypes.LPARAM]
    user32.EnumDisplayMonitors(None, None, cb, 0)
    user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MonitorInfoEx)]
    user32.EnumDisplaySettingsW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(_DevMode)]
    out = []
    for h in handles:
        info = _MonitorInfoEx(cbSize=ctypes.sizeof(_MonitorInfoEx))
        if not user32.GetMonitorInfoW(h, ctypes.byref(info)):
            continue
        r = info.rcMonitor
        line = f"{r.right - r.left}x{r.bottom - r.top} at ({r.left},{r.top})"
        dx, dy = wintypes.UINT(), wintypes.UINT()
        try:
            if ctypes.windll.shcore.GetDpiForMonitor(h, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
                line += f", {round(dx.value * 100 / 96)} % scale"
        except (AttributeError, OSError):
            pass
        mode = _DevMode(dmSize=ctypes.sizeof(_DevMode))
        if user32.EnumDisplaySettingsW(info.szDevice, -1 & 0xFFFFFFFF, ctypes.byref(mode)):   # ENUM_CURRENT_SETTINGS
            line += f", {mode.dmDisplayFrequency} Hz"
        if info.dwFlags & 1:                                                                    # MONITORINFOF_PRIMARY
            line += ", main display"
        out.append(line)
    aware = ctypes.c_int(-1)
    try:
        ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(aware))
    except (AttributeError, OSError):
        pass
    names = {0: "unaware (sizes are scaled)", 1: "system aware", 2: "per-monitor aware"}
    out.append(f"app DPI awareness: {names.get(aware.value, aware.value)}")
    return out


def memory() -> str:
    import resources

    class MEMSTAT(ctypes.Structure):
        _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    m = MEMSTAT(dwLength=ctypes.sizeof(MEMSTAT))
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    card = resources.gpu_memory_mb()
    guard = f"card limit {card} MB" if card else "no card limit (integrated graphics or not known)"
    return f"RAM {m.ullTotalPhys / 2**30:.1f} GB, {m.ullAvailPhys / 2**30:.1f} GB free; memory guard: {guard}"


def players() -> list[str]:
    import ytdlp
    mpv = C.find_mpv()
    shipped = os.path.join(C.app_dir(), "mpv", "mpv.exe")
    if mpv:
        kind = "shipped copy" if os.path.normcase(os.path.abspath(mpv)) == os.path.normcase(shipped) else mpv
        out = [f"mpv: {_first_line([mpv, '--no-config', '--version'])} ({kind})"]
    else:
        out = ["mpv: not found"]
    use = ytdlp.candidates()
    own = ytdlp.read_state().get("version") if os.path.isfile(ytdlp.own_path()) else None
    out.append(f"yt-dlp: shipped {ytdlp.bundled_version() or 'none'}, own copy {own or 'none'}, "
               f"links use {use[0] if use else 'nothing'}")
    deno = ytdlp.deno_path()
    out.append(f"Deno: {_first_line([deno, '--version']) if os.path.isfile(deno) else 'not shipped'}")
    return out


def changed_settings() -> list[str]:
    out = []
    for _section, name, default, _help in C.SETTINGS:
        value = getattr(C, name, default)
        if value != default:
            out.append(f"{name.lower()} = {value!r}")
    return out or ["none (all defaults)"]


def log_path() -> str:
    return C.LOG_PATH or os.path.join(tempfile.gettempdir(), "tesserawall.log")


def previous_log(path: str) -> str:
    """Where the last run's log is kept: tesserawall.log -> tesserawall.previous.log (tesserawall.pyw
    moves it there at start, before the new log is opened)."""
    root, ext = os.path.splitext(path)
    return f"{root}.previous{ext or '.log'}"


def log_tail(path: str, lines: int = LOG_LINES) -> list[str]:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            start = max(0, size - LOG_READ_BYTES)
            f.seek(max(0, start - 1))
            cut = start > 0 and f.read(1) != b"\n"         # the read starts inside a line
            data = f.read().decode("utf-8", "replace")
    except OSError as e:
        return [f"(no log: {e})"]
    rows = data.splitlines()
    if cut:
        rows = rows[1:]                                    # that first, partial line is left out
    return rows[-lines:]


def redact(text: str) -> str:
    """Take the Windows user name out of paths, however they are spelled: C:\\Users\\name, C:/Users/name,
    file:///C:/Users/name and its %-encoded form (C%3A/Users/name)."""
    sep = r"(?:\\|/|%5C|%2F)+"
    home = os.path.expanduser("~")
    if home and home != "~":
        drive, rest = os.path.splitdrive(home)
        parts = [re.escape(p) for p in rest.replace("/", "\\").split("\\") if p]
        pattern = re.escape(drive).replace(":", "(?::|%3A)") + sep + sep.join(parts) + r"(?![^\\/\s\"'%])"
        text = re.sub(pattern, "%USERPROFILE%", text, flags=re.IGNORECASE)
    name = os.environ.get("USERNAME")
    text = re.sub(r"(?i)\b([A-Z](?::|%3A)" + sep + "Users" + sep + r")(?!Public\b)[^\\/\s\"'%]+", r"\1<user>",
                  text)
    if name and len(name) > 2:            # anywhere else it still turns up (a share path, a log line)
        text = re.sub(r"(?i)(?<![\w.-])" + re.escape(name) + r"(?![\w.-])", "<user>", text)
    return text


# ---- the report -------------------------------------------------------------------------------------

def report() -> str:
    def part(fn):
        try:
            return fn()
        except Exception as e:                             # one part failing must not lose the rest
            return f"could not read ({type(e).__name__}: {e})"

    def block(title, lines):
        lines = lines if isinstance(lines, list) else [lines]
        return [f"{title}:"] + [f"  {ln}" for ln in lines]

    started = time.monotonic()
    out = ["Tessera Wall diagnostics. Check before posting: the log lines below name the videos and links",
           "that were played.", "",
           part(app), part(windows), ""]
    out += block("Graphics", part(graphics))
    out += block("Displays", part(displays))
    out += block("Memory", part(memory))
    out += block("Players", part(players))
    out += block("Changed settings", part(changed_settings))
    # The run before this one first: usually the one that went wrong, the app having been reopened to copy this.
    for title, path, n in (("previous run", previous_log(log_path()), LOG_LINES),
                           ("this run", log_path(), LOG_LINES // 4)):
        tail = part(lambda: log_tail(path, n))
        out += ["", f"Last {n} log lines, {title} ({path}):"] + (tail if isinstance(tail, list) else [tail])
    out += ["", f"(collected in {time.monotonic() - started:.1f} s)"]
    return redact("\n".join(out))


# ---- clipboard ----------------------------------------------------------------------------------------

def copy_text(text: str) -> bool:
    """Put text on the Windows clipboard (CF_UNICODETEXT). It stays there after the app closes, unlike
    Tk's clipboard, which can render its contents only while the app runs."""
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    k32.GlobalFree.argtypes = [ctypes.c_void_p]
    u32.SetClipboardData.restype = ctypes.c_void_p
    u32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
    data = (text + "\0").encode("utf-16-le")
    for _ in range(10):                                    # another app may have the clipboard open briefly
        if u32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False
    try:
        u32.EmptyClipboard()
        mem = k32.GlobalAlloc(0x0002, len(data))           # GMEM_MOVEABLE
        if not mem:
            return False
        ptr = k32.GlobalLock(mem)
        ctypes.memmove(ptr, data, len(data))
        k32.GlobalUnlock(mem)
        if not u32.SetClipboardData(13, mem):              # CF_UNICODETEXT; on success Windows owns mem
            k32.GlobalFree(mem)
            return False
        return True
    finally:
        u32.CloseClipboard()
