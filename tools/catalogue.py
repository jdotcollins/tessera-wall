"""Build and check the Tessera Wall shader catalogue.

Tessera Wall never hosts shader files: the catalogue is a versioned JSON document whose entries link to curated
third-party mpv shaders at their upstream location, pinned to a commit, gist revision or release tag, with a sha256
and size so a download can be verified before use. The format is described in data/catalogue/schema.json.

`build` assembles that document from a small inputs folder (sources.json, licences.tsv, census.tsv, sliders.tsv,
curation.json), a corpus folder holding the shader files themselves (exactly as upstream serves them: check them out
with core.autocrlf=false), and data/shader-costs.json. Every curation entry must have a 'listed' licence row, a known
source folder, a sliders row and a readable corpus file, or the build fails with exit code 2. Run it from the
repository root like:

    python tools/catalogue.py build --inputs data/catalogue --corpus DIR \\
        --costs data/shader-costs.json --version 2026.12.02 --out data/shader-catalogue.json

`check` downloads every entry's URL (up to its recorded size, 32 MB at most) and compares the sha256 and size against the entry,
reporting DEAD for unreachable files and CHANGED for files that no longer match, so a moved or edited upstream file
is caught before it reaches users:

    python tools/catalogue.py check data/shader-catalogue.json

`build` exits 0 or 2; `check` exits 0 when everything matched, 1 when any entry is dead or changed, 2 when the
catalogue itself is invalid. The fetching function behind `check` is injectable so tests need no network.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.request
from urllib.parse import urlparse

SCHEMA = 1
TESTED_KEYS = ("mpv", "gpu", "driver", "vo")
TOP_KEYS = ["schema", "version", "tested", "note", "shaders"]
ENTRY_KEYS = ["id", "name", "description", "category", "download", "source", "licence", "renderers", "sliders", "cost"]
NOTE = ("Files are not hosted here: each entry links to its upstream file at a "
        "pinned commit. Check the sha256 before using a download.")

CATEGORIES = ["upscale", "sharpen", "denoise", "deband", "crt", "retro", "colour", "effect", "other"]
RENDERER_VALUES = ["ok", "unsupported", "failed", "untested"]
COST_CLASSES = ["light", "medium", "heavy", "none"]
URL_HOSTS = {"raw.githubusercontent.com", "gist.githubusercontent.com", "github.com"}

VERSION_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2}(\.\d+)?$")
SHA_RE = re.compile(r"[0-9a-f]{64}")

VOS = ("gpu-next", "gpu")
SCALES = ("1x", "up")
MPV_VALUES = {"true", "notrun", "false", "runtime-error", "noframe"}

LICENCE_COLUMNS = ["file", "repo_licence", "file_licence", "copyright", "author", "verdict", "evidence", "note"]
CENSUS_COLUMNS = ["file", "vo", "scale", "mpv"]
SLIDER_COLUMNS = ["file", "sliders"]

MAX_FETCH_BYTES = 32 * 1024 * 1024    # some generated CRT shaders embed their lookup textures: 8.6 MB
USER_AGENT = "TesseraWall-catalogue-check"


class BuildError(Exception):
    """A named, user-fixable problem with the inputs."""


# ---- shared helpers ------------------------------------------------------------------------------------------------

def _load_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except OSError as exc:
        raise BuildError(f"cannot read {path}: {exc}") from None
    except ValueError as exc:
        raise BuildError(f"{path}: invalid JSON ({exc})") from None


def _read_tsv(path, columns):
    """Read a headered TSV into dicts; a row with the wrong field count is an input mistake, not something to paper
    over."""
    with open(path, encoding="utf-8", newline="") as fh:
        lines = fh.read().splitlines()
    if not lines:
        raise BuildError(f"{path}: file is empty")
    if lines[0].split("\t") != columns:
        raise BuildError(f"{path}: expected the header {' TAB '.join(columns)}")
    rows = []
    for n, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        fields = line.split("\t")
        if len(fields) != len(columns):
            raise BuildError(f"{path}:{n}: expected {len(columns)} fields, got {len(fields)}")
        rows.append(dict(zip(columns, fields)))
    return rows


def _is_int(value):
    # bool is a subclass of int; JSON true/false must not pass as 1/0.
    return isinstance(value, int) and not isinstance(value, bool)


def text_sha256(data: bytes) -> str:
    """The key data/shader-costs.json uses: sha256 of the text with CRLF line endings as LF (tools/shader_costs.py)."""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


# ---- build ---------------------------------------------------------------------------------------------------------

def build(inputs, corpus, costs_path, version, out):
    """Assemble the catalogue and write it to `out`; returns the shader count."""
    if not VERSION_RE.match(version):
        raise BuildError(f"version {version!r} must look like 2026.12.02 or 2026.12.02.1")

    sources = {}
    for src in _load_json(os.path.join(inputs, "sources.json")).get("sources", []):
        folder = src.get("folder") if isinstance(src, dict) else None
        if not isinstance(folder, str) or not folder:
            raise BuildError("sources.json: every source needs a non-empty 'folder'")
        sources[folder] = src

    licence_rows = {r["file"]: r for r in _read_tsv(os.path.join(inputs, "licences.tsv"), LICENCE_COLUMNS)}

    census = {}
    for r in _read_tsv(os.path.join(inputs, "census.tsv"), CENSUS_COLUMNS):
        if r["vo"] not in VOS:
            raise BuildError(f"{r['file']}: census vo {r['vo']!r} is not one of {', '.join(VOS)}")
        if r["scale"] not in SCALES:
            raise BuildError(f"{r['file']}: census scale {r['scale']!r} is not one of {', '.join(SCALES)}")
        if r["mpv"] not in MPV_VALUES:
            raise BuildError(f"{r['file']}: census mpv {r['mpv']!r} is not one of {', '.join(sorted(MPV_VALUES))}")
        census.setdefault((r["file"], r["vo"]), []).append(r["mpv"])

    sliders = {}
    for r in _read_tsv(os.path.join(inputs, "sliders.tsv"), SLIDER_COLUMNS):
        try:
            sliders[r["file"]] = int(r["sliders"])
        except ValueError:
            raise BuildError(f"{r['file']}: sliders {r['sliders']!r} is not an integer") from None

    costs = _load_json(costs_path)
    measured = costs.get("measured")
    if not isinstance(measured, dict):
        raise BuildError(f"{costs_path}: missing 'measured'")
    try:
        tested = {k: measured[k] for k in TESTED_KEYS}
    except KeyError as exc:
        raise BuildError(f"{costs_path}: 'measured' is missing {exc.args[0]!r}") from None
    # Keyed by text_sha256: an edited file simply stops matching and gets no cost.
    by_sha = {s["sha256"]: s for s in costs.get("shaders", []) if isinstance(s, dict) and isinstance(s.get("sha256"), str)}

    entries = _load_json(os.path.join(inputs, "curation.json")).get("entries")
    if not isinstance(entries, list):
        raise BuildError(os.path.join(inputs, "curation.json") + ": missing 'entries'")

    shaders = [_build_entry(n, cur, sources, licence_rows, census, sliders, by_sha, corpus)
               for n, cur in enumerate(entries)]
    doc = {"schema": SCHEMA, "version": version, "tested": tested, "note": NOTE, "shaders": shaders}

    errors = validate(doc)
    if errors:
        raise BuildError("built catalogue failed validation:\n" + "\n".join("  " + e for e in errors))

    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    return len(shaders)


def _build_entry(n, cur, sources, licences, census, sliders, by_sha, corpus):
    where = f"curation.json entry {n}"
    for key in ("file", "description", "category"):
        if key not in cur:
            raise BuildError(f"{where}: missing {key!r}")
    path = cur["file"]

    lic = licences.get(path)
    if lic is None:
        raise BuildError(f"{path}: no licences.tsv row")
    if lic["verdict"] not in ("listed", "left-out"):
        raise BuildError(f"{path}: licence verdict {lic['verdict']!r} is not 'listed' or 'left-out'")
    if lic["verdict"] != "listed":
        raise BuildError(f"{path}: licence verdict is 'left-out', so it cannot be listed")

    if "/" not in path:
        raise BuildError(f"{path}: expected '<folder>/<file...>'")
    folder, rel = path.split("/", 1)
    src = sources.get(folder)
    if src is None:
        raise BuildError(f"{path}: folder {folder!r} is not in sources.json")

    corpus_path = os.path.join(corpus, *path.split("/"))
    try:
        with open(corpus_path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        raise BuildError(f"{path}: cannot read corpus file ({exc})") from None

    url, page = _urls(folder, rel, src)

    if path not in sliders:
        raise BuildError(f"{path}: no sliders.tsv row")

    cost_src = by_sha.get(text_sha256(data))
    cost = None
    if cost_src is not None:
        cost = {"class": cost_src.get("class"),
                "down_us": _scenario_total(cost_src.get("down")),
                "up_us": _scenario_total(cost_src.get("up"))}

    return {
        "id": path,
        "name": os.path.basename(path).rsplit(".", 1)[0],
        "description": cur["description"],
        "category": cur["category"],
        # The download is checked byte for byte, so this is the raw file, not text_sha256.
        "download": {"url": url, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)},
        "source": {"page": page},
        "licence": {
            "id": lic["file_licence"] or lic["repo_licence"],
            "authors": [lic["author"]] if lic["author"] else [],
            "copyright": lic["copyright"] or None,
        },
        "renderers": {vo: _renderer(census.get((path, vo), [])) for vo in VOS},
        "sliders": sliders[path],
        "cost": cost,
    }


def _source_field(src, key, folder):
    value = src.get(key)
    if not isinstance(value, str) or not value:
        raise BuildError(f"sources.json: source {folder!r} is missing {key!r}")
    return value


def _urls(folder, rel, src):
    filename = rel.rsplit("/", 1)[-1]
    kind = src.get("kind")
    if kind == "github":
        repo = _source_field(src, "repo", folder)
        commit = _source_field(src, "commit", folder)
        root = src.get("root", "")
        if not isinstance(root, str):
            raise BuildError(f"sources.json: source {folder!r}: 'root' must be a string")
        tail = "/".join(part for part in (root.strip("/"), rel) if part)
        return (f"https://raw.githubusercontent.com/{repo}/{commit}/{tail}",
                f"https://github.com/{repo}/blob/{commit}/{tail}")
    if kind == "gist":
        owner = _source_field(src, "owner", folder)
        gist_id = _source_field(src, "id", folder)
        revision = _source_field(src, "revision", folder)
        return (f"https://gist.githubusercontent.com/{owner}/{gist_id}/raw/{revision}/{filename}",
                f"https://gist.github.com/{owner}/{gist_id}/{revision}")
    if kind == "release":
        repo = _source_field(src, "repo", folder)
        tag = _source_field(src, "tag", folder)
        return (f"https://github.com/{repo}/releases/download/{tag}/{filename}",
                f"https://github.com/{repo}/releases/tag/{tag}")
    raise BuildError(f"sources.json: source {folder!r} has unknown kind {kind!r}")


def _renderer(rows):
    if not rows:
        return "untested"
    # Loaded and ran at some size beats everything; a refusal to load means the renderer cannot use it; a crash
    # only counts when nothing worked.
    if any(v == "true" for v in rows) or all(v == "notrun" for v in rows):
        return "ok"
    if any(v == "false" for v in rows):
        return "unsupported"
    return "failed"   # runtime-error or noframe (census values are validated)


def _scenario_total(scenario):
    if not isinstance(scenario, dict):
        return None
    return scenario.get("total_us")


# ---- check ---------------------------------------------------------------------------------------------------------

def _default_fetch(url, timeout, limit=MAX_FETCH_BYTES):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        # One byte more than expected, so a grown file shows up as a size mismatch instead of silently
        # truncating to a matching prefix.
        return response.read(limit + 1)


def check(doc, fetch=None, timeout=20):
    """Download every entry and compare sha256 and size; returns 0 or 1. A given fetch(url, timeout) returns the
    bytes; the default reads at most the entry's own size plus one byte (the catalogue knows it)."""
    entries = doc.get("shaders", []) if isinstance(doc, dict) else []
    dead = changed = 0
    for entry in entries:
        ident = entry.get("id", "?")
        try:
            if fetch is None:
                size = entry["download"]["size"]
                data = _default_fetch(entry["download"]["url"], timeout, min(size, MAX_FETCH_BYTES))
            else:
                data = fetch(entry["download"]["url"], timeout)
        except Exception as exc:  # any network failure means "dead"; keep going
            print(f"DEAD {ident}: {exc}")
            dead += 1
            continue
        if hashlib.sha256(data).hexdigest() != entry["download"]["sha256"]:
            print(f"CHANGED {ident}: sha256 differs")
            changed += 1
        elif len(data) != entry["download"]["size"]:
            print(f"CHANGED {ident}: size differs")
            changed += 1
    print(f"checked {len(entries)}: {dead} dead, {changed} changed")
    return 1 if (dead or changed) else 0


# ---- validate ------------------------------------------------------------------------------------------------------

def validate(doc):
    """Return a list of readable problems; empty means the document is valid."""
    errors = []
    if not isinstance(doc, dict):
        return ["catalogue: expected a JSON object"]

    for key in TOP_KEYS:
        if key not in doc:
            errors.append(f"catalogue: missing key {key!r}")
    for key in doc:
        if key not in TOP_KEYS:
            errors.append(f"catalogue: unexpected key {key!r}")

    if doc.get("schema") != SCHEMA:
        errors.append("catalogue: 'schema' must be 1")
    version = doc.get("version")
    if not isinstance(version, str) or not VERSION_RE.match(version):
        errors.append(f"catalogue: 'version' {version!r} must look like 2026.12.02 or 2026.12.02.1")

    tested = doc.get("tested")
    if (not isinstance(tested, dict) or set(tested) != set(TESTED_KEYS)
            or not all(isinstance(v, str) and v for v in tested.values())):
        errors.append(f"catalogue: 'tested' must map exactly {', '.join(TESTED_KEYS)} to non-empty strings")

    if not isinstance(doc.get("note"), str):
        errors.append("catalogue: 'note' must be a string")

    shaders = doc.get("shaders")
    if not isinstance(shaders, list):
        errors.append("catalogue: 'shaders' must be an array")
        return errors

    seen = set()
    for i, entry in enumerate(shaders):
        label = f"shaders[{i}]"
        if not isinstance(entry, dict):
            errors.append(f"{label}: expected a JSON object")
            continue
        ident = entry.get("id")
        if isinstance(ident, str) and ident:
            label = f"shaders[{i}] ({ident})"
            if ident in seen:
                errors.append(f"{label}: duplicate id")
            seen.add(ident)
        else:
            errors.append(f"{label}: 'id' must be a non-empty string")

        for key in ENTRY_KEYS:
            if key not in entry:
                errors.append(f"{label}: missing key {key!r}")
        for key in entry:
            if key not in ENTRY_KEYS:
                errors.append(f"{label}: unexpected key {key!r}")

        if not isinstance(entry.get("name"), str) or not entry["name"]:
            errors.append(f"{label}: 'name' must be a non-empty string")
        if not isinstance(entry.get("description"), str) or not entry["description"]:
            errors.append(f"{label}: 'description' must be a non-empty string")
        category = entry.get("category")
        if category not in CATEGORIES:
            errors.append(f"{label}: category {category!r} is not one of {', '.join(CATEGORIES)}")

        download = entry.get("download")
        if isinstance(download, dict):
            url = download.get("url")
            host = urlparse(url).netloc if isinstance(url, str) else ""
            if not isinstance(url, str) or not url.startswith("https://") or host not in URL_HOSTS:
                errors.append(f"{label}: download.url {url!r} must be https:// on one of {', '.join(sorted(URL_HOSTS))}")
            sha = download.get("sha256")
            if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
                errors.append(f"{label}: download.sha256 {sha!r} is not 64 lowercase hex digits")
            size = download.get("size")
            if not _is_int(size) or size <= 0 or size > MAX_FETCH_BYTES:
                errors.append(f"{label}: download.size must be an integer from 1 to {MAX_FETCH_BYTES}")
        else:
            errors.append(f"{label}: 'download' must be a JSON object")

        source = entry.get("source")
        if isinstance(source, dict):
            page = source.get("page")
            if not isinstance(page, str) or not page.startswith("https://"):
                errors.append(f"{label}: source.page must be an https:// URL")
        else:
            errors.append(f"{label}: 'source' must be a JSON object")

        licence = entry.get("licence")
        if isinstance(licence, dict):
            if not isinstance(licence.get("id"), str) or not licence["id"]:
                errors.append(f"{label}: licence.id must be a non-empty string")
            authors = licence.get("authors")
            if not isinstance(authors, list) or not all(isinstance(a, str) for a in authors):
                errors.append(f"{label}: licence.authors must be an array of strings")
            copyright_ = licence.get("copyright")
            if copyright_ is not None and not isinstance(copyright_, str):
                errors.append(f"{label}: licence.copyright must be a string or null")
        else:
            errors.append(f"{label}: 'licence' must be a JSON object")

        renderers = entry.get("renderers")
        if isinstance(renderers, dict):
            for vo in VOS:
                if renderers.get(vo) not in RENDERER_VALUES:
                    errors.append(f"{label}: renderers.{vo} {renderers.get(vo)!r} is not one of "
                                  f"{', '.join(RENDERER_VALUES)}")
        else:
            errors.append(f"{label}: 'renderers' must be a JSON object")

        sliders = entry.get("sliders")
        if not _is_int(sliders) or sliders < 0:
            errors.append(f"{label}: 'sliders' must be an integer >= 0")

        cost = entry.get("cost")
        if cost is not None:
            if not isinstance(cost, dict):
                errors.append(f"{label}: 'cost' must be null or a JSON object")
            else:
                cls = cost.get("class")
                if cls is not None and cls not in COST_CLASSES:
                    errors.append(f"{label}: cost.class {cls!r} is not one of {', '.join(COST_CLASSES)} or null")
                for key in ("down_us", "up_us"):
                    value = cost.get(key)
                    if value is not None and not (isinstance(value, (int, float)) and not isinstance(value, bool)):
                        errors.append(f"{label}: cost.{key} must be a number or null")
    return errors


# ---- command line --------------------------------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(prog="catalogue.py", description="Build and check the Tessera Wall shader catalogue.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_build = sub.add_parser("build", help="build the catalogue from inputs, corpus and costs")
    p_build.add_argument("--inputs", required=True, help="folder with sources.json, *.tsv, curation.json")
    p_build.add_argument("--corpus", required=True, help="folder holding the shader files, as upstream serves them")
    p_build.add_argument("--costs", required=True, help="shader-costs.json from the measurement pass")
    p_build.add_argument("--version", required=True, help="catalogue version, e.g. 2026.12.02")
    p_build.add_argument("--out", required=True, help="output catalogue JSON path")

    p_check = sub.add_parser("check", help="download every entry and compare sha256 and size")
    p_check.add_argument("catalogue", help="catalogue JSON path")
    p_check.add_argument("--timeout", type=int, default=20, help="per-download timeout in seconds")

    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            count = build(args.inputs, args.corpus, args.costs, args.version, args.out)
            print(f"wrote {count} shaders to {args.out}")
            return 0
        doc = _load_json(args.catalogue)
        errors = validate(doc)
        if errors:
            for error in errors:
                print(error, file=sys.stderr)
            return 2
        return check(doc, timeout=args.timeout)
    except (BuildError, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
