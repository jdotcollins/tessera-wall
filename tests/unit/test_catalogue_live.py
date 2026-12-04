"""Live check of the bundled shader catalogue (needs the network; CI runs it with TESSERAWALL_LIVE=1).

Every entry is downloaded through shader_downloads.fetch, the same code the Get more shaders window uses, so
each must still serve bytes matching its sha256 and size, and every redirect (release assets go to another
GitHub host) must land on an allowed host. A failure here means an upstream file moved or GitHub changed where
it redirects: update the catalogue or ALLOWED_HOSTS before release. Skipped without TESSERAWALL_LIVE=1.
Run: set TESSERAWALL_LIVE=1 && python test_catalogue_live.py"""
import _root  # noqa: F401  (first: puts the app's folder on sys.path)
import os
import tempfile

import shader_downloads as D


def test_every_catalogue_download_still_matches():
    """...and the Look panel finds each downloaded shader's GPU cost (looks.cost_entry: by content, as for any
    shader file), so the cost line works for shaders installed from Get more shaders."""
    import looks
    cat = D.load_catalogue()
    assert cat["entries"], "the bundled catalogue is empty"
    costs = looks.load_costs(looks.costs_path())
    failed = []
    with tempfile.TemporaryDirectory() as d:
        for e in cat["entries"]:
            dl = e["download"]
            path = os.path.join(d, D.file_name(e))
            try:
                D.fetch(dl["url"], dl["size"], dl["sha256"], path)
            except D.DownloadError as err:
                failed.append(f"{e['name']}: {err}")
                continue
            entry = looks.cost_entry(path, costs)
            if not entry or entry.get("class") != e["cost"]["class"]:
                failed.append(f"{e['name']}: GPU cost not found for the downloaded file")
    assert not failed, "\n".join(failed)


def test_release_asset_redirects_land_on_allowed_hosts():
    cat = D.load_catalogue()
    assets = [e for e in cat["entries"] if "/releases/download/" in e["download"]["url"]]
    assert assets, "no release asset in the catalogue to check"
    with tempfile.TemporaryDirectory() as d:
        e = assets[0]
        dl = e["download"]
        D.fetch(dl["url"], dl["size"], dl["sha256"], os.path.join(d, D.file_name(e)))   # raises off the list


if __name__ == "__main__":
    if os.environ.get("TESSERAWALL_LIVE") != "1":
        print("skipped (set TESSERAWALL_LIVE=1 to run against GitHub)")
    else:
        for name, fn in list(globals().items()):
            if name.startswith("test_"):
                fn()
                print("ok", name)
