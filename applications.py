#!/usr/bin/env python3
"""Application tracker: the jobs marked "Applied" in the portal, with a status for each.

Saved in data/applications.json on this computer only (git-ignored, because the GitHub repo is public).
The previous version is kept in data/applications.json.bak. serve.py exposes this at /api/applications.
"""
import json
import os
import re
import shutil
import subprocess
import threading
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FILE = ROOT / "data" / "applications.json"
BACKUP = ROOT / "data" / "applications.json.bak"
STATUSES = ["applied", "in process", "accepted", "rejected"]
LOCK = threading.RLock()


def load():
    """Rows in the order they were added. Raises ValueError on a damaged file, so it is never overwritten."""
    path = FILE if FILE.exists() else BACKUP
    if not path.exists():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))["applications"]
        if not isinstance(rows, list):
            raise TypeError
        return rows
    except (ValueError, KeyError, TypeError):
        raise ValueError(f"data/{path.name} is damaged. Fix it or restore data/{BACKUP.name}, then reload.")


def write(rows):
    FILE.parent.mkdir(exist_ok=True)
    tmp = FILE.with_name(FILE.name + ".tmp")
    tmp.write_text(json.dumps({"applications": rows}, indent=1, ensure_ascii=False), encoding="utf-8")
    if FILE.exists():
        shutil.copyfile(FILE, BACKUP)
    os.replace(tmp, FILE)


def clean_date(value):
    """YYYY-MM-DD, or "" when the date isn't known."""
    value = value or ""
    if value:
        try:
            if datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d") != value:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError("The date must look like 2026-12-31.")
    return value


def find_jobs(keys):
    """Postings by key: the latest scan first, then older scans in git history for ones that have closed."""
    missing, found = set(keys), {}

    def take(text):
        for j in json.loads(text)["jobs"]:
            if j["key"] in missing:
                found[j["key"]] = j
                missing.discard(j["key"])

    try:
        take((ROOT / "data" / "jobs.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError):
        pass
    if missing:
        git = lambda *a: subprocess.run(["git", *a], cwd=ROOT, capture_output=True, timeout=30, check=True).stdout.decode("utf-8")
        try:
            for commit in git("log", "-n", "60", "--format=%h", "--", "data/jobs.json").split():
                take(git("show", f"{commit}:data/jobs.json"))
                if not missing:
                    break
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            pass
    return found


def add(items):
    """Add jobs [{key, date_applied, company?, title?, zone?, url?}]; ones already in the table are left alone."""
    with LOCK:
        rows = load()
        have = {r["key"] for r in rows}
        new = {}
        for it in items:
            key = it.get("key") if isinstance(it, dict) else None
            if not isinstance(key, str) or not key or len(key) > 300:
                raise ValueError("Missing job key.")
            if key not in have:
                new.setdefault(key, (it, clean_date(it.get("date_applied"))))
        jobs = find_jobs(new) if new else {}
        for key, (it, date) in new.items():
            src = jobs.get(key) or it
            text = lambda name: str(src.get(name) or "")[:300]
            url = str(src.get("apply_url") or src.get("url") or "")
            rows.append({
                "key": key,
                "company": text("company") or (key.split(":") + [""])[1] or "Unknown",
                "title": text("title") or "Posting no longer listed",
                "zone": text("zone"),
                "url": url if re.match(r"https?://", url, re.I) else "",
                "status": "applied",
                "date_applied": date,
            })
        if new:
            write(rows)
        return rows


def update(key, status=None, date_applied=None):
    with LOCK:
        rows = load()
        row = next((r for r in rows if r["key"] == key), None)
        if not row:
            raise ValueError("That application is no longer in the table.")
        if status is not None:
            if status not in STATUSES:
                raise ValueError("Unknown status.")
            row["status"] = status
        if date_applied is not None:
            row["date_applied"] = clean_date(date_applied)
        write(rows)
        return rows


def remove(key):
    with LOCK:
        rows = load()
        kept = [r for r in rows if r["key"] != key]
        if len(kept) != len(rows):
            write(kept)
        return kept
