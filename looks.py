"""Wall-wide looks: one GLSL shader on every video, tuned live from the Look panel (V).

The shader work is done by hookdial (vendor/hookdial, MIT, https://github.com/jdotcollins/mpv-hookdial), a Lua
script loaded into every player. It reads the shader's tunable values (//!PARAM, or numeric #defines in shaders
that have none), publishes them, and applies changes, including the copy a #define change needs. The wall
talks to it over each player's IPC pipe: properties under user-data/hookdial/ and script messages
(hookdial's docs/api.md, api_version 1).

What the user chose is kept in state.json as {"look": {"shader": path or "", "values": {path: {name: value}}}}:
values are remembered per shader, so switching back to one brings its tuning back. Pure apart from listing
folders and reading the state file; the wall and the panel do the talking to players.
"""
from __future__ import annotations

import os

import config as C
from files import read_state, write_state

API_VERSION = 1                       # the hookdial api_version this was written against
SHADER_EXTS = (".glsl", ".hook")
PROPS = ("user-data/hookdial/api_version", "user-data/hookdial/shaders", "user-data/hookdial/last_error")


def hookdial_dir() -> str | None:
    """The hookdial script folder: beside the program in a packaged build, vendor/ in the source tree."""
    for parts in (("hookdial",), ("vendor", "hookdial")):
        d = os.path.join(C.app_dir(), *parts)
        if os.path.isfile(os.path.join(d, "main.lua")):
            return d
    return None


def shader_folders(config_path: str) -> list[str]:
    """Where shaders are looked for: Tessera Wall's own folder beside the settings file, then mpv's
    (%APPDATA%\\mpv\\shaders), where people who use mpv usually keep theirs."""
    folders = [os.path.join(os.path.dirname(os.path.abspath(config_path)), "shaders")]
    appdata = os.environ.get("APPDATA")
    if appdata:
        folders.append(os.path.join(appdata, "mpv", "shaders"))
    return folders


def norm_path(path: str) -> str:
    """One spelling per file, so the same shader picked from the list and through "Choose a file…" keeps one
    set of values: separators, '.', '..' and the drive letter's case. "" stays "" (no look)."""
    if not path:
        return ""
    path = os.path.normpath(path)
    return path[0].upper() + path[1:] if len(path) > 1 and path[1] == ":" else path


def shader_name(path: str) -> str:
    """The name hookdial (and mpv's glsl-shader-opts) know a shader by: its file name without the extension."""
    base = os.path.basename(path)
    stem, ext = os.path.splitext(base)
    return stem if ext and stem else base


def list_shaders(folders: list[str]) -> list[tuple[str, str]]:
    """(name, path) of every shader file directly in the folders, by name; a name found twice keeps the first
    folder's, since hookdial addresses a shader by its name."""
    found, seen = [], set()
    for folder in folders:
        try:
            entries = os.listdir(folder)
        except OSError:
            continue
        for e in sorted(entries, key=str.lower):
            path = norm_path(os.path.join(folder, e))
            name = shader_name(path)
            if e.lower().endswith(SHADER_EXTS) and os.path.isfile(path) and name.lower() not in seen:
                seen.add(name.lower())
                found.append((name, path))
    return sorted(found, key=lambda x: x[0].lower())


# ---- what the user chose ---------------------------------------------------------------------------------

def load(config_path: str) -> dict:
    """The saved look: {"shader": path or "", "values": {path: {name: value}}}. A shader file that has gone
    since is dropped, so the wall starts without a look."""
    raw = read_state(config_path).get("look")
    look = {"shader": "", "values": {}}
    if isinstance(raw, dict):
        if isinstance(raw.get("values"), dict):
            look["values"] = {norm_path(p): dict(v) for p, v in raw["values"].items()
                              if isinstance(p, str) and p and isinstance(v, dict)}
        shader = raw.get("shader")
        if isinstance(shader, str) and shader and os.path.isfile(shader):
            look["shader"] = norm_path(shader)
    return look


def save(config_path: str, look: dict) -> None:
    write_state(config_path, look={"shader": look.get("shader") or "", "values": look.get("values") or {}})


def player_args(look: dict, hookdial: str | None) -> list[str]:
    """mpv options for a new player: hookdial always (it reads nothing until asked, so it costs nothing on a wall
    without a look), and the look's shader. -append takes one path as it is: a ';' in it is no separator."""
    if not hookdial:
        return []
    args = [f"--script={hookdial}"]
    if look.get("shader"):
        args.append(f"--glsl-shaders-append={look['shader']}")
    return args


def value_text(value) -> str:
    """A value as hookdial's `set` takes it: ENUM names as they are, numbers without float noise."""
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def set_command(shader: str, name: str, value) -> tuple:
    return ("script-message-to", "hookdial", "set", shader_name(shader), name, value_text(value))


def reset_command(shader: str) -> tuple:
    return ("script-message-to", "hookdial", "reset", shader_name(shader))


def shaders_value(shader: str | None) -> list[str]:
    """glsl-shaders for a running player once the user picked a look (or none)."""
    return [shader] if shader else []


def replay_commands(look: dict) -> list[tuple]:
    """What a player that has just loaded the look's shader is sent, so that it matches the others."""
    shader = look.get("shader")
    if not shader:
        return []
    values = (look.get("values") or {}).get(shader) or {}
    return [set_command(shader, n, v) for n, v in sorted(values.items())]


# ---- the panel's controls --------------------------------------------------------------------------------

def controls(published, shader: str | None) -> tuple[list[dict], str | None]:
    """Sliders for the look's shader from hookdial's published list, and a line for the user (or None).

    Each control: name, desc, low, high, step, whole, enum (names, or None), value, default. As in hookdial's
    own menu, a shader's //!PARAMs are shown, or its #defines when it has none. A value without a range gets
    one around its default. #defines are treated as decimals: hookdial's list does not say which are whole
    (hookdial rounds a whole one itself)."""
    if not shader:
        return [], None
    entry = None
    if isinstance(published, list):
        entry = next((s for s in published if isinstance(s, dict) and s.get("name") == shader_name(shader)), None)
    if entry is None:
        return [], "Loading the shader…"
    values = [v for v in entry.get("values") or [] if isinstance(v, dict) and isinstance(v.get("name"), str)]
    params = [v for v in values if v.get("kind") == "param"]
    out = []
    for v in params or [v for v in values if v.get("kind") == "define"]:
        if _number(v.get("min")) and v.get("min") == v.get("max"):
            continue                      # a fixed value, such as a RetroArch-style section heading: nothing to move
        enum = v.get("enum")
        if isinstance(enum, list) and enum:
            out.append({"name": v["name"], "desc": v.get("desc"), "low": 0, "high": max(1, len(enum) - 1),
                        "step": 1, "whole": True, "enum": [str(e) for e in enum], "value": v.get("value"),
                        "default": v.get("default")})
            continue
        value, default = v.get("value"), v.get("default")
        if not _number(value):
            continue
        base = default if _number(default) else value
        low, high = v.get("min"), v.get("max")
        if not _number(low):
            low = min(0.0, base * 2) if base else -1.0
        if not _number(high):
            high = max(1.0, base * 2) if base else 1.0
        if high <= low:
            high = low + 1
        whole = v.get("type") in ("int", "uint")
        out.append({"name": v["name"], "desc": v.get("desc"), "low": low, "high": high,
                    "step": 1 if whole else (high - low) / 100, "whole": whole, "enum": None, "value": value,
                    "default": default})
    if entry.get("status") in ("failed", "unsupported"):
        name, why = shader_name(shader), str(entry.get("message") or entry.get("status"))
        return out, why if why.startswith(name + ":") else f"{name}: {why}"   # hookdial's message may name it
    if not out:
        return out, f"{shader_name(shader)} has no values to tune"
    return out, None


def _number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)
