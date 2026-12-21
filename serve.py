#!/usr/bin/env python3
"""Local huntr server: serves the portal at http://127.0.0.1:8765 and makes tailored resumes,
and keeps the application tracker (applications.py).

Only listens on this computer (127.0.0.1) and only accepts requests from its own pages.
Started by run.bat; stop it by closing its window.
"""
import json
import mimetypes
import sys
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import applications
import tailor

ROOT = Path(__file__).resolve().parent
PORT = 8765
ORIGINS = {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}
STATIC = [ROOT / "portal", ROOT / "output" / "resumes"]
LOCK = threading.Lock()   # one tailoring at a time


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *a):
        if "/api/" in (a[0] if a else ""):
            sys.stderr.write("%s\n" % (fmt % a))

    def send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def same_origin(self):
        o = self.headers.get("Origin")
        return o in ORIGINS and self.local_host()

    def local_host(self):
        return self.headers.get("Host", "") in {x.split("//")[1] for x in ORIGINS}

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            return self.send(302, b"", extra={"Location": "/portal/index.html"})
        if u.path == "/api/status":
            return self.send(200, {"ok": True, "ai": tailor.ai_available(),
                                   "master": tailor.MASTER.exists() and tailor.TEMPLATE.exists()})
        if u.path == "/api/applications":
            if not self.local_host():
                return self.send(403, {"error": "Open the portal from http://127.0.0.1:%d." % PORT})
            try:
                return self.send(200, {"applications": applications.load()})
            except (OSError, ValueError) as e:
                return self.send(500, {"error": str(e)})
        if u.path == "/api/zone":
            zone = (parse_qs(u.query).get("zone") or [""])[0]
            zones = tailor.load_zones()
            zone = zone if zone in zones else "General Security"
            if zone not in zones:
                return self.send(404, {"error": "no ready-made resumes (config/resume/zones.json missing)"})
            with LOCK:
                rep = tailor.build_zone(zone)
            return self.send(200, {"zone": zone, "docx_url": "/" + rep["docx"], "pdf_url": "/" + rep["pdf"] if rep.get("pdf") else None,
                                   "pages": rep.get("pages"), "projects": [p["title"] for p in rep["projects_used"]]})
        if u.path == "/api/description":
            key = (parse_qs(u.query).get("key") or [""])[0]
            try:
                job = tailor.load_job(key)
                desc, src = tailor.job_description(job)
                return self.send(200, {"description": desc, "source": src})
            except SystemExit as e:
                return self.send(404, {"error": str(e)})
        # static files from portal/ and output/resumes/ only
        p = (ROOT / unquote(u.path).lstrip("/")).resolve()
        if not any(p.is_relative_to(d.resolve()) for d in STATIC) or not p.is_file():
            return self.send(404, {"error": "not found"})
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        extra = {"Content-Disposition": f'attachment; filename="{p.name}"'} if p.suffix in (".docx", ".pdf") else None
        return self.send(200, p.read_bytes(), ctype, extra)

    def do_POST(self):
        path = urlparse(self.path).path
        if path not in ("/api/tailor", "/api/applications"):
            return self.send(404, {"error": "not found"})
        if not self.same_origin() or "application/json" not in (self.headers.get("Content-Type") or ""):
            return self.send(403, {"error": "Open the portal from http://127.0.0.1:%d (run.bat does this)." % PORT})
        try:
            req = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 400_000)) or b"{}")
            if path == "/api/applications":
                return self.change_applications(req)
            key = req.get("key")
            job = tailor.load_job(key) if key else {"title": req.get("title") or "Security Analyst", "company": req.get("company") or "Company"}
            desc = (req.get("description") or "").strip()
            src = "edited in the portal" if desc else None
            if not desc:
                desc, src = tailor.job_description(job) if key else ("", "none")
            if not LOCK.acquire(timeout=60):
                return self.send(429, {"error": "Already making a resume; try again in a moment."})
            try:
                rep = tailor.tailor(job["title"], job["company"], desc, bool(req.get("ai")), key, src, zone=job.get("zone"))
            finally:
                LOCK.release()
            rep["docx_url"] = "/" + rep["docx"]
            rep["pdf_url"] = "/" + rep["pdf"] if rep.get("pdf") else None
            return self.send(200, rep)
        except SystemExit as e:
            return self.send(400, {"error": str(e)})
        except Exception as e:
            traceback.print_exc()
            return self.send(500, {"error": f"{e.__class__.__name__}: {e}"})

    def change_applications(self, req):
        """{"action": "add", "jobs": [...]} | {"action": "update", "key", "status"?, "date_applied"?} | {"action": "remove", "key"}"""
        try:
            action = req.get("action")
            if action == "add":
                rows = applications.add(req.get("jobs") or [])
            elif action == "update":
                rows = applications.update(req.get("key"), req.get("status"), req.get("date_applied"))
            elif action == "remove":
                rows = applications.remove(req.get("key"))
            else:
                return self.send(400, {"error": "unknown action"})
            return self.send(200, {"applications": rows})
        except ValueError as e:
            return self.send(400, {"error": str(e)})


def main():
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        print(f"huntr is already running at http://127.0.0.1:{PORT}/ ; opening it.")
        if "--no-browser" not in sys.argv:
            webbrowser.open(f"http://127.0.0.1:{PORT}/portal/index.html")
        return
    def warm():   # build any missing or outdated ready-made zone resumes in the background
        try:
            with LOCK:
                for z in tailor.load_zones():
                    tailor.build_zone(z, log=lambda *a: None)
        except Exception as e:
            print(f"Could not build the ready-made resumes: {e}")
    if tailor.MASTER.exists() and tailor.TEMPLATE.exists():
        threading.Thread(target=warm, daemon=True).start()
    url = f"http://127.0.0.1:{PORT}/portal/index.html"
    print(f"huntr portal: {url}\nKeep this window open while you use it. Close it to stop.")
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
