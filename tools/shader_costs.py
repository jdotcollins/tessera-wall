"""Convert mpv shader-cost measurements into shader-costs.json.

hookdial's cost tool (tests/tools/cost.ps1 in https://github.com/jdotcollins/mpv-hookdial) measures
every shader in a folder with mpv, once per scenario: "down" (a 1920x1080 video shown in a 640x360
window, i.e. shrunk) and "up" (a 640x360 video in a 1280x720 window, i.e. enlarged). Each scenario is
written as a tab-separated file with the columns file, status, passes, total_us, own_us, peak_us, error.

This tool reads both TSVs, hashes each measured file under the corpus folder (so the app can recognise
a shader by its content, not its name), classifies each shader's GPU cost against a 60 Hz frame budget,
and writes the JSON the app uses to warn when tiles times cost exceeds that budget.

Run from the repository root:

    python tools/shader_costs.py --down D.tsv --up U.tsv --corpus DIR \\
        --gpu "AMD Radeon RX 9070 XT" --driver 32.0.32029.2010 \\
        --mpv "v0.42.0-38-gbcde6b93c" --date 2026-12-01 \\
        [--vo gpu-next] --out shader-costs.json

Every option is required except --vo. The corpus must be the same files that were measured: a file
changed since then gets the new file's hash and the old file's cost. Exits 0 on success and 2 on bad
input (a malformed TSV, a bad date, or a measured file missing from the corpus).
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import sys

# Thresholds in microseconds of GPU time per frame, chosen against a 60 Hz frame budget of 16667 us:
# light leaves room for 64+ tiles, medium 16-64, heavy fewer than 16.
LIGHT_BELOW_US = 250
HEAVY_FROM_US = 1000
FRAME_BUDGET_60HZ_US = 16667

HEADER = ["file", "status", "passes", "total_us", "own_us", "peak_us", "error"]
STATUSES = ("ok", "notrun", "ambiguous", "failed")
NUMERIC_FIELDS = ("passes", "total_us", "own_us", "peak_us")
SCENARIO_ORDER = ("down", "up")
CLASS_RANK = {"light": 0, "medium": 1, "heavy": 2}

NOTE = ("GPU time per frame measured on one GPU. Other GPUs and drivers "
        "differ; use these to compare shaders with each other, not as a promise.")


def text_sha256(data: bytes) -> str:
    """sha256 of a shader's text with CRLF line endings turned into LF. The same file comes as LF from GitHub and
    as CRLF from a git checkout on Windows (core.autocrlf), so the raw bytes would make the two look different."""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def classify(total_us):
    """Classify a per-frame GPU cost in microseconds as light/medium/heavy."""
    if total_us < LIGHT_BELOW_US:
        return "light"
    if total_us < HEAVY_FROM_US:
        return "medium"
    return "heavy"


def read_tsv(path):
    """Read one measurement TSV into a list of row dicts.

    Raises ValueError (with path and line number) on a wrong header, a wrong column count, an unknown
    status, a non-numeric number, or a file named twice.
    """
    with open(path, "r", encoding="utf-8") as f:
        lines = f.read().splitlines()
    if not lines or lines[0].split("\t") != HEADER:
        raise ValueError("%s:1: bad header, expected %s" % (path, "\\t".join(HEADER)))
    rows = []
    seen = set()
    for lineno, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) != len(HEADER):
            raise ValueError("%s:%d: expected %d columns, got %d" % (path, lineno, len(HEADER), len(parts)))
        row = dict(zip(HEADER, parts))
        if row["status"] not in STATUSES:
            raise ValueError("%s:%d: unknown status %r" % (path, lineno, row["status"]))
        for field in NUMERIC_FIELDS:
            try:
                row[field] = float(row[field])
            except ValueError:
                raise ValueError("%s:%d: %s is not a number: %r" % (path, lineno, field, row[field])) from None
        if row["passes"] != int(row["passes"]):
            raise ValueError("%s:%d: passes is not an integer: %r" % (path, lineno, row["passes"]))
        row["passes"] = int(row["passes"])
        if row["file"] in seen:
            raise ValueError("%s:%d: duplicate file %r" % (path, lineno, row["file"]))
        seen.add(row["file"])
        rows.append(row)
    return rows


def shader_name(file):
    """The name mpv gives a shader: file name without the last extension."""
    return os.path.splitext(file.split("/")[-1])[0]


def _scenario(row):
    """One TSV row -> one scenario object, numbers rounded to 1 decimal.

    total_us is clamped to >= 0 before rounding and classifying, because the measurement can come out
    slightly negative on cheap shaders (it is the frame minus a no-shader baseline).
    """
    status = row["status"]
    if status == "notrun":
        return {"status": "notrun", "class": "none"}
    if status == "failed":
        return {"status": "failed", "class": None, "error": row["error"]}
    total = max(0.0, row["total_us"])
    return {
        "status": status,
        "passes": row["passes"],
        "total_us": round(total, 1),
        "own_us": round(row["own_us"], 1),
        "peak_us": round(row["peak_us"], 1),
        "class": classify(total),
    }


def _entry_class(down, up):
    """The heaviest class across scenarios; "none" if the shader ran in neither; None if it only failed."""
    ranked = [s["class"] for s in (down, up) if s is not None and s["class"] in CLASS_RANK]
    if ranked:
        return max(ranked, key=CLASS_RANK.get)
    if any(s is not None and s["class"] == "none" for s in (down, up)):
        return "none"
    return None


def convert(down_rows, up_rows, hashes, meta):
    """Build the full output document from both row lists.

    hashes maps each measured file (corpus-relative, "/") to text_sha256 of its bytes; meta holds gpu,
    driver, mpv, vo and date.
    """
    files = sorted({r["file"] for r in down_rows} | {r["file"] for r in up_rows})
    scenarios = {}
    for name, rows in zip(SCENARIO_ORDER, (down_rows, up_rows)):
        scenarios[name] = {r["file"]: _scenario(r) for r in rows}
    shaders = []
    for file in files:
        down = scenarios["down"].get(file)
        up = scenarios["up"].get(file)
        shaders.append({
            "name": shader_name(file),
            "file": file,
            "sha256": hashes[file],
            "class": _entry_class(down, up),
            "down": down,
            "up": up,
        })
    return {
        "schema": 1,
        "measured": {
            "gpu": meta["gpu"],
            "driver": meta["driver"],
            "mpv": meta["mpv"],
            "vo": meta["vo"],
            "date": meta["date"],
            "scenarios": {
                "down": "1920x1080 video in a 640x360 window",
                "up": "640x360 video in a 1280x720 window",
            },
        },
        "note": NOTE,
        "sha256_of": "the file's text with CRLF line endings as LF",
        "thresholds_us": {
            "light_below": LIGHT_BELOW_US,
            "heavy_from": HEAVY_FROM_US,
            "frame_budget_60hz": FRAME_BUDGET_60HZ_US,
        },
        "shaders": shaders,
    }


def _parse_date(text):
    """Validate --date as a real calendar day in YYYY-MM-DD form."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError("invalid --date %r: expected YYYY-MM-DD" % text)
    try:
        datetime.date.fromisoformat(text)
    except ValueError:
        raise ValueError("invalid --date %r: not a real date" % text) from None
    return text


def main(argv=None):
    parser = argparse.ArgumentParser(description="Convert mpv shader-cost TSVs into shader-costs.json.")
    parser.add_argument("--down", required=True, help="TSV for the down scenario")
    parser.add_argument("--up", required=True, help="TSV for the up scenario")
    parser.add_argument("--corpus", required=True, help="the folder of shaders that was measured")
    parser.add_argument("--gpu", required=True, help="GPU name, as Windows reports it")
    parser.add_argument("--driver", required=True, help="GPU driver version")
    parser.add_argument("--mpv", required=True, help="mpv version (first line of mpv --version)")
    parser.add_argument("--date", required=True, help="measurement date, YYYY-MM-DD")
    parser.add_argument("--vo", default="gpu-next", help="mpv video output used (default gpu-next)")
    parser.add_argument("--out", required=True, help="output JSON path")
    args = parser.parse_args(argv)
    try:
        date = _parse_date(args.date)
        down_rows = read_tsv(args.down)
        up_rows = read_tsv(args.up)
        files = sorted({r["file"] for r in down_rows} | {r["file"] for r in up_rows})
        hashes = {}
        for file in files:
            path = os.path.join(args.corpus, *file.split("/"))
            if not os.path.isfile(path):
                print("error: measured file missing from corpus: %s" % file, file=sys.stderr)
                return 2
            with open(path, "rb") as f:
                hashes[file] = text_sha256(f.read())
        data = convert(down_rows, up_rows, hashes,
                       {"gpu": args.gpu, "driver": args.driver, "mpv": args.mpv, "vo": args.vo, "date": date})
        text = json.dumps(data, indent=1, ensure_ascii=False) + "\n"
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    except (ValueError, OSError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    counts = {}
    for shader in data["shaders"]:
        label = shader["class"] if shader["class"] is not None else "failed"
        counts[label] = counts.get(label, 0) + 1
    print("wrote %d shaders to %s" % (len(data["shaders"]), args.out))
    for label in ("light", "medium", "heavy", "none", "failed"):
        if label in counts:
            print("  %s: %d" % (label, counts[label]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
