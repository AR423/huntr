#!/usr/bin/env python3
"""Background job scan for Windows Task Scheduler (task "huntr scan", set up by run.bat).

Runs without a window: pulls the latest code, runs aggregate.py, and logs to data/scan.log.
The evening run (after 6 PM) also commits and pushes the day's scan results, so every
device that pulls the repo gets them. Use --commit to do that by hand.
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
            subprocess.run(["git", "checkout", "--", "data/jobs.json", "portal/data.js"], timeout=60, **kw)  # rebuilt by the scan
            subprocess.run(["git", "pull", "--rebase", "--autostash", "--quiet"], timeout=120, **kw)
        except Exception as e:  # no git or offline: scan with the local copy
            log.write(f"git pull skipped: {e}\n")
        log.flush()
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        r = subprocess.run([str(py), "aggregate.py"], timeout=900, env=env, **kw)
        log.write(f"exit code {r.returncode}\n")
        if r.returncode == 0 and (time.localtime().tm_hour >= 18 or "--commit" in sys.argv):
            commit_results(kw, log)


RESULTS = ["data/state.json", "data/jobs.json", "portal/data.js"]


def commit_results(kw, log):
    """End of day: commit the scan results and push them (pull first so several devices can share)."""
    git = lambda *a, t=120: subprocess.run(["git", *a], timeout=t, **kw).returncode
    try:
        git("add", *RESULTS)
        if git("diff", "--cached", "--quiet") == 0:
            log.write("no new results to commit\n")
            return
        git("commit", "--quiet", "-m", f"Scan results {time.strftime('%Y-%m-%d')}")
        if git("pull", "--rebase", "--quiet", "-X", "theirs") != 0:   # on a clash keep this device's newer results
            git("rebase", "--abort")
            log.write("pull before push failed; results committed locally, will push next evening\n")
            return
        log.write("pushed scan results\n" if git("push", "--quiet") == 0 else "push failed (offline or not signed in to GitHub); will retry next evening\n")
    except Exception as e:
        log.write(f"commit/push skipped: {e}\n")


if __name__ == "__main__":
    main()
