"""Unit tests for looks.py: finding shaders, the saved look, player options, hookdial commands and the
panel's sliders built from what hookdial publishes. No mpv needed."""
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
    assert looks.controls(failed, "C:/s/bad.glsl") == ([], "bad: line 3: oops")
    named = [{"name": "bad", "status": "failed", "message": "bad: line 3: oops", "values": []}]
    assert looks.controls(named, "C:/s/bad.glsl") == ([], "bad: line 3: oops")      # not "bad: bad: ..."


def test_controls_skip_fixed_values():
    pub = [{"name": "crt", "values": [
        {"kind": "param", "name": "HEADING", "type": "float", "value": 0, "default": 0, "min": 0, "max": 0},
        {"kind": "param", "name": "scan", "type": "float", "value": 0.5, "default": 0.5, "min": 0, "max": 1}]}]
    ctrls, msg = looks.controls(pub, "C:/s/crt.glsl")
    assert [c["name"] for c in ctrls] == ["scan"] and msg is None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
