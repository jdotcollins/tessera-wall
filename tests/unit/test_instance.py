"""Unit tests for instance.py: the control pipe that hands later launches' files to the running wall.
Uses its own pipe name, so it does not touch a wall that is open. Run: python test_instance.py"""
import _root  # noqa: F401  (first: puts the app's folder on sys.path)
import os
import queue
import secrets
import threading
import time
from multiprocessing.connection import Client

import instance


def fresh_pipe():
    # Random, not a clock: on Python 3.11 under Windows time.monotonic_ns() ticks every ~15 ms, so two tests
    # in a row could get the same name and the second would find the first one's pipe still open.
    instance.CONTROL_PIPE = rf"\\.\pipe\tesserawall-unittest-{os.getpid()}-{secrets.token_hex(8)}"


def test_own_user_is_known():
    assert instance.MY_SID and instance.MY_SID.startswith("S-1-")
    assert instance.process_sid(os.getpid()) == instance.MY_SID
    assert instance.MY_SID in instance._control_pipe()


def test_first_launch_claims_and_later_ones_hand_over():
    fresh_pipe()
    listener = instance.claim_control_pipe(["a.mp4"])
    assert listener is not None and listener is not instance.ALONE
    incoming: queue.Queue = queue.Queue()
    threading.Thread(target=instance.listen, args=(listener, incoming), daemon=True).start()
    assert instance.claim_control_pipe(["b.mp4", "c.mp4"]) is None          # handed over, same user
    assert [incoming.get(timeout=3), incoming.get(timeout=3)] == ["b.mp4", "c.mp4"]


def test_a_silent_client_does_not_stall_the_listener():
    fresh_pipe()
    listener = instance.claim_control_pipe([])
    incoming: queue.Queue = queue.Queue()
    threading.Thread(target=instance.listen, args=(listener, incoming), daemon=True).start()
    silent = Client(instance.CONTROL_PIPE, family="AF_PIPE")               # connects, never writes
    try:
        start = time.monotonic()
        assert instance.claim_control_pipe(["late.mp4"]) is None
        assert incoming.get(timeout=instance.LISTEN_WAIT + 3) == "late.mp4"
        assert time.monotonic() - start < instance.LISTEN_WAIT + 3
    finally:
        silent.close()


def test_server_owner_is_this_user():
    fresh_pipe()
    listener = instance.claim_control_pipe([])
    got = {}

    def serve():
        with listener.accept() as conn:
            conn.recv_bytes()
            got["client"] = instance.pipe_client_sid(conn.fileno())
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    with Client(instance.CONTROL_PIPE, family="AF_PIPE") as c:
        got["server"] = instance.pipe_server_sid(c.fileno())
        c.send_bytes(b"[]")
    t.join(3)
    assert got == {"server": instance.MY_SID, "client": instance.MY_SID}


def test_only_this_user_may_connect():
    """The control pipe's DACL names this user alone (security T5): read back from the pipe itself."""
    import ctypes
    from ctypes import wintypes
    fresh_pipe()
    listener = instance.claim_control_pipe([])
    assert isinstance(listener, instance.OwnerOnlyPipeListener)
    adv = ctypes.WinDLL("advapi32")
    adv.GetSecurityInfo.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p,
                                    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    adv.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR), ctypes.c_void_p]
    sd, text = ctypes.c_void_p(), wintypes.LPWSTR()
    DACL = 4
    assert adv.GetSecurityInfo(listener._handle_queue[0], 6, DACL, None, None, None, None, ctypes.byref(sd)) == 0
    assert adv.ConvertSecurityDescriptorToStringSecurityDescriptorW(sd, 1, DACL, ctypes.byref(text), None)
    dacl = text.value
    aces = dacl.split("(")[1:]
    assert dacl.startswith("D:P") and len(aces) == 1, dacl
    # The trustee is the last field; Windows may write well-known accounts as an alias ("LA" for the
    # built-in Administrator, as on CI runners), so turn it back into a SID before comparing.
    trustee = aces[0].rstrip(")").split(";")[-1]
    adv.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    psid, sid_text = ctypes.c_void_p(), wintypes.LPWSTR()
    assert adv.ConvertStringSidToSidW(trustee, ctypes.byref(psid)) and adv.ConvertSidToStringSidW(psid, ctypes.byref(sid_text))
    assert sid_text.value == instance.MY_SID, (dacl, sid_text.value)
    listener.close()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
