"""The name of a running wall's nth player pipe, for the end-to-end tests.

The wall names its players' pipes \\\\.\\pipe\\tesserawall-<pid>-<random>-<n> (the random part keeps other
users on the PC from guessing them) and logs the prefix once at start: "player pipes <prefix>-N". This reads
it from the log (%TEMP%\\tesserawall.log, which every test uses), waiting for the wall to write it."""
import os
import re
import tempfile
import time

LOG = os.path.join(tempfile.gettempdir(), "tesserawall.log")


def player_pipe(pid: int, n: int, wait: float = 20.0) -> str:
    pattern = re.compile(r"player pipes (\\\\\.\\pipe\\tesserawall-%d-[0-9a-f]+)-N" % pid)
    end = time.monotonic() + wait
    while True:
        try:
            with open(LOG, encoding="utf-8", errors="replace") as f:
                m = pattern.search(f.read())
            if m:
                return f"{m.group(1)}-{n}"
        except OSError:
            pass
        if time.monotonic() > end:
            raise TimeoutError(f"no 'player pipes' line for pid {pid} in {LOG}")
        time.sleep(0.1)
