"""Unit tests for tools/catalogue.py, which builds and checks the shader catalogue. No network or mpv needed."""
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "tools"))
import catalogue as K  # noqa: E402

COMMIT = "a" * 40
REV = "b" * 40
TAG_COMMIT = "c" * 40
GIST_ID = "1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d"

RESTORE = b"//!VSHADER\nuniform float strength;\nrestore body\n"
SSIM = b"//!HOOK SCALED\nssim body\n"
FSRCNNX = b"//!HOOK MAINPRESUB\nfsrcnnx body\n"

CORPUS = {
    "Anime4K/Restore.glsl": RESTORE,
    "gist-abc/ssim.glsl": SSIM,
    "FSRCNNX/FSRCNNX_x2.glsl": FSRCNNX,
}

SOURCES = {
    "sources": [
        {"folder": "Anime4K", "kind": "github", "repo": "bloc97/Anime4K", "commit": COMMIT, "root": ".config/mpv/shaders"},
        {"folder": "gist-abc", "kind": "gist", "owner": "igv", "id": GIST_ID, "revision": REV},
        {"folder": "FSRCNNX", "kind": "release", "repo": "igv/FSRCNN-TensorFlow", "tag": "1.1", "commit": TAG_COMMIT},
    ]
}

LICENCES = "\n".join([
    "file\trepo_licence\tfile_licence\tcopyright\tauthor\tverdict\tevidence\tnote",
    "Anime4K/Restore.glsl\tMIT\t\t2021 bloc97\tbloc97\tlisted\trepo README\t",
    "gist-abc/ssim.glsl\tnone\tLGPL-3.0-or-later\t\tigv\tlisted\tgist header\t",
    "FSRCNNX/FSRCNNX_x2.glsl\tMIT\tLGPL-3.0-or-later\t\tigv\tlisted\trepo LICENSE\t",
    "Anime4K/Extra.glsl\tMIT\t\t\tbloc97\tleft-out\tunclear header\t",
]) + "\n"

CENSUS = "\n".join([
    "file\tvo\tscale\tmpv",
    "Anime4K/Restore.glsl\tgpu-next\t1x\ttrue",
    "Anime4K/Restore.glsl\tgpu-next\tup\ttrue",
    "Anime4K/Restore.glsl\tgpu\t1x\ttrue",
    "Anime4K/Restore.glsl\tgpu\tup\ttrue",
    "gist-abc/ssim.glsl\tgpu-next\t1x\tnotrun",
    "gist-abc/ssim.glsl\tgpu-next\tup\tnotrun",
    "gist-abc/ssim.glsl\tgpu\t1x\tfalse",
    "gist-abc/ssim.glsl\tgpu\tup\tfalse",
    "FSRCNNX/FSRCNNX_x2.glsl\tgpu-next\t1x\truntime-error",
    "FSRCNNX/FSRCNNX_x2.glsl\tgpu-next\tup\tnoframe",
]) + "\n"

SLIDERS = "\n".join([
    "file\tsliders",
    "Anime4K/Restore.glsl\t0",
    "gist-abc/ssim.glsl\t3",
    "FSRCNNX/FSRCNNX_x2.glsl\t1",
]) + "\n"

CURATION = {
    "entries": [
        {"file": "Anime4K/Restore.glsl", "description": "Anime4K restore pass", "category": "upscale"},
        {"file": "gist-abc/ssim.glsl", "description": "SSIM-aware downscaling", "category": "effect"},
        {"file": "FSRCNNX/FSRCNNX_x2.glsl", "description": "FSRCNNX 2x upscale", "category": "upscale"},
    ]
}

COSTS = {
    "schema": 1,
    "measured": {"gpu": "AMD Radeon RX 6600", "driver": "24.10.1", "mpv": "0.40.0", "vo": "gpu-next",
                 "date": "2026-11-20"},
    "shaders": [
        {"name": "Restore", "file": "Anime4K/Restore.glsl", "sha256": hashlib.sha256(RESTORE).hexdigest(),
         "class": "medium", "down": {"status": "ok", "total_us": 1200.0}, "up": {"status": "ok", "total_us": 1500.0}},
        {"name": "ssim", "file": "gist-abc/ssim.glsl", "sha256": hashlib.sha256(SSIM).hexdigest(), "class": "heavy",
         "down": None, "up": {"status": "ok", "total_us": 9000.0}},
    ],
}


def make_tree(d, census=None, curation=None, licences=None, sliders=None, corpus=None):
    inputs = os.path.join(d, "catalogue-inputs")
    corpus_dir = os.path.join(d, "corpus")
    os.makedirs(inputs)
    for rel, data in (corpus or CORPUS).items():
        path = os.path.join(corpus_dir, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)

    def write(name, text):
        with open(os.path.join(inputs, name), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    write("sources.json", json.dumps(SOURCES, indent=1))
    write("licences.tsv", licences if licences is not None else LICENCES)
    write("census.tsv", census if census is not None else CENSUS)
    write("sliders.tsv", sliders if sliders is not None else SLIDERS)
    write("curation.json", json.dumps(curation if curation is not None else CURATION, indent=1))

    costs = os.path.join(d, "shader-costs.json")
    with open(costs, "w", encoding="utf-8") as fh:
        json.dump(COSTS, fh)
    return inputs, corpus_dir, costs


def build_args(d, version="2026.12.02", **tree_overrides):
    inputs, corpus, costs = make_tree(d, **tree_overrides)
    out = os.path.join(d, "shader-catalogue.json")
    return ["build", "--inputs", inputs, "--corpus", corpus, "--costs", costs, "--version", version, "--out", out], out


def run_build(d, version="2026.12.02", **tree_overrides):
    args, out = build_args(d, version, **tree_overrides)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        code = K.main(args)
    return code, out, buf.getvalue()


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def test_build_urls_and_pages():
    with tempfile.TemporaryDirectory() as d:
        code, out, stdout = run_build(d)
        assert code == 0
        assert "wrote 3 shaders to" in stdout
        by_id = {s["id"]: s for s in load(out)["shaders"]}
        gh = by_id["Anime4K/Restore.glsl"]
        assert gh["download"]["url"] == f"https://raw.githubusercontent.com/bloc97/Anime4K/{COMMIT}/.config/mpv/shaders/Restore.glsl"
        assert gh["source"]["page"] == f"https://github.com/bloc97/Anime4K/blob/{COMMIT}/.config/mpv/shaders/Restore.glsl"
        gist = by_id["gist-abc/ssim.glsl"]
        assert gist["download"]["url"] == f"https://gist.githubusercontent.com/igv/{GIST_ID}/raw/{REV}/ssim.glsl"
        assert gist["source"]["page"] == f"https://gist.github.com/igv/{GIST_ID}/{REV}"
        rel = by_id["FSRCNNX/FSRCNNX_x2.glsl"]
        assert rel["download"]["url"] == "https://github.com/igv/FSRCNN-TensorFlow/releases/download/1.1/FSRCNNX_x2.glsl"
        assert rel["source"]["page"] == "https://github.com/igv/FSRCNN-TensorFlow/releases/tag/1.1"


def test_build_sha256_size_names_and_licences():
    with tempfile.TemporaryDirectory() as d:
        code, out, _ = run_build(d)
        assert code == 0
        by_id = {s["id"]: s for s in load(out)["shaders"]}
        gh = by_id["Anime4K/Restore.glsl"]
        assert gh["download"]["sha256"] == hashlib.sha256(RESTORE).hexdigest()
        assert gh["download"]["size"] == len(RESTORE)
        assert gh["name"] == "Restore"
        assert gh["licence"] == {"id": "MIT", "authors": ["bloc97"], "copyright": "2021 bloc97"}
        gist = by_id["gist-abc/ssim.glsl"]
        assert gist["licence"] == {"id": "LGPL-3.0-or-later", "authors": ["igv"], "copyright": None}   # file wins
        assert by_id["FSRCNNX/FSRCNNX_x2.glsl"]["name"] == "FSRCNNX_x2"


def test_name_keeps_inner_dots():
    with tempfile.TemporaryDirectory() as d:
        corpus = {"Anime4K/x.hook.glsl": RESTORE}
        licences = LICENCES + "Anime4K/x.hook.glsl\tMIT\t\t\tbloc97\tlisted\t\t\n"
        curation = {"entries": [{"file": "Anime4K/x.hook.glsl", "description": "d", "category": "other"}]}
        code, out, _ = run_build(d, corpus=corpus, licences=licences, curation=curation,
                                 sliders="file\tsliders\nAnime4K/x.hook.glsl\t0\n")
        assert code == 0 and load(out)["shaders"][0]["name"] == "x.hook"


def test_renderers_rules():
    restore = "Anime4K/Restore.glsl"
    cases = [
        ([("gpu-next", "true"), ("gpu", "true")], {"gpu-next": "ok", "gpu": "ok"}),
        ([("gpu-next", "notrun"), ("gpu", "notrun")], {"gpu-next": "ok", "gpu": "ok"}),
        ([("gpu-next", "notrun"), ("gpu-next", "true")], {"gpu-next": "ok", "gpu": "untested"}),
        ([("gpu-next", "false"), ("gpu", "false")], {"gpu-next": "unsupported", "gpu": "unsupported"}),
        ([("gpu-next", "runtime-error"), ("gpu", "notrun")], {"gpu-next": "failed", "gpu": "ok"}),
        ([("gpu-next", "noframe")], {"gpu-next": "failed", "gpu": "untested"}),
    ]
    for rows, expected in cases:
        census = "\n".join(["file\tvo\tscale\tmpv"] + [f"{restore}\t{vo}\t1x\t{mpv}" for vo, mpv in rows]) + "\n"
        curation = {"entries": [{"file": restore, "description": "restore", "category": "upscale"}]}
        with tempfile.TemporaryDirectory() as d:
            code, out, _ = run_build(d, census=census, curation=curation)
            assert code == 0, rows
            assert load(out)["shaders"][0]["renderers"] == expected, rows


def test_cost_found_by_sha256_and_null_otherwise():
    with tempfile.TemporaryDirectory() as d:
        code, out, _ = run_build(d)
        assert code == 0
        by_id = {s["id"]: s for s in load(out)["shaders"]}
        assert by_id["Anime4K/Restore.glsl"]["cost"] == {"class": "medium", "down_us": 1200.0, "up_us": 1500.0}
        assert by_id["gist-abc/ssim.glsl"]["cost"] == {"class": "heavy", "down_us": None, "up_us": 9000.0}
        assert by_id["FSRCNNX/FSRCNNX_x2.glsl"]["cost"] is None


def test_cost_found_for_a_crlf_corpus_copy_but_download_hash_stays_raw():
    # shader-costs.json hashes text with LF line endings; a CRLF copy is the same shader for its cost, while the
    # download is checked byte for byte against what upstream serves.
    crlf = RESTORE.replace(b"\n", b"\r\n")
    with tempfile.TemporaryDirectory() as d:
        code, out, _ = run_build(d, corpus=dict(CORPUS, **{"Anime4K/Restore.glsl": crlf}))
        assert code == 0
        entry = {s["id"]: s for s in load(out)["shaders"]}["Anime4K/Restore.glsl"]
        assert entry["cost"]["class"] == "medium"
        assert entry["download"]["sha256"] == hashlib.sha256(crlf).hexdigest() and entry["download"]["size"] == len(crlf)


def test_left_out_licence_exits_2():
    with tempfile.TemporaryDirectory() as d:
        curation = {"entries": CURATION["entries"] + [{"file": "Anime4K/Extra.glsl", "description": "x", "category": "other"}]}
        code, out, _ = run_build(d, curation=curation)
        assert code == 2 and not os.path.exists(out)


def test_missing_licence_row_exits_2():
    with tempfile.TemporaryDirectory() as d:
        curation = {"entries": CURATION["entries"] + [{"file": "Anime4K/Ghost.glsl", "description": "x", "category": "other"}]}
        code, out, _ = run_build(d, curation=curation)
        assert code == 2 and not os.path.exists(out)


def test_bad_version_exits_2():
    with tempfile.TemporaryDirectory() as d:
        code, _, _ = run_build(d, version="tomorrow")
        assert code == 2


def test_validate_catches_bad_category():
    with tempfile.TemporaryDirectory() as d:
        _, out, _ = run_build(d)
        doc = load(out)
        assert K.validate(doc) == []
        doc["shaders"][0]["category"] = "foo"
        assert any(e.startswith("shaders[0] (Anime4K/Restore.glsl): category 'foo'") for e in K.validate(doc))


def test_validate_catches_bad_sha256():
    with tempfile.TemporaryDirectory() as d:
        _, out, _ = run_build(d)
        doc = load(out)
        doc["shaders"][0]["download"]["sha256"] = "NOTAHASH"
        assert any("sha256" in e and "hex" in e for e in K.validate(doc))


def test_validate_catches_disallowed_host():
    with tempfile.TemporaryDirectory() as d:
        _, out, _ = run_build(d)
        doc = load(out)
        doc["shaders"][0]["download"]["url"] = "https://example.com/Restore.glsl"
        assert any("download.url" in e for e in K.validate(doc))
        doc["shaders"][0]["download"]["url"] = "http://raw.githubusercontent.com/x/y/z.glsl"
        assert any("download.url" in e for e in K.validate(doc))


def test_validate_catches_bad_size():
    with tempfile.TemporaryDirectory() as d:
        _, out, _ = run_build(d)
        doc = load(out)
        doc["shaders"][0]["download"]["size"] = K.MAX_FETCH_BYTES + 1
        assert any("download.size" in e for e in K.validate(doc))
        doc["shaders"][0]["download"]["size"] = 8_598_286          # a large CRT shader is fine
        assert K.validate(doc) == []


def test_default_fetch_reads_the_entry_size_plus_one():
    seen = []
    real = K._default_fetch
    K._default_fetch = lambda url, timeout, limit: seen.append(limit) or b"x" * (limit + 1)
    try:
        doc = {"shaders": [{"id": "a/b.glsl", "download": {"url": "https://raw.githubusercontent.com/a/b/c", "sha256": "0" * 64, "size": 8_598_286}}]}
        with contextlib.redirect_stdout(io.StringIO()):
            assert K.check(doc) == 1                                 # one byte too many: changed, not truncated
        assert seen == [8_598_286]
    finally:
        K._default_fetch = real


def test_validate_catches_duplicate_id():
    with tempfile.TemporaryDirectory() as d:
        _, out, _ = run_build(d)
        doc = load(out)
        doc["shaders"][1]["id"] = doc["shaders"][0]["id"]
        assert any("duplicate id" in e for e in K.validate(doc))


def test_key_order():
    with tempfile.TemporaryDirectory() as d:
        code, out, _ = run_build(d)
        assert code == 0
        doc = load(out)
        assert list(doc.keys()) == K.TOP_KEYS
        assert doc["schema"] == 1
        assert doc["tested"] == {"mpv": "0.40.0", "gpu": "AMD Radeon RX 6600", "driver": "24.10.1", "vo": "gpu-next"}
        assert doc["note"].startswith("Files are not hosted here")
        for entry in doc["shaders"]:
            assert list(entry.keys()) == K.ENTRY_KEYS


def test_check_with_fake_fetch():
    with tempfile.TemporaryDirectory() as d:
        code, out, _ = run_build(d)
        assert code == 0
        doc = load(out)
        blobs = {s["download"]["url"]: CORPUS[s["id"]] for s in doc["shaders"]}

        def quiet(fetch):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                result = K.check(doc, fetch=fetch)
            return result, buf.getvalue()

        result, text = quiet(lambda url, timeout: blobs[url])
        assert result == 0 and "checked 3: 0 dead, 0 changed" in text

        dead_id, dead_url = doc["shaders"][0]["id"], doc["shaders"][0]["download"]["url"]

        def fetch_dead(url, timeout):
            if url == dead_url:
                raise RuntimeError("HTTP Error 404: Not Found")
            return blobs[url]
        result, text = quiet(fetch_dead)
        assert result == 1 and f"DEAD {dead_id}: HTTP Error 404: Not Found" in text and "1 dead" in text

        changed_id, changed_url = doc["shaders"][1]["id"], doc["shaders"][1]["download"]["url"]
        result, text = quiet(lambda url, timeout: b"someone edited the file upstream" if url == changed_url else blobs[url])
        assert result == 1 and f"CHANGED {changed_id}: sha256 differs" in text and "1 changed" in text


def test_schema_file_matches_format():
    with open(os.path.join(HERE, "data", "catalogue", "schema.json"), encoding="utf-8") as fh:
        schema = json.load(fh)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert list(schema["required"]) == K.TOP_KEYS
    entry = schema["properties"]["shaders"]["items"]
    assert list(entry["required"]) == K.ENTRY_KEYS
    assert entry["properties"]["category"]["enum"] == K.CATEGORIES
    assert entry["properties"]["renderers"]["properties"]["gpu"]["enum"] == K.RENDERER_VALUES


def test_runs_as_a_program():
    with tempfile.TemporaryDirectory() as d:
        args, out = build_args(d)
        r = subprocess.run([sys.executable, os.path.join(HERE, "tools", "catalogue.py")] + args,
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        assert "wrote 3 shaders" in r.stdout and os.path.isfile(out)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
