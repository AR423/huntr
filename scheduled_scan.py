#!/usr/bin/env python3
"""Background job scan for Windows Task Scheduler (task "huntr scan", set up by run.bat).

Runs without a window: pulls the latest code, runs aggregate.py, and logs to data/scan.log.
The portal picks up the new results the next time you open or refresh it.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG = ROOT / "data" / "scan.log"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def main():
    LOG.parent.mkdir(exist_ok=True)
    # keep the log short: last ~200 KB
    if LOG.exists() and LOG.stat().st_size > 400_000:
        LOG.write_bytes(LOG.read_bytes()[-200_000:])
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe" and (py.parent / "python.exe").exists():
        py = py.parent / "python.exe"   # console-less parent, so the child needs no window either
    with open(LOG, "a", encoding="utf-8") as log:
        log.write(f"\n==== {time.strftime('%Y-%m-%d %H:%M')} scheduled scan ====\n")
        log.flush()
        kw = dict(cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        try:
            subprocess.run(["git", "pull", "--ff-only", "--quiet"], timeout=120, **kw)
        except Exception as e:  # no git or offline: scan with the local copy
            log.write(f"git pull skipped: {e}\n")
        log.flush()
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        r = subprocess.run([str(py), "aggregate.py"], timeout=900, env=env, **kw)
        log.write(f"exit code {r.returncode}\n")


if __name__ == "__main__":
    main()
