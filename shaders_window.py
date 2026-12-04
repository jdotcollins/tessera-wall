"""Get more shaders: the bundled catalogue as a list, with a preview, the licence and Install / Remove per shader.

Opened from the Look panel's shader list. Showing it reads only local files (shader_downloads); the network is
used when a preview or Install is clicked, one at a time. A download runs on a worker thread and reports back
through a queue the window polls, so the wall never waits on it. Installed shaders appear in the Look panel's
list like any other file in Tessera Wall's shaders folder.
"""
from __future__ import annotations

import logging
import os
import queue
import subprocess
import threading
import tkinter as tk
import webbrowser

import shader_downloads as D
import ui
from winapi import monitor_under_cursor

log = logging.getLogger("tesserawall")
POLL_MS = 150


def shaders_window(parent, wall, topmost: bool = False, on_installed=None) -> tk.Toplevel:
    m = ui.metrics_for(parent)
    f = m.f
    cat = D.load_catalogue()
    win = tk.Toplevel(parent)
    win.withdraw()
    win.title("Tessera Wall – Get more shaders")
    win.configure(bg=ui.BG, padx=f(28), pady=f(22))
    win.resizable(False, False)
    mx, my, mw, mh = monitor_under_cursor()
    panel_w = f(640)
    results: queue.Queue = queue.Queue()
    state = {"busy": None, "closed": False, "poll": None}
    rows: dict = {}                         # file name -> {"action": Button, "entry": entry}

    tk.Label(win, text="Get more shaders", bg=ui.BG, fg=ui.TITLE, font=m.title).pack(anchor="w")
    version = f" (catalogue {cat['version']})" if cat["version"] else ""
    tk.Label(win, text="Shaders chosen and checked for Tessera Wall. Each download is checked against the "
                       f"catalogue that came with this version{version}; a file that differs is not kept.",
             bg=ui.BG, fg=ui.DIM, font=m.caption, anchor="w", justify="left", wraplength=panel_w).pack(anchor="w")
    tk.Label(win, text="Previews and downloads come from GitHub (github.com, raw.githubusercontent.com, "
                       "gist.githubusercontent.com) only when you click. Nothing about you or your settings is sent.",
             bg=ui.BG, fg=ui.DIM, font=m.caption, anchor="w", justify="left",
             wraplength=panel_w).pack(anchor="w", pady=(f(4), f(14)))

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
    win.bind("<MouseWheel>", lambda e: view.yview_scroll(int(-e.delta / 120) * 3, "units"))

    foot = tk.Frame(win, bg=ui.BG)
    foot.pack(fill="x", pady=(f(18), 0))
    status = tk.Label(foot, text="", bg=ui.BG, fg=ui.DIM, font=m.caption, anchor="w", justify="left",
                      wraplength=f(440))
    done_b = ui.Button(foot, "Done", lambda: close(), m, kind="accent")
    done_b.pack(side="right")
    status.pack(side="left", fill="x", expand=True)

    def say(text, problem=False):
        status.config(text=text, fg=ui.ERROR if problem else ui.DIM)

    # ---- one card per shader -------------------------------------------------------------------------
    def action_text(entry):
        s = D.status(entry, wall.config_path)
        name = D.file_name(entry)
        if s == "installed":
            return ("Remove" if name in D.installed(wall.config_path) else "Installed"), s
        return ("Install" if s == "available" else "Name in use"), s

    def refresh(name):
        row = rows[name]
        text, s = action_text(row["entry"])
        row["action"].set_text(text)
        mine = s == "installed" and name in D.installed(wall.config_path)
        row["action"].set_enabled(state["busy"] is None and (s == "available" or mine))

    def refresh_all():
        for name in rows:
            refresh(name)
        win.after(200, log_layout)

    def log_layout():          # the end-to-end test clicks at these (tests/shaders_ui_test.py)
        try:
            items = [f"done={done_b.winfo_rootx()},{done_b.winfo_rooty()},{done_b.winfo_width()},"
                     f"{done_b.winfo_height()}"]
            for name, row in rows.items():
                for key, w in row["buttons"].items():
                    items.append(f"{key}:{name}={w.winfo_rootx()},{w.winfo_rooty()},{w.winfo_width()},"
                                 f"{w.winfo_height()}")
            log.info("shaders window layout: %s", " ".join(items))
        except tk.TclError:    # closed meanwhile
            pass

    def preview(entry, kind):
        """Download the clip (checked, cached) on a worker thread; play() opens it once it is there."""
        url = D.preview_url(entry, kind)
        if not url or not wall.mpv:
            return
        log.info("shader preview (%s): %s", kind, url)
        say(f"Getting the {entry['name']} preview…")

        def work():
            try:
                results.put(("preview", (entry, kind), D.fetch_preview(entry, kind), None))
            except (D.DownloadError, OSError) as e:
                results.put(("preview", (entry, kind), None, str(e)))
        threading.Thread(target=work, daemon=True).start()

    def play(entry, kind, path):
        say("")
        log.info("shader preview playing: %s", path)
        if os.environ.get("TESSERAWALL_NO_DIALOGS") == "1":
            return
        args = [wall.mpv, "--no-config", "--force-window=yes", "--loop-file=inf", "--mute=yes",
                "--ontop",                              # above this window, which stays on top of the wall
                f"--user-agent={D.user_agent()}", f"--title={entry['name']} ({kind} preview)", "--autofit=60%"]
        log_dir = os.environ.get("TESSERAWALL_MPV_LOG_DIR")
        if log_dir:                                     # as the wall's players: for diagnosing
            os.makedirs(log_dir, exist_ok=True)
            args.append("--log-file=" + os.path.join(log_dir, f"preview-{kind}.log"))
        subprocess.Popen(args + [path])

    def act(entry):
        name = D.file_name(entry)
        if state["busy"] is not None:
            return
        if name in D.installed(wall.config_path) and D.status(entry, wall.config_path) == "installed":
            try:
                D.remove(name, wall.config_path)
                say(f"Removed {entry['name']}.")
                log.info("shader removed: %s", name)
            except (D.DownloadError, OSError) as e:
                say(str(e), problem=True)
            refresh_all()
            return
        state["busy"] = name
        rows[name]["action"].set_text("Installing…")
        refresh_all()
        say(f"Downloading {entry['name']}…")
        log.info("shader download: %s", entry["download"]["url"])

        def work():
            try:
                path = D.install(entry, wall.config_path, cat["version"])
                results.put(("install", name, path, None))
            except (D.DownloadError, OSError) as e:
                results.put(("install", name, None, str(e)))
        threading.Thread(target=work, daemon=True).start()

    def poll():
        state["poll"] = None
        if state["closed"]:
            return
        try:
            while True:
                what, name, path, err = results.get_nowait()
                if what == "preview":
                    if err:
                        say(err, problem=True)
                        log.warning("shader preview failed: %s", err)
                    else:
                        play(*name, path)
                    continue
                state["busy"] = None
                if err:
                    say(err, problem=True)
                    log.warning("shader download failed: %s: %s", name, err)
                else:
                    say(f"Installed {name}. Choose it in the Look panel's shader list.")
                    log.info("shader installed: %s", path)
                    if on_installed:
                        on_installed(path)
                refresh_all()
        except queue.Empty:
            pass
        state["poll"] = win.after(POLL_MS, poll)

    def link(parent_, text, url):
        lab = tk.Label(parent_, text=text, bg=ui.CARD, fg=ui.ACCENT, font=m.caption, cursor="hand2")
        lab.bind("<Button-1>", lambda e: webbrowser.open(url))
        return lab

    if not cat["entries"]:
        say("The shader catalogue is missing from this copy of Tessera Wall.", problem=True)
    for entry in cat["entries"]:
        name = D.file_name(entry)
        cv, inner = ui.card_frame(body, m, min_h=f(64))
        cv.pack(fill="x", pady=(0, f(4)))
        inner.grid_columnconfigure(0, weight=1)
        left = tk.Frame(inner, bg=ui.CARD)
        left.grid(row=0, column=0, sticky="w")
        cost = (entry.get("cost") or {}).get("class") if isinstance(entry.get("cost"), dict) else None
        meta = " · ".join(x for x in (entry.get("category"), cost and f"{cost} GPU cost") if x)
        tk.Label(left, text=entry["name"], bg=ui.CARD, fg=ui.FG, font=m.strong, anchor="w").pack(anchor="w")
        if meta:
            tk.Label(left, text=meta, bg=ui.CARD, fg=ui.DIM, font=m.caption, anchor="w").pack(anchor="w")
        if entry.get("description"):
            tk.Label(left, text=entry["description"], bg=ui.CARD, fg=ui.FG, font=m.caption, anchor="w",
                     justify="left", wraplength=panel_w - f(260)).pack(anchor="w")
        lic = entry.get("licence") if isinstance(entry.get("licence"), dict) else {}
        line = tk.Frame(left, bg=ui.CARD)
        line.pack(anchor="w")
        who = ", ".join(str(a) for a in lic.get("authors") or [])
        tk.Label(line, text=" · ".join(x for x in (f"Licence: {lic.get('id') or 'see source'}", who) if x) + " · ",
                 bg=ui.CARD, fg=ui.DIM, font=m.caption).pack(side="left")
        source = (entry.get("source") or {}).get("page")
        if source:
            link(line, "Source", source).pack(side="left")
        right = tk.Frame(inner, bg=ui.CARD)
        right.grid(row=0, column=1, sticky="e", padx=(f(12), 0))
        buttons = {}
        for kind, label in (("wall", "Preview"), ("tuning", "Tuning clip")):
            if D.preview_url(entry, kind) and wall.mpv:
                buttons[kind] = ui.Button(right, label, lambda e=entry, k=kind: preview(e, k), m, kind="subtle",
                                          behind=ui.CARD)
                buttons[kind].pack(side="left", padx=(0, f(4)))
        action = ui.Button(right, "Install", lambda e=entry: act(e), m, behind=ui.CARD)
        action.pack(side="left")
        buttons["action"] = action
        rows[name] = {"action": action, "entry": entry, "buttons": buttons}
        cv.wire()
    refresh_all()

    def close():
        if state["closed"]:
            return
        state["closed"] = True
        if state["poll"]:
            win.after_cancel(state["poll"])
        win.destroy()

    def detach(widget):        # keys and clicks here must not reach the wall's app-wide bindings
        widget.bindtags(tuple(t for t in widget.bindtags() if t != "all"))
        for child in widget.winfo_children():
            detach(child)
    detach(win)
    win.bind("<Escape>", lambda e: close())
    win.protocol("WM_DELETE_WINDOW", close)
    win.update_idletasks()
    sync_view()
    w, h = win.winfo_reqwidth(), win.winfo_reqheight()
    win.geometry(f"+{mx + (mw - w) // 2}+{my + max(f(40), (mh - h) // 3)}")
    win.deiconify()
    ui.dark_title_bar(win)
    if topmost:
        win.attributes("-topmost", True)
    win.lift()
    win.focus_force()
    log.info("shaders window shown: %d shader(s), catalogue %s", len(cat["entries"]), cat["version"])
    poll()
    return win
