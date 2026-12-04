"""The Look panel (V): choose one shader for every video and tune it with sliders.

The wall does the talking to players (Wall.set_look, set_look_value, reset_look, look_published); this window
only shows what hookdial publishes and passes the user's changes on. Built from ui.py's controls (cards, the
slider look, Button, popup_list) so it matches the Settings window. Colours are read from `ui` when drawn, so
a contrast theme applied at start is followed.
"""
from __future__ import annotations

import logging
import math
import os
import time
import tkinter as tk
from tkinter import filedialog

import looks
import ui
from shaders_window import shaders_window
from winapi import monitor_under_cursor

log = logging.getLogger("tesserawall")
POLL_MS = 250                  # how often the panel looks at what hookdial published
SEND_MS = 40                   # a dragged slider sends at most this often


def decimals_for(step: float) -> int:
    """Decimals that show a slider's step exactly (0.25: 2, 0.0025: 4), at most 4; a step with no short decimal
    form (a range of 1/3) gets as many as its first significant digit needs."""
    if step >= 1:
        return 0
    for d in range(5):
        if abs(round(step, d) - step) <= step * 1e-6:
            return d
    return min(4, max(0, -math.floor(math.log10(step) + 1e-9)))


def look_window(parent, wall, topmost: bool = False) -> tk.Toplevel:
    m = ui.metrics_for(parent)
    u, f = m.u, m.f
    log.info("look panel text unit %d", u)   # a slider's inner margin is u // 2 (tests click along it)
    win = tk.Toplevel(parent)
    win.withdraw()
    win.title("Tessera Wall – Look")
    win.configure(bg=ui.BG, padx=f(28), pady=f(22))
    win.resizable(False, False)
    mx, my, mw, mh = monitor_under_cursor()
    panel_w = f(560)
    control_w, control_h = f(220), f(32)
    value_w = m.measure(win, "-0000.0000") + f(8)
    state = {"sig": None, "closed": False, "poll": None, "defaults_due": None, "defaults_late": None}
    pending: dict = {}             # control name -> value waiting to be sent
    send_timer = [None]

    tk.Label(win, text="Look", bg=ui.BG, fg=ui.TITLE, font=m.title).pack(anchor="w")
    tk.Label(win, text="One shader on every video. Moving a slider changes all of them.", bg=ui.BG, fg=ui.DIM,
             font=m.caption, anchor="w").pack(anchor="w", pady=(0, f(14)))

    # The shader: a button that opens the list of shaders found.
    row = tk.Frame(win, bg=ui.BG)
    row.pack(fill="x", pady=(0, f(10)))
    tk.Label(row, text="Shader", bg=ui.BG, fg=ui.FG, font=m.body).pack(side="left")

    def current_name():
        return looks.shader_name(wall.look["shader"]) if wall.look["shader"] else "None"

    chooser = ui.Button(row, current_name() + "  ▾", lambda: open_list(), m, width=control_w + value_w)
    chooser.pack(side="right")

    # What the look costs the graphics card on this wall (looks.cost_line); empty without a look or cost data.
    cost = tk.Label(win, text="", bg=ui.BG, fg=ui.DIM, font=m.caption, anchor="w", justify="left",
                    wraplength=panel_w)
    cost.pack(anchor="w", fill="x", pady=(0, f(10)))

    # The sliders, in a view that scrolls when a shader has more than the screen holds.
    middle = tk.Frame(win, bg=ui.BG)
    middle.pack(fill="x")
    view = tk.Canvas(middle, bg=ui.BG, highlightthickness=0, width=panel_w, height=1)
    view.pack(side="left")
    body = tk.Frame(view, bg=ui.BG)
    view.create_window(0, 0, anchor="nw", window=body, width=panel_w)
    max_view_h = int(mh * 0.6)

    def sync_view(e=None):
        h = body.winfo_reqheight()
        view.config(height=max(1, min(h, max_view_h)), scrollregion=(0, 0, panel_w, h))
    body.bind("<Configure>", sync_view)
    view.config(yscrollincrement=f(16))
    win.bind("<MouseWheel>", lambda e: view.yview_scroll(int(-e.delta / 120) * 3, "units")
             if body.winfo_reqheight() > view.winfo_height() else None)

    foot = tk.Frame(win, bg=ui.BG)
    foot.pack(fill="x", pady=(f(18), 0))
    status = tk.Label(foot, text="", bg=ui.BG, fg=ui.DIM, font=m.caption, anchor="w", justify="left",
                      wraplength=f(300))
    done_b = ui.Button(foot, "Done", lambda: close(), m, kind="accent")
    done_b.pack(side="right", padx=(f(8), 0))
    reset_b = ui.Button(foot, "Reset values", lambda: reset(), m)
    reset_b.pack(side="right", padx=(f(8), 0))
    status.pack(side="left", fill="x", expand=True)

    def detach(widget):      # keys and clicks here must not reach the wall's app-wide bindings (as Settings)
        widget.bindtags(tuple(t for t in widget.bindtags() if t != "all"))
        for child in widget.winfo_children():
            detach(child)

    # ---- the list of shaders -------------------------------------------------------------------------
    def choose(path):
        problem = looks.problem_for(wall.config_path, path) if path else None
        if problem:
            # A shader the wall switched off before is put back only by a deliberate choice (plan 2.4a), every time.
            wall.dialog_open = True
            try:
                again = ui.ask_confirm(win, "Use this shader again?", looks.problem_text(problem), "Use it",
                                       topmost=True)
            finally:
                wall.dialog_open = False
            log.info("shader with a problem record %s: %s", looks.shader_name(path), "used" if again else "not used")
            if not again:
                return
        flush()
        wall.set_look(path)
        chooser.set_text(current_name() + "  ▾")
        state["sig"] = None                      # rebuild the sliders for the new shader
        build([], "Loading the shader…" if path else "")

    def add_file():
        wall.dialog_open = True
        try:
            path = filedialog.askopenfilename(parent=win, title="Choose a shader",
                                              filetypes=[("mpv shaders", "*.glsl *.hook"), ("All files", "*.*")])
        finally:
            wall.dialog_open = False
        if path:
            choose(os.path.normpath(path))

    def open_folder():
        folder = looks.shader_folders(wall.config_path)[0]
        os.makedirs(folder, exist_ok=True)
        if os.environ.get("TESSERAWALL_NO_DIALOGS") == "1":
            log.info("would open %s", folder)
        else:
            os.startfile(folder)

    def open_more():
        if state.get("more") is not None:
            try:
                state["more"].lift()
                return
            except tk.TclError:
                pass
        state["more"] = shaders_window(win, wall, topmost=True)

    def open_list():
        current = wall.look["shader"]
        found = looks.list_shaders(looks.shader_folders(wall.config_path))
        entries = [("None", "✓" if not current else "", lambda: choose(""))]
        entries += [(name + (f"  ·  {cls}" if (cls := looks.cost_class(path)) else ""),
                     "✓" if os.path.normcase(path) == os.path.normcase(current or "") else "",
                     lambda p=path: choose(p)) for name, path in found]
        if current and all(os.path.normcase(p) != os.path.normcase(current) for _, p in found):
            entries.append((looks.shader_name(current), "✓", lambda: None))
        entries += [("Get more shaders…", "", open_more), ("Choose a file…", "", add_file),
                    ("Open the shaders folder", "", open_folder)]
        log.info("look list: %d shader(s)", len(found))
        ui.popup_list(win, chooser.winfo_rootx(), chooser.winfo_rooty() + chooser.winfo_height() + 4, entries, m)

    # ---- sliders -------------------------------------------------------------------------------------
    def send(name, value):
        pending[name] = value
        if send_timer[0] is None:
            send_timer[0] = win.after(SEND_MS, flush)

    def flush():
        if send_timer[0] is not None:
            win.after_cancel(send_timer[0])
            send_timer[0] = None
        for name, value in list(pending.items()):
            wall.set_look_value(name, value)
        pending.clear()

    def slider(parent_, c):
        stored = (wall.look["values"].get(wall.look["shader"]) or {}).get(c["name"])
        enum, low, high, step = c["enum"], c["low"], c["high"], c["step"]
        if enum:
            start = stored if stored in enum else c["value"]
            now = [enum.index(start) if start in enum else 0]
        else:
            start = stored if isinstance(stored, (int, float)) else c["value"]
            now = [min(high, max(low, start))]
        fine, coarse = c.get("fine", step), c.get("coarse", step)
        digits = 0 if c["whole"] else decimals_for(fine)     # as hookdial's menu: enough to show a Ctrl step
        sw_, sh_, pad = control_w, control_h, u // 2
        cv = tk.Canvas(parent_, width=sw_, height=sh_, bg=ui.CARD, highlightthickness=0, cursor="hand2",
                       takefocus=1)
        cv.pack(side="left")
        box = tk.Frame(parent_, bg=ui.CARD, width=value_w, height=sh_)
        box.pack(side="left")
        box.pack_propagate(False)
        shown = tk.Label(box, bg=ui.CARD, fg=ui.DIM, font=m.body, anchor="e")
        shown.pack(fill="both", expand=True)

        def text(v):
            if enum:
                return enum[int(v)]
            return f"{int(round(v))}" if c["whole"] else f"{v:.{digits}f}"

        def draw(value=None):
            value = now[0] if value is None else value
            now[0] = value
            x = pad + (sw_ - 2 * pad) * (value - low) / (high - low)
            mid, t = sh_ // 2, max(2, f(4) // 2)
            cv.delete("all")
            if cv.focus_get() is cv:
                ui.focus_ring(cv, 0, 0, sw_, sh_, f(4), ui.CARD, ui.CARD)
            cv.create_rectangle(pad, mid - t, sw_ - pad, mid + t, fill=ui.TRACK, width=0)
            cv.create_rectangle(pad, mid - t, x, mid + t, fill=ui.ACCENT, width=0)
            ui.rounded(cv, x - pad, mid - pad, x + pad, mid + pad, pad, ui.THUMB, ui.CARD)
            r2 = max(2, pad * 5 // 9)
            ui.rounded(cv, x - r2, mid - r2, x + r2, mid + r2, r2, ui.ACCENT, ui.THUMB)
            shown.config(text=text(value))

        def value_out(v):
            if enum:
                return enum[int(v)]
            return int(round(v)) if c["whole"] else round(v, digits + 2)

        def put(v):
            v = min(high, max(low, v))
            v = round((v - low) / fine) * fine + low
            v = min(high, max(low, v))
            v = int(round(v)) if c["whole"] else round(v, digits + 2)
            if v != now[0]:
                draw(v)
                send(c["name"], value_out(v))

        def pick(e):
            put(low + (e.x - pad) / max(1, sw_ - 2 * pad) * (high - low))

        cv.bind("<Button-1>", lambda e: (cv.focus_set(), pick(e)))
        cv.bind("<B1-Motion>", pick)
        cv.bind("<ButtonRelease-1>", lambda e: flush())
        # As hookdial's menu: Shift moves ten steps, Ctrl a tenth of one. Page Up/Down stay ten steps.
        for key, by in (("<Left>", -step), ("<Down>", -step), ("<Right>", step), ("<Up>", step),
                        ("<Shift-Left>", -coarse), ("<Shift-Down>", -coarse),
                        ("<Shift-Right>", coarse), ("<Shift-Up>", coarse),
                        ("<Control-Left>", -fine), ("<Control-Down>", -fine),
                        ("<Control-Right>", fine), ("<Control-Up>", fine),
                        ("<Prior>", 10 * step), ("<Next>", -10 * step)):
            cv.bind(key, lambda e, by=by: (put(now[0] + by), "break")[1])
        cv.bind("<Home>", lambda e: (put(low), "break")[1])
        cv.bind("<End>", lambda e: (put(high), "break")[1])
        cv.bind("<FocusIn>", lambda e: draw())
        cv.bind("<FocusOut>", lambda e: draw())
        draw()
        return cv

    def build(ctrls, message):
        for w in body.winfo_children():
            w.destroy()
        located = {"chooser": chooser, "reset": reset_b, "done": done_b}
        for c in ctrls:
            cv, inner = ui.card_frame(body, m, min_h=f(56))
            cv.pack(fill="x", pady=(0, f(4)))
            inner.grid_columnconfigure(0, weight=1)
            left = tk.Frame(inner, bg=ui.CARD)
            left.grid(row=0, column=0, sticky="w")
            tk.Label(left, text=c["name"], bg=ui.CARD, fg=ui.FG, font=m.body, anchor="w").pack(anchor="w")
            if c.get("desc"):
                tk.Label(left, text=c["desc"], bg=ui.CARD, fg=ui.DIM, font=m.caption, anchor="w", justify="left",
                         wraplength=panel_w - control_w - value_w - f(80)).pack(anchor="w")
            right = tk.Frame(inner, bg=ui.CARD)
            right.grid(row=0, column=1, sticky="e", padx=(f(12), 0))
            located["slider:" + c["name"]] = slider(right, c)
            cv.wire()
        status.config(text=message or "", fg=ui.ERROR if isinstance(message, looks.Problem) else ui.DIM)
        reset_b.set_enabled(bool(ctrls))
        detach(body)
        win.update_idletasks()
        sync_view()
        view.yview_moveto(0)
        def log_layout():                     # the end-to-end test clicks at these (tests/looks_test.py)
            try:
                log.info("look panel layout: %s", " ".join(
                    f"{k}={w.winfo_rootx()},{w.winfo_rooty()},{w.winfo_width()},{w.winfo_height()}"
                    for k, w in located.items()))
            except tk.TclError:               # rebuilt or closed meanwhile
                pass
        win.after(200, log_layout)            # once the window is placed and drawn

    def show_cost():
        line = looks.cost_line(wall.look["shader"], wall.look_enlarged())
        text, level = line if line else ("", "info")
        colour = ui.ERROR if level == "over" else ui.FG if level == "near" else ui.DIM
        if cost.cget("text") != text or str(cost.cget("fg")) != str(colour):
            cost.config(text=text, fg=colour)
            if text:
                log.info("look cost (%s): %s", level, text)

    def poll():
        state["poll"] = None
        if state["closed"]:
            return
        if chooser.text != current_name() + "  ▾":    # the wall switched the look off (Wall.look_crashed)
            chooser.set_text(current_name() + "  ▾")
            state["sig"] = None
        show_cost()
        # A failing shader shows through hookdial's per-shader status (controls() turns it into the message),
        # which clears once the shader loads; its last_error is never cleared, so it is not used here.
        published, _ = wall.look_published()
        shader = wall.look["shader"]
        ctrls, message = looks.controls(published, shader)
        if shader and not wall.look_ref:
            message = "Waiting for a video to play…"
        if state["defaults_due"] is not None:
            # After Reset: build once the players report the defaults (or after 2 s), not from values that
            # are still the old ones, which would then stay on screen.
            at_defaults = all(c["value"] == c["default"] for c in ctrls)
            if not at_defaults and time.monotonic() < state["defaults_due"]:
                state["poll"] = win.after(POLL_MS, poll)
                return
            # Built now either way; if the defaults were not there yet, rebuild once when they arrive (a heavy
            # shader's players can take longer), since the slider signature below does not include values.
            state["defaults_late"] = None if at_defaults else time.monotonic() + 10.0
            state["defaults_due"] = None
        elif state["defaults_late"] is not None:
            if time.monotonic() > state["defaults_late"]:
                state["defaults_late"] = None
            elif ctrls and all(c["value"] == c["default"] for c in ctrls):
                state["defaults_late"], state["sig"] = None, None
        sig = (shader, tuple((c["name"], c["low"], c["high"], tuple(c["enum"] or ())) for c in ctrls))
        if sig != state["sig"]:
            state["sig"] = sig
            build(ctrls, message)
            log.info("look panel: %s, %d slider(s)%s", looks.shader_name(shader) if shader else "none",
                     len(ctrls), f" ({message})" if message else "")
        elif message and status.cget("text") != message:
            # The sliders stay, the line changes: a compile error after a value change, or "no values to tune"
            # once a shader with none has loaded (its empty list looks the same as while loading).
            status.config(text=message, fg=ui.ERROR if isinstance(message, looks.Problem) else ui.DIM)
        elif not message:
            saved = "Saved for next time." if shader else ""     # with no shader there is nothing to save
            if status.cget("text") != saved:
                status.config(text=saved, fg=ui.DIM)
        state["poll"] = win.after(POLL_MS, poll)

    def reset():
        pending.clear()
        wall.reset_look()
        state["sig"] = None                      # rebuild from the defaults once hookdial has them
        state["defaults_due"] = time.monotonic() + 2.0

    def close():
        if state["closed"]:
            return
        state["closed"] = True
        if state["poll"]:
            win.after_cancel(state["poll"])
        flush()
        wall.look_closed()
        ui.fade(win, 0.0, 80, win.destroy)

    build([], "")
    detach(win)
    win.close = close
    win.bind("<Escape>", lambda e: close())
    for seq in ("<v>", "<V>"):            # V opened it, so V closes it too: the panel has the keys once open
        win.bind(seq, lambda e: close())
    win.protocol("WM_DELETE_WINDOW", close)
    win.update_idletasks()
    w, h = win.winfo_reqwidth(), win.winfo_reqheight()
    win.geometry(f"+{mx + mw - w - f(40)}+{my + f(60)}")   # at the right, so the videos stay in sight
    win.attributes("-alpha", 0.0)
    win.deiconify()
    ui.dark_title_bar(win)
    if topmost:
        win.attributes("-topmost", True)
    win.lift()
    win.focus_force()
    ui.fade(win, 1.0, 120)
    poll()
    return win
