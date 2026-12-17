"""JSearch (OpenWeb Ninja) feed: Google for Jobs results, which include LinkedIn, Indeed, ZipRecruiter
and employer postings, through a licensed API.

Free plan: 200 requests a month. huntr spends at most `monthly_budget` of them, spread evenly by
day, and records usage in data/jsearch_usage.json.

Your key is read from the JSEARCH_API_KEY environment variable or config/secrets.json
({"jsearch_api_key": "..."}). secrets.json is git-ignored, so the key never reaches GitHub.
"""
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

PROVIDERS = {
    # Key from openwebninja.com
    "openwebninja": ("https://api.openwebninja.com/jsearch/search-v2", lambda k: {"x-api-key": k}),
    # Key from rapidapi.com (JSearch listing)
    "rapidapi": ("https://jsearch.p.rapidapi.com/search",
                 lambda k: {"X-RapidAPI-Key": k, "X-RapidAPI-Host": "jsearch.p.rapidapi.com"}),
}


def api_key(root):
    k = os.environ.get("JSEARCH_API_KEY")
    if k:
        return k.strip()
    try:
        return json.loads((root / "config" / "secrets.json").read_text(encoding="utf-8")).get("jsearch_api_key", "").strip()
    except (OSError, ValueError):
        return ""


def _jobs_from(payload):
    d = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(d, dict):
        d = d.get("jobs") or d.get("data")
    return d if isinstance(d, list) else []


def best_apply(job):
    """Prefer a direct employer link over job boards."""
    opts = job.get("apply_options") or []
    for o in opts:
        if o.get("is_direct") and o.get("apply_link"):
            return o["apply_link"]
    for o in opts:
        link = o.get("apply_link") or ""
        if link and not re.search(r"linkedin\.com|indeed\.com|ziprecruiter|glassdoor|monster\.com|simplyhired", link):
            return link
    return job.get("job_apply_link") or (opts[0].get("apply_link") if opts else "")


def to_lead(job):
    loc = ", ".join(x for x in (job.get("job_city"), job.get("job_state")) if x)
    if job.get("job_is_remote"):
        loc = (loc + " (Remote)").strip() if loc else "Remote, US"
    if not loc:
        loc = job.get("job_country") or ""
    li = next((o.get("apply_link") for o in job.get("apply_options") or [] if "linkedin.com" in (o.get("apply_link") or "")), None)
    if not li and "linkedin" in (job.get("job_publisher") or "").lower():
        li = job.get("job_apply_link")
    return {
        "id": "jsearch:" + str(job.get("job_id")),
        "title": job.get("job_title") or "",
        "company": job.get("employer_name") or "",
        "location": loc,
        "posted": job.get("job_posted_at_timestamp"),
        "url": li or job.get("job_apply_link") or "",
        "apply_url": best_apply(job),
        "description": job.get("job_description") or "",
        "publisher": job.get("job_publisher") or "",
        "via": "jsearch",
    }


def fetch_leads(cfg, root, log=print):
    key = api_key(root)
    if not key:
        log("   JSearch: no API key (see README), skipped")
        return []
    base, headers = PROVIDERS[cfg.get("provider", "openwebninja")]
    usage_p = root / "data" / "jsearch_usage.json"
    month, day = time.strftime("%Y-%m"), time.strftime("%Y-%m-%d")
    try:
        usage = json.loads(usage_p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        usage = {}
    if usage.get("month") != month:
        usage = {"month": month, "used": 0, "days": {}}
    budget = cfg.get("monthly_budget", 180)
    days_left = 32 - int(time.strftime("%d"))
    per_day = max(1, (budget - usage["used"] + usage["days"].get(day, 0)) // max(1, days_left))
    allowed = min(budget - usage["used"], per_day - usage["days"].get(day, 0))
    if allowed <= 0:
        log(f"   JSearch: today's share of the monthly budget is used ({usage['used']}/{budget} this month), skipped")
        return []
    leads = []
    for q in cfg["queries"][:allowed]:
        params = {"query": q, "country": "us", "date_posted": cfg.get("date_posted", "today")}
        if cfg.get("provider") == "rapidapi":
            params.update({"page": 1, "num_pages": 1})
        req = urllib.request.Request(f"{base}?{urllib.parse.urlencode(params)}", headers={**headers(key), "User-Agent": "huntr/0.3"})
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                payload = json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("error", {}).get("message", "")
            except Exception:
                msg = ""
            log(f"   JSearch error HTTP {e.code} on '{q}': {msg or 'no message'}" + (" (check your key and that you're subscribed to JSearch's free plan)" if e.code in (401, 403) else ""))
            if e.code in (401, 403, 429):
                break
            continue
        except Exception as e:
            log(f"   JSearch error on '{q}': {e}")
            continue
        finally:
            usage["used"] += 1
            usage["days"][day] = usage["days"].get(day, 0) + 1
        got = [to_lead(j) for j in _jobs_from(payload)]
        leads += got
        log(f"   JSearch '{q}': {len(got)} jobs")
    usage["days"] = {d: n for d, n in usage["days"].items() if d.startswith(month)}
    usage_p.write_text(json.dumps(usage, indent=1), encoding="utf-8")
    return leads
