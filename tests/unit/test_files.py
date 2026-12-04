"""Unit tests for files.py: folders with and without subfolders, and the small state file."""
import _root  # noqa: F401  (first: puts the app's folder on sys.path)
import os
import tempfile

import config as C
import files


def make_tree(root):
    for rel in ["b.mp4", "a.mkv", "notes.txt", os.path.join("sub", "c.mp4"), os.path.join("sub", "deep", "d.webm"),
                os.path.join(".hidden", "e.mp4"), os.path.join("$RECYCLE.BIN", "f.mp4"), os.path.join("Z", "g.mp4")]:
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()


def names(paths, root):
    return [os.path.relpath(p, root).replace("\\", "/") for p in paths]


def test_folder_without_subfolders():
    with tempfile.TemporaryDirectory() as root:
        make_tree(root)
        assert names(files.folder_videos(root, False), root) == ["a.mkv", "b.mp4"]


def test_folder_with_subfolders_in_order_skipping_hidden():
    with tempfile.TemporaryDirectory() as root:
        make_tree(root)
        assert names(files.folder_videos(root, True), root) == ["a.mkv", "b.mp4", "sub/c.mp4", "sub/deep/d.webm",
                                                                "Z/g.mp4"]


def test_expand_follows_the_setting():
    with tempfile.TemporaryDirectory() as root:
        make_tree(root)
        try:
            C.INCLUDE_SUBFOLDERS = False
            assert len(files.expand([root])) == 2
            C.INCLUDE_SUBFOLDERS = True
            assert len(files.expand([root])) == 5
        finally:
            C.INCLUDE_SUBFOLDERS = C.DEFAULTS["INCLUDE_SUBFOLDERS"]


def test_subfolder_limit():
    with tempfile.TemporaryDirectory() as root:
        make_tree(root)
        old = files.SUBFOLDER_LIMIT
        try:
            files.SUBFOLDER_LIMIT = 3
            assert len(files.folder_videos(root, True)) == 3
        finally:
            files.SUBFOLDER_LIMIT = old


def test_state_round_trip_and_bad_file():
    with tempfile.TemporaryDirectory() as root:
        cfg = os.path.join(root, "config.toml")
        assert files.read_state(cfg) == {}
        files.write_state(cfg, hint_walls=2)
        files.write_state(cfg, other=True)
        assert files.read_state(cfg) == {"hint_walls": 2, "other": True}
        with open(os.path.join(root, "state.json"), "w") as f:
            f.write("[not a dict")
        assert files.read_state(cfg) == {}



def test_state_with_a_bom_is_read_and_kept():
    """An editor or PowerShell 5.1 may save state.json with a BOM: it must be read, and a save must keep it."""
    with tempfile.TemporaryDirectory() as root:
        cfg, path = os.path.join(root, "config.toml"), os.path.join(root, "state.json")
        with open(path, "wb") as f:
            f.write(b'\xef\xbb\xbf{"look": {"shader": "a.glsl", "values": {}}, "hint_walls": 3}')
        assert files.read_state(cfg)["hint_walls"] == 3
        files.write_state(cfg, look_in_use="")
        assert files.read_state(cfg) == {"look": {"shader": "a.glsl", "values": {}}, "hint_walls": 3, "look_in_use": ""}
        assert not os.path.exists(path + ".new")


def test_unreadable_state_is_kept_aside_not_lost():
    with tempfile.TemporaryDirectory() as root:
        cfg, path = os.path.join(root, "config.toml"), os.path.join(root, "state.json")
        with open(path, "w") as f:
            f.write('{"hint_walls": 3,')                  # cut short
        files.write_state(cfg, other=True)
        assert files.read_state(cfg) == {"other": True}
        assert open(path + ".bad").read() == '{"hint_walls": 3,', "what the user had is still there"


def test_save_retries_while_the_file_is_briefly_held():
    import userfiles
    with tempfile.TemporaryDirectory() as root:
        path, real, calls = os.path.join(root, "state.json"), os.replace, []
        def flaky(src, dst):
            calls.append(dst)
            if len(calls) < 3:
                raise PermissionError("held by another process")
            real(src, dst)
        userfiles.os.replace = flaky
        try:
            userfiles.write_json(path, {"a": 1})
        finally:
            userfiles.os.replace = real
        assert len(calls) == 3 and userfiles.read_json(path) == {"a": 1}

        def held(src, dst):                                    # held for good: the save fails
            raise PermissionError("held by another process")
        userfiles.os.replace = held
        try:
            userfiles.write_json(path, {"a": 2})
            raise AssertionError("expected PermissionError")
        except PermissionError:
            pass
        finally:
            userfiles.os.replace = real
        assert userfiles.read_json(path) == {"a": 1} and not os.path.exists(path + ".new"), "no .new left behind"


def test_saved_walls_whose_names_make_the_same_file_name_are_both_kept():
    import userfiles as U
    d = tempfile.mkdtemp(prefix="tesserawall-walls-")
    cfg = os.path.join(d, "config.toml")
    a = files.save_wall(cfg, "Mix: 1", [{"path": "a", "pos": 0}])
    b = files.save_wall(cfg, "Mix? 1", [{"path": "b", "pos": 0}])      # also "Mix_ 1" as a file name
    assert a != b and os.path.exists(a) and os.path.exists(b)
    assert U.read_json(a)["videos"][0]["path"] == "a"
    again = files.save_wall(cfg, "mix: 1", [{"path": "c", "pos": 0}])   # the same name: that wall is updated
    assert os.path.normcase(again) == os.path.normcase(a)
    assert U.read_json(a)["videos"][0]["path"] == "c"


def test_session_with_a_bom():
    with tempfile.TemporaryDirectory() as root:
        path = os.path.join(root, "session.json")
        with open(path, "wb") as f:
            f.write(b'\xef\xbb\xbf{"videos": [{"path": "https://example.invalid/v", "pos": 2}]}')
        assert files.load_session(path) == [("https://example.invalid/v", 2.0)]

if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
