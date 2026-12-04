"""Unit tests for shader_downloads.py (Get more shaders): the bundled catalogue, safe names, checked downloads,
installing and removing. No network: downloads go through a fake opener. Run: python test_shader_downloads.py"""
import _root  # noqa: F401  (first: puts the app's folder on sys.path)
import hashlib
import io
import os
import tempfile
import urllib.error
import urllib.request

import shader_downloads as D

BODY = b"//!HOOK MAIN\n//!BIND HOOKED\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n"


def entry(name="CAS", body=BODY, url="https://raw.githubusercontent.com/o/r/0123abcd/CAS.glsl", ext=".glsl"):
    return {"name": name, "id": f"pack/sub/{name}{ext}", "category": "sharpen",
            "download": {"url": url, "sha256": hashlib.sha256(body).hexdigest(), "size": len(body)},
            "licence": {"id": "MIT", "authors": ["someone"], "copyright": "Copyright (c) 2026 someone"},
            "source": {"page": "https://github.com/o/r/blob/0123abcd/CAS.glsl"}}


class Resp(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self.url, self.reads = url, 0

    def geturl(self):
        return self.url

    def read(self, n=-1):
        self.reads += 1
        return super().read(n)


class Opener:
    """Stands in for urllib's opener: counts requests and serves one body."""

    def __init__(self, data=BODY, final=None, error=None):
        self.data, self.final, self.error, self.calls, self.resp = data, final, error, [], None

    def __call__(self, req, timeout=None):
        self.calls.append((req.full_url, req.get_header("User-agent"), timeout))
        if self.error:
            raise self.error
        self.resp = Resp(self.data, self.final or req.full_url)
        return self.resp


def config_in(d):
    return os.path.join(d, "settings.toml")


def files_in(folder):
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


def test_bundled_catalogue_is_complete_and_safe():
    cat = D.load_catalogue()
    assert cat["version"] and len(cat["entries"]) == 26, (cat["version"], len(cat["entries"]))
    names = [D.file_name(e) for e in cat["entries"]]
    assert len(set(n.lower() for n in names)) == 26        # no two entries install over each other
    for e in cat["entries"]:
        assert D.host_ok(e["download"]["url"]), e["name"]


def test_bundled_catalogue_and_costs_come_from_the_same_hookdial_build():
    # Both files are hookdial's (vendor/README.md). Each catalogue entry's cost must be the cost file's entry for
    # the same shader: found by checksum, or by name for files whose upstream copy has CRLF line endings (the
    # cost file hashes text with LF, as looks.file_sha256 does; the catalogue hashes the download's bytes).
    import json
    import looks
    costs = json.load(open(looks.costs_path(), encoding="utf-8"))["shaders"]
    by_hash, by_name = {e["sha256"]: e for e in costs}, {e["name"]: e for e in costs}
    for e in D.load_catalogue()["entries"]:
        c = by_hash.get(e["download"]["sha256"]) or by_name.get(e["name"])
        assert c, e["name"]

        def us(case):
            x = c.get(case) or {}
            return x.get("total_us") if x.get("status") == "ok" else None
        assert (c["class"], us("down"), us("up")) == (e["cost"]["class"], e["cost"]["down_us"], e["cost"]["up_us"]), \
            e["name"]


def test_damaged_or_missing_catalogue_is_empty():
    with tempfile.TemporaryDirectory() as d:
        assert D.load_catalogue(os.path.join(d, "none.json")) == {"version": None, "entries": []}
        bad = os.path.join(d, "bad.json")
        with open(bad, "w") as f:
            f.write("{not json")
        assert D.load_catalogue(bad)["entries"] == []


def test_file_names_are_made_here_and_strict():
    assert D.file_name(entry("CAS")) == "CAS.glsl"
    assert D.file_name(entry("sCurve.hk")) == "sCurve.hk.glsl"
    assert D.file_name(entry("gSmooth", ext=".hook")) == "gSmooth.hook"
    for bad in ("../evil", "a/b", "a\\b", "C:evil", "CON", "nul", "com1", "Lpt9.x", "trailing.", "", ".hidden",
                "-dash", "sp ace", "x" * 101):
        assert D.file_name(entry(bad)) is None, bad
    assert D.file_name(entry("CAS", ext=".txt")) is None         # not a shader
    e = entry("CAS")
    e["id"] = "../../../Windows/System32/CAS.glsl"                # the id's path never matters
    assert D.file_name(e) == "CAS.glsl"


def test_only_https_to_known_hosts():
    ok = ["https://raw.githubusercontent.com/o/r/c/f.glsl", "https://gist.githubusercontent.com/u/g/raw/c/f",
          "https://github.com/o/r/releases/download/t/f.glsl", "https://objects.githubusercontent.com/x",
          "https://release-assets.githubusercontent.com/x"]
    bad = ["http://raw.githubusercontent.com/o/r/c/f.glsl", "https://example.com/f.glsl",
           "https://raw.githubusercontent.com.evil.example/f", "https://raw.githubusercontent.com:8443/f",
           "https://user@raw.githubusercontent.com/f", "file:///C:/f.glsl", "ftp://github.com/f", "not a url"]
    assert all(D.host_ok(u) for u in ok)
    assert not any(D.host_ok(u) for u in bad)
    e = entry(url="http://raw.githubusercontent.com/o/r/c/CAS.glsl")
    assert not D.valid_entry(e)


def test_redirects_are_checked_at_every_hop():
    h = D._CheckedRedirects()
    req = urllib.request.Request("https://github.com/o/r/releases/download/t/f.glsl")
    new = h.redirect_request(req, None, 302, "Found", {}, "https://objects.githubusercontent.com/f?sig=1")
    assert new is not None and new.hops == 1
    for target in ("https://evil.example/f", "http://objects.githubusercontent.com/f"):
        try:
            h.redirect_request(req, None, 302, "Found", {}, target)
            raise AssertionError("expected DownloadError for " + target)
        except D.DownloadError as e:
            assert "does not trust" in str(e)
    deep = req
    try:
        for _ in range(D.MAX_REDIRECTS + 1):
            deep = h.redirect_request(deep, None, 302, "Found", {}, "https://github.com/next")
        raise AssertionError("expected too many redirects")
    except D.DownloadError as e:
        assert "too many" in str(e)


def test_a_mismatching_download_is_rejected_and_nothing_is_left():
    with tempfile.TemporaryDirectory() as d:
        dest = os.path.join(d, "shaders", "CAS.glsl")
        e = entry()
        for data in (BODY.replace(b"MAIN", b"LUMA"), BODY[:-1]):         # same size, other bytes; one byte short
            try:
                D.fetch(e["download"]["url"], e["download"]["size"], e["download"]["sha256"], dest,
                        open_url=Opener(data))
                raise AssertionError("expected DownloadError")
            except D.DownloadError as err:
                assert "checksum" in str(err)
            assert files_in(os.path.dirname(dest)) == []


def test_a_larger_download_stops_at_the_catalogue_size():
    with tempfile.TemporaryDirectory() as d:
        dest = os.path.join(d, "shaders", "CAS.glsl")
        e = entry()
        op = Opener(BODY * 100000)                                       # about 7 MB where 75 bytes are expected
        try:
            D.fetch(e["download"]["url"], e["download"]["size"], e["download"]["sha256"], dest, open_url=op)
            raise AssertionError("expected DownloadError")
        except D.DownloadError as err:
            assert "larger" in str(err)
        assert op.resp.reads == 1 and files_in(os.path.dirname(dest)) == []   # stopped at the first chunk


def test_a_download_ending_on_an_untrusted_host_is_not_kept():
    with tempfile.TemporaryDirectory() as d:
        dest = os.path.join(d, "shaders", "CAS.glsl")
        e = entry()
        try:
            D.fetch(e["download"]["url"], e["download"]["size"], e["download"]["sha256"], dest,
                    open_url=Opener(final="https://evil.example/CAS.glsl"))
            raise AssertionError("expected DownloadError")
        except D.DownloadError:
            pass
        assert files_in(os.path.dirname(dest)) == []


def test_unavailable_and_unreachable_sources_say_so():
    with tempfile.TemporaryDirectory() as d:
        e = entry()
        dest = os.path.join(d, "CAS.glsl")
        gone = urllib.error.HTTPError(e["download"]["url"], 404, "Not Found", {}, None)
        for err, words in ((gone, "no longer available"), (urllib.error.URLError("offline"), "Could not connect")):
            try:
                D.fetch(e["download"]["url"], e["download"]["size"], e["download"]["sha256"], dest,
                        open_url=Opener(error=err))
                raise AssertionError("expected DownloadError")
            except D.DownloadError as x:
                assert words in str(x)
        assert files_in(d) == []


def test_install_one_click_one_request_and_a_licence_notice():
    with tempfile.TemporaryDirectory() as d:
        cfg = config_in(d)
        e = entry()
        op = Opener()
        assert D.status(e, cfg) == "available"
        path = D.install(e, cfg, "2026.12.02.2", open_url=op)
        assert len(op.calls) == 1 and op.calls[0][1].startswith("TesseraWall/") and op.calls[0][2] == D.TIMEOUT_S
        assert path == os.path.join(D.shaders_folder(cfg), "CAS.glsl") and open(path, "rb").read() == BODY
        notice = open(os.path.join(D.shaders_folder(cfg), "CAS.licence.txt"), encoding="utf-8").read()
        assert "Licence: MIT" in notice and "Copyright (c) 2026 someone" in notice and e["source"]["page"] in notice
        assert D.status(e, cfg) == "installed"
        assert D.installed(cfg) == {"CAS.glsl": {"sha256": e["download"]["sha256"], "catalogue": "2026.12.02.2"}}
        assert files_in(D.shaders_folder(cfg)) == ["CAS.glsl", "CAS.licence.txt"]


def test_an_existing_file_is_never_replaced():
    with tempfile.TemporaryDirectory() as d:
        cfg = config_in(d)
        folder = D.shaders_folder(cfg)
        os.makedirs(folder)
        mine = os.path.join(folder, "CAS.glsl")
        with open(mine, "wb") as f:
            f.write(b"// the user's own CAS\n")
        e, op = entry(), Opener()
        assert D.status(e, cfg) == "taken"
        try:
            D.install(e, cfg, "v", open_url=op)
            raise AssertionError("expected DownloadError")
        except D.DownloadError as err:
            assert "different file" in str(err)
        assert open(mine, "rb").read() == b"// the user's own CAS\n" and op.calls == [] and D.installed(cfg) == {}
        with open(mine, "wb") as f:
            f.write(BODY)                                  # the same file, put there by hand: counts as installed
        own_notice = os.path.join(folder, "CAS.licence.txt")
        with open(own_notice, "w", encoding="utf-8") as f:
            f.write("my own notes on CAS\n")                # ... and its notice, the user's: kept
        D.install(e, cfg, "v", open_url=op)
        assert op.calls == [] and "CAS.glsl" in D.installed(cfg)
        assert open(own_notice, encoding="utf-8").read() == "my own notes on CAS\n"
        D.remove("CAS.glsl", cfg)
        assert files_in(folder) == ["CAS.licence.txt"], "remove takes the shader, not the user's notice"


def test_reinstalling_refreshes_our_own_notice():
    with tempfile.TemporaryDirectory() as d:
        cfg = config_in(d)
        e = entry()
        D.install(e, cfg, "v1", open_url=Opener())
        notice = os.path.join(D.shaders_folder(cfg), "CAS.licence.txt")
        e["licence"]["id"] = "BSD-2-Clause"                # the catalogue corrected it
        D.install(e, cfg, "v2", open_url=Opener())
        assert "Licence: BSD-2-Clause" in open(notice, encoding="utf-8").read()


def test_remove_touches_only_what_was_installed_here():
    with tempfile.TemporaryDirectory() as d:
        cfg = config_in(d)
        folder = D.shaders_folder(cfg)
        os.makedirs(folder)
        other = os.path.join(folder, "Other.glsl")
        with open(other, "wb") as f:
            f.write(BODY)
        try:
            D.remove("Other.glsl", cfg)                     # never installed here
            raise AssertionError("expected DownloadError")
        except D.DownloadError:
            pass
        assert os.path.exists(other)
        e = entry()
        path = D.install(e, cfg, "v", open_url=Opener())
        with open(path, "ab") as f:
            f.write(b"// edited\n")                         # changed since: left as it is
        try:
            D.remove("CAS.glsl", cfg)
            raise AssertionError("expected DownloadError")
        except D.DownloadError as err:
            assert "changed" in str(err)
        assert os.path.exists(path)
        with open(path, "wb") as f:
            f.write(BODY)
        D.remove("CAS.glsl", cfg)
        assert files_in(folder) == ["Other.glsl"] and D.installed(cfg) == {}


def test_showing_the_catalogue_makes_no_request():
    calls = []
    real_urlopen, real_opener = urllib.request.urlopen, D.opener
    urllib.request.urlopen = lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError("network"))
    D.opener = lambda: calls.append("opener") or (_ for _ in ()).throw(AssertionError("network"))
    try:
        with tempfile.TemporaryDirectory() as d:
            cat = D.load_catalogue()
            for e in cat["entries"]:
                D.status(e, config_in(d))
                D.preview_url(e, "wall")
                D.preview_url(e, "tuning")
                D.notice_text(e)
        assert calls == []
    finally:
        urllib.request.urlopen, D.opener = real_urlopen, real_opener


CLIP = b"\x00\x00\x00\x18ftypmp42 a tiny stand-in clip"


def clip(url):
    return {"url": url, "sha256": hashlib.sha256(CLIP).hexdigest(), "size": len(CLIP)}


def test_previews_come_only_from_hookdials_releases_with_a_checksum():
    e = entry()
    e["previews"] = {"wall": clip(D.PREVIEW_PREFIX + "catalogue-x/CAS.wall.mp4"),
                     "tuning": clip("https://example.com/CAS.tuning.mp4")}
    assert D.preview_url(e, "wall").endswith("CAS.wall.mp4") and D.preview_url(e, "tuning") is None
    assert D.preview_url(entry(), "wall") is None
    e["previews"]["wall"].pop("sha256")
    assert D.preview_url(e, "wall") is None                          # nothing to verify it by
    assert all(D.preview_url(x, "wall") for x in D.load_catalogue()["entries"])   # every bundled entry has one


def test_preview_clips_are_downloaded_checked_and_reused():
    with tempfile.TemporaryDirectory() as d:
        e = entry()
        e["previews"] = {"wall": clip(D.PREVIEW_PREFIX + "catalogue-x/CAS.wall.mp4")}
        op = Opener(CLIP)
        path = D.fetch_preview(e, "wall", cache=d, open_url=op)
        assert path == os.path.join(d, "CAS.wall.mp4") and open(path, "rb").read() == CLIP and len(op.calls) == 1
        D.fetch_preview(e, "wall", cache=d, open_url=op)                # already there and right: no request
        assert len(op.calls) == 1
        os.remove(path)
        try:
            D.fetch_preview(e, "wall", cache=d, open_url=Opener(CLIP + b"x"))
            raise AssertionError("expected DownloadError")
        except D.DownloadError:
            pass
        assert files_in(d) == []


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
