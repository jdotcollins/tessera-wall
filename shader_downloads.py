"""Get more shaders: the catalogue that ships with Tessera Wall, and installing a shader from it safely.

The rules are the shader download trust plan's (plan 2.4a):
- The catalogue is data/shader-catalogue.json, copied from hookdial's release into each Tessera Wall release.
  Nothing is fetched to show it.
- A download is kept only when its sha256 and size match the catalogue. HTTPS only, from a short list of GitHub
  hosts, checked on the first address and on every redirect; at most the catalogue's size is read.
- Files go into Tessera Wall's own shaders folder under a name made here, never a path from the catalogue. A
  file already there is never replaced, and only files recorded as installed here are removed.
- Each installed shader gets <name>.licence.txt beside it, with its copyright line, licence and source.
Network use is one request per click (a redirect is part of the same request), with the User-Agent the update
check uses and nothing about the user.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request

import config as C
import looks
import updates
from files import WINDOWS_RESERVED, read_state, write_state

ALLOWED_HOSTS = frozenset({
    "raw.githubusercontent.com", "gist.githubusercontent.com", "github.com",
    "objects.githubusercontent.com", "release-assets.githubusercontent.com",   # where release assets redirect
})
PREVIEW_PREFIX = "https://github.com/jdotcollins/mpv-hookdial/releases/download/"
TIMEOUT_S = 30
CHUNK = 64 * 1024
MAX_SIZE = 32 * 1024 * 1024        # no catalogue entry comes near this (largest: 8.6 MB)
MAX_REDIRECTS = 5
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
SHA_RE = re.compile(r"[0-9a-f]{64}")


class DownloadError(Exception):
    """Something the user is told in the dialog, as it stands."""


# ---- the catalogue ---------------------------------------------------------------------------------------

def catalogue_path() -> str:
    return os.path.join(C.app_dir(), "data", "shader-catalogue.json")


def load_catalogue(path: str | None = None) -> dict:
    """{"version": str or None, "entries": [entry]} from the bundled catalogue; entries that lack what a safe
    download needs are left out. Empty when the file is missing or damaged."""
    out = {"version": None, "entries": []}
    try:
        with open(path or catalogue_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return out
    if not isinstance(data, dict) or data.get("schema") != 1:
        return out
    out["version"] = data.get("version") if isinstance(data.get("version"), str) else None
    for e in data.get("shaders") or []:
        if valid_entry(e):
            out["entries"].append(e)
    return out


def valid_entry(e) -> bool:
    if not isinstance(e, dict) or not isinstance(e.get("name"), str) or not isinstance(e.get("id"), str):
        return False
    d = e.get("download")
    if not isinstance(d, dict) or not isinstance(d.get("url"), str) or not host_ok(d["url"]):
        return False
    size = d.get("size")
    return (isinstance(d.get("sha256"), str) and bool(SHA_RE.fullmatch(d["sha256"]))
            and isinstance(size, int) and not isinstance(size, bool) and 0 < size <= MAX_SIZE
            and file_name(e) is not None)


def file_name(entry: dict) -> str | None:
    """The file name a shader is installed under: the entry's name and its file's extension. None when the
    name is not plain (letters, digits, '.', '-', '_'), would be a Windows device name, or the extension is not
    a shader's. The entry's id, a path in the upstream project, never becomes a path here."""
    name = entry.get("name")
    ext = os.path.splitext(entry.get("id") or "")[1].lower()
    if not isinstance(name, str) or not NAME_RE.fullmatch(name) or name.endswith(".") or ext not in looks.SHADER_EXTS:
        return None
    if name.split(".")[0].upper() in WINDOWS_RESERVED:
        return None
    return name + ext


def host_ok(url: str) -> bool:
    """HTTPS to one of ALLOWED_HOSTS on the standard port, with no login in the address."""
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
    except ValueError:
        return False
    return (u.scheme == "https" and (u.hostname or "") in ALLOWED_HOSTS and port in (None, 443)
            and u.username is None and u.password is None)


def preview_url(entry: dict, kind: str) -> str | None:
    """The address of an entry's preview clip ("wall" or "tuning"), if it has one from hookdial's releases with
    a checksum and size to verify it by."""
    p = (entry.get("previews") or {}).get(kind)
    if not isinstance(p, dict):
        return None
    url, size = p.get("url"), p.get("size")
    if not (isinstance(url, str) and url.startswith(PREVIEW_PREFIX) and host_ok(url)):
        return None
    if not (isinstance(p.get("sha256"), str) and SHA_RE.fullmatch(p["sha256"]) and isinstance(size, int)
            and not isinstance(size, bool) and 0 < size <= MAX_SIZE):
        return None
    return url


def preview_cache() -> str:
    return os.path.join(tempfile.gettempdir(), "TesseraWall", "previews")


def fetch_preview(entry: dict, kind: str, cache: str | None = None, open_url=None) -> str:
    """Download an entry's preview clip (checked like a shader: hosts, size, sha256) into the cache folder and
    return its path; a clip already there with the right checksum is used as it is. mpv then plays the local
    file: its own HTTPS check fails on a fresh Windows that has not yet fetched GitHub's root certificate."""
    url = preview_url(entry, kind)
    name = file_name(entry)
    if not url or not name:
        raise DownloadError("This shader has no preview clip.")
    p = entry["previews"][kind]
    path = os.path.join(cache or preview_cache(), f"{os.path.splitext(name)[0]}.{kind}.mp4")
    if raw_sha256(path) != p["sha256"]:
        fetch(url, p["size"], p["sha256"], path, open_url=open_url)
    return path


def user_agent() -> str:
    return f"TesseraWall/{updates.current_version()}"


# ---- downloading -----------------------------------------------------------------------------------------

class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to an allowed host, and only a few times."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        hops = getattr(req, "hops", 0) + 1
        if not host_ok(newurl):
            raise DownloadError(f"The download was sent to an address Tessera Wall does not trust "
                                f"({urllib.parse.urlsplit(newurl).hostname or newurl}), so it was stopped.")
        if hops > MAX_REDIRECTS:
            raise DownloadError("The download was redirected too many times, so it was stopped.")
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            new.hops = hops
        return new


def opener():
    """urllib with Windows' certificate check (as the update check) and the checked redirects."""
    ctx = updates.tls_context()
    https = urllib.request.HTTPSHandler(context=ctx) if ctx is not None else urllib.request.HTTPSHandler()
    return urllib.request.build_opener(https, _CheckedRedirects())


def fetch(url: str, size: int, sha256: str, dest: str, open_url=None) -> None:
    """Download `url` to `dest`, keeping it only if it is exactly `size` bytes with this sha256. Writes a
    temporary file beside `dest` and moves it into place; on any failure nothing is left behind. Raises
    DownloadError with a message for the user."""
    if not host_ok(url):
        raise DownloadError("This download's address is not one Tessera Wall trusts, so it was not tried.")
    open_url = open_url or opener().open
    req = urllib.request.Request(url, headers={"User-Agent": user_agent()})
    folder = os.path.dirname(os.path.abspath(dest))
    os.makedirs(folder, exist_ok=True)
    tmp = None
    try:
        try:
            resp = open_url(req, timeout=TIMEOUT_S)
        except DownloadError:
            raise
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                raise DownloadError("This shader is no longer available at its source.") from None
            raise DownloadError(f"The download failed (the server answered {e.code}).") from None
        except (urllib.error.URLError, OSError) as e:
            raise DownloadError(f"Could not connect to download it ({getattr(e, 'reason', e)}).") from None
        with resp:
            final = resp.geturl() if hasattr(resp, "geturl") else url
            if not host_ok(final):
                raise DownloadError("The download came from an address Tessera Wall does not trust, so it was "
                                    "not kept.")
            digest, total = hashlib.sha256(), 0
            fd, tmp = tempfile.mkstemp(prefix=".download-", suffix=".tmp", dir=folder)
            with os.fdopen(fd, "wb") as out:
                while True:
                    block = resp.read(CHUNK)
                    if not block:
                        break
                    total += len(block)
                    if total > size:
                        raise DownloadError("The download was larger than the catalogue says, so it was "
                                            "stopped and not kept.")
                    digest.update(block)
                    out.write(block)
        if total != size or digest.hexdigest() != sha256:
            raise DownloadError("The downloaded file is not the one the catalogue lists (its checksum differs), "
                                "so it was not kept.")
        os.replace(tmp, dest)
        tmp = None
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# ---- installing and removing -----------------------------------------------------------------------------

def shaders_folder(config_path: str) -> str:
    """Tessera Wall's own shaders folder (the first place the Look panel's list looks)."""
    return looks.shader_folders(config_path)[0]


def raw_sha256(path: str) -> str | None:
    """sha256 of the file's bytes as they are (the catalogue's checksums are of the downloaded bytes)."""
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def installed(config_path: str) -> dict:
    """{file name: {"sha256", "catalogue"}} of the shaders installed from the catalogue."""
    rec = read_state(config_path).get("downloaded_shaders")
    return {k: v for k, v in rec.items() if isinstance(k, str) and isinstance(v, dict)} \
        if isinstance(rec, dict) else {}


def _record(config_path: str, name: str, value: dict | None) -> None:
    rec = installed(config_path)
    if value is None:
        rec.pop(name, None)
    else:
        rec[name] = value
    write_state(config_path, downloaded_shaders=rec)


def status(entry: dict, config_path: str) -> str:
    """"installed" (a file with this name and the catalogue's checksum is in the folder), "taken" (a different
    file has the name, so it cannot be installed) or "available". Reads only local files."""
    name = file_name(entry)
    path = os.path.join(shaders_folder(config_path), name)
    if not os.path.exists(path):
        return "available"
    return "installed" if raw_sha256(path) == entry["download"]["sha256"] else "taken"


def notice_text(entry: dict) -> str:
    lic = entry.get("licence") if isinstance(entry.get("licence"), dict) else {}
    source = (entry.get("source") or {}).get("page") or entry["download"]["url"]
    lines = [f"{entry['name']}{NOTICE_MARK}", ""]
    if lic.get("copyright"):
        lines.append(str(lic["copyright"]))
    if lic.get("authors"):
        lines.append("Authors: " + ", ".join(str(a) for a in lic["authors"]))
    lines += [f"Licence: {lic.get('id') or 'see the source'}", f"Source: {source}",
              f"Downloaded from: {entry['download']['url']}", f"sha256: {entry['download']['sha256']}", ""]
    return "\n".join(lines)


def notice_name(file: str) -> str:
    return os.path.splitext(file)[0] + ".licence.txt"


NOTICE_MARK = ", installed by Tessera Wall from hookdial's shader catalogue."   # notice_text's first line ends so


def _our_notice(path: str) -> bool:
    """True if the notice at path is missing or one this module wrote: only those are (re)written or removed, so
    a notice the user keeps beside their own copy of a shader is never replaced."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.readline().rstrip("\r\n").endswith(NOTICE_MARK)
    except FileNotFoundError:
        return True
    except OSError:
        return False


def install(entry: dict, config_path: str, catalogue_version: str | None, open_url=None) -> str:
    """Download and install one catalogue entry; returns the shader's path. A file already there with the same
    checksum counts as installed; a different file with that name is left alone and nothing is installed."""
    name = file_name(entry)
    if not name or not valid_entry(entry):
        raise DownloadError("This catalogue entry cannot be installed safely.")
    folder = shaders_folder(config_path)
    path = os.path.join(folder, name)
    d = entry["download"]
    if os.path.exists(path):
        if raw_sha256(path) != d["sha256"]:
            raise DownloadError(f"A different file named {name} is already in the shaders folder, so nothing was "
                                "installed.")
    else:
        fetch(d["url"], d["size"], d["sha256"], path, open_url=open_url)
    notice = os.path.join(folder, notice_name(name))
    if _our_notice(notice):
        with open(notice, "w", encoding="utf-8") as f:
            f.write(notice_text(entry))
    _record(config_path, name, {"sha256": d["sha256"], "catalogue": catalogue_version})
    return path


def remove(name: str, config_path: str) -> None:
    """Remove a shader installed here, and its licence notice. A file not installed here, or changed since, is
    left as it is."""
    rec = installed(config_path).get(name)
    if rec is None:
        raise DownloadError(f"{name} was not installed by Tessera Wall, so it was left as it is.")
    folder = shaders_folder(config_path)
    path = os.path.join(folder, name)
    if os.path.exists(path):
        if raw_sha256(path) != rec.get("sha256"):
            raise DownloadError(f"{name} has changed since it was installed, so it was left as it is.")
        os.remove(path)
    notice = os.path.join(folder, notice_name(name))
    if os.path.exists(notice) and _our_notice(notice):
        os.remove(notice)
    _record(config_path, name, None)
