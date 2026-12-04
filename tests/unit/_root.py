"""Imported first by every unit test: puts the app's folder (two up from here) on sys.path, so a test runs
the same from any folder with `python tests/unit/test_x.py`."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
