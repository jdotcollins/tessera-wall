# ui_suite.ps1 -SlowSleep only: stretches the TEST scripts' own time.sleep (not the app's: it runs as a separate
# process without tests\ in its arguments), since players start slowly in Windows Sandbox.
import os
import sys
import time


def _is_test(arg):
    parts = arg.replace("/", os.sep).lower().split(os.sep)
    return "tests" in parts and arg.lower().endswith(".py")


if any(_is_test(a) for a in getattr(sys, "orig_argv", [])):
    _sleep, _factor = time.sleep, 2.5
    time.sleep = lambda s: _sleep(s * _factor)
