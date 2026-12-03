"""The start hint as mpv shows it. Opens a wall of two generated videos for a few seconds and screenshots it
(--out\\hint.png) while the hint ("Point at a video to hear it ...") is up, to check it shows as written, with
no "$>" in front. Takes no input. Run in Windows Sandbox: tests\\sandbox\\ui_run.ps1 -Test hint_ui_test.py
Run: python tests/hint_ui_test.py [--out DIR] [--mpv PATH]"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "tesserawall.pyw")
V = "av://lavfi:testsrc2=s=640x360:r=30"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(tempfile.gettempdir(), "tesserawall-hint"))
    ap.add_argument("--mpv", default="")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    home = tempfile.mkdtemp(prefix="tesserawall-hint-")
    cfg, log = os.path.join(home, "config.toml"), os.path.join(home, "tesserawall.log")
    with open(cfg, "w", encoding="utf-8") as f:
        f.write(f"update_check = false\nlog_path = '{log}'\n" + (f"mpv_path = '{a.mpv}'\n" if a.mpv else ""))
    wall = subprocess.Popen([sys.executable, APP, "--exit-after", "20", "--config", cfg, V, V],
                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    shown = False
    end = time.monotonic() + 20
    while time.monotonic() < end and not shown:
        try:
            shown = bool(re.search(r"aspect known", open(log, encoding="utf-8", errors="replace").read()))
        except FileNotFoundError:
            pass
        time.sleep(0.2)
    time.sleep(1.5)                                    # the hint shows for 5 s once the videos play
    shot = os.path.join(a.out, "hint.png")
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
                    "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds;"
                    "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
                    "$g=[System.Drawing.Graphics]::FromImage($bmp);$g.CopyFromScreen(0,0,0,0,$bmp.Size);"
                    f"$bmp.Save('{shot}')"], creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)
    wall.wait(30)
    report = {"passed": shown and os.path.exists(shot), "videos_played": shown, "screenshot": shot,
              "check": "look at hint.png: the hint must start 'Point at a video', with no '$>'"}
    with open(os.path.join(a.out, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)
    print(json.dumps(report, indent=1))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
