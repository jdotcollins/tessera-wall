"""Unit tests for ipc.py helpers that need no running mpv. Run: python test_ipc.py"""
from ipc import gpu_lost_text
from ipc import literal_osd


def test_gpu_lost_is_recognised_in_mpv_error_messages():
    # what mpv 0.42 logged on this machine when dxcap -forcetdr reset the driver
    removed = {"event": "log-message", "prefix": "vo/gpu-next/d3d11", "level": "fatal",
               "text": "Couldn't resize swapchain: The GPU device instance has been suspended. Use "
                       "GetDeviceRemovedReason to determine the appropriate action. (0x887a0005)\n"}
    assert gpu_lost_text(removed).endswith("(0x887a0005)")
    assert gpu_lost_text(dict(removed, level="error", text="vkQueueSubmit: VK_ERROR_DEVICE_LOST"))
    # the per-frame error that follows, other errors, other levels and other events are not it
    assert gpu_lost_text(dict(removed, level="error", text="GetBuffer: invalid call (0x887a0001)")) is None
    assert gpu_lost_text(dict(removed, level="error", text="Failed to open file.mp4")) is None
    assert gpu_lost_text(dict(removed, level="v")) is None
    assert gpu_lost_text({"event": "property-change", "name": "x", "data": "0x887a0005"}) is None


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
