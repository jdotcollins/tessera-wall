"""Unit tests for ipc.py helpers that need no running mpv. Run: python test_ipc.py"""
import _root  # noqa: F401  (first: puts the app's folder on sys.path)
from ipc import gpu_lost_text
from ipc import no_expansion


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


def test_commands_go_as_written():
    """mpv takes IPC commands literally, so text (a title like "${working-directory}", the start hint) is sent
    as it is: no "$>" escape, which mpv would show on screen."""
    for cmd in (("show-text", "${working-directory}", 2000), ("show-text", "Point at a video to hear it"),
                ("set_property", "mute", True), ("loadfile", "${x}.mp4"), ({"name": "osd-overlay"},), ()):
        assert no_expansion(cmd) == cmd


def test_property_expansion_is_refused():
    for cmd in (("expand-properties", "show-text", "${working-directory}"),
                ("osd-auto", "expand-properties", "show-text", "x"),
                ({"name": "show-text", "text": "x", "_flags": ["expand-properties"]},)):
        try:
            no_expansion(cmd)
            raise AssertionError(f"expected ValueError for {cmd}")
        except ValueError:
            pass


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
