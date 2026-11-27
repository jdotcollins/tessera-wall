"""Unit tests for ipc.py helpers that need no running mpv. Run: python test_ipc.py"""
from ipc import literal_osd


def test_show_text_is_literal():
    """mpv expands ${...} in show-text; a title like "${working-directory}" must show as written."""
    assert literal_osd(("show-text", "${working-directory}", 2000)) == ("show-text", "$>${working-directory}", 2000)
    assert literal_osd(("show-text", "Volume: 50%")) == ("show-text", "$>Volume: 50%")
    assert literal_osd(("show-text", "$>already literal", 1000)) == ("show-text", "$>already literal", 1000)


def test_other_commands_are_unchanged():
    assert literal_osd(("set_property", "mute", True)) == ("set_property", "mute", True)
    assert literal_osd(("loadfile", "${x}.mp4")) == ("loadfile", "${x}.mp4")
    assert literal_osd(({"name": "osd-overlay"},)) == ({"name": "osd-overlay"},)
    assert literal_osd(()) == ()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
