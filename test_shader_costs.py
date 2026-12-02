"""Unit tests for tools/shader_costs.py, which turns hookdial's cost measurements into shader-costs.json.
No mpv needed."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "tools"))
import shader_costs as S  # noqa: E402

META = {"gpu": "AMD Radeon RX 9070 XT", "driver": "32.0.32029.2010",
        "mpv": "v0.42.0-38-gbcde6b93c", "vo": "gpu-next", "date": "2026-12-01"}

HEADER = "file\tstatus\tpasses\ttotal_us\town_us\tpeak_us\terror\n"


def row(file, status, passes=0, total=0.0, own=0.0, peak=0.0, error=""):
    return {"file": file, "status": status, "passes": passes, "total_us": total,
            "own_us": own, "peak_us": peak, "error": error}


def expect_value_error(fn):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def write_tsv(dirpath, name, text):
    path = os.path.join(dirpath, name)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return path


def convert_one(down, up):
    hashes = {r["file"]: "h" for r in down + up}
    return S.convert(down, up, hashes, META)["shaders"][0]


def test_classify_thresholds():
    assert S.classify(0) == "light"
    assert S.classify(249.9) == "light"
    assert S.classify(250) == "medium"
    assert S.classify(999.9) == "medium"
    assert S.classify(1000) == "heavy"


def test_negative_total_clamped_to_zero_and_light():
    shader = convert_one([row("a.glsl", "ok", 5, -3.4, 10.0, 2.0)], [])
    assert shader["down"]["total_us"] == 0.0
    assert shader["down"]["class"] == "light"


def test_notrun_has_no_numbers():
    shader = convert_one([row("a.glsl", "notrun")], [])
    assert shader["down"] == {"status": "notrun", "class": "none"}


def test_failed_keeps_error_and_null_class():
    shader = convert_one([row("a.glsl", "failed", error="boom")], [])
    assert shader["down"] == {"status": "failed", "class": None, "error": "boom"}
    assert shader["class"] is None


def test_ambiguous_is_classified_by_total():
    shader = convert_one([row("a.glsl", "ambiguous", 0, 400.0)], [])
    assert shader["down"]["status"] == "ambiguous" and shader["class"] == "medium"


def test_entry_class_is_heavier_scenario():
    shader = convert_one([row("a.glsl", "ok", 1, 300.0)], [row("a.glsl", "ok", 1, 1500.0)])
    assert shader["class"] == "heavy"
    shader = convert_one([row("a.glsl", "ok", 1, 1500.0)], [row("a.glsl", "ok", 1, 300.0)])
    assert shader["class"] == "heavy"


def test_entry_class_ignores_notrun_and_failed():
    shader = convert_one([row("a.glsl", "ok", 1, 300.0)], [row("a.glsl", "notrun")])
    assert shader["class"] == "medium"
    shader = convert_one([row("a.glsl", "ok", 1, 300.0)], [row("a.glsl", "failed", error="x")])
    assert shader["class"] == "medium"


def test_entry_class_none_when_all_notrun():
    shader = convert_one([row("a.glsl", "notrun")], [row("a.glsl", "notrun")])
    assert shader["class"] == "none"


def test_entry_class_null_when_only_failed():
    shader = convert_one([row("a.glsl", "failed", error="x")], [row("a.glsl", "failed", error="y")])
    assert shader["class"] is None


def test_file_in_one_tsv_only_other_scenario_null():
    shader = convert_one([row("a.glsl", "ok", 1, 100.0)], [])
    assert shader["down"]["status"] == "ok"
    assert shader["up"] is None


def test_name_stripping():
    rows = [row("x/a.glsl", "notrun"), row("b.hook", "notrun"), row("c.hook.glsl", "notrun")]
    names = {s["file"]: s["name"] for s in S.convert(rows, [], {r["file"]: "h" for r in rows}, META)["shaders"]}
    assert names == {"x/a.glsl": "a", "b.hook": "b", "c.hook.glsl": "c.hook"}


def test_read_tsv_bad_header():
    with tempfile.TemporaryDirectory() as d:
        path = write_tsv(d, "bad.tsv", HEADER.replace("total_us", "total"))
        expect_value_error(lambda: S.read_tsv(path))


def test_read_tsv_duplicate_file():
    with tempfile.TemporaryDirectory() as d:
        text = HEADER + "a.glsl\tok\t1\t1.0\t1.0\t1.0\t\na.glsl\tok\t1\t1.0\t1.0\t1.0\t\n"
        path = write_tsv(d, "dup.tsv", text)
        expect_value_error(lambda: S.read_tsv(path))


def test_read_tsv_unknown_status():
    with tempfile.TemporaryDirectory() as d:
        path = write_tsv(d, "st.tsv", HEADER + "a.glsl\tweird\t1\t1.0\t1.0\t1.0\t\n")
        expect_value_error(lambda: S.read_tsv(path))


def test_read_tsv_bad_number():
    with tempfile.TemporaryDirectory() as d:
        path = write_tsv(d, "num.tsv", HEADER + "a.glsl\tok\t1\tabc\t1.0\t1.0\t\n")
        expect_value_error(lambda: S.read_tsv(path))


def test_read_tsv_wrong_column_count():
    with tempfile.TemporaryDirectory() as d:
        path = write_tsv(d, "cols.tsv", HEADER + "a.glsl\tok\t1\t1.0\t1.0\n")
        expect_value_error(lambda: S.read_tsv(path))


def main_args(d, out_path, date=META["date"]):
    return ["--down", os.path.join(d, "down.tsv"), "--up", os.path.join(d, "up.tsv"),
            "--corpus", os.path.join(d, "corpus"), "--gpu", META["gpu"], "--driver", META["driver"],
            "--mpv", META["mpv"], "--date", date, "--out", out_path]


def setup_e2e(d, drop_file=None):
    corpus = os.path.join(d, "corpus")
    os.makedirs(os.path.join(corpus, "pack"))
    files = {"pack/Anime4K.glsl": "// a\n", "ravu.hook": "// b\n"}
    for name, text in files.items():
        if name != drop_file:
            with open(os.path.join(corpus, *name.split("/")), "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
    write_tsv(d, "down.tsv", HEADER + "pack/Anime4K.glsl\tok\t5\t190.2\t191.8\t43.8\t\n"
                                      "ravu.hook\tnotrun\t0\t3.1\t0.0\t0.0\t\n")
    write_tsv(d, "up.tsv", HEADER + "pack/Anime4K.glsl\tok\t2\t300.0\t310.0\t90.0\t\n")


def test_main_end_to_end():
    with tempfile.TemporaryDirectory() as d:
        setup_e2e(d)
        out_path = os.path.join(d, "shader-costs.json")
        assert S.main(main_args(d, out_path)) == 0
        with open(out_path, "rb") as f:
            raw = f.read()
        assert raw.endswith(b"\n") and b"\r" not in raw
        data = json.loads(raw.decode("utf-8"))
        assert list(data) == ["schema", "measured", "note", "sha256_of", "thresholds_us", "shaders"]
        assert data["schema"] == 1
        assert list(data["measured"]) == ["gpu", "driver", "mpv", "vo", "date", "scenarios"]
        assert data["measured"]["vo"] == "gpu-next"
        assert data["thresholds_us"] == {"light_below": 250, "heavy_from": 1000, "frame_budget_60hz": 16667}
        assert [s["file"] for s in data["shaders"]] == ["pack/Anime4K.glsl", "ravu.hook"]
        anime, ravu = data["shaders"]
        assert list(anime) == ["name", "file", "sha256", "class", "down", "up"]
        assert anime["name"] == "Anime4K" and anime["class"] == "medium"
        assert anime["down"]["total_us"] == 190.2
        with open(os.path.join(d, "corpus", "pack", "Anime4K.glsl"), "rb") as f:
            assert anime["sha256"] == hashlib.sha256(f.read()).hexdigest()   # written with LF: the same
        assert ravu["name"] == "ravu" and ravu["class"] == "none" and ravu["up"] is None


def test_text_sha256_ignores_crlf():
    # A git checkout on Windows turns LF into CRLF; GitHub serves LF. Both must hash alike.
    lf, crlf = b"//!HOOK MAIN\nvec4 hook() {}\n", b"//!HOOK MAIN\r\nvec4 hook() {}\r\n"
    assert S.text_sha256(crlf) == S.text_sha256(lf) == hashlib.sha256(lf).hexdigest()
    assert S.text_sha256(b"a\rb") != S.text_sha256(b"ab")       # a lone CR is content, not a line ending


def test_main_returns_2_on_bad_input():
    with tempfile.TemporaryDirectory() as d:
        setup_e2e(d, drop_file="ravu.hook")
        assert S.main(main_args(d, os.path.join(d, "out.json"))) == 2
    with tempfile.TemporaryDirectory() as d:
        setup_e2e(d)
        assert S.main(main_args(d, os.path.join(d, "out.json"), date="2026-02-30")) == 2


def test_runs_as_a_program():
    with tempfile.TemporaryDirectory() as d:
        setup_e2e(d)
        out_path = os.path.join(d, "shader-costs.json")
        r = subprocess.run([sys.executable, os.path.join(HERE, "tools", "shader_costs.py")] + main_args(d, out_path),
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        assert "wrote 2 shaders" in r.stdout and os.path.isfile(out_path)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
