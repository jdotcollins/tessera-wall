"""Keys from the end-to-end tests go to Tessera Wall and nowhere else.

Windows does not let a program started in the background take the foreground while someone has used the PC
lately: the wall's focus_force() at start is then refused, and a test's keys go to whatever has the focus. On
2026-12-04 controls2_test's Shift+Space and arrows opened Windows Search and Start from the taskbar. Importing
this module wraps user32.keybd_event, which every test uses for keys: before a key goes down, the foreground
window must belong to Tessera Wall (any of its windows: the wall, the menu bar, Settings, a dialog). If it does
not, the wall is brought to the front (AttachThreadInput, the way Windows allows a background program to); if
that fails too, the test stops with an error instead of typing into another program.

    import keyguard  # noqa: F401  (first of the test's own imports)
"""
import ctypes
import time
from ctypes import wintypes

user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
KEYEVENTF_KEYUP = 0x0002
_real_keybd_event = user32.keybd_event

EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _pid(hwnd) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _title(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value


def tessera_windows() -> list:
    """Visible top-level windows titled Tessera Wall (the wall is "Tessera Wall"; its other windows start so)."""
    found = []

    def each(h, _):
        if user32.IsWindowVisible(h) and _title(h).startswith("Tessera Wall"):
            found.append(h)
        return True
    user32.EnumWindows(EnumWindowsProc(each), 0)
    return found


def ours(hwnd) -> bool:
    """hwnd belongs to a process that has a Tessera Wall window (a dialog's own title can be anything)."""
    return bool(hwnd) and _pid(hwnd) in {_pid(h) for h in tessera_windows()}


def bring_to_front() -> bool:
    """Make the wall the foreground window. True once a Tessera Wall window has the foreground."""
    if ours(user32.GetForegroundWindow()):
        return True
    walls = [h for h in tessera_windows() if _title(h) == "Tessera Wall"] or tessera_windows()
    if not walls:
        return False
    target = walls[0]
    me = kernel32.GetCurrentThreadId()
    there = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
    attached = there and there != me and user32.AttachThreadInput(me, there, True)
    try:
        user32.BringWindowToTop(target)
        user32.SetForegroundWindow(target)
    finally:
        if attached:
            user32.AttachThreadInput(me, there, False)
    end = time.monotonic() + 1.0
    while time.monotonic() < end:
        if ours(user32.GetForegroundWindow()):
            return True
        time.sleep(0.05)
    return False


def _guarded_keybd_event(vk, scan, flags, extra):
    if not flags & KEYEVENTF_KEYUP and not bring_to_front():
        fg = user32.GetForegroundWindow()
        raise RuntimeError(f"keyguard: a key would go to {_title(fg)!r} (pid {_pid(fg)}), not Tessera Wall; "
                           "the wall could not be brought to the front")
    return _real_keybd_event(vk, scan, flags, extra)


user32.keybd_event = _guarded_keybd_event
