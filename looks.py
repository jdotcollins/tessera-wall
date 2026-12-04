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

import hashlib
import json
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


# ---- after a shader broke the graphics card (plan 2.4a, decision 4) ---------------------------------------
# A forced power-off gives the wall no chance to switch a look off, and a second driver reset can leave the
# driver unstable until Windows restarts. So a look in use is noted in state.json and the note is cleared on a
# clean exit; a note still there at the next start means the wall stops short of putting that look back. And
# a shader the wall switched off is remembered by its file's hash, so choosing it again asks first, every time.

def mark_in_use(config_path: str, shader: str) -> None:
    """Note the look now on the players ("" = none, which clears the note)."""
    write_state(config_path, look_in_use=shader or "")


def start_look(config_path: str) -> tuple[dict, str | None]:
    """The saved look to start with, and the shader left out because the last run did not end cleanly while it
    was on (None when there was nothing to leave out). The note is then set for this run."""
    look = load(config_path)
    unclean = read_state(config_path).get("look_in_use")
    held_back = None
    if isinstance(unclean, str) and unclean and look["shader"]:
        held_back, look["shader"] = look["shader"], ""
        save(config_path, look)
    mark_in_use(config_path, look["shader"])
    return look, held_back


def record_problem(config_path: str, shader: str, what: str, date: str) -> None:
    """Remember that `shader` was switched off because the videos `what` ("crashed", "froze", "went black")."""
    digest = file_sha256(shader) if shader else None
    if not digest:
        return
    problems = read_state(config_path).get("look_problems")
    problems = dict(problems) if isinstance(problems, dict) else {}
    problems[digest] = {"name": shader_name(shader), "what": what, "date": date}
    write_state(config_path, look_problems=problems)


def problem_for(config_path: str, shader: str) -> dict | None:
    """The record of this shader being switched off, or None: {"name", "what", "date" (YYYY-MM-DD)}."""
    digest = file_sha256(shader) if shader else None
    problems = read_state(config_path).get("look_problems")
    entry = problems.get(digest) if digest and isinstance(problems, dict) else None
    return entry if isinstance(entry, dict) else None


def problem_text(entry: dict) -> str:
    """The warning shown before such a shader is used again."""
    import datetime
    try:
        when = datetime.date.fromisoformat(entry.get("date") or "").strftime("%d %b %Y").lstrip("0")
    except (ValueError, TypeError):                      # a hand-edited state.json can hold anything
        when = "an earlier day"
    because = {"crashed": "the videos crashed", "froze": "the videos froze",
               "went black": "the graphics driver reset"}.get(str(entry.get("what")), "the videos stopped")
    return (f"{entry.get('name') or 'This shader'} was switched off on {when} because {because} while it was on. "
            "A shader too heavy for the graphics card can do that, and another driver reset can leave the "
            "graphics driver unstable until Windows restarts.")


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

class Problem(str):
    """A line for the user that reports a problem: the panel shows it in the error colour."""


def controls(published, shader: str | None) -> tuple[list[dict], str | None]:
    """Sliders for the look's shader from hookdial's published list, and a line for the user (or None).

    Each control: name, desc, low, high, step, fine, coarse (the steps with Ctrl and Shift, as hookdial's
    menu has them), whole, enum (names, or None), value, default. As in hookdial's
    own menu, a shader's //!PARAMs are shown, or its #defines when it has none. A value without a range gets
    one around its default. A whole-number value (an int or uint //!PARAM, or a #define written as a whole
    number, which hookdial 0.1.2 publishes as type "int") moves in whole steps."""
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
            if len(enum) < 2:
                continue                  # one name: nothing to choose (and no second index to move to)
            out.append({"name": v["name"], "desc": v.get("desc"), "low": 0, "high": max(1, len(enum) - 1),
                        "step": 1, "fine": 1, "coarse": 1, "whole": True, "enum": [str(e) for e in enum],
                        "value": v.get("value"),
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
        whole = v.get("type") in ("int", "uint", "define")    # a //!TYPE DEFINE param is a whole-number #define
        step = 1 if whole else (high - low) / 100
        out.append({"name": v["name"], "desc": v.get("desc"), "low": low, "high": high, "step": step,
                    "fine": 1 if whole else step / 10,
                    "coarse": max(1, round((high - low) / 10)) if whole else step * 10,
                    "whole": whole, "enum": None, "value": value, "default": default})
    if entry.get("status") in ("failed", "unsupported"):
        name, why = shader_name(shader), str(entry.get("message") or entry.get("status"))
        if why.startswith(name + ":"):                                     # hookdial's message may name it
            why = why[len(name) + 1:].lstrip()
        verb = "can't run here" if entry.get("status") == "unsupported" else "didn't load"
        return out, Problem(f"{name} {verb}: {why}")
    if not out:
        return out, f"{shader_name(shader)} has no values to tune"
    return out, None


def _number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


# ---- GPU cost --------------------------------------------------------------------------------------------
# data/shader-costs.json (from hookdial's catalogue: catalogue/tools/shader_costs.py there; vendor/README.md):
# GPU time per frame of common shaders, measured on one PC in
# two cases: a 1080p video shrunk into a small tile ("down") and a 360p video enlarged ("up"). A shader is
# found by its file's sha256, so an edited or different version is "not measured" rather than wrong.

FRAME_BUDGET_US = 16667               # one frame at 60 Hz
_costs: dict | None = None
_hashes: dict = {}                    # path -> ((size, mtime), sha256)


def costs_path() -> str:
    return os.path.join(C.app_dir(), "data", "shader-costs.json")


def load_costs(path: str | None = None) -> dict:
    """{"measured": {...} or None, "by_hash": {sha256: entry}}; empty when the file is missing or damaged
    (no cost line then, nothing else changes). Read once."""
    global _costs
    if _costs is not None and path is None:
        return _costs
    out = {"measured": None, "by_hash": {}}
    try:
        with open(path or costs_path(), encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("schema") == 1:
            out["measured"] = data.get("measured") if isinstance(data.get("measured"), dict) else None
            out["by_hash"] = {e["sha256"]: e for e in data.get("shaders") or []
                              if isinstance(e, dict) and isinstance(e.get("sha256"), str)}
    except (OSError, ValueError):
        pass
    if path is None:
        _costs = out
    return out


def file_sha256(path: str) -> str | None:
    """sha256 of the file's text with CRLF line endings as LF, as data/shader-costs.json records it (a git checkout
    on Windows turns a shader's LF into CRLF). Remembered while its size and time stay the same (the panel asks
    often)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (st.st_size, st.st_mtime_ns)
    known = _hashes.get(path)
    if known and known[0] == key:
        return known[1]
    try:
        with open(path, "rb") as f:
            digest = hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()   # as hookdial's shader_costs.py
    except OSError:
        return None
    _hashes[path] = (key, digest)
    return digest


def cost_entry(path: str, costs: dict | None = None) -> dict | None:
    """The measured entry for this shader file, or None."""
    digest = file_sha256(path) if path else None
    return (costs or load_costs())["by_hash"].get(digest) if digest else None


def _case_us(entry: dict, case: str):
    """GPU time per frame in one case: a number, 0 when the shader does no work there, None if unknown."""
    c = entry.get(case)
    if not isinstance(c, dict):
        return None
    if c.get("status") == "notrun":
        return 0.0
    t = c.get("total_us")
    return float(t) if _number(t) else None


def estimate_us(entry: dict, enlarged: list) -> float | None:
    """Total GPU time per frame for one shader on every video: `enlarged` has one item per video, True when
    its picture is shown larger than the video (the "up" case), False when shrunk or the same ("down"),
    None when not known yet (the dearer case is assumed). None if a needed case was not measured."""
    total = 0.0
    for e in enlarged:
        cases = ["up"] if e else ["down"] if e is False else ["down", "up"]
        values = [_case_us(entry, c) for c in cases]
        known = [v for v in values if v is not None]
        if not known:
            return None
        total += max(known)
    return total


def _ms(us: float) -> str:
    ms = us / 1000
    if ms < 0.1:
        return "under 0.1 ms"
    return f"{ms:.1f} ms" if ms < 10 else f"{ms:.0f} ms"


def cost_line(path: str, enlarged: list, costs: dict | None = None) -> tuple[str, str] | None:
    """The panel's line about the look's GPU cost and how serious it is ("info", "near" or "over"), or None
    when there is no look or no cost data at all."""
    costs = costs or load_costs()
    if not path or not costs["by_hash"]:
        return None
    entry = cost_entry(path, costs)
    if entry is None:
        return "GPU cost: not measured for this file.", "info"
    gpu = (costs.get("measured") or {}).get("gpu") or "one graphics card"
    where = f"Measured on a PC with {gpu}; slower graphics cards take longer."
    cls = entry.get("class")
    if cls == "none":
        return f"GPU cost: none in the measured cases. {where}", "info"
    if cls not in ("light", "medium", "heavy"):
        return "GPU cost: could not be measured (the shader failed).", "info"
    total = estimate_us(entry, enlarged) if enlarged else None
    if total is None:
        return f"GPU cost: {cls}. {where}", "info"
    n = len(enlarged)
    videos = "1 video" if n == 1 else f"{n} videos"
    text = f"GPU cost: {cls}, about {_ms(total)} per frame for {videos}"
    if total > FRAME_BUDGET_US:
        return (f"{text}, more than the 16.7 ms a frame has at 60 Hz: expect stutter. "
                f"Fewer videos or a lighter shader help. {where}"), "over"
    if total > FRAME_BUDGET_US / 2:
        return f"{text}, over half of a 60 Hz frame. {where}", "near"
    return f"{text}. {where}", "info"


def cost_class(path: str, costs: dict | None = None) -> str | None:
    """light / medium / heavy for the shader list, or None if not measured or no work."""
    entry = cost_entry(path, costs)
    cls = entry.get("class") if entry else None
    return cls if cls in ("light", "medium", "heavy") else None
