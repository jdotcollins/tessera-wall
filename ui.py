"""The start window, the Settings window, and the small window helpers they and the wall share
(dark title bar, fades, rounded corners, hover colours, icon, drag-and-drop)."""
import ctypes
import logging
import os
import queue
import tkinter as tk
from ctypes import wintypes
from tkinter import filedialog

import config as C
import updates
from files import expand, list_walls
from ytdlp import links_from_text
from winapi import GA_ROOT, animations_enabled, monitor_under_cursor, read_clipboard, user32

log = logging.getLogger("tesserawall")


def dropped_items(root, data: str) -> list:
    """What a drop carries: files and folders from Explorer, or a link (text) dragged from a browser."""
    if "://" in data:
        return [i for item in links_from_text(data) for i in ([item] if "://" in item else expand([item]))]
    return expand(list(root.tk.splitlist(data)))


def items_from_clipboard(text: str, files: list) -> list:
    """What Ctrl+V plays: files copied in Explorer (folders expanded), else the links and paths in the text."""
    if files:
        return expand(files)
    return [i for item in links_from_text(text) for i in ([item] if "://" in item else expand([item]))]


PASTE_TIMEOUT_MS = 5000


def paste_async(root, done):
    """Ctrl+V without freezing: read the clipboard (and list any copied folders) in a worker thread, then call
    done(items) on the Tk thread, or done(None) if the app that owns the clipboard has not answered within
    PASTE_TIMEOUT_MS (the worker is then abandoned; it ends when that app answers or Windows gives up)."""
    import threading
    import time
    result = queue.Queue()

    def work():
        try:
            result.put(items_from_clipboard(*read_clipboard()))
        except Exception as e:
            log.warning("clipboard read failed: %s", e)
            result.put([])
    threading.Thread(target=work, daemon=True, name="paste").start()
    deadline = time.monotonic() + PASTE_TIMEOUT_MS / 1000

    def poll():
        try:
            items = result.get_nowait()
        except queue.Empty:
            if time.monotonic() < deadline:
                root.after(50, poll)
            else:
                log.info("clipboard: no answer from the app that owns it")
                done(None)
            return
        done(items)
    root.after(20, poll)


def enable_drop(root, incoming: queue.Queue):
    """Optional: accept files, and links dragged from a browser, dropped on the running wall.
    Needs `pip install tkinterdnd2`."""
    try:
        from tkinterdnd2 import DND_FILES, DND_TEXT
        root.drop_target_register(DND_FILES, DND_TEXT)
        root.dnd_bind("<<Drop>>", lambda e: [incoming.put(p) for p in dropped_items(root, e.data)])
        log.info("drag-and-drop enabled")
    except Exception as e:
        log.info("drag-and-drop onto the wall disabled: %s", e)


def dark_title_bar(win) -> bool:
    """Give a window a dark title bar matching its body (#141115), through the same Windows option
    dark-mode apps use. Windows 11 honours the exact colour; Windows 10 20H1+ uses its own dark grey. Left to
    Windows under a contrast theme, which draws title bars in the theme's own colours."""
    if HIGH_CONTRAST:
        return False
    try:
        win.update_idletasks()
        hwnd = wintypes.HWND(user32.GetAncestor(win.winfo_id(), GA_ROOT))
        dwm = ctypes.windll.dwmapi
        on = ctypes.c_int(1)
        ok = dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), ctypes.sizeof(on)) == 0   # immersive dark mode
        caption, text = ctypes.c_uint(0x00151114), ctypes.c_uint(0x00E8E5E8)                  # COLORREF = 0x00BBGGRR
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), 4)
        dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text), 4)
        return ok
    except Exception as e:
        log.info("dark title bar unavailable: %s", e)
        return False


def motion() -> bool:
    """Animate? The animations setting: "on", "off", or (default) whatever Windows' Animation effects says."""
    if C.ANIMATIONS == "on":
        return True
    if C.ANIMATIONS == "off":
        return False
    return animations_enabled()


def fade(win, to: float, ms: int, then=None):
    """Change a window's opacity smoothly, then run `then`. Quietly stops if the window is gone.
    Ending at 1.0 makes the window opaque again (tk drops the layered style), which screen capture needs.
    With animations off (motion()) it changes in one step."""
    try:
        start = float(win.attributes("-alpha"))
    except tk.TclError:
        return
    steps = max(1, ms // 15) if motion() else 1

    def step(i):
        try:
            win.attributes("-alpha", start + (to - start) * i / steps)
        except tk.TclError:
            return
        if i < steps:
            win.after(15, step, i + 1)
        elif then:
            then()
    step(1)


def round_corners(win) -> bool:
    """Windows 11: round a borderless window's corners like a normal one. No effect on Windows 10."""
    try:
        hwnd = wintypes.HWND(user32.GetAncestor(win.winfo_id(), GA_ROOT))
        pref = ctypes.c_int(2)                                   # DWMWCP_ROUND
        return ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), 4) == 0
    except Exception:
        return False


def hover(widget, normal: str, hot: str):
    """Lighten a flat button while the pointer is over it."""
    widget.bind("<Enter>", lambda e: widget.config(bg=hot), add="+")
    widget.bind("<Leave>", lambda e: widget.config(bg=normal), add="+")


def set_icon(win):
    """Window/taskbar icon. The files sit next to the program (build.ps1 copies them into packaged builds)."""
    try:
        win.iconbitmap(default=os.path.join(C.app_dir(), "tesserawall.ico"))
    except Exception:
        try:
            win._icon = tk.PhotoImage(master=win, file=os.path.join(C.app_dir(), "tesserawall.png"))
            win.iconphoto(True, win._icon)
        except Exception as e:
            log.info("no window icon: %s", e)


def make_root():
    try:
        from tkinterdnd2 import TkinterDnD
        root = TkinterDnD.Tk()
    except Exception:
        root = tk.Tk()
    set_icon(root)
    return root


# The settings window: the few settings worth a control, in plain words. Everything else stays in the
# settings file. Two columns of cards; each entry is one of
#   ("column",)                                      start the right-hand column
#   ("section", title)                               a card with this heading
#   ("scale", NAME, label, low, high, step, unit)    unit formats the value shown, e.g. "{} ms"
#   ("choice", NAME, label, [(value, text), ...])
#   ("check", NAME, label)  or  ("check", NAME, label, value_when_on, value_when_off)
# followed, for the last three, by an optional dict: {"hint": grey line under the label,
# "clean": True for what clean mode overrides (greyed while it is on)}.
SETTINGS_UI = [
    ("section", "When you point at a video"),
    ("scale", "FOCUS_SCALE", "How much it grows", 1.0, 2.5, 0.05, "{:.2f}×"),
    ("scale", "DIM_UNFOCUSED", "Dim the others", 0, 60, 1, "{} %", {"clean": True}),
    ("scale", "CROSSFADE_MS", "Sound fade", 0, 1000, 10, "{} ms", {"hint": "From one video's sound to the next"}),
    ("section", "Layout"),
    ("choice", "LAYOUT_MODE", "Arrangement", [("grow", "Grow on hover"), ("flat", "Best fit"), ("grid", "Even grid")]),
    ("choice", "CROP_MODE", "Black bars", [("limited", "Crop a little"), ("fill", "Crop to fill"), ("fit", "Never crop")]),
    ("choice", "ANIMATIONS", "Animations", [("system", "Follow Windows"), ("on", "Always"), ("off", "Never")],
     {"hint": "Videos moving into place, windows fading"}),
    ("section", "Playing"),
    ("choice", "WHEN_FINISHED", "When a video ends",
     [("loop", "Play it again"), ("next", "Next"), ("random", "Random"), ("stop", "Stop")],
     {"hint": "Videos from files and folders"}),
    ("choice", "SWITCH_SECONDS", "Move on", [(0, "Never"), (30, "30 s"), (60, "1 min"), (120, "2 min")],
     {"hint": "Change a video after a while"}),
    ("check", "RANDOM_START", "Start at a random point"),
    ("check", "INCLUDE_SUBFOLDERS", "Include subfolders", {"hint": "When you open or add a folder"}),
    ("section", "Other"),
    ("check", "UNFOCUSED_SKIP", "Save power", "nonref", "",
     {"hint": "The other videos play at a lower, choppy frame rate"}),
    ("check", "UPDATE_CHECK", "Check for a new version", {"hint": "Once a week"}),
    ("check", "SAFE_RENDERING", "Compatibility mode", {"hint": "Recommended. Applies to videos opened after this"}),
    ("column",),
    ("section", "Channels, playlists and searches"),
    ("scale", "SOURCE_COUNT", "Videos to open", 1, 24, 1, "{}", {"hint": "How many each one adds to the wall"}),
    ("choice", "SOURCE_ORDER", "Which ones", [("random", "At random"), ("newest", "Newest first")]),
    ("choice", "SOURCE_WHEN_FINISHED", "When one ends",
     [("random", "Another"), ("next", "The next"), ("loop", "Play it again"), ("stop", "Stop")]),
    ("section", "On screen"),
    ("check", "CLEAN_MODE", "Clean mode", {"hint": "Just the videos: turns off the greyed-out settings. Press I in the wall"}),
    ("check", "FOCUS_OUTLINE", "Outline", {"hint": "Around the video you point at", "clean": True}),
    ("check", "SEEKBAR_HEIGHT", "Progress line and time", 6, 0, {"hint": "On the video you point at", "clean": True}),
    ("check", "SEEKBAR_SHOW_NAME", "File name next to the time", {"clean": True}),
    ("check", "TOP_MENU", "Menu bar", {"hint": "When the pointer rests on the top edge", "clean": True}),
    ("check", "SHOW_MESSAGES", "Messages", {"hint": "Volume, modes and errors, on the videos", "clean": True}),
    ("check", "SHOW_HELP_HINT", "Controls hint when a wall opens", {"clean": True}),
    ("check", "CURSOR_HIDE_SECONDS", "Hide the pointer", 2.0, 0.0, {"hint": "When it isn't moving", "clean": True}),
]


def typed(name: str, value: str):
    """A choice's value comes back from tk as text; give whole-number settings their number back."""
    default = C.DEFAULTS[name]
    if isinstance(default, int) and not isinstance(default, bool):
        return int(value)
    return value


def _split(item):
    """An entry without its optional trailing options dict, and that dict."""
    return (item[:-1], item[-1]) if isinstance(item[-1], dict) else (item, {})


_AA_CACHE: dict = {}


def _rgb(colour: str) -> tuple:
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))


def _aa_corners(master, r: int, fill: str, bg: str, stroke: str | None, sw: int) -> list:
    """The four r x r corner images of a rounded rectangle, smoothed (4 x 4 samples a pixel): tk's own ovals
    have hard, stair-stepped edges. Cached per colour set; held by the Tk root so they outlive one window.
    Keyed by the Tk interpreter, not the root's name: every root is called ".", and the wall gets a new root
    after the start window's is destroyed, whose images are gone with it. The entry holds the interpreter
    object so its id cannot be reused by a later one."""
    key = (id(master.tk), r, fill, bg, stroke, sw)
    if key in _AA_CACHE:
        return _AA_CACHE[key][1]
    import math
    F, B, S = _rgb(fill), _rgb(bg), _rgb(stroke or fill)
    n, rows = 4, []
    for y in range(r):
        row = []
        for x in range(r):
            cf = cs = 0
            for sy in range(n):
                for sx in range(n):
                    d = math.hypot(r - (x + (sx + 0.5) / n), r - (y + (sy + 0.5) / n))
                    if d <= r - sw:
                        cf += 1
                    elif d <= r:
                        cs += 1
            cf, cs = cf / n / n, cs / n / n
            row.append("#%02x%02x%02x" % tuple(round(F[i] * cf + S[i] * cs + B[i] * (1 - cf - cs)) for i in range(3)))
        rows.append(row)
    images = []
    for flip_x, flip_y in ((0, 0), (1, 0), (0, 1), (1, 1)):          # top-left, top-right, bottom-left, bottom-right
        img = tk.PhotoImage(master=master, width=r, height=r)
        img.put(" ".join("{" + " ".join(rows[r - 1 - y if flip_y else y][::-1 if flip_x else 1]) + "}"
                         for y in range(r)))
        images.append(img)
    _AA_CACHE[key] = (master.tk, images)
    return images


def rounded(cv, x0, y0, x1, y1, r, fill: str, bg: str, stroke: str | None = None, sw: int = 0, tag="shape"):
    """Draw a smooth rounded rectangle (or, with r = half the height, a pill or circle) on a canvas whose
    background behind it is `bg`. With `stroke`, a `sw` px border of that colour."""
    x0, y0, x1, y1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
    r = max(1, min(int(r), (x1 - x0) // 2, (y1 - y0) // 2))
    tl, tr, bl, br = _aa_corners(cv._root(), r, fill, bg, stroke if sw else None, sw if stroke else 0)
    for img, x, y in ((tl, x0, y0), (tr, x1 - r, y0), (bl, x0, y1 - r), (br, x1 - r, y1 - r)):
        cv.create_image(x, y, anchor="nw", image=img, tags=tag)
    edge = stroke if (stroke and sw) else fill
    cv.create_rectangle(x0 + r, y0, x1 - r, y1, fill=edge, width=0, tags=tag)
    cv.create_rectangle(x0, y0 + r, x1, y1 - r, fill=edge, width=0, tags=tag)
    if stroke and sw:
        cv.create_rectangle(x0 + r, y0 + sw, x1 - r, y1 - sw, fill=fill, width=0, tags=tag)
        cv.create_rectangle(x0 + sw, y0 + r, x1 - sw, y1 - r, fill=fill, width=0, tags=tag)


# ---- the design language: one set of colours, sizes and controls for every window ------------------------
# After Windows 11 (Fluent 2): 14 px body text, 12 px captions, 4 px grid, 32 px controls, 4 px corners on
# controls and 5 px on cards, all scaled by Metrics.f to the screen. Settings, the start window, the template
# window, the text dialogs, the wall's menu bar, Recent list and controls list are all built from these.
# The greys lean slightly toward the icon's plum (hue about 290 degrees), each at the same luminance as the
# neutral grey it replaced, so the contrast ratios noted below did not change.
BG, CARD, EDGE, WELL, CTL = "#141115", "#211C22", "#2D252F", "#181318", "#352F36"
# The accent is the amber of the icon's playing tile (tools/make_icon.py); text on it is near-black brown.
FG, DIM, FAINT, ACCENT, ACCENT_HOT, HOT = "#E8E5E8", "#B1A9B2", "#685E6A", "#FFB547", "#FFC861", "#312933"
ON_ACCENT, DANGER, THUMB = "#1E1407", "#C42B1C", "#443E45"
LIT_WELL = "#2A1F10"         # a drop zone with something dragged over it: a dark, warm version of the accent
TRACK = "#7C6F7D"            # a slider's unfilled track: 3.5:1 on CARD (WCAG 1.4.11 asks 3:1 for controls)
TITLE, PANEL, SOFT, ERROR = "#FFFFFF", "#231C24", "#A9A0AA", "#FF8A80"
CTL_EDGE = CTL               # the outline of a button, text box or segmented control
KEY_EDGE, BOX_EDGE, SCROLL, WARM_EDGE = "#453F46", "#9A8E9B", "#574F59", "#463F48"
KNOB, KNOB_DARK = "#C0BAC2", "#0B0D0F"                       # a switch's knob, off and on
ON_HOT, ON_DANGER, CARD_HOT = FG, "#FFFFFF", HOT             # text on a hovered row; a hovered card
HIGH_CONTRAST = False


def _high_contrast_colours() -> dict | None:
    """Windows' high-contrast (contrast themes) colours when one is on, else None. Read once at start:
    tk has no way to repaint every window, so a theme switched while the app runs applies next time.
    TESSERAWALL_TEST_HIGH_CONTRAST = six #RRGGBB colours (window, text, highlight, highlight text, disabled
    text, link) forces it for tests, as if that theme were on."""
    test = os.environ.get("TESSERAWALL_TEST_HIGH_CONTRAST")
    names = ("window", "text", "highlight", "on_highlight", "disabled", "link")
    if test:
        return dict(zip(names, test.split(",")))
    try:
        class HighContrast(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwFlags", wintypes.DWORD), ("scheme", wintypes.LPWSTR)]
        hc = HighContrast(ctypes.sizeof(HighContrast), 0, None)
        if not ctypes.windll.user32.SystemParametersInfoW(0x42, hc.cbSize, ctypes.byref(hc), 0):   # SPI_GETHIGHCONTRAST
            return None
        if not hc.dwFlags & 1:                                                                   # HCF_HIGHCONTRASTON
            return None
        get = ctypes.windll.user32.GetSysColor
        colours = []
        for index in (5, 8, 13, 14, 17, 26):  # COLOR_WINDOW, _WINDOWTEXT, _HIGHLIGHT, _HIGHLIGHTTEXT, _GRAYTEXT, _HOTLIGHT
            c = get(index)
            colours.append("#%02X%02X%02X" % (c & 0xFF, (c >> 8) & 0xFF, (c >> 16) & 0xFF))
        return dict(zip(names, colours))
    except Exception as e:
        log.info("high-contrast check failed: %s", e)
        return None


def _apply_high_contrast():
    """With a contrast theme on, draw every window in its colours, the way Windows' own apps do: one background,
    text and every outline in the text colour, the accent and hovered rows in the highlight colours, disabled
    text in the disabled colour. Cards keep their outline; a hovered card's outline turns to the highlight."""
    global BG, CARD, EDGE, WELL, CTL, FG, DIM, FAINT, ACCENT, ACCENT_HOT, HOT, ON_ACCENT, DANGER, THUMB, LIT_WELL
    global TRACK, TITLE, PANEL, SOFT, ERROR, CTL_EDGE, KEY_EDGE, BOX_EDGE, SCROLL, WARM_EDGE, KNOB, KNOB_DARK
    global ON_HOT, ON_DANGER, CARD_HOT, HIGH_CONTRAST
    hc = _high_contrast_colours()
    if not hc:
        return
    window, text, high, on_high = hc["window"], hc["text"], hc["highlight"], hc["on_highlight"]
    BG = CARD = WELL = CTL = THUMB = LIT_WELL = PANEL = CARD_HOT = window
    FG = DIM = TITLE = SOFT = ERROR = KNOB = text
    EDGE = TRACK = CTL_EDGE = KEY_EDGE = BOX_EDGE = SCROLL = WARM_EDGE = text
    ACCENT = ACCENT_HOT = HOT = DANGER = high
    ON_ACCENT = KNOB_DARK = ON_HOT = ON_DANGER = on_high
    FAINT = hc["disabled"]
    HIGH_CONTRAST = True
    log.info("high contrast: window %s, text %s, highlight %s on %s", window, text, high, on_high)


_apply_high_contrast()


def focus_ring(cv, x0, y0, x1, y1, r, fill, behind):
    """Fluent's focus visual on a drawn control: a 2 px light outer line and a 1 px dark inner line, so one
    of them stands out on any fill (the light one alone is only about 1.3:1 on the amber accent). Draw it in
    place of the control's own background shape; draw the control's content on top."""
    rounded(cv, x0, y0, x1, y1, r, fill, behind, FG, 2)
    rounded(cv, x0 + 2, y0 + 2, x1 - 2, y1 - 2, max(1, r - 2), fill, FG, BG, 1)


class Metrics:
    """Fluent sizes at a given text size u (screen height / 90, at least 12; 16 on a 1440p screen)."""

    def __init__(self, u: int):
        self.u = u
        self.body, self.caption = ("Segoe UI", -self.f(14)), ("Segoe UI", -self.f(12))
        self.strong = ("Segoe UI Semibold", -self.f(14))
        self.subtitle, self.title = ("Segoe UI Semibold", -self.f(20)), ("Segoe UI Semibold", -self.f(28))
        self.control_h = self.f(32)

    def f(self, px):         # a Fluent size (designed around 14 px text) at this screen's text size
        return max(1, round(px * self.u / 14))

    def measure(self, widget, text: str, font=None) -> int:
        import tkinter.font as tkfont
        family, size = font or self.body
        return tkfont.Font(root=widget, family=family, size=size).measure(text)


def icon_font(widget, size: int):
    """Windows' own icon font (Segoe Fluent Icons on 11, Segoe MDL2 Assets on 10), or None."""
    import tkinter.font as tkfont
    families = set(tkfont.families(widget))
    for name in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
        if name in families:
            return (name, -size)
    return None


def text_unit(widget) -> int:
    """The body text size in pixels: Fluent's 14 px, times the display scale Windows uses for the monitor
    (Settings > Display > Scale) and the "Text size" setting (Accessibility). The app is DPI aware, so tk
    works in real pixels and this is where Windows' scaling comes in."""
    dpi = 96
    try:
        widget.update_idletasks()
        hwnd = wintypes.HWND(user32.GetAncestor(widget.winfo_id(), GA_ROOT))
        dpi = user32.GetDpiForWindow(hwnd) or 96
    except Exception:
        pass
    scale = 100
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Accessibility") as key:
            scale = int(winreg.QueryValueEx(key, "TextScaleFactor")[0])
    except (OSError, ValueError):
        pass
    if os.environ.get("TESSERAWALL_TEST_SCALE"):     # tests: as if Windows scaled by this many percent
        dpi = 96 * int(os.environ["TESSERAWALL_TEST_SCALE"]) // 100
    return max(10, round(14 * dpi / 96 * min(225, max(100, scale)) / 100))


def metrics_for(widget) -> Metrics:
    return Metrics(text_unit(widget))


class Button(tk.Canvas):
    """Fluent's button, drawn: `kind` "accent" (the main action), "standard" (outlined) or "subtle" (no fill
    until pointed at, for bars and icons). width=None fits the text (at least 120 px, except subtle);
    width="fill" takes the width it is given. Acts on release, like a native button; Space or Enter act
    when it has the keyboard focus. `shortcut` ("Ctrl+O") is drawn after the text in a quieter colour,
    as menus show their keys."""

    def __init__(self, parent, text, command, m: Metrics, kind="standard", width=None, height=None,
                 behind=BG, font=None, danger=False, takefocus=1, fg=None, shortcut=None):
        self.m, self.kind, self.text, self.command, self.fg = m, kind, text, command, fg
        self.behind, self.danger, self.enabled, self.shortcut = behind, danger, True, shortcut
        self.font = font or (m.strong if kind == "accent" else m.body)
        self.fill_w = width == "fill"
        h = height or m.control_h
        self.text_w = m.measure(parent, text, self.font)
        self.key_w = m.measure(parent, shortcut, self.font) + m.f(10) if shortcut else 0
        if width is None or self.fill_w:
            least = 0 if kind == "subtle" else m.f(120)
            width = max(least, self.text_w + self.key_w + 2 * m.f(12))
        super().__init__(parent, width=width, height=h, bg=behind, highlightthickness=0, cursor="hand2",
                         takefocus=takefocus)
        self.state = {"hot": False, "down": False}
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Enter>", lambda e: self._set(hot=True))
        self.bind("<Leave>", lambda e: self._set(hot=False, down=False))
        self.bind("<ButtonPress-1>", lambda e: self._set(down=True))
        self.bind("<ButtonRelease-1>", self._release)
        for key in ("<space>", "<Return>"):
            self.bind(key, lambda e: self.invoke())
        self.bind("<FocusIn>", lambda e: self.draw())
        self.bind("<FocusOut>", lambda e: self.draw())

    def _set(self, **kw):
        self.state.update(kw)
        self.draw()

    def _release(self, e):
        inside = 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height()
        self._set(down=False)
        if inside:
            self.invoke()

    def invoke(self):
        if self.enabled and self.command:
            self.command()

    def set_enabled(self, on: bool):
        self.enabled = on
        self.config(cursor="hand2" if on else "")
        self.draw()

    def set_text(self, text: str):
        self.text = text
        self.draw()

    def draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 1:
            w, h = int(self.cget("width")), int(self.cget("height"))
        self.delete("all")
        m, hot, r = self.m, self.state["hot"] and self.enabled, self.m.f(4)
        focused = self.focus_get() is self
        if self.kind == "accent":
            fill = (ACCENT_HOT if hot else ACCENT) if self.enabled else CTL
            colour = ON_ACCENT if self.enabled else FAINT
        elif self.kind == "standard":
            fill = HOT if hot else CARD
            colour = (ON_HOT if hot else FG) if self.enabled else FAINT
        else:
            fill = (DANGER if self.danger else HOT) if hot else self.behind
            colour = ((ON_DANGER if self.danger else ON_HOT) if hot and (self.danger or HIGH_CONTRAST)
                      else (self.fg or FG)) if self.enabled else FAINT
        if focused:
            focus_ring(self, 0, 0, w, h, r, fill, self.behind)
        elif self.kind == "accent":
            rounded(self, 0, 0, w, h, r, fill, self.behind)
        elif self.kind == "standard":
            rounded(self, 0, 0, w, h, r, fill, self.behind, CTL_EDGE, 1)
        elif hot:
            rounded(self, 0, 0, w, h, r, fill, self.behind)
        if self.shortcut:
            x = (w - self.text_w - self.key_w) / 2
            self.create_text(x, h / 2, text=self.text, font=self.font, fill=colour, anchor="w")
            key = colour if (hot and (self.danger or HIGH_CONTRAST)) or not self.enabled else DIM
            self.create_text(x + self.text_w + self.key_w, h / 2, text=self.shortcut, font=self.font, fill=key,
                             anchor="e")
        else:
            self.create_text(w / 2, h / 2, text=self.text, font=self.font, fill=colour)


def card_frame(parent, m: Metrics, behind=BG, click=None, min_h=None, accent_edge=False):
    """A rounded card (Fluent's SettingsCard) as a canvas holding a frame. Returns (canvas, inner frame); put
    content in the frame with bg=CARD. With `click`, the whole card is a button: it lightens under the
    pointer and calls click() on release; Tab reaches it (a white outline shows the focus) and Space or
    Enter click it. The canvas sizes itself to the frame (at least min_h high).
    Call canvas.wire() once the content is in: it sizes the card, and makes every part of it take the
    pointer."""
    pad_x, pad_y = m.f(16), m.f(8)
    min_h = m.f(56) if min_h is None else min_h
    cv = tk.Canvas(parent, bg=behind, highlightthickness=0, height=min_h)
    inner = tk.Frame(cv, bg=CARD)
    item = cv.create_window(pad_x, pad_y, anchor="nw", window=inner)
    look = {"fill": CARD, "hot": False}

    def focused():
        try:
            return cv.focus_get() is cv
        except (KeyError, tk.TclError):            # focus in a window tk does not know (a native dialog)
            return False

    def redraw(e=None):
        w_, h_ = cv.winfo_width(), cv.winfo_height()
        cv.delete("shape")
        if click and focused():                    # Fluent's focus visual: a 2 px light outline
            rounded(cv, 0, 0, w_, h_, m.f(5), look["fill"], behind, FG, 2)
        else:
            hot_edge = HIGH_CONTRAST and look["hot"]       # contrast themes: the fill cannot change, the edge does
            rounded(cv, 0, 0, w_, h_, m.f(5), look["fill"], behind, ACCENT if accent_edge or hot_edge else EDGE,
                    2 if hot_edge else 1)
        cv.itemconfig(item, width=w_ - 2 * pad_x)
        cv.coords(item, pad_x, (h_ - inner.winfo_reqheight()) // 2)

    def fit(e=None):         # a canvas does not size itself to the frame inside it: ask for that size
        w_ = inner.winfo_reqwidth() + 2 * pad_x
        h_ = max(min_h, inner.winfo_reqheight() + 2 * pad_y)
        if (int(cv.cget("width")), int(cv.cget("height"))) != (w_, h_):
            cv.config(width=w_, height=h_)
        else:
            redraw()
    cv.bind("<Configure>", redraw)
    inner.bind("<Configure>", fit)

    def shade(colour, hot=False):   # the card and everything on it that shares its colour
        def walk(w):
            try:
                if w.cget("bg") == look["fill"]:
                    w.config(bg=colour)
            except tk.TclError:
                pass
            for c in w.winfo_children():
                if isinstance(c, Button):
                    c.behind = colour
                    c.config(bg=colour)
                    c.draw()
                else:
                    walk(c)
        if colour != look["fill"]:
            walk(inner)
        look["fill"], look["hot"] = colour, hot
        redraw()

    def pointer_inside():
        x, y = cv.winfo_pointerxy()
        w = cv.winfo_containing(x, y)
        while w is not None:
            if w is cv:
                return True
            w = w.master
        return False

    def wire():
        inner.update_idletasks()     # size the card now, even if it is not on screen yet (it may never be,
        fit()                        # if the window was sized before it existed)
        if not click:
            return

        def enter(e):
            if not look["hot"]:
                shade(CARD_HOT, hot=True)

        def leave(e):
            cv.after(1, lambda: None if pointer_inside() else shade(CARD))

        def release(e):
            if pointer_inside():
                click()

        def hook(w):
            if isinstance(w, Button):
                return
            w.bind("<Enter>", enter, add="+")
            w.bind("<Leave>", leave, add="+")
            w.bind("<ButtonRelease-1>", release, add="+")
            w.config(cursor="hand2")
            for c in w.winfo_children():
                hook(c)
        hook(cv)
        cv.config(takefocus=1)
        cv.bind("<FocusIn>", redraw, add="+")
        cv.bind("<FocusOut>", redraw, add="+")
        for key in ("<space>", "<Return>"):
            cv.bind(key, lambda e: (click(), "break")[1])
    cv.wire = wire
    cv.fit = fit                     # measure again, after content was added
    cv.shade = shade
    return cv, inner


def key_chip(parent, text: str, font, behind: str) -> tk.Canvas:
    """A keyboard key, drawn as a small rounded chip (the controls list)."""
    import tkinter.font as tkfont
    fnt = tkfont.Font(root=parent, family=font[0], size=font[1])
    pad, h = max(5, -font[1] // 2), int(-font[1] * 1.7)
    w = max(h, fnt.measure(text) + 2 * pad)
    cv = tk.Canvas(parent, width=w, height=h, bg=behind, highlightthickness=0)
    rounded(cv, 0, 0, w, h, max(3, h // 6), CTL, behind, KEY_EDGE, 1)
    cv.create_text(w / 2, h / 2, text=text, font=font, fill=TITLE)
    return cv


def ask_text(parent, title: str, prompt: str, ok: str, initial: str = "", topmost: bool = False) -> str | None:
    """Fluent's content dialog with one text box: title, prompt, OK (accent) and Cancel. Modal over `parent`;
    returns the text, or None if cancelled. Replaces tkinter's simpledialog, which is light grey and
    unstyled. Enter is OK, Esc is Cancel."""
    m = metrics_for(parent)
    win = tk.Toplevel(parent)
    win.withdraw()
    win.transient(parent)
    win.title(title)
    win.configure(bg=BG, padx=m.f(24), pady=m.f(20))
    win.resizable(False, False)
    answer: list = []
    tk.Label(win, text=title, bg=BG, fg=TITLE, font=m.subtitle).pack(anchor="w", pady=(0, m.f(12)))
    tk.Label(win, text=prompt, bg=BG, fg=FG, font=m.body).pack(anchor="w", pady=(0, m.f(8)))
    box_w, box_h = m.f(360), m.control_h
    box = tk.Canvas(win, width=box_w, height=box_h, bg=BG, highlightthickness=0)
    box.pack(anchor="w")
    entry = tk.Entry(box, bg=WELL, fg=FG, insertbackground=FG, relief="flat", bd=0, font=m.body,
                     highlightthickness=0, selectbackground=ACCENT, selectforeground=ON_ACCENT)
    entry.insert(0, initial)

    def draw_box(e=None):    # Fluent's text box: a well with a bottom line, accent while typing
        box.delete("shape")
        focused = entry.focus_get() is entry
        rounded(box, 0, 0, box_w, box_h, m.f(4), WELL, BG, CTL_EDGE, 1)
        box.create_rectangle(m.f(4), box_h - (2 if focused else 1), box_w - m.f(4), box_h,
                             fill=ACCENT if focused else BOX_EDGE, width=0, tags="shape")
        box.tag_lower("shape")
    box.create_window(m.f(10), box_h // 2, anchor="w", window=entry, width=box_w - 2 * m.f(10))
    entry.bind("<FocusIn>", draw_box)
    entry.bind("<FocusOut>", draw_box)
    draw_box()
    row = tk.Frame(win, bg=BG)
    row.pack(fill="x", pady=(m.f(24), 0))
    row.grid_columnconfigure(0, weight=1, uniform="b")
    row.grid_columnconfigure(1, weight=1, uniform="b")

    def done(text=None):
        if text is not None:
            answer.append(text)
        win.grab_release()
        win.destroy()
    Button(row, ok, lambda: done(entry.get()), m, kind="accent", width="fill").grid(row=0, column=0, sticky="ew",
                                                                                     padx=(0, m.f(4)))
    Button(row, "Cancel", done, m, width="fill").grid(row=0, column=1, sticky="ew", padx=(m.f(4), 0))
    win.bind("<Return>", lambda e: (done(entry.get()), "break")[1])    # the key stops here (see popup_list)
    win.bind("<Escape>", lambda e: (done(), "break")[1])
    win.protocol("WM_DELETE_WINDOW", done)
    win.update_idletasks()
    w, h = win.winfo_reqwidth(), win.winfo_reqheight()
    px, py = parent.winfo_rootx(), parent.winfo_rooty()
    pw, ph = parent.winfo_width(), parent.winfo_height()
    if pw < w or ph < h:                                 # a slim bar as parent: centre on its screen instead
        px, py, pw, ph = monitor_under_cursor()
    win.geometry(f"+{px + (pw - w) // 2}+{py + (ph - h) // 3}")
    win.deiconify()
    dark_title_bar(win)
    if topmost:
        win.attributes("-topmost", True)
    win.lift()
    win.update()
    win.grab_set()
    entry.focus_force()
    entry.select_range(0, "end")
    log.info("text dialog shown: %s", title)
    parent.wait_window(win)
    return answer[0] if answer else None


def ask_confirm(parent, title: str, text: str, ok: str, cancel: str = "Cancel", topmost: bool = False) -> bool:
    """Fluent's content dialog with a message and two buttons: `ok` (accent) and `cancel`. Modal over `parent`;
    True if `ok` was chosen. Enter is `ok`, Esc is `cancel`. TESSERAWALL_CONFIRM=yes|no answers it without a
    window (end-to-end tests)."""
    preset = os.environ.get("TESSERAWALL_CONFIRM")
    if preset in ("yes", "no"):
        log.info("confirm dialog answered %s: %s", preset, title)
        return preset == "yes"
    m = metrics_for(parent)
    win = tk.Toplevel(parent)
    win.withdraw()
    win.transient(parent)
    win.title(title)
    win.configure(bg=BG, padx=m.f(24), pady=m.f(20))
    win.resizable(False, False)
    answer = [False]
    tk.Label(win, text=title, bg=BG, fg=TITLE, font=m.subtitle).pack(anchor="w", pady=(0, m.f(12)))
    tk.Label(win, text=text, bg=BG, fg=FG, font=m.body, justify="left", anchor="w",
             wraplength=m.f(420)).pack(anchor="w")
    row = tk.Frame(win, bg=BG)
    row.pack(fill="x", pady=(m.f(24), 0))
    row.grid_columnconfigure(0, weight=1, uniform="b")
    row.grid_columnconfigure(1, weight=1, uniform="b")

    def done(yes=False):
        answer[0] = yes
        win.grab_release()
        win.destroy()
    ok_b = Button(row, ok, lambda: done(True), m, kind="accent", width="fill")
    ok_b.grid(row=0, column=0, sticky="ew", padx=(0, m.f(4)))
    cancel_b = Button(row, cancel, done, m, width="fill")
    cancel_b.grid(row=0, column=1, sticky="ew", padx=(m.f(4), 0))

    def log_layout():          # end-to-end tests click at these
        try:
            log.info("confirm dialog layout: %s", " ".join(
                f"{k}={b.winfo_rootx()},{b.winfo_rooty()},{b.winfo_width()},{b.winfo_height()}"
                for k, b in (("ok", ok_b), ("cancel", cancel_b))))
        except tk.TclError:
            pass
    win.after(200, log_layout)
    win.bind("<Return>", lambda e: (done(True), "break")[1])
    win.bind("<Escape>", lambda e: (done(), "break")[1])
    win.protocol("WM_DELETE_WINDOW", done)
    win.update_idletasks()
    w, h = win.winfo_reqwidth(), win.winfo_reqheight()
    px, py = parent.winfo_rootx(), parent.winfo_rooty()
    pw, ph = parent.winfo_width(), parent.winfo_height()
    if pw < w or ph < h:
        px, py, pw, ph = monitor_under_cursor()
    win.geometry(f"+{px + (pw - w) // 2}+{py + (ph - h) // 3}")
    win.deiconify()
    dark_title_bar(win)
    if topmost:
        win.attributes("-topmost", True)
    win.lift()
    win.update()
    win.grab_set()
    win.focus_force()
    log.info("confirm dialog shown: %s", title)
    parent.wait_window(win)
    return answer[0]


def popup_list(parent, x: int, y: int, entries: list, m: Metrics, on_close=None, mark_font=None):
    """A themed drop-down list at screen x, y (Fluent's menu flyout), kept inside the monitor. Entries are
    (text, mark, action), (text, mark, action, on_mark) or (text, mark, action, on_mark, shortcut): mark is
    a short glyph shown before the text, as a string (drawn in the accent colour) or (glyph, colour), or "".
    Picking an entry runs its action and closes the list. With on_mark, the mark is a button of its own:
    clicking it calls on_mark(), which returns the new mark, and the list stays open (the Recent list's pin
    star). A shortcut ("Ctrl+O") is shown at the right, quieter. Up/Down move, Enter picks, Esc or a click
    elsewhere closes. Returns the window."""
    win = tk.Toplevel(parent)
    win.withdraw()
    win.overrideredirect(True)
    win.configure(bg=CARD, padx=m.f(4), pady=m.f(4))
    closed = [False]
    mark_font = mark_font or m.body

    def close(then=None):
        if closed[0]:
            return
        closed[0] = True
        try:
            win.grab_release()
        except tk.TclError:
            pass
        win.destroy()
        if then:
            then()
        if on_close:
            on_close()

    def glyph(mark):
        return mark[0] if isinstance(mark, tuple) else mark
    mark_w = max([m.measure(win, glyph(e[1]), mark_font) for e in entries if e[1]] + [0])
    rows = []
    for entry in entries:
        text, mark, action = entry[:3]
        on_mark = entry[3] if len(entry) > 3 else None
        shortcut = entry[4] if len(entry) > 4 else None
        b = Button(win, text, lambda a=action: close(a), m, kind="subtle", width="fill", behind=CARD, takefocus=0)
        key_w = m.measure(win, shortcut) + m.f(32) if shortcut else 0
        b.config(width=max(int(b.cget("width")), m.measure(win, text) + mark_w + key_w + 4 * m.f(12)))
        b.mark, b.mark_font, b.mark_w, b.label, b.shortcut = mark, mark_font, mark_w, text, shortcut
        b.draw = (lambda b=b: _menu_row_draw(b))
        if on_mark:
            zone = m.f(12) + mark_w + m.f(5)               # the mark's own column

            def release(e, b=b, on_mark=on_mark, zone=zone):
                inside = 0 <= e.x < b.winfo_width() and 0 <= e.y < b.winfo_height()
                b.state["down"] = False
                if inside and e.x < zone:
                    b.mark = on_mark()
                    b.draw()
                elif inside:
                    b.invoke()
            b.bind("<ButtonRelease-1>", release)
        b.pack(fill="x")
        rows.append(b)
    at = [None]

    def move(step):
        if not rows:
            return
        at[0] = 0 if at[0] is None else (at[0] + step) % len(rows)
        for i, r in enumerate(rows):
            r.state["hot"] = i == at[0]
            r.draw()

    # "break": the key stops here. Otherwise it would go on to the app-wide bindings once the list has
    # closed (Esc would also quit the wall behind it, Up and Down would change its volume).
    win.bind("<Escape>", lambda e: (close(), "break")[1])
    win.bind("<Down>", lambda e: (move(1), "break")[1])
    win.bind("<Up>", lambda e: (move(-1), "break")[1])
    win.bind("<Return>", lambda e: (rows[at[0]].invoke() if at[0] is not None else None, "break")[1])

    def outside(e):          # with the grab on, clicks anywhere come here
        if not (0 <= e.x_root - win.winfo_rootx() < win.winfo_width()
                and 0 <= e.y_root - win.winfo_rooty() < win.winfo_height()):
            close()
    win.bind("<ButtonPress-1>", outside, add="+")
    win.update_idletasks()
    w, h = max(win.winfo_reqwidth(), m.f(240)), win.winfo_reqheight()
    mx, my, mw, mh = monitor_under_cursor()               # opened near the right or bottom edge: stay on screen
    x, y = max(mx, min(x, mx + mw - w)), max(my, min(y, my + mh - h))
    win.geometry(f"{w}x{h}+{x}+{y}")
    win.deiconify()
    win.attributes("-topmost", True)
    round_corners(win)
    win.lift()
    win.update()
    win.grab_set()
    win.focus_force()
    win.rows = rows
    return win


def _menu_row_draw(b: "Button"):
    """A popup_list row: left-aligned, the mark (a star) in its own column."""
    w, h = b.winfo_width(), b.winfo_height()
    if w <= 1:
        w, h = int(b.cget("width")), int(b.cget("height"))
    b.delete("all")
    if b.state["hot"]:
        rounded(b, 0, 0, w, h, b.m.f(4), HOT, b.behind)
    x = b.m.f(12)
    if b.mark_w:
        if b.mark:
            glyph, colour = b.mark if isinstance(b.mark, tuple) else (b.mark, ACCENT)
            if b.state["hot"] and HIGH_CONTRAST:
                colour = ON_HOT
            b.create_text(x, h / 2, text=glyph, font=b.mark_font, fill=colour, anchor="w")
        x += b.mark_w + b.m.f(10)
    on = ON_HOT if b.state["hot"] else FG
    b.create_text(x, h / 2, text=b.label, font=b.m.body, fill=on, anchor="w")
    if b.shortcut:
        b.create_text(w - b.m.f(12), h / 2, text=b.shortcut, font=b.m.body,
                      fill=on if b.state["hot"] and HIGH_CONTRAST else DIM, anchor="e")


def settings_window(parent, config_path: str, apply, on_close, topmost: bool = False) -> tk.Toplevel:
    """Build and show the settings window. Each change is written to the settings file at once and
    `apply(names)` is called, so the wall behind it updates while the user watches.

    Laid out after Windows 11's Settings (Fluent 2): one rounded card per setting, title and grey description
    on the left, the control on the right. Sizes are Fluent's (14 px body text, 4 px grid, 32 px controls)
    scaled to the screen by f(). Every choice control has the same width, its options split evenly, so the
    controls line up down each column; sliders take that width too.

    Its widgets are taken out of the app-wide key and mouse bindings (bindtag "all"): otherwise Space
    on a switch would also pause a video, and clicks would reach the wall's handlers.
    """
    m = metrics_for(parent)
    u, f = m.u, m.f
    log.info("settings text unit %d", u)               # tests work out the sliders' margins from it
    bg, card, edge, well, ctl = BG, CARD, EDGE, WELL, CTL_EDGE
    fg, dim, faint, accent, accent_hot, hot = FG, DIM, FAINT, ACCENT, ACCENT_HOT, HOT
    body, caption, strong, title_font = m.body, m.caption, m.strong, m.title
    win = tk.Toplevel(parent)
    win.withdraw()
    win.title("Tessera Wall – Settings")
    win.configure(bg=bg, padx=f(32), pady=f(24))
    win.resizable(False, False)
    measure = lambda text: m.measure(win, text)

    items = [_split(i) for i in SETTINGS_UI]
    seg_pad = f(12)
    control_w = max([f(240)] + [len(i[0][3]) * (max(measure(t) for _, t in i[0][3]) + 2 * seg_pad)
                                for i in items if i[0][0] == "choice"])
    control_h, card_pad_x, card_pad_y, card_min_h = f(32), f(16), f(8), f(56)
    hint_wrap = f(280)

    pending: dict = {}
    timer = [None]
    ready = [False]          # controls fire when first given a value; ignore until shown
    refreshers, located = [], {}
    greyed = []              # (title, description) of what clean mode overrides
    clean = tk.BooleanVar(win)

    def flush():
        timer[0] = None
        if not pending:
            return
        values = dict(pending)
        pending.clear()
        try:
            C.set_user_values(config_path, values)
            apply(list(values))
            status.config(text="Saved.", fg=dim)
            log.info("settings saved: %s", ", ".join(f"{k.lower()}={v!r}" for k, v in values.items()))
        except Exception as e:
            status.config(text=f"Could not save: {e}"[:90], fg=ERROR)
            log.error("settings window: %s: %s", type(e).__name__, e)

    def change(name, value, delay=0):
        if not ready[0]:
            return
        pending[name] = value
        if timer[0]:
            win.after_cancel(timer[0])
        timer[0] = win.after(delay, flush)

    def grey_out(*a):
        for lab, hint in greyed:
            lab.config(fg=faint if clean.get() else fg)
            if hint:
                hint.config(fg=faint if clean.get() else dim)
    clean.trace_add("write", grey_out)

    title = tk.Label(win, text="Settings", bg=bg, fg=TITLE, font=title_font)
    title.pack(anchor="w", pady=(0, f(16)))
    # The cards sit in a canvas, so that on a screen too short for them they scroll (wheel, a thin bar on
    # the right, and Tab brings the focused control into view). On a tall enough screen nothing scrolls.
    mx, my, mw, mh = monitor_under_cursor()
    if os.environ.get("TESSERAWALL_TEST_SCREEN_H"):      # tests: behave as if the screen were this tall
        mh = min(mh, int(os.environ["TESSERAWALL_TEST_SCREEN_H"]))
    log.info("settings screen area %d,%d %dx%d", mx, my, mw, mh)
    # Two columns are about 95 text units wide (1330 px at 100 %). Where that would not fit (a 1080p
    # laptop at 150 % scale is 1280 px wide in those units), use one column; it scrolls if need be.
    one_column = 95 * u > mw * 0.96
    if one_column:
        log.info("settings in one column")
    middle = tk.Frame(win, bg=bg)
    middle.pack(fill="both")
    view = tk.Canvas(middle, bg=bg, highlightthickness=0, width=1, height=1)
    view.pack(side="left", fill="both")
    sb = tk.Canvas(middle, bg=bg, highlightthickness=0, width=f(6), height=1)
    body_frame = tk.Frame(view, bg=bg)
    view.create_window(0, 0, anchor="nw", window=body_frame)
    scroll = {"on": False, "first": 0.0, "last": 1.0}

    def draw_bar(first=None, last=None):
        if first is not None:
            if scroll["on"] and round(float(first), 2) != round(scroll["first"], 2):
                log.info("settings scrolled to %.2f", float(first))
            scroll["first"], scroll["last"] = float(first), float(last)
        sb.delete("all")
        h_ = sb.winfo_height()
        if scroll["on"] and h_ > 1:
            y0, y1 = scroll["first"] * h_, max(scroll["first"] * h_ + f(24), scroll["last"] * h_)
            rounded(sb, 0, y0, f(6), min(h_, y1), f(3), SCROLL, bg)
    view.config(yscrollcommand=draw_bar)
    sb.bind("<Configure>", lambda e: draw_bar())
    sb.bind("<B1-Motion>", lambda e: view.yview_moveto(max(0.0, e.y / max(1, sb.winfo_height())
                                                           - (scroll["last"] - scroll["first"]) / 2)))
    sb.bind("<Button-1>", lambda e: view.yview_moveto(max(0.0, e.y / max(1, sb.winfo_height())
                                                          - (scroll["last"] - scroll["first"]) / 2)))

    footer_built: list = []
    cards: list = []

    def sync(e=None):        # the view is the cards' size, or as tall as the screen allows
        if not footer_built:
            return
        foot = footer_built[0]
        bw, bh = body_frame.winfo_reqwidth(), body_frame.winfo_reqheight()
        chrome = (title.winfo_reqheight() + f(16) + foot.winfo_reqheight() + f(24) + 2 * f(24)
                  + f(40))                         # the title bar, roughly
        room = int(mh * 0.94) - chrome
        on = bh > room
        if on != scroll["on"]:
            scroll["on"] = on
            if on:
                sb.pack(side="left", fill="y", padx=(f(10), 0))
                log.info("settings scroll: on, view %d of %d px", room, bh)
            else:
                sb.pack_forget()
                view.yview_moveto(0)
        view.config(width=bw, height=min(bh, room), scrollregion=(0, 0, bw, bh))
        draw_bar()
    body_frame.bind("<Configure>", sync)

    def wheel(e):
        if scroll["on"]:
            view.yview_scroll(int(-e.delta / 120) * 3, "units")
    view.config(yscrollincrement=f(16))
    win.bind("<MouseWheel>", wheel)

    def into_view(e):        # Tab to a control below the fold: scroll it into sight
        if not scroll["on"] or e.widget is win:
            return
        try:
            top = e.widget.winfo_rooty() - body_frame.winfo_rooty()
        except tk.TclError:
            return
        bh = body_frame.winfo_height()
        shown_top, shown_h = scroll["first"] * bh, view.winfo_height()
        if top < shown_top or top + e.widget.winfo_height() > shown_top + shown_h:
            view.yview_moveto(max(0.0, (top - shown_h / 3) / bh))
    win.bind("<FocusIn>", into_view, add="+")
    columns = [tk.Frame(body_frame, bg=bg)]
    columns[0].grid(row=0, column=0, sticky="nsew")
    body_frame.grid_columnconfigure(0, weight=1, uniform="col")

    def section(text):
        top = f(16) if columns[-1].winfo_children() else 0
        tk.Label(columns[-1], text=text, bg=bg, fg=fg, font=strong).pack(anchor="w", pady=(top, f(8)))

    def card_row(label, opts, click=None):
        """One setting: a rounded card with its title (and description) on the left; returns the frame on the
        right for the control, and the card itself."""
        cv, inner = card_frame(columns[-1], m, min_h=card_min_h)
        cards.append(cv)
        cv.pack(fill="x", pady=(0, f(4)))
        inner.grid_columnconfigure(0, weight=1)
        left = tk.Frame(inner, bg=card)
        left.grid(row=0, column=0, sticky="w")
        lab = tk.Label(left, text=label, bg=card, fg=fg, font=body, anchor="w")
        lab.pack(anchor="w")
        hint = None
        if opts.get("hint"):
            hint = tk.Label(left, text=opts["hint"], bg=card, fg=dim, font=caption, anchor="w", justify="left",
                            wraplength=hint_wrap)
            hint.pack(anchor="w")
        right = tk.Frame(inner, bg=card)
        right.grid(row=0, column=1, sticky="e", padx=(f(16), 0))
        cv.wire()
        if opts.get("clean"):
            greyed.append((lab, hint))
        if click:                     # the whole card toggles, not only the switch
            for w in (cv, inner, left, lab, right) + ((hint,) if hint else ()):
                w.bind("<Button-1>", click)
                w.config(cursor="hand2")
        return cv, right

    def slider(parent_, name, low, high, step, unit):
        whole = isinstance(C.DEFAULTS[name], int)
        value_w = measure("1000 ms") + f(8)
        # The canvas is the track only, with a margin of u // 2 at each end (tests click at known fractions).
        sw_, sh_, pad = control_w - value_w, control_h, u // 2
        cv = tk.Canvas(parent_, width=sw_, height=sh_, bg=card, highlightthickness=0, cursor="hand2",
                       takefocus=1)
        cv.pack(side="left")
        now = [low]
        box = tk.Frame(parent_, bg=card, width=value_w, height=sh_)
        box.pack(side="left")
        box.pack_propagate(False)
        shown = tk.Label(box, bg=card, fg=dim, font=body, anchor="e")
        shown.pack(fill="both", expand=True)

        def draw(value=None):
            value = now[0] if value is None else value
            now[0] = value
            x = pad + (sw_ - 2 * pad) * (value - low) / (high - low)
            mid, t = sh_ // 2, max(2, f(4) // 2)
            cv.delete("all")
            if cv.focus_get() is cv:
                focus_ring(cv, 0, 0, sw_, sh_, f(4), card, card)
            cv.create_rectangle(pad, mid - t, sw_ - pad, mid + t, fill=TRACK, width=0)
            cv.create_rectangle(pad, mid - t, x, mid + t, fill=accent, width=0)
            r_ = pad                                       # Fluent's thumb: a dark disc with an accent dot
            rounded(cv, x - r_, mid - r_, x + r_, mid + r_, r_, THUMB, card)
            r2 = max(2, r_ * 5 // 9)
            rounded(cv, x - r2, mid - r2, x + r2, mid + r2, r2, accent, THUMB)
            shown.config(text=unit.format(int(value) if whole else value))

        def pick(e):
            frac = min(1.0, max(0.0, (e.x - pad) / (sw_ - 2 * pad)))
            value = low + round(frac * (high - low) / step) * step
            value = int(round(value)) if whole else round(value, 2)
            draw(value)
            change(name, value, 150)

        def nudge(steps=None, to=None):        # keys: a step, ten steps, or an end
            value = to if to is not None else now[0] + steps * step
            value = min(high, max(low, value))
            value = int(round(value)) if whole else round(value, 2)
            if value != now[0]:
                draw(value)
                change(name, value, 300)
            return "break"

        cv.bind("<Button-1>", lambda e: (cv.focus_set(), pick(e)))
        cv.bind("<B1-Motion>", pick)
        for key, steps in (("<Left>", -1), ("<Down>", -1), ("<Right>", 1), ("<Up>", 1),
                           ("<Prior>", 10), ("<Next>", -10)):
            cv.bind(key, lambda e, n=steps: nudge(n))
        cv.bind("<Home>", lambda e: nudge(to=low))
        cv.bind("<End>", lambda e: nudge(to=high))
        cv.bind("<FocusIn>", lambda e: draw())
        cv.bind("<FocusOut>", lambda e: draw())
        refreshers.append(lambda: draw(getattr(C, name)))
        located[name] = cv

    def segments(parent_, name, options):
        """A segmented choice, control_w wide, options of equal width; the chosen one is in the accent colour.
        Left and Right change it when it has the keyboard focus."""
        cv = tk.Canvas(parent_, width=control_w, height=control_h, bg=card, highlightthickness=0, cursor="hand2",
                       takefocus=1)
        cv.pack(side="right")
        var = tk.StringVar(win)
        values = [str(v) for v, _ in options]
        hover_at = [None]
        seg_w = control_w / len(options)

        def draw(*a):
            cv.delete("all")
            if cv.focus_get() is cv:
                focus_ring(cv, 0, 0, control_w, control_h, f(4), well, card)
            else:
                rounded(cv, 0, 0, control_w, control_h, f(4), well, card, ctl, 1)
            for i, (value, text) in enumerate(options):
                x0, x1 = round(i * seg_w), round((i + 1) * seg_w)
                chosen = str(value) == var.get()
                if chosen or hover_at[0] == i:
                    rounded(cv, x0 + 3, 3, x1 - 3, control_h - 3, f(3), accent if chosen else hot, well)
                cv.create_text((x0 + x1) / 2, control_h / 2, text=text, font=body,
                               fill=KNOB_DARK if chosen else (ON_HOT if hover_at[0] == i else dim))
                located[f"{name}:{value}"] = (cv, x0, 0, x1 - x0, control_h)

        def choose(i):
            i = max(0, min(len(values) - 1, i))
            if values[i] != var.get():
                var.set(values[i])
                change(name, typed(name, values[i]))

        def hover_to(i):
            if hover_at[0] != i:
                hover_at[0] = i
                draw()

        cv.bind("<Button-1>", lambda e: choose(int(e.x // seg_w)))
        cv.bind("<Motion>", lambda e: hover_to(min(len(values) - 1, int(e.x // seg_w))))
        cv.bind("<Leave>", lambda e: hover_to(None))
        cv.bind("<Left>", lambda e: choose(values.index(var.get()) - 1) if var.get() in values else None)
        cv.bind("<Right>", lambda e: choose(values.index(var.get()) + 1) if var.get() in values else None)
        cv.bind("<FocusIn>", draw)
        cv.bind("<FocusOut>", draw)
        var.trace_add("write", draw)
        refreshers.append(lambda: var.set(str(getattr(C, name))))

    def switch(parent_, name, on, off, card_cv):
        """Fluent's toggle switch with "On"/"Off" beside it; the whole card is clickable, Space toggles it when
        it has the keyboard focus."""
        w_, h_ = f(40), f(20)
        var = clean if name == "CLEAN_MODE" else tk.BooleanVar(win)
        cv = tk.Canvas(parent_, width=w_, height=h_, bg=card, highlightthickness=0, cursor="hand2", takefocus=1)
        cv.pack(side="right")
        word = tk.Label(parent_, bg=card, fg=fg, font=body)
        word.pack(side="right", padx=(0, f(12)))

        def draw(*a):
            cv.delete("all")
            focused = cv.focus_get() is cv
            r_ = h_ // 2
            if var.get():
                if focused:
                    focus_ring(cv, 0, 0, w_, h_, r_, accent, card)
                else:
                    rounded(cv, 0, 0, w_, h_, r_, accent, card)
                k = f(6) if focused else f(7)
                rounded(cv, w_ - r_ - k, r_ - k, w_ - r_ + k, r_ + k, k, KNOB_DARK, accent)
            else:
                rounded(cv, 0, 0, w_, h_, r_, card, card, fg if focused else BOX_EDGE, 2 if focused else 1)
                k = f(6)
                rounded(cv, r_ - k, r_ - k, r_ + k, r_ + k, k, KNOB, card)
            word.config(text="On" if var.get() else "Off")

        def toggle(e=None):
            var.set(not var.get())
            change(name, on if var.get() else off)
            return "break"

        var.trace_add("write", draw)
        for w in (cv, word):
            w.bind("<Button-1>", toggle)
            w.config(cursor="hand2")
        cv.bind("<space>", toggle)
        cv.bind("<FocusIn>", draw)
        cv.bind("<FocusOut>", draw)
        refreshers.append(lambda: var.set(getattr(C, name) != off))
        located[name] = card_cv
        return toggle

    for item, opts in items:
        kind = item[0]
        if kind == "column" and one_column:
            continue
        if kind == "column":
            columns.append(tk.Frame(body_frame, bg=bg))
            columns[-1].grid(row=0, column=len(columns) - 1, sticky="nsew", padx=(f(24), 0))
            body_frame.grid_columnconfigure(len(columns) - 1, weight=1, uniform="col")
        elif kind == "section":
            section(item[1])
        elif kind == "scale":
            _, name, label, low, high, step, unit = item
            _cv, right = card_row(label, opts)
            slider(right, name, low, high, step, unit)
        elif kind == "choice":
            _, name, label, options = item
            _cv, right = card_row(label, opts)
            segments(right, name, options)
        elif kind == "check":
            name, label = item[1], item[2]
            on, off = (item[3], item[4]) if len(item) > 3 else (True, False)
            flip = []
            card_cv, right = card_row(label, opts, click=lambda e, fl=flip: fl[0]())
            flip.append(switch(right, name, on, off, card_cv))

    def refresh():
        ready[0] = False
        for fn in refreshers:
            fn()
        win.after(250, lambda: ready.__setitem__(0, True))

    def reset():
        names = [item[1] for item, _ in items if item[0] not in ("section", "column")]
        ready[0] = True
        for n in names:
            pending[n] = None
        flush()
        refresh()

    def close():
        if timer[0]:
            win.after_cancel(timer[0])
        flush()
        log.info("settings closed")
        on_close()
        fade(win, 0.0, 80, win.destroy)

    foot = tk.Frame(win, bg=bg)
    foot.pack(fill="x", pady=(f(24), 0))
    footer_built.append(foot)
    status = tk.Label(foot, text="Changes are saved as you make them.", bg=bg, fg=dim, font=caption)

    def button(key, text, command, primary=False):
        b = Button(foot, text, command, m, kind="accent" if primary else "standard")
        b.pack(side="right", padx=(f(8), 0))
        located[key] = b

    button("done", "Done", close, primary=True)
    button("reset", "Reset to defaults", reset)
    button("file", "Open the settings file", lambda: os.startfile(config_path)
           if os.environ.get("TESSERAWALL_NO_DIALOGS") != "1" else log.info("would open %s", config_path))
    status.pack(side="left")

    def detach(widget):      # no app-wide bindings inside this window (see docstring)
        widget.bindtags(tuple(t for t in widget.bindtags() if t != "all"))
        for child in widget.winfo_children():
            detach(child)
    detach(win)
    win.close = close
    win.bind("<Escape>", lambda e: close())
    win.protocol("WM_DELETE_WINDOW", close)

    refresh()
    for _ in range(3):       # the cards measure themselves with their controls in; then the view takes
        win.update_idletasks()   # their size
        for cv in cards:
            cv.fit()
        win.update_idletasks()
        sync()
    w, h = win.winfo_reqwidth(), win.winfo_reqheight()
    win.geometry(f"+{mx + (mw - w) // 2}+{my + max(0, (mh - h) // 2 - f(20))}")
    win.attributes("-alpha", 0.0)
    win.deiconify()
    log.info("settings dark title bar: %s", dark_title_bar(win))
    if topmost:              # above the full-screen wall; must be set after the window is mapped
        win.attributes("-topmost", True)
    win.lift()
    win.focus_force()
    win.update()
    fade(win, 1.0, 120)

    def rect(v):             # a widget, or (canvas, x, y, w, h) for part of one (a segment)
        if isinstance(v, tuple):
            cv, x, y, w_, h_ = v
            return cv.winfo_rootx() + x, cv.winfo_rooty() + y, w_, h_
        return v.winfo_rootx(), v.winfo_rooty(), v.winfo_width(), v.winfo_height()
    log.info("settings shown: %s", " ".join("%s=%d,%d,%d,%d" % ((k,) + rect(v)) for k, v in located.items()))
    return win


def start_window(last_session: list, incoming: queue.Queue, checker: "updates.Checker | None" = None,
                 config_path: str | None = None) -> list | None:
    """The front door: shown when tesserawall is started with nothing to play.

    Returns the chosen items (paths, or (path, position) pairs for a resumed session), or None if the
    window was closed. It is a separate Tk root that is destroyed before the wall is created.
    """
    root = make_root()
    root.withdraw()                                       # built hidden and shown once, finished
    root.title("Tessera Wall")
    chosen: list = []
    chosen_plan: list = []                                # a templates.Plan, when a template was chosen
    u = text_unit(root)                                   # layout unit in pixels: 14 at 100 % scaling
    bg, panel, fg, dim, accent = BG, PANEL, FG, SOFT, ACCENT
    w, h = u * 42, u * 31
    mx, my, mw, mh = monitor_under_cursor()
    root.geometry(f"{w}x{h}+{mx + (mw - w) // 2}+{my + (mh - h) // 2}")
    root.configure(bg=bg, padx=u * 2, pady=u * 2)
    root.resizable(False, False)

    def font(scale=1.0, bold=False):
        return ("Segoe UI", -int(u * scale), "bold") if bold else ("Segoe UI", -int(u * scale))

    poll: list = []                                       # pending check_handed_over, cancelled on close
    jobs: list = []                                       # other pending after() calls, cancelled on close

    def close():
        for job in poll + jobs:
            try:
                root.after_cancel(job)
            except tk.TclError:
                pass
        root.destroy()

    def finish(items):
        if items:
            chosen.extend(items)
            close()
        else:
            status.config(text="No videos found in that selection.")

    def search():
        words = ask_text(root, "Search YouTube", "Search for:", "Search")
        if words and words.strip():
            import sources
            finish([sources.search_url(words)])

    def pick_files():
        patterns = " ".join("*" + e for e in sorted(C.VIDEO_EXTS))
        files = filedialog.askopenfilenames(parent=root, title="Choose videos",
                                            filetypes=[("Videos", patterns), ("All files", "*.*")])
        if files:
            finish(expand(list(files)))

    def pick_folder():
        folder = filedialog.askdirectory(parent=root, title="Choose a folder of videos")
        if folder:
            finish(expand([folder]))

    def pick_template():
        # Tests answer the (native, undrivable) folder dialog through this variable.
        folder = (os.environ.get("TESSERAWALL_TEST_PICK_FOLDER")
                  or filedialog.askdirectory(parent=root, title="Choose a folder of videos for the template"))
        if folder:
            plan = template_window([folder], config_path, parent=root)
            if plan and plan.items:
                chosen_plan.append(plan)
                close()

    m = metrics_for(root)
    f = m.f
    tk.Label(root, text="Tessera Wall", bg=bg, fg=TITLE, font=m.title).pack(anchor="w")
    tk.Label(root, text="Play several videos at once, side by side.", bg=bg, fg=DIM, font=m.body
             ).pack(anchor="w", pady=(0, f(16)))
    can_drop = hasattr(root, "drop_target_register")
    drop = tk.Canvas(root, bg=bg, highlightthickness=0, cursor="hand2", height=u * 8)
    drop.pack(fill="both", expand=True, pady=(0, f(12)))
    zone = {"state": "idle"}
    glyph = icon_font(root, f(28))

    def draw_zone(state=None):
        zone["state"] = state or zone["state"]
        w_, h_ = drop.winfo_width(), drop.winfo_height()
        if w_ < 10:
            return
        lit = zone["state"] == "drag"
        warm = zone["state"] == "hover"
        drop.delete("all")
        rounded(drop, 0, 0, w_, h_, f(8), LIT_WELL if lit else (HOT if warm else CARD), bg,
                ACCENT if lit else (WARM_EDGE if warm else EDGE), 2 if lit else 1)
        top = h_ // 2 - (f(22) if glyph else f(10))
        if glyph:                                          # an upload arrow, from Windows' icon font
            drop.create_text(w_ // 2, top - f(4), text="", font=glyph, fill=ACCENT if lit else DIM)
        drop.create_text(w_ // 2, top + (f(30) if glyph else 0), fill=ACCENT if lit else FG,
                         font=("Segoe UI Semibold", -f(16)),
                         text="Release to play" if lit else
                         ("Drop videos, folders or links here" if can_drop else "Choose what to play"))
        drop.create_text(w_ // 2, top + (f(54) if glyph else f(24)), fill=DIM, font=m.caption,
                         text="" if lit else "or click to choose videos  ·  Ctrl+V pastes a link")

    drop.bind("<Configure>", lambda e: draw_zone())
    drop.bind("<Enter>", lambda e: draw_zone("hover") if zone["state"] != "drag" else None)
    drop.bind("<Leave>", lambda e: draw_zone("idle") if zone["state"] != "drag" else None)
    drop.bind("<Button-1>", lambda e: pick_files())
    buttons = {}
    busy = [False]                                         # a template is being read: ignore clicks

    first = Button(root, "Choose videos…", pick_files, m, kind="accent", width="fill", height=f(40))
    first.pack(fill="x", pady=(0, f(8)))
    first.focus_set()
    buttons["videos"] = first
    trio = tk.Frame(root, bg=bg)             # the other ways in, side by side
    trio.pack(fill="x")
    for col, (key, text, command) in enumerate((("folder", "Choose a folder…", pick_folder),
                                                ("search", "Search YouTube…", search),
                                                ("template", "Use a template…", pick_template))):
        trio.grid_columnconfigure(col, weight=1, uniform="trio")
        b = Button(trio, text, command, m, width="fill", height=f(36))
        b.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else f(4), 0))
        buttons[key] = b

    def heading(text):
        lab = tk.Label(root, text=text, bg=bg, fg=FG, font=m.strong)
        lab.pack(anchor="w", pady=(f(16), f(8)))
        return lab

    chevron = icon_font(root, f(12))

    def list_card(key, title, detail, action):
        """A clickable card: title and grey detail on the left, a chevron on the right (Fluent's
        clickable SettingsCard)."""
        cv, inner = card_frame(root, m, click=lambda: None if busy[0] else action(), min_h=f(48))
        cv.pack(fill="x", pady=(0, f(4)))
        inner.grid_columnconfigure(0, weight=1)
        left = tk.Frame(inner, bg=CARD)
        left.grid(row=0, column=0, sticky="w")
        tk.Label(left, text=title, bg=CARD, fg=FG, font=m.body, anchor="w").pack(anchor="w")
        if detail:
            tk.Label(left, text=detail, bg=CARD, fg=DIM, font=m.caption, anchor="w").pack(anchor="w")
        tk.Label(inner, text="" if chevron else "›", bg=CARD, fg=DIM,
                 font=chevron or m.subtitle).grid(row=0, column=1, sticky="e")
        cv.wire()
        buttons[key] = cv
        return cv

    def videos(n):
        return f"{n} video{'s' if n != 1 else ''}"

    # Templates whose every slot names a folder need no folder chosen: one click opens them.
    import templates as T
    ready = [t for t in (T.load_templates(T.user_file_path(config_path))[0] if config_path else [])
             if not t.needs_chosen_folder][:4]
    walls = list_walls(config_path) if config_path else []
    if last_session or walls or ready:
        heading("Open again")
    if last_session:
        list_card("resume", "Last session", videos(len(last_session)), lambda: finish(last_session))
    for i, (name, items) in enumerate(walls):
        list_card(f"wall{i}", name, f"Saved wall · {videos(len(items))}", lambda items=items: finish(items))

    def play_ready(t):
        import threading
        import probe
        state: dict = {}
        status.config(text=f"Reading video shapes for “{t.name}”…")
        busy[0] = True
        for b in buttons.values():
            if isinstance(b, Button):
                b.set_enabled(False)

        def work():
            try:
                read = lambda files: probe.probe(files, probe.cache_path_for(config_path))
                _, per = T.gather([t], [], expand, read)
                state["plan"] = T.plan(t, {}, folder_shapes=per[t.name])
            except Exception as e:                         # say so, instead of a window stuck on "Reading…"
                log.exception("start window template %s failed", t.name)
                state["error"] = f"Couldn't read the videos for “{t.name}”: {e}"

        def wait():
            plan = state.get("plan")
            if plan is None and "error" in state:
                status.config(text=state["error"][:90])
                busy[0] = False
                for b in buttons.values():
                    if isinstance(b, Button):
                        b.set_enabled(True)
                return
            if plan is None:
                jobs.append(root.after(100, wait))
                return
            log.info("start window template %s: %d videos, rows=%s%s", t.name, len(plan.items), plan.rows,
                     f" ({plan.message})" if plan.message else "")
            if plan.items:
                chosen_plan.append(plan)
                close()
            else:
                status.config(text=plan.message[:90])
                busy[0] = False
                for b in buttons.values():
                    if isinstance(b, Button):
                        b.set_enabled(True)
        threading.Thread(target=work, daemon=True).start()
        jobs.append(root.after(100, wait))

    for i, t in enumerate(ready):
        list_card(f"tpl{i}", f"Template “{t.name}”", videos(t.count), lambda t=t: play_ready(t))

    # Recent and pinned channels, playlists and searches: one click opens a wall of them. The star pins one
    # (pinned ones stay listed, first); the cross forgets one.
    import sources
    remembered = sources.recent(config_path, limit=sources.RECENT_SHOWN) if config_path else []
    sources_heading = heading("Channels and searches") if remembered else None
    heading_h = (sources_heading.winfo_reqheight() + f(24)) if sources_heading else 0
    star_font = icon_font(root, f(14))

    def recent_row(i, d):
        src = d["source"]

        def open_it():
            if not busy[0]:
                log.info("start window recent picked: %s", src)
                finish([src])
        row, inner = card_frame(root, m, min_h=f(48), click=open_it)
        row.pack(fill="x", pady=(0, f(4)))
        inner.grid_columnconfigure(0, weight=1)
        tk.Label(inner, text=sources.menu_name(src, d.get("title")), bg=CARD, fg=FG, font=m.body, anchor="w"
                 ).grid(row=0, column=0, sticky="w")
        state = {"pinned": bool(d.get("pinned"))}
        icon = f(32)

        def star_text():
            if star_font:                                  # FavoriteStarFill / FavoriteStar
                return "" if state["pinned"] else ""
            return "★" if state["pinned"] else "☆"

        def toggle():
            state["pinned"] = not state["pinned"]
            sources.set_pinned(config_path, src, state["pinned"])
            log.info("start window %s %s", "pinned" if state["pinned"] else "unpinned", src)
            pin.fg = ACCENT if state["pinned"] else DIM
            pin.set_text(star_text())

        def drop_row():
            sources.forget(config_path, src)
            log.info("start window forgot %s", src)
            # Shrink the window by the row, so the drop zone (which takes spare room) doesn't grow and
            # push the rest of the list down under the pointer. The heading goes with the last row.
            gone = row.winfo_height() + f(4)
            row.destroy()
            for key in (f"recent{i}", f"pin{i}", f"forget{i}"):
                buttons.pop(key, None)                 # gone: nothing may configure them any more
            if not any(k.startswith("recent") for k in buttons) and sources_heading is not None:
                sources_heading.destroy()
                gone += heading_h
            root.geometry(f"{w}x{max(1, root.winfo_height() - gone)}")

        pin = Button(inner, star_text(), toggle, m, kind="subtle", width=icon, height=icon, behind=CARD,
                     font=star_font or m.body, fg=ACCENT if state["pinned"] else DIM)
        pin.grid(row=0, column=1, padx=(0, f(2)))
        cross = Button(inner, "" if star_font else "✕", drop_row, m, kind="subtle", width=icon,
                       height=icon, behind=CARD, font=icon_font(root, f(12)) or m.caption, fg=DIM)
        cross.grid(row=0, column=2)
        row.wire()
        buttons[f"recent{i}"], buttons[f"pin{i}"], buttons[f"forget{i}"] = row, pin, cross

    for i, d in enumerate(remembered):
        recent_row(i, d)
    footer = tk.Frame(root, bg=bg)
    footer.pack(fill="x", pady=(f(12), 0))
    status = tk.Label(footer, text="In the wall: H shows the controls, Esc exits.", bg=bg, fg=DIM, font=m.caption)
    status.pack(side="left")
    open_settings: list = []

    def show_settings():
        if not open_settings and config_path:
            open_settings.append(settings_window(root, config_path, lambda names: C.load(config_path),
                                                 lambda: open_settings.clear()))

    settings_link = Button(footer, "Settings", show_settings, m, kind="subtle")
    settings_link.pack(side="right")
    buttons["settings"] = settings_link
    collecting: list = []

    def copy_diagnostics():
        """A report for a bug report (diagnostics.py), collected off the Tk thread: it runs mpv and
        yt-dlp's helpers for their versions, about a second."""
        if collecting:
            return
        import threading
        import diagnostics
        result: list = []
        collecting.append(True)
        status.config(text="Collecting diagnostics…")

        def work():
            try:
                result.append(diagnostics.report())
            except Exception as e:                         # shown, not lost in a dead thread
                log.exception("diagnostics failed")
                result.append(e)

        def wait():
            if not result:
                jobs.append(root.after(100, wait))
                return
            collecting.clear()
            text = result[0]
            if isinstance(text, Exception) or not diagnostics.copy_text(text):
                status.config(text="Could not copy the diagnostics. Attach %TEMP%\\tesserawall.log instead.")
                return
            log.info("diagnostics copied: %d lines", text.count("\n") + 1)
            status.config(text="Diagnostics copied. Paste them into a GitHub issue.")
        threading.Thread(target=work, name="diagnostics", daemon=True).start()
        jobs.append(root.after(100, wait))

    diag_link = Button(footer, "Copy diagnostics", copy_diagnostics, m, kind="subtle")
    diag_link.pack(side="right", padx=(0, f(4)))
    buttons["diagnostics"] = diag_link

    if can_drop:
        try:
            from tkinterdnd2 import DND_FILES, DND_TEXT
            root.drop_target_register(DND_FILES, DND_TEXT)
            def drag_enter(e):
                draw_zone("drag")
                log.info("drop zone highlighted")
                return e.action

            def drag_leave(e):
                draw_zone("idle")
                return e.action

            def dropped(e):
                draw_zone("idle")
                finish(dropped_items(root, e.data))
                return e.action

            root.dnd_bind("<<DropEnter>>", drag_enter)
            root.dnd_bind("<<DropLeave>>", drag_leave)
            root.dnd_bind("<<Drop>>", dropped)
        except Exception as e:
            log.info("start window: drag-and-drop unavailable: %s", e)
    root.bind("<Escape>", lambda e: close())
    root.protocol("WM_DELETE_WINDOW", close)

    def paste(e=None):
        def done(items):
            try:
                if not root.winfo_exists():
                    return
            except tk.TclError:
                return
            log.info("start window paste: %s item(s)", "no answer" if items is None else len(items))
            if items:
                finish(items)
            elif items is None:
                status.config(text="The app that copied this is not answering. Try copying it again.")
            else:
                status.config(text="Nothing to play on the clipboard: copy a video link or file first.")
        paste_async(root, done)
    for seq in ("<Control-v>", "<Control-V>"):
        root.bind(seq, paste)

    update_link: list = []

    def fit():
        """Grow (never shrink) the window to its contents: saved walls, the template button and the
        update link can add up to more than the design height. The drop zone takes any spare room."""
        root.update_idletasks()
        root.geometry(f"{w}x{max(h, root.winfo_reqheight())}")

    def show_update(found):
        """Fluent's info bar: a card with an accent edge, the news, and a Download button, above the footer."""
        bar, inner = card_frame(root, m, accent_edge=True, min_h=f(48))
        bar.pack(fill="x", pady=(f(8), 0), before=footer)       # a banner above the footer
        inner.grid_columnconfigure(0, weight=1)
        tk.Label(inner, text=f"Tessera Wall {found['version']} is available.", bg=CARD, fg=FG, font=m.body,
                 anchor="w").grid(row=0, column=0, sticky="w")
        link = Button(inner, "Download", lambda: updates.open_release_page(found["url"]), m, kind="accent",
                      behind=CARD)
        link.grid(row=0, column=1, sticky="e")
        root.update_idletasks()
        root.geometry(f"{w}x{root.winfo_height() + bar.winfo_reqheight() + f(12)}")  # room, window stays put
        update_link.append(link)

        def report():   # once the button is on screen; a drawn button has its width before it has a place
            try:
                if not link.winfo_viewable() or link.winfo_rootx() == link.winfo_rooty() == 0:
                    root.after(30, report)
                    return
            except tk.TclError:          # the window was closed meanwhile
                return
            log.info("start window update at %d,%d %dx%d: %s", link.winfo_rootx(), link.winfo_rooty(),
                     link.winfo_width(), link.winfo_height(), found["version"])
        report()

    def check_handed_over():  # files sent by a later launch (right-click, Send To) open the wall
        items = []
        while not incoming.empty():
            items.append(incoming.get_nowait())
        if items:
            finish(items)
            return
        if checker and checker.result and not update_link:
            show_update(checker.result)
        poll[:] = [root.after(150, check_handed_over)]
    poll[:] = [root.after(150, check_handed_over)]
    fit()
    root.attributes("-alpha", 0.0)
    root.deiconify()
    log.info("start window dark title bar: %s", dark_title_bar(root))
    root.update()
    for key, b in {**buttons, "drop": drop}.items():      # positions, so tests can click the real buttons
        log.info("start window %s at %d,%d %dx%d", key, b.winfo_rootx(), b.winfo_rooty(),
                 b.winfo_width(), b.winfo_height())
    root.attributes("-topmost", True)                     # come to the front even if launched in the background
    root.lift()
    root.focus_force()
    fade(root, 1.0, 120)
    root.after(400, lambda: root.attributes("-topmost", False))
    root.mainloop()
    return chosen_plan[0] if chosen_plan else (chosen or None)


def template_window(folders: list, config_path: str | None, parent=None) -> "templates.Plan | None":
    """Choose a template for the videos in `folders`. Reads the videos' shapes first (cached after the
    first time, with progress shown), then lists Best fit and every template with how many matching
    videos it would get. Returns the Plan chosen, or None if the window was closed.

    With `parent` (the start window) it is a modal window over it; without (Explorer's "Play as
    template" and --choose-template) it is its own window."""
    import random
    import threading
    import probe
    import templates as T

    own = parent is None
    win = make_root() if own else tk.Toplevel(parent)
    win.withdraw()
    if not own:
        # Before it is shown: on Windows, making an already visible window transient leaves it unmapped,
        # so a modal window opened that way never appeared and its grab froze the start window.
        win.transient(parent)
    win.title("Tessera Wall – Templates")
    u = text_unit(win)
    bg, panel, fg, dim, accent = BG, PANEL, FG, SOFT, ACCENT
    win.configure(bg=bg, padx=u * 2, pady=u * 2)
    win.resizable(False, False)
    font = lambda s=1.0, b=False: ("Segoe UI", -int(u * s), "bold") if b else ("Segoe UI", -int(u * s))
    result: list = []
    mx, my, mw, mh = monitor_under_cursor()
    tpl_path = T.user_file_path(config_path) if config_path else None
    all_templates, problems, options = T.load_templates(tpl_path)
    for p in problems:
        log.warning("templates: %s", p)
    paths = expand(list(folders))
    name = ", ".join(os.path.basename(os.path.normpath(f)) or f for f in folders)
    state = {"done": 0, "total": len(paths), "shapes": None, "per_template": {}}

    m = metrics_for(win)
    tk.Label(win, text="Choose a template", bg=bg, fg=TITLE, font=m.title).pack(anchor="w")
    tk.Label(win, text=f"{name} – {len(paths)} video{'s' if len(paths) != 1 else ''}", bg=bg, fg=DIM,
             font=m.body, wraplength=u * 36, justify="left").pack(anchor="w", pady=(0, m.f(16)))
    status = tk.Label(win, text="Reading video shapes…", bg=bg, fg=DIM, font=m.caption)
    status.pack(anchor="w", pady=(0, m.f(8)))
    body = tk.Frame(win, bg=bg)
    body.pack(fill="x")
    located: dict = {}

    jobs: list = []                                     # pending after() calls, cancelled on close

    def later(ms, fn):
        jobs.append(win.after(ms, fn))

    def close(plan=None):
        if plan:
            result.append(plan)
        for job in jobs:
            try:
                win.after_cancel(job)
            except tk.TclError:
                pass
        if own:
            win.destroy()
        else:
            win.grab_release()
            win.destroy()

    def choose(make):
        plan = make()
        log.info("template chosen: %s, %d videos, rows=%s%s", plan.name, len(plan.items), plan.rows,
                 f" ({plan.message})" if plan.message else "")
        close(plan)

    chevron = icon_font(win, m.f(12))

    def entry(key, title, detail, command, enabled=True, primary=False):
        """A template as a clickable card: name, how many videos it gets here, a chevron. The best fit,
        the default, has an accent edge; a template with no matching videos here is greyed and inert."""
        cv, inner = card_frame(body, m, click=command if enabled else None, min_h=m.f(48), accent_edge=primary)
        cv.pack(fill="x", pady=(0, m.f(4)))
        inner.grid_columnconfigure(0, weight=1)
        left = tk.Frame(inner, bg=CARD)
        left.grid(row=0, column=0, sticky="w")
        tk.Label(left, text=title, bg=CARD, fg=FG if enabled else FAINT, font=m.strong if primary else m.body,
                 anchor="w").pack(anchor="w")
        if detail:
            tk.Label(left, text=detail, bg=CARD, fg=DIM if enabled else FAINT, font=m.caption, anchor="w"
                     ).pack(anchor="w")
        if enabled:
            tk.Label(inner, text="\uE76C" if chevron else "\u203a", bg=CARD, fg=DIM,
                     font=chevron or m.subtitle).grid(row=0, column=1, sticky="e")
        cv.wire()
        located[key] = cv

    def build():
        shapes = state["shapes"]
        known = sum(1 for a in shapes.values() if a)
        status.config(text=f"{known} of {len(shapes)} files are playable videos." if known else
                      "No playable videos in that folder.")
        if not known:
            return
        most = options.get("best_fit_max", T.BEST_FIT_MAX)
        preview = T.best_fit(shapes, mw, mh, C.MAX_CROP, C.BALANCE_WEIGHT, most, random.Random(0))
        entry("best", preview.name, "", lambda: choose(lambda: T.best_fit(
            shapes, mw, mh, C.MAX_CROP, C.BALANCE_WEIGHT, most)), primary=True)
        for i, t in enumerate(all_templates):
            own = state["per_template"].get(t.name, {})
            got, need = T.availability(t, shapes, own)
            detail = (f"{need} videos" if got == need else f"Only {got} of {need} here" if got else
                      "No matching videos here")
            entry(f"t{i}", t.name, detail, lambda t=t, own=own: choose(lambda: T.plan(t, shapes, folder_shapes=own)),
                  enabled=got > 0)
        win.update_idletasks()
        for _ in range(3):                       # the cards size themselves to their content first; each
            win.update()                         # resize is another layout pass
        place()
        win.update()
        for key, b in located.items():           # positions, so tests can click the real buttons
            log.info("template window %s at %d,%d %dx%d", key, b.winfo_rootx(), b.winfo_rooty(),
                     b.winfo_width(), b.winfo_height())

    def work():
        # One read for the chosen folder and every folder a template's slots name.
        read = lambda files: probe.probe(files, probe.cache_path_for(config_path or C.user_config_path()),
                                         progress=lambda d, n: state.update(done=d, total=n))
        try:
            shapes, per_template = T.gather(all_templates, list(folders), expand, read)
        except Exception as e:                             # say so, instead of a progress line forever
            log.exception("template window: reading shapes failed")
            state["error"] = f"Couldn't read the video shapes: {e}"
            return
        state["per_template"] = per_template
        state["shapes"] = shapes

    def poll():
        if state.get("error"):
            status.config(text=state["error"][:90])
            return
        if state["shapes"] is not None:
            build()
            return
        status.config(text=f"Reading video shapes… {state['done']} of {state['total']}")
        later(100, poll)

    def place():
        win.update_idletasks()
        w, h = max(win.winfo_reqwidth(), u * 40), win.winfo_reqheight()
        win.geometry(f"{w}x{h}+{mx + (mw - w) // 2}+{my + (mh - h) // 2}")

    win.bind("<Escape>", lambda e: close())
    win.protocol("WM_DELETE_WINDOW", close)
    threading.Thread(target=work, daemon=True).start()
    place()
    win.attributes("-alpha", 0.0)
    win.deiconify()
    log.info("template window dark title bar: %s", dark_title_bar(win))
    win.attributes("-topmost", True)
    win.lift()
    win.focus_force()
    fade(win, 1.0, 120)
    later(400, lambda: win.attributes("-topmost", False))
    later(100, poll)
    if own:
        win.mainloop()
    else:
        win.update()                    # visible first: a grab on a window that is not shown freezes input
        log.info("template window shown: %s", bool(win.winfo_ismapped()))
        win.grab_set()
        parent.wait_window(win)
    return result[0] if result else None
