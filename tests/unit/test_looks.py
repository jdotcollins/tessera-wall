"""Unit tests for looks.py: finding shaders, the saved look, player options, hookdial commands and the
panel's sliders built from what hookdial publishes. No mpv needed."""
import _root  # noqa: F401  (first: puts the app's folder on sys.path)
import os
import tempfile

import config as C
import looks


def touch(path, text="//!HOOK MAIN\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def test_shader_name_is_hookdials():
    assert looks.shader_name(r"C:\s\crt-hyllian.glsl") == "crt-hyllian"
    assert looks.shader_name("C:/s/FSRCNNX_x2_8-0-4-1.glsl") == "FSRCNNX_x2_8-0-4-1"
    assert looks.shader_name("/s/noext") == "noext"
    assert looks.shader_name("/s/.hidden") == ".hidden"


def test_norm_path_one_spelling_per_file():
    assert looks.norm_path("") == ""
    assert looks.norm_path("c:/Users/x/../x/shaders/./crt.glsl") == os.path.normpath("C:/Users/x/shaders/crt.glsl")
    assert looks.norm_path(r"C:\s\crt.glsl") == looks.norm_path("c:/s/crt.glsl")


def test_load_normalises_paths():
    with tempfile.TemporaryDirectory() as root:
        cfg = os.path.join(root, "config.toml")
        shader = os.path.join(root, "crt.glsl")
        touch(shader)
        odd = shader.replace(os.sep, "/").replace("/crt.glsl", "/./crt.glsl")
        from files import write_state
        write_state(cfg, look={"shader": odd, "values": {odd: {"a": 1}}})
        look = looks.load(cfg)
        assert look["shader"] == looks.norm_path(shader)
        assert look["values"] == {looks.norm_path(shader): {"a": 1}}


def test_list_shaders_sorted_first_folder_wins():
    with tempfile.TemporaryDirectory() as root:
        own, mpv = os.path.join(root, "own"), os.path.join(root, "mpv")
        for p in (os.path.join(own, "b.glsl"), os.path.join(own, "A.hook"), os.path.join(own, "notes.txt"),
                  os.path.join(mpv, "b.glsl"), os.path.join(mpv, "c.GLSL")):
            touch(p)
        os.makedirs(os.path.join(own, "dir.glsl"))
        found = looks.list_shaders([own, mpv, os.path.join(root, "missing")])
        assert [n for n, _ in found] == ["A", "b", "c"]
        assert dict(found)["b"] == os.path.join(own, "b.glsl")


def test_shader_folders():
    folders = looks.shader_folders(os.path.join("C:\\", "x", "config.toml"))
    assert folders[0] == os.path.join("C:\\", "x", "shaders")
    if os.environ.get("APPDATA"):
        assert folders[1] == os.path.join(os.environ["APPDATA"], "mpv", "shaders")


def test_look_round_trip_and_missing_shader():
    with tempfile.TemporaryDirectory() as root:
        cfg = os.path.join(root, "config.toml")
        assert looks.load(cfg) == {"shader": "", "values": {}}
        shader = os.path.join(root, "crt.glsl")
        touch(shader)
        looks.save(cfg, {"shader": shader, "values": {shader: {"mask": "SLOT", "scan": 0.5}}})
        assert looks.load(cfg) == {"shader": shader, "values": {shader: {"mask": "SLOT", "scan": 0.5}}}
        os.remove(shader)
        assert looks.load(cfg)["shader"] == ""          # gone: no look, but its values are kept
        assert looks.load(cfg)["values"] == {shader: {"mask": "SLOT", "scan": 0.5}}


def test_load_ignores_a_damaged_entry():
    with tempfile.TemporaryDirectory() as root:
        cfg = os.path.join(root, "config.toml")
        from files import write_state
        write_state(cfg, look={"shader": 5, "values": {"x": [1], "y": {"a": 1}}})
        assert looks.load(cfg) == {"shader": "", "values": {"y": {"a": 1}}}
        write_state(cfg, look="nonsense")
        assert looks.load(cfg) == {"shader": "", "values": {}}


def test_player_args():
    assert looks.player_args({"shader": "C:/s/a;b.glsl"}, None) == []
    assert looks.player_args({"shader": ""}, "C:/app/hookdial") == ["--script=C:/app/hookdial"]
    assert looks.player_args({"shader": "C:/s/a;b.glsl"}, "C:/app/hookdial") == [
        "--script=C:/app/hookdial", "--glsl-shaders-append=C:/s/a;b.glsl"]


def test_hookdial_dir_prefers_the_packaged_folder():
    with tempfile.TemporaryDirectory() as root:
        old = C.app_dir
        try:
            C.app_dir = lambda: root
            assert looks.hookdial_dir() is None
            touch(os.path.join(root, "vendor", "hookdial", "main.lua"))
            assert looks.hookdial_dir() == os.path.join(root, "vendor", "hookdial")
            touch(os.path.join(root, "hookdial", "main.lua"))
            assert looks.hookdial_dir() == os.path.join(root, "hookdial")
        finally:
            C.app_dir = old


def test_commands():
    assert looks.value_text(1.0) == "1"
    assert looks.value_text(0.1 + 0.2) == "0.3"
    assert looks.value_text(3) == "3"
    assert looks.value_text("SLOT") == "SLOT"
    assert looks.set_command("C:/s/crt.glsl", "scan", 0.25) == (
        "script-message-to", "hookdial", "set", "crt", "scan", "0.25")
    assert looks.reset_command("C:/s/crt.glsl") == ("script-message-to", "hookdial", "reset", "crt")
    look = {"shader": "C:/s/crt.glsl", "values": {"C:/s/crt.glsl": {"b": 2, "a": "X"}, "C:/s/o.glsl": {"z": 1}}}
    assert looks.replay_commands(look) == [looks.set_command("C:/s/crt.glsl", "a", "X"),
                                           looks.set_command("C:/s/crt.glsl", "b", 2)]
    assert looks.replay_commands({"shader": "", "values": {}}) == []
    assert looks.shaders_value("") == [] and looks.shaders_value("C:/x.glsl") == ["C:/x.glsl"]


PUBLISHED = [
    {"name": "other", "values": []},
    {"name": "crt", "path": "C:/t/crt.hd1x1", "source": "C:/s/crt.glsl", "values": [
        {"kind": "param", "name": "scan", "type": "float", "value": 0.5, "default": 0.5, "min": 0, "max": 2,
         "desc": "Scanlines", "changed": False},
        {"kind": "param", "name": "mask", "type": "int", "enum": ["NONE", "SLOT"], "value": "SLOT",
         "default": "NONE", "changed": True},
        {"kind": "param", "name": "taps", "type": "int", "value": 4, "default": 4, "min": 1, "max": 8},
        {"kind": "param", "name": "free", "type": "float", "value": 3, "default": 3},
        {"kind": "define", "name": "HIDDEN", "value": 1, "default": 1},
    ]},
]


def test_controls_from_published_values():
    ctrls, msg = looks.controls(PUBLISHED, "C:/s/crt.glsl")
    assert msg is None
    assert [c["name"] for c in ctrls] == ["scan", "mask", "taps", "free"]   # params only: like hookdial's menu
    scan, mask, taps, free = ctrls
    assert (scan["low"], scan["high"], scan["whole"], scan["desc"]) == (0, 2, False, "Scanlines")
    assert abs(scan["step"] - 0.02) < 1e-12
    assert (mask["enum"], mask["value"], mask["low"], mask["high"], mask["whole"]) == (["NONE", "SLOT"], "SLOT",
                                                                                        0, 1, True)
    assert (taps["step"], taps["whole"]) == (1, True)
    assert (free["low"], free["high"]) == (0.0, 6)                     # no range: one around the default


def test_controls_defines_when_no_params():
    pub = [{"name": "sharp", "values": [{"kind": "define", "name": "STRENGTH", "value": 1, "default": 1,
                                         "min": 0, "max": 2}]}]
    ctrls, msg = looks.controls(pub, "C:/s/sharp.glsl")
    assert [c["name"] for c in ctrls] == ["STRENGTH"] and ctrls[0]["whole"] is False and msg is None


def test_controls_messages():
    assert looks.controls(PUBLISHED, "") == ([], None)
    assert looks.controls(None, "C:/s/crt.glsl") == ([], "Loading the shader…")
    assert looks.controls(PUBLISHED, "C:/s/new.glsl") == ([], "Loading the shader…")
    assert looks.controls([{"name": "empty", "values": []}], "C:/s/empty.glsl") == ([], "empty has no values to tune")
    failed = [{"name": "bad", "status": "failed", "message": "line 3: oops", "values": []}]
    assert looks.controls(failed, "C:/s/bad.glsl") == ([], "bad didn't load: line 3: oops")
    named = [{"name": "bad", "status": "failed", "message": "bad: line 3: oops", "values": []}]
    assert looks.controls(named, "C:/s/bad.glsl") == ([], "bad didn't load: line 3: oops")   # named once
    unsupported = [{"name": "bad", "status": "unsupported", "message": "needs vo=gpu-next", "values": []}]
    assert looks.controls(unsupported, "C:/s/bad.glsl") == ([], "bad can't run here: needs vo=gpu-next")


def test_controls_problems_are_marked_and_other_lines_are_not():
    # The panel colours a line by this, not by its wording: "Loading…" or a name with a colon is no problem.
    failed = [{"name": "bad", "status": "failed", "message": "line 3: oops", "values": []}]
    assert isinstance(looks.controls(failed, "C:/s/bad.glsl")[1], looks.Problem)
    assert not isinstance(looks.controls(None, "C:/s/crt.glsl")[1], looks.Problem)
    assert not isinstance(looks.controls([{"name": "a:b", "values": []}], "C:/s/a:b.glsl")[1], looks.Problem)


def test_controls_fine_and_coarse_steps_match_hookdial():
    # hookdial's menu: Ctrl moves a tenth of a step, Shift ten steps; whole numbers by 1 and a tenth of the range.
    ctrls, _ = looks.controls(PUBLISHED, "C:/s/crt.glsl")
    scan, mask, taps = ctrls[0], ctrls[1], ctrls[2]
    assert abs(scan["fine"] - 0.002) < 1e-12 and abs(scan["coarse"] - 0.2) < 1e-12
    assert (mask["fine"], mask["coarse"]) == (1, 1)
    assert taps["fine"] == 1 and taps["coarse"] == max(1, round((taps["high"] - taps["low"]) / 10))


def test_controls_skip_fixed_values():
    pub = [{"name": "crt", "values": [
        {"kind": "param", "name": "HEADING", "type": "float", "value": 0, "default": 0, "min": 0, "max": 0},
        {"kind": "param", "name": "scan", "type": "float", "value": 0.5, "default": 0.5, "min": 0, "max": 1}]}]
    ctrls, msg = looks.controls(pub, "C:/s/crt.glsl")
    assert [c["name"] for c in ctrls] == ["scan"] and msg is None


def test_controls_whole_define_from_hookdial_type():
    # hookdial 0.1.2 publishes a #define written as a whole number with type "int".
    pub = [{"name": "sharp", "values": [
        {"kind": "define", "name": "TAPS", "type": "int", "value": 2, "default": 2, "min": 1, "max": 4},
        {"kind": "define", "name": "AMOUNT", "type": "float", "value": 0.5, "default": 0.5, "min": 0, "max": 1}]}]
    ctrls, _ = looks.controls(pub, "C:/s/sharp.glsl")
    assert [(c["name"], c["whole"], c["step"]) for c in ctrls] == [("TAPS", True, 1), ("AMOUNT", False, 0.01)]


def test_controls_define_type_param_and_one_name_enum():
    # A //!PARAM declared //!TYPE DEFINE is published with type "define" (hookdial docs/api.md): whole steps,
    # as hookdial's own menu moves it (CAS's BetterDiagonals). An ENUM with one name has nothing to choose.
    pub = [{"name": "CAS", "values": [
        {"kind": "param", "name": "BetterDiagonals", "type": "define", "value": 1, "default": 1, "min": 0, "max": 1},
        {"kind": "param", "name": "MODE", "type": "int", "enum": ["ONLY"], "value": "ONLY", "default": "ONLY"}]}]
    ctrls, msg = looks.controls(pub, "C:/s/CAS.glsl")
    assert [(c["name"], c["whole"], c["step"]) for c in ctrls] == [("BetterDiagonals", True, 1)] and msg is None


def costs_fixture(d, shaders):
    """A shader-costs.json with the given (file text, class, down, up) and the shader files; returns
    (costs, {text: path})."""
    import hashlib
    import json
    entries, paths = [], {}
    for i, (text, cls, down, up) in enumerate(shaders):
        path = os.path.join(d, f"s{i}.glsl")
        touch(path, text)
        paths[text] = path
        entries.append({"name": f"s{i}", "file": f"s{i}.glsl", "class": cls, "down": down, "up": up,
                        "sha256": hashlib.sha256(text.encode()).hexdigest()})
    data = os.path.join(d, "costs.json")
    with open(data, "w", encoding="utf-8") as f:
        json.dump({"schema": 1, "measured": {"gpu": "Test GPU"}, "shaders": entries}, f)
    return looks.load_costs(data), paths


def ok(us, cls):
    return {"status": "ok", "total_us": us, "class": cls}


def test_cost_line():
    with tempfile.TemporaryDirectory() as d:
        costs, p = costs_fixture(d, [
            ("light;", "light", ok(100.0, "light"), ok(80.0, "light")),
            ("heavy;", "heavy", ok(5000.0, "heavy"), ok(1200.0, "heavy")),
            ("prescaler;", "heavy", {"status": "notrun", "class": "none"}, ok(2000.0, "heavy")),
            ("idle;", "none", {"status": "notrun", "class": "none"}, {"status": "notrun", "class": "none"}),
            ("broken;", None, {"status": "failed", "class": None, "error": "x"}, None)])
        other = os.path.join(d, "other.glsl")
        touch(other, "not measured;")
        assert looks.cost_line("", [False], costs) is None
        assert looks.cost_line(other, [False], costs) == ("GPU cost: not measured for this file.", "info")
        text, level = looks.cost_line(p["light;"], [False, False], costs)
        assert level == "info" and "about 0.2 ms per frame for 2 videos" in text and "Test GPU" in text
        text, level = looks.cost_line(p["heavy;"], [False] * 4, costs)        # 4 x 5 ms = 20 ms
        assert level == "over" and "about 20 ms" in text and "16.7 ms" in text
        assert looks.cost_line(p["heavy;"], [False, False], costs)[1] == "near"   # 10 ms
        assert looks.cost_line(p["heavy;"], [True], costs)[1] == "info"            # 1.2 ms enlarged
        # A prescaler costs nothing on shrunk videos and its "up" figure on enlarged ones.
        assert "under 0.1 ms" in looks.cost_line(p["prescaler;"], [False, False], costs)[0]
        assert "about 4.0 ms" in looks.cost_line(p["prescaler;"], [True, True], costs)[0]
        assert "about 2.0 ms" in looks.cost_line(p["prescaler;"], [None], costs)[0]   # unknown: dearer case
        assert looks.cost_line(p["idle;"], [False], costs)[0].startswith("GPU cost: none")
        assert "failed" in looks.cost_line(p["broken;"], [False], costs)[0]
        text, level = looks.cost_line(p["light;"], [], costs)                      # no videos yet
        assert text.startswith("GPU cost: light.") and level == "info"
        assert looks.cost_class(p["heavy;"], costs) == "heavy" and looks.cost_class(p["idle;"], costs) is None
        assert looks.cost_class(other, costs) is None


def test_cost_found_for_a_crlf_copy():
    # The cost data hashes text with LF line endings; a CRLF copy (git on Windows) is the same shader.
    with tempfile.TemporaryDirectory() as d:
        costs, p = costs_fixture(d, [("line one\nline two\n", "light", ok(100.0, "light"), ok(80.0, "light"))])
        crlf = os.path.join(d, "copy.glsl")
        with open(crlf, "wb") as f:
            f.write(b"line one\r\nline two\r\n")
        assert looks.cost_class(crlf, costs) == "light"
        assert looks.file_sha256(crlf) == looks.file_sha256(p["line one\nline two\n"])


def test_cost_data_missing_or_damaged():
    with tempfile.TemporaryDirectory() as d:
        bad = os.path.join(d, "bad.json")
        touch(bad, "{not json")
        costs = looks.load_costs(bad)
        assert costs["by_hash"] == {}
        touch(os.path.join(d, "s.glsl"))
        assert looks.cost_line(os.path.join(d, "s.glsl"), [False], costs) is None
        assert looks.load_costs(os.path.join(d, "missing.json"))["by_hash"] == {}


def test_shipped_cost_data_loads():
    costs = looks.load_costs(looks.costs_path())
    assert costs["measured"]["gpu"] and len(costs["by_hash"]) > 100


class FakeWall:
    """Just what Wall.look_crashed uses."""
    LOOK_BURST_S, LOOK_FRESH_S = 10, 30

    def __init__(self, since):
        self.look = {"shader": "C:/s/heavy.glsl", "values": {}}
        self.look_since, self.look_crashes, self.said = since, [], []
        self.config_path = os.path.join(tempfile.mkdtemp(), "settings.toml")   # look_off records the problem

    def set_look(self, shader):
        self.look["shader"] = shader

    def announce(self, text, ms=2000, problem=False):
        self.said.append(text)

    def look_off(self, why, what):
        import wall
        wall.Wall.look_off(self, why, what)


def test_look_switched_off_after_a_burst_of_crashes():
    import wall
    w = FakeWall(since=0.0)
    wall.Wall.look_crashed(w, 100.0)                # one crash long after choosing: an ordinary restart
    assert w.look["shader"] and not w.said
    wall.Wall.look_crashed(w, 115.0)                # the next one 15 s later: still not a burst
    assert w.look["shader"]
    wall.Wall.look_crashed(w, 118.0)                # two within 10 s: the look goes
    assert w.look["shader"] == "" and "heavy" in w.said[0] and "(V)" in w.said[0]


def test_look_switched_off_after_a_crash_soon_after_choosing():
    import wall
    w = FakeWall(since=50.0)
    wall.Wall.look_crashed(w, 70.0)                 # 20 s after choosing it
    assert w.look["shader"] == ""


def test_a_file_that_never_played_does_not_switch_the_look_off():
    import wall
    w = FakeWall(since=50.0)
    wall.Wall.look_crashed(w, 55.0, showed_picture=False)   # a bad file failing at once, right after choosing
    wall.Wall.look_crashed(w, 56.0, showed_picture=False)
    assert w.look["shader"] and not w.said


def test_look_enlarged_counts_the_inset_and_magnification():
    import types
    import wall
    from layout import Rect
    gap = wall.C.TILE_GAP
    half = max(0, int(gap)) // 2

    def tile(w, h, vw, vh, mag=0.0):
        return types.SimpleNamespace(failed=False, target=Rect(0, 0, w + 2 * half, h + 2 * half), rect=None,
                                     size=(vw, vh), mag=mag)
    fake = types.SimpleNamespace(tiles=[
        tile(640, 360, 1920, 1080),              # shrunk
        tile(1280, 720, 640, 360),               # enlarged
        tile(1920, 1080, 1920, 1080),            # same size: not enlarged
        tile(640, 360, 1920, 1080, mag=2.0),     # shrunk to a third, magnified x4: enlarged
        types.SimpleNamespace(failed=False, target=None, rect=None, size=None, mag=0.0),   # not known yet
        types.SimpleNamespace(failed=True)])     # a failed tile has no player
    assert wall.Wall.look_enlarged(fake) == [False, True, False, True, None]


class FakeIpc:
    alive = True

    def __init__(self):
        self.props = {"time-pos": 10.0, "core-idle": False}
        self.gpu_lost = None

    def value(self, name):
        return self.props.get(name)


class FakeProc:
    killed = False

    def kill(self):
        self.killed = True


def stall_wall(n, shader="C:/s/heavy.glsl"):
    import types
    import wall
    w = FakeWall(since=0.0)
    w.look["shader"] = shader
    w.LOOK_STALL_S = wall.Wall.LOOK_STALL_S
    w.tiles = [wall.Tile(f"v{i}", None, FakeProc(), "pipe", 0.0, ipc=FakeIpc(), aspect_known=True,
                         look_synced=shader) for i in range(n)]
    w.look_stalls = types.MethodType(wall.Wall.look_stalls, w)
    return w


S = 60     # Wall.LOOK_STALL_S, checked in test_stall_threshold


def test_stall_threshold():
    import wall
    assert wall.Wall.LOOK_STALL_S == S


def play(w, start, end, moving):
    """Ticks every 0.5 s from start to end; tiles in `moving` advance 0.5 s each tick."""
    t = start
    while t <= end:
        for i, tile in enumerate(w.tiles):
            if i in moving:
                tile.ipc.props["time-pos"] += 0.5
        w.look_stalls(t)
        t += 0.5


def test_stuck_players_switch_the_look_off_and_are_ended():
    w = stall_wall(3)
    play(w, 0, 5, moving={0, 1, 2})                  # all play a few seconds with the look
    play(w, 5.5, 5 + S + 1, moving={2})              # two stop moving while mpv says they play
    assert w.look["shader"] == "" and "froze" in w.said[0]
    assert [t.proc.killed for t in w.tiles] == [True, True, False]


def test_one_stuck_player_of_several_is_left_alone():
    w = stall_wall(3)
    play(w, 0, 5, moving={0, 1, 2})
    play(w, 5.5, 5 + 2 * S, moving={1, 2})
    assert w.look["shader"] and not any(t.proc.killed for t in w.tiles)


def test_the_only_player_stuck_counts():
    w = stall_wall(1)
    play(w, 0, 5, moving={0})
    play(w, 5.5, 5 + S + 1, moving=set())
    assert w.look["shader"] == "" and w.tiles[0].proc.killed


def test_a_later_compile_shorter_than_the_threshold_is_not_a_stall():
    w = stall_wall(2)
    play(w, 0, 5, moving={0, 1})
    play(w, 5.5, 5 + S - 5, moving=set())            # both blocked by a long later compile
    play(w, S + 0.5, S + 5, moving={0, 1})
    assert w.look["shader"] and not any(t.proc.killed for t in w.tiles)


def test_a_long_first_compile_is_not_a_stall():
    w = stall_wall(2)
    play(w, 0, 2 * S, moving=set())                 # frozen from the start: compiling, never played with it
    assert w.look["shader"]
    play(w, 2 * S + 0.5, 2 * S + 3, moving={0, 1})   # then plays normally
    assert w.look["shader"]


def test_paused_or_buffering_is_not_a_stall():
    w = stall_wall(2)
    play(w, 0, 5, moving={0, 1})
    for t in w.tiles:
        t.ipc.props["core-idle"] = True              # paused, buffering a link, or at the end
    play(w, 5.5, 5 + 2 * S, moving=set())
    assert w.look["shader"] and not any(t.proc.killed for t in w.tiles)


def test_a_look_in_use_at_an_unclean_exit_is_held_back_at_the_next_start():
    with tempfile.TemporaryDirectory() as root:
        cfg = os.path.join(root, "settings.toml")
        shader = os.path.join(root, "shaders", "heavy.glsl")
        touch(shader)
        looks.save(cfg, {"shader": shader, "values": {}})
        look, held = looks.start_look(cfg)                 # first start: no note yet, the look comes back
        assert look["shader"] == looks.norm_path(shader) and held is None
        assert looks.read_state(cfg)["look_in_use"] == looks.norm_path(shader)
        look, held = looks.start_look(cfg)                 # no clean exit since: held back, and saved off
        assert look["shader"] == "" and held == looks.norm_path(shader)
        assert looks.load(cfg)["shader"] == "" and looks.read_state(cfg)["look_in_use"] == ""
        looks.save(cfg, {"shader": shader, "values": {}})
        looks.mark_in_use(cfg, "")                         # what a clean quit does
        look, held = looks.start_look(cfg)
        assert look["shader"] == looks.norm_path(shader) and held is None


def test_a_shader_switched_off_is_remembered_by_its_contents():
    with tempfile.TemporaryDirectory() as root:
        cfg = os.path.join(root, "settings.toml")
        a, b = os.path.join(root, "a.glsl"), os.path.join(root, "copy-of-a.glsl")
        touch(a, "//!HOOK MAIN\n// heavy\n")
        touch(b, "//!HOOK MAIN\n// heavy\n")
        assert looks.problem_for(cfg, a) is None
        looks.record_problem(cfg, a, "went black", "2026-12-02")
        assert looks.problem_for(cfg, a) == {"name": "a", "what": "went black", "date": "2026-12-02"}
        assert looks.problem_for(cfg, b)["name"] == "a"        # same file under another name: still known
        text = looks.problem_text(looks.problem_for(cfg, a))
        assert "2 Dec 2026" in text and "graphics driver reset" in text
        assert "an earlier day" in looks.problem_text({"date": 20261202, "what": "crashed"})   # hand-edited
        assert "the videos stopped" in looks.problem_text({"date": "2026-12-02", "what": ["crashed"]})
        looks.record_problem(cfg, os.path.join(root, "gone.glsl"), "crashed", "2026-12-02")   # no file: nothing
        assert len(looks.read_state(cfg)["look_problems"]) == 1


def test_look_off_records_the_problem():
    import wall
    w = FakeWall(since=0.0)
    shader = os.path.join(os.path.dirname(w.config_path), "heavy.glsl")
    touch(shader)
    w.look["shader"] = shader
    wall.Wall.look_off(w, "a graphics driver reset", "went black")
    assert w.look["shader"] == "" and looks.problem_for(w.config_path, shader)["what"] == "went black"


def lost_wall(n, shader):
    import types
    import wall
    w = stall_wall(n, shader)
    w.renderer_lost = types.MethodType(wall.Wall.renderer_lost, w)
    return w


def test_players_that_lost_the_graphics_card_are_restarted_and_the_look_switched_off():
    # a driver reset: mpv keeps playing (the position moves) to a black window, so only its message tells
    w = lost_wall(3, "C:/s/heavy.glsl")
    w.renderer_lost()
    assert w.look["shader"] and not any(t.proc.killed for t in w.tiles)
    for t in w.tiles[:2]:
        t.ipc.gpu_lost = "Couldn't resize swapchain: ... (0x887a0005)"
    w.renderer_lost()
    assert w.look["shader"] == "" and "went black" in w.said[0]
    assert [t.proc.killed for t in w.tiles] == [True, True, False]
    assert all(t.ipc.gpu_lost is None for t in w.tiles)
    w.tiles[2].ipc.gpu_lost = "(0x887a0005)"         # a later one: restarted, nothing more to switch off
    w.renderer_lost()
    assert w.tiles[2].proc.killed and len(w.said) == 1


def test_without_a_look_the_players_are_still_restarted():
    w = lost_wall(2, "")
    w.tiles[0].ipc.gpu_lost = "(0x887a0005)"
    w.renderer_lost()
    assert [t.proc.killed for t in w.tiles] == [True, False] and not w.said


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
