"""Reading and writing the small files a user may open in an editor: settings, templates, state, sessions.

Editors and PowerShell 5.1 may save UTF-8 with a byte order mark (BOM). Python's json and tomllib reject
one, which made a file the user saved look broken or empty, and a later save could then throw its
contents away. Everything here reads with or without a BOM, and writes whole files atomically (a
power-off mid-write leaves the old file, not half a new one).
"""
from __future__ import annotations

import json
import logging
import os
import time
import tomllib

log = logging.getLogger("tesserawall")

BOM = b"\xef\xbb\xbf"


def read_toml(path: str) -> dict:
    """tomllib.load, with an optional BOM. Raises as tomllib does (OSError, TOMLDecodeError)."""
    with open(path, "rb") as f:
        data = f.read()
    return tomllib.loads(data.removeprefix(BOM).decode("utf-8"))


def read_json(path: str):
    """json.load, with an optional BOM. Raises OSError or ValueError."""
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def write_text(path: str, text: str) -> None:
    """Replace a file's text all at once: written beside it first, then swapped in. Raises OSError."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".new"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    for wait in (0.05, 0.2, 0.5, None):
        try:
            os.replace(tmp, path)
            return
        except OSError as e:
            # PermissionError: antivirus or the search indexer holding the file for a moment, so try again.
            if wait is None or not isinstance(e, PermissionError):
                try:
                    os.remove(tmp)       # the old file is untouched; leave no .new copy beside it
                except OSError:
                    pass
                raise
            time.sleep(wait)


def write_json(path: str, data, **dump_args) -> None:
    write_text(path, json.dumps(data, **dump_args))


def read_json_dict(path: str) -> dict:
    """A JSON object file the app keeps (state.json...): {} if it is missing; OSError if it is there but
    cannot be opened (so a caller about to save knows not to). One that opens but is not a JSON object
    is moved aside to <name>.bad (replacing an older one) and {} is returned, so the next save does not
    silently destroy what the user had: it stays in the .bad file."""
    try:
        data = read_json(path)
        if isinstance(data, dict):
            return data
        problem = "not a JSON object"
    except FileNotFoundError:
        return {}
    except ValueError as e:
        problem = str(e)
    try:
        os.replace(path, path + ".bad")
        log.warning("%s could not be read (%s); kept as %s.bad", path, problem, os.path.basename(path))
    except OSError as e:
        log.info("could not move aside %s: %s", path, e)
    return {}
