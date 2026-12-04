"""Unit tests for look_panel.py: the Look panel built for real (Tk, hidden root) against a fake wall that
publishes what hookdial would. Nothing is clicked on screen; the panel's own poll runs through root.update()."""
import _root  # noqa: F401  (first: puts the app's folder on sys.path)
import os
import tempfile
import time
import tkinter as tk

import look_panel


def published(value, default=1.0, status=None, message=None, values=None):
    v = {"kind": "param", "name": "gain", "type": "float", "value": value, "default": default,
         "min": 0.0, "max": 2.0, "desc": "Output gain", "changed": value != default}
    entry = {"name": "gain", "path": "C:/s/gain.glsl", "source": "C:/s/gain.glsl",
             "values": [v] if values is None else values}
    if status:
        entry["status"] = status
    if message:
        entry["message"] = message
    return [entry]


class FakeWall:
    def __init__(self, published):
        self.config_path = os.path.join(tempfile.mkdtemp(prefix="tesserawall-panel-"), "config.toml")
        open(self.config_path, "w").close()
        self.look = {"shader": "C:/s/gain.glsl", "values": {}}
        self.dialog_open = False
        self.mpv = None
        self.look_ref = object()          # a video is playing, so the panel does not say "Waiting…"
        self.published = published
        self.calls = []

    def look_enlarged(self):
        return [False]

    def look_published(self):
        return self.published, None

    def set_look(self, shader):
        self.calls.append(("set_look", shader))

    def set_look_value(self, name, value):
        self.calls.append(("set_look_value", name, value))

    def reset_look(self):
        self.calls.append(("reset_look",))

    def look_closed(self):
        self.calls.append(("look_closed",))


def walk(w):
    yield w
    for c in w.winfo_children():
        yield from walk(c)


def pump(root, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        time.sleep(0.01)


def status_of(win):
    return win.winfo_children()[-1].winfo_children()[0].cget("text")


def slider_text(win):
    body = win.winfo_children()[4].winfo_children()[0].winfo_children()[0]
    values = [x.cget("text") for x in walk(body) if isinstance(x, tk.Label)]
    return values[-1] if values else ""


def panel(wall):
    root = tk.Tk()
    root.withdraw()
    # Built and polled as usual, but never shown, put on the taskbar or given the keyboard focus: the tests
    # run on the developer's desktop too.
    saved = tk.Toplevel.deiconify, tk.Toplevel.focus_force
    tk.Toplevel.deiconify = tk.Toplevel.focus_force = lambda self, *a: None
    try:
        win = look_panel.look_window(root, wall)
    finally:
        tk.Toplevel.deiconify, tk.Toplevel.focus_force = saved
    return root, win


def close(root, win):
    try:
        win.close()
    except Exception:
        pass
    pump(root, 0.3)
    root.destroy()


def test_decimals_show_the_step_exactly():
    assert [look_panel.decimals_for(s) for s in (2, 1, 0.5, 0.25, 0.1, 0.01, 0.0025, 0.015)] == \
        [0, 0, 1, 2, 1, 2, 4, 3]
    assert look_panel.decimals_for(1 / 300) == 3, "no short form: as many as the first significant digit needs"


def test_a_failing_shader_is_reported_after_the_sliders_are_built():
    wall = FakeWall(published(1.5))
    root, win = panel(wall)
    try:
        pump(root, 0.8)
        assert status_of(win) == "Saved for next time.", status_of(win)
        wall.published = published(1.5, status="failed", message="line 3: oops")   # e.g. after a #define change
        pump(root, 0.8)
        assert "oops" in status_of(win), status_of(win)
    finally:
        close(root, win)


def test_a_shader_without_values_says_so_once_loaded():
    wall = FakeWall(None)
    root, win = panel(wall)
    try:
        pump(root, 0.4)
        assert status_of(win) == "Loading the shader…", status_of(win)
        wall.published = [{"name": "gain", "path": "C:/s/gain.glsl", "source": "C:/s/gain.glsl", "values": []}]
        pump(root, 0.8)
        assert status_of(win) == "gain has no values to tune", status_of(win)
    finally:
        close(root, win)


def test_reset_shows_the_defaults_when_they_come_late():
    wall = FakeWall(published(1.5))
    root, win = panel(wall)
    try:
        pump(root, 0.8)
        assert slider_text(win) == "1.500", slider_text(win)
        win.winfo_children()[-1].winfo_children()[2].invoke()      # "Reset values"
        pump(root, 2.5)                                            # the players have not answered yet
        wall.published = published(1.0)                            # now the defaults arrive
        pump(root, 0.8)
        assert slider_text(win) == "1.000", slider_text(win)
    finally:
        close(root, win)


def status_colour(win):
    return str(win.winfo_children()[-1].winfo_children()[0].cget("fg"))


def slider_canvas(win):
    body = win.winfo_children()[4].winfo_children()[0].winfo_children()[0]
    return next(x for x in walk(body) if isinstance(x, tk.Canvas) and str(x.cget("takefocus")) == "1")


def test_a_problem_is_red_by_what_it_is_not_by_a_colon():
    import ui
    wall = FakeWall(published(1.5, status="failed", message="line 3: oops"))
    root, win = panel(wall)
    try:
        pump(root, 0.8)
        assert status_of(win) == "gain didn't load: line 3: oops", status_of(win)
        assert status_colour(win) == ui.ERROR
        wall.published = published(1.5)
        pump(root, 0.8)
        assert status_colour(win) == ui.DIM, "a plain line after the problem cleared"
    finally:
        close(root, win)


def test_no_shader_claims_nothing_was_saved():
    wall = FakeWall(published(1.5))
    wall.look = {"shader": "", "values": {}}
    root, win = panel(wall)
    try:
        pump(root, 0.8)
        assert status_of(win) == "", status_of(win)
    finally:
        close(root, win)


def press(widget, sequence):
    """Run widget's binding for sequence. The panel is never mapped (see panel()), and Tk drops key events
    sent to an unmapped window, so the bound script is evaluated directly, its % fields filled in."""
    import re
    script = widget.bind(sequence)
    assert script, f"no binding for {sequence}"
    try:
        widget.tk.eval(re.sub(r"%(.)", lambda m: str(widget) if m.group(1) == "W" else "0", script))
    except tk.TclError as e:          # the handler returned "break", which only a real event can take
        if "break" not in str(e):
            raise


def test_shift_and_ctrl_step_as_in_hookdial():
    # Range 0..2: a step is 0.02 (1/100), Shift ten steps, Ctrl a tenth of one, as hookdial's menu.
    wall = FakeWall(published(1.0))
    root, win = panel(wall)
    try:
        pump(root, 0.8)
        cv = slider_canvas(win)
        for key, want in (("<Right>", "1.020"), ("<Shift-Right>", "1.220"), ("<Control-Right>", "1.222"),
                          ("<Control-Left>", "1.220"), ("<Shift-Left>", "1.020")):
            press(cv, key)
            pump(root, 0.05)
            assert slider_text(win) == want, (key, slider_text(win))
    finally:
        close(root, win)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
