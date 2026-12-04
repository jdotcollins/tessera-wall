"""Turning command-line arguments into video paths, Explorer's sort order, and the saved session."""
import ctypes
import functools
import logging
import os
import tempfile
from ctypes import wintypes

import config as C
import userfiles as U

log = logging.getLogger("tesserawall")


SESSION_PATH = os.path.join(os.environ.get("APPDATA") or tempfile.gettempdir(), "TesseraWall", "session.json")
SUBFOLDER_LIMIT = 5000      # include_subfolders: most files one folder gives, so a whole drive cannot hang the app
SUBFOLDER_SECONDS = 3.0     # ... and the longest it may spend looking
SKIP_DIRS = {"$recycle.bin", "system volume information"}


def folder_videos(folder: str, subfolders: bool) -> list[str]:
    """The videos in a folder, by name; with subfolders, then those of each subfolder in turn (by name,
    depth first), up to SUBFOLDER_LIMIT files or SUBFOLDER_SECONDS. Hidden (.name) folders are skipped."""
    import time
    out, deadline = [], time.monotonic() + SUBFOLDER_SECONDS
    for here, dirs, names in os.walk(folder):
        dirs[:] = sorted((d for d in dirs if not d.startswith(".") and d.lower() not in SKIP_DIRS),
                         key=str.lower) if subfolders else []
        for name in sorted(names, key=str.lower):
            if os.path.splitext(name)[1].lower() in C.VIDEO_EXTS:
                out.append(os.path.abspath(os.path.join(here, name)))
        if subfolders and (len(out) >= SUBFOLDER_LIMIT or time.monotonic() > deadline):
            log.info("subfolders of %s: stopped at %d files", folder, len(out))
            return out[:SUBFOLDER_LIMIT]
    return out


def expand(args: list[str]) -> list[str]:
    out = []
    for a in args:
        if "://" in a:
            out.append(a)
        elif a.lower().startswith("ytsearch"):           # yt-dlp's spelling of a search: a search source
            import sources
            link = sources.from_search_text(a)
            if link:
                out.append(link)
        elif os.path.isdir(a):
            out += folder_videos(a, C.INCLUDE_SUBFOLDERS)
        elif os.path.isfile(a):
            out.append(os.path.abspath(a))
    return out


def state_path(config_path: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(config_path)), "state.json")


def read_state(config_path: str) -> dict:
    """Small things the app remembers between runs (not settings): state.json beside the settings file."""
    try:
        return U.read_json_dict(state_path(config_path))
    except OSError:
        return {}


def write_state(config_path: str, **values) -> None:
    path = state_path(config_path)
    try:
        data = U.read_json_dict(path)          # there but unopenable: do not save over it
        data.update(values)
        U.write_json(path, data)
    except OSError as e:
        log.info("could not save %s: %s", path, e)


WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}


def walls_dir(config_path: str) -> str:
    """Saved walls live next to the settings file, so tests (with their own --config) stay separate."""
    return os.path.join(os.path.dirname(os.path.abspath(config_path)), "walls")


def save_wall(config_path: str, name: str, items: list) -> str:
    safe = "".join(ch if ch.isalnum() or ch in " -_." else "_" for ch in name).strip(" .")[:60] or "wall"
    if safe.split(".")[0].upper() in WINDOWS_RESERVED:    # "CON", "nul.json"...: devices, not files
        safe = "_" + safe
    folder = walls_dir(config_path)
    os.makedirs(folder, exist_ok=True)
    name = name.strip()[:60]
    # The same name (in any case: Windows file names ignore it) replaces that wall: that is how a wall is
    # updated. A different name that comes out as the same file name ("Mix: 1" and "Mix? 1" are both
    # "Mix_ 1") gets a file of its own instead of replacing someone else's wall.
    path, n = os.path.join(folder, safe + ".json"), 1
    while os.path.exists(path) and _wall_name(path).casefold() != name.casefold():
        n += 1
        path = os.path.join(folder, f"{safe} ({n}).json")
    U.write_json(path, {"name": name, "videos": items}, indent=1)
    return path


def _wall_name(path: str) -> str:
    try:
        name = U.read_json(path).get("name")
    except (OSError, ValueError, AttributeError):
        return ""                                       # unreadable: not this name, so it is kept
    return name if isinstance(name, str) else ""


def list_walls(config_path: str, limit: int = 4) -> list[tuple[str, list]]:
    """Most recently saved walls first, as (name, items) with items ready for load_session's format."""
    folder = walls_dir(config_path)
    try:
        files = sorted((os.path.join(folder, f) for f in os.listdir(folder) if f.endswith(".json")),
                       key=os.path.getmtime, reverse=True)
    except OSError:
        return []
    out = []
    for path in files[:limit]:
        items = load_session(path)
        if items:
            try:
                name = U.read_json(path).get("name") or os.path.splitext(os.path.basename(path))[0]
            except (OSError, ValueError):
                name = os.path.splitext(os.path.basename(path))[0]
            out.append((str(name), items))
    return out


def load_session(path: str) -> list[tuple]:
    """Videos from the last saved session as (path, position) pairs, or (path, position, source) for a
    video picked from a channel or playlist (sources.py); files that are gone are skipped."""
    try:
        videos = U.read_json(path)["videos"]
        return [(v["path"], float(v.get("pos") or 0)) + ((v["pool"],) if v.get("pool") else ())
                for v in videos if "://" in v["path"] or os.path.isfile(v["path"])]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def explorer_sorted(paths: list) -> list:
    """Paths in Explorer's name order ("clip 2" before "clip 10"), case-insensitive."""
    cmp = ctypes.windll.shlwapi.StrCmpLogicalW
    cmp.argtypes, cmp.restype = [wintypes.LPCWSTR, wintypes.LPCWSTR], ctypes.c_int
    return sorted(paths, key=functools.cmp_to_key(cmp))
