"""Unit tests for diagnostics.py: the report behind Copy diagnostics. Run: python test_diagnostics.py
The clipboard itself is not touched (it would replace whatever the person running the tests had copied)."""
import _root  # noqa: F401  (first: puts the app's folder on sys.path)
import os
import tempfile

import config as C
import diagnostics as D


def test_user_name_is_taken_out_of_paths():
    home = os.path.expanduser("~")
    text = D.redact(f"open {home}\\Videos\\a.mp4 and {home.upper()}\\b.mkv")
    assert home.lower() not in text.lower() and text.count("%USERPROFILE%") == 2
    assert D.redact(r"D:\Users\someone\clip.mp4") == r"D:\Users\<user>\clip.mp4"     # another drive or account
    assert D.redact(r"C:\Users\Public\Videos\x.mp4") == r"C:\Users\Public\Videos\x.mp4"
    assert D.redact("https://www.youtube.com/watch?v=abc") == "https://www.youtube.com/watch?v=abc"
    # Other spellings of the same paths (security T6): forward slashes, file URLs, %-encoding.
    fwd = home.replace("\\", "/")
    for spelled in (fwd + "/Videos/a.mp4", "file:///" + fwd + "/a.mp4",
                    "file:///" + fwd.replace(":", "%3A", 1) + "/a.mp4"):
        assert os.environ["USERNAME"].lower() not in D.redact(spelled).lower(), spelled
    assert D.redact("file:///D:/Users/bob/a.mp4") == "file:///D:/Users/<user>/a.mp4"


def test_log_tail_is_the_end_of_the_log():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "t.log")
        with open(path, "w", encoding="utf-8") as f:
            f.write("".join(f"line {i}\n" for i in range(1000)))
        tail = D.log_tail(path, 5)
        assert tail == [f"line {i}" for i in range(995, 1000)]
        assert D.log_tail(os.path.join(d, "missing.log"))[0].startswith("(no log")


def test_log_tail_of_a_big_log_drops_the_cut_line():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "big.log")
        with open(path, "w", encoding="utf-8") as f:
            f.write("x" * 100 + "\n")
            f.write("".join(f"row {i:07d} " + "y" * 50 + "\n" for i in range(20000)))   # about 1.3 MB
        tail = D.log_tail(path, 10_000_000)
        assert all(r.startswith("row ") for r in tail)                   # the partial first line is gone
        assert tail[-1].startswith("row 0019999")


def test_log_tail_keeps_a_whole_first_line():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "aligned.log")
        n = D.LOG_READ_BYTES // 1024
        with open(path, "wb") as f:                       # the read window starts exactly at a line
            f.write(b"older\n" + b"".join(b"%06d" % i + b"z" * 1017 + b"\n" for i in range(n)))
        tail = D.log_tail(path, 10_000_000)
        assert len(tail) == n and tail[0].startswith("000000"), (len(tail), tail[0][:8])


def test_previous_log_sits_beside_the_log():
    assert D.previous_log(r"C:\t\tesserawall.log") == r"C:\t\tesserawall.previous.log"
    assert D.previous_log(r"C:\t\mylog") == r"C:\t\mylog.previous.log"


def test_changed_settings_lists_only_changes():
    default = C.SEEK_SECONDS
    C.SEEK_SECONDS = default + 7
    try:
        assert D.changed_settings() == [f"seek_seconds = {default + 7!r}"]
    finally:
        C.SEEK_SECONDS = default
    assert D.changed_settings() == ["none (all defaults)"]


def test_report_has_every_section_even_when_a_part_fails():
    real = D.graphics
    D.graphics = lambda: 1 / 0
    try:
        text = D.report()
    finally:
        D.graphics = real
    for title in ("Graphics:", "Displays:", "Memory:", "Players:", "Changed settings:", "log lines"):
        assert title in text, title
    assert "could not read (ZeroDivisionError" in text
    assert "previous run" in text and "this run" in text
    assert text.index("previous run") < text.index("this run")
    assert "Tessera Wall " in text and "Windows " in text
    assert os.path.expanduser("~").lower() not in text.lower()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
