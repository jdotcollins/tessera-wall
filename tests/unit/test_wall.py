"""Unit tests for wall.py's player lifecycle: a crashed player restarted in place, a failed link retried in
place. No Tk, no mpv: the Wall methods run on a stand-in with just the attributes they use."""
import _root  # noqa: F401  (first: puts the app's folder on sys.path)
import types

import wall


class FakeIpc:
    alive = True

    def __init__(self, **props):
        self.props = props
        self.closed = False

    def value(self, name):
        return self.props.get(name)

    def close(self):
        self.closed = True


class FakeProc:
    def poll(self):
        return None

    def kill(self):
        pass


def fake_wall(tile):
    w = types.SimpleNamespace(tiles=[tile], look_ref=tile, need_layout=False, failed=[])
    w.spawn = lambda frame, path, start=0: (FakeProc(), "pipe-2")
    w.show_loading = lambda t: None
    w.fail_in_place = lambda t, why: w.failed.append((t, why))
    for name in ("restart", "respawn", "watch_reopened"):
        setattr(w, name, types.MethodType(getattr(wall.Wall, name), w))
    return w


def playing_tile(path="C:/videos/a.mp4"):
    t = wall.Tile(path, None, FakeProc(), "pipe-1", 0.0, ipc=FakeIpc(**{"time-pos": 42.0}), aspect_known=True,
                  aspect=16 / 9, size=(1920, 1080), look_synced="C:/s/look.glsl")
    t.pos_seen, t.look_from, t.look_ran = 40.0, 30.0, True
    return t


def test_restart_resends_the_look_and_watches_the_new_player():
    t = playing_tile()
    w = fake_wall(t)
    assert w.restart(t, 1)
    assert t.look_synced is None and w.look_ref is None
    assert t.aspect_known, "the size is kept, so a second crash still counts against the look (look_crashed)"
    assert t.reopened and t.idle_since is None


def test_a_restarted_player_whose_file_has_gone_fails_in_place():
    t = playing_tile()
    w = fake_wall(t)
    w.restart(t, 1)
    t.ipc = FakeIpc(**{"idle-active": True})           # the new player could not open the file
    assert w.watch_reopened(t, 100.0) and not w.failed  # seen idle once: maybe a moment between files
    assert w.watch_reopened(t, 100.3) and not w.failed
    assert w.watch_reopened(t, 100.7)
    assert w.failed == [(t, "mpv could not reopen the file")] and not t.reopened


def test_a_restarted_player_that_plays_again_is_left_alone():
    t = playing_tile()
    w = fake_wall(t)
    w.restart(t, 1)
    t.ipc = FakeIpc(**{"idle-active": True})
    w.watch_reopened(t, 100.0)
    t.ipc.props = {"idle-active": False}                # still opening: the idle moment does not count
    assert not w.watch_reopened(t, 100.2) and t.idle_since is None and t.reopened
    t.ipc.props = {"time-pos": 42.0}
    assert not w.watch_reopened(t, 101.0) and not t.reopened
    assert not w.failed


def test_respawn_resends_the_look():
    t = playing_tile("https://example.com/v")
    t.failed, t.ipc = True, None
    w = fake_wall(t)
    assert w.respawn(t)
    assert t.look_synced is None and w.look_ref is None
    assert (t.pos_seen, t.look_from, t.look_ran) == (None, None, False)
    assert not t.aspect_known and not t.failed


def test_a_link_retried_after_a_failed_restart_loads_normally():
    t = playing_tile("https://example.com/v")
    w = fake_wall(t)
    w.restart(t, 1)                      # restarted after a crash ...
    t.failed, t.ipc = True, None         # ... but its player never connected: failed in place, retried
    w.respawn(t)
    assert not t.reopened, "a retry is a new start, not a restart that must play at once"




def help_height(screen_w, screen_h):
    """The Controls list as toggle_help builds it for a wall of this size: (requested height, log line).
    Built for real (Tk) but never shown."""
    import logging
    import os
    import tempfile
    import tkinter as tk
    lines = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(record.getMessage())
    logging.getLogger("tesserawall").addHandler(handler)
    level = logging.getLogger("tesserawall").level
    logging.getLogger("tesserawall").setLevel(logging.INFO)
    root = tk.Tk()
    root.withdraw()
    saved = tk.Toplevel.deiconify
    tk.Toplevel.deiconify = lambda self, *a: None
    try:
        cfg = os.path.join(tempfile.mkdtemp(prefix="tesserawall-help-"), "config.toml")
        w = types.SimpleNamespace(root=root, W=screen_w, H=screen_h, help=None, config_path=cfg)
        wall.Wall.toggle_help(w)
        return w.help.winfo_reqheight(), next(x for x in lines if x.startswith("help shown"))
    finally:
        tk.Toplevel.deiconify = saved
        logging.getLogger("tesserawall").removeHandler(handler)
        logging.getLogger("tesserawall").setLevel(level)
        root.destroy()


def test_the_controls_list_fits_a_short_screen():
    # A 1366 x 768 laptop: the text size from the screen height alone made the list taller than the screen.
    h, line = help_height(1366, 768)
    assert h <= 768 * 0.95, (h, line)


def test_the_controls_list_keeps_its_size_where_it_fits():
    h, line = help_height(2560, 1440)
    assert line.endswith("text=22px"), line            # 1440 // 64: not shrunk
    assert h <= 1440 * 0.95, (h, line)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
