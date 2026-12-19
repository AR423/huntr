#!/usr/bin/env python3
"""huntr aggregator: collects entry-level US cybersecurity postings and writes portal data.

Sources (checkpoint 1):
  * SimplifyJobs New-Grad listings (GitHub, daily-updated, structured JSON)
  * Employer ATS feeds: Greenhouse, Lever, Ashby. Board slugs are harvested from the
    GitHub new-grad / internship lists, plus config/companies.json.

Standard library only, Python 3.9+. Works on Windows:  py aggregate.py
Writes data/jobs.json and portal/data.js (so portal/index.html opens without a server).
"""
import concurrent.futures as cf
import html
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import jsearch
import linkedin

ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / "config" / "profile.json").read_text(encoding="utf-8"))
COMPANIES = json.loads((ROOT / "config" / "companies.json").read_text(encoding="utf-8"))
UA = {"User-Agent": "huntr-personal-job-aggregator/0.1"}
NOW = time.time()

GITHUB_LISTS = {
    "simplify_newgrad": "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json",
    "simplify_intern": "https://raw.githubusercontent.com/SimplifyJobs/Summer2026-Internships/dev/.github/scripts/listings.json",
}
# Markdown lists used only to discover more employer job boards.
SLUG_SOURCES = [
    "https://raw.githubusercontent.com/vanshb03/New-Grad-2027/master/README.md",
    "https://raw.githubusercontent.com/speedyapply/2027-SWE-College-Jobs/master/README.md",
    "https://raw.githubusercontent.com/jobright-ai/2026-Software-Engineer-New-Grad/master/README.md",
]


def rx(p):
    return re.compile(p, re.I)


R = {k: rx(CFG[k]) for k in ("cyber_title", "not_cyber_title", "senior_title", "mid_title", "intern_title", "entry_title")}
HARD = {k: rx(v) for k, v in CFG["hard_exclude"].items()}
SOFT = {k: rx(v) for k, v in CFG["soft_flags"].items()}
POS = {k: rx(v) for k, v in CFG["positive_signals"].items()}
ZONES = {k: rx(v) for k, v in CFG["zones"].items()}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def get(url, timeout=25, retries=2):
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (404, 410, 400, 403):
                return None
            if i == retries:
                return None
        except Exception:
            if i == retries:
                return None
        time.sleep(1.5 * (i + 1))


def get_json(url, **kw):
    b = get(url, **kw)
    if not b:
        return None
    try:
        return json.loads(b)
    except ValueError:
        return None


TAG = re.compile(r"<[^>]+>")


def strip_html(s):
    if not s:
        return ""
    s = html.unescape(s)  # greenhouse content is entity-escaped HTML
    s = re.sub(r"<\s*(br|/p|/li|/h\d|/div)\s*/?>", "\n", s, flags=re.I)
    s = TAG.sub(" ", s)
    s = html.unescape(s)
    return re.sub(r"[ \t\xa0]+", " ", s).strip()


# ---------------------------------------------------------------- location
STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho",
    "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
    "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}
STATE_ABBR = re.compile(r"(?:,|\b-)\s*(" + "|".join(STATES) + r")\b")
STATE_NAME = re.compile(r"\b(" + "|".join(STATES.values()) + r")\b", re.I)
US_WORDS = re.compile(r"\b(united states|usa|u\.s\.a?\.?|us|americas?|north america|nyc|sf|bay area|silicon valley)\b", re.I)
NON_US = re.compile(
    r"\b(canada|toronto|vancouver|montreal|ontario|british columbia|quebec|united kingdom|uk|england|london|ireland|dublin|"
    r"germany|berlin|munich|france|paris|netherlands|amsterdam|spain|madrid|barcelona|portugal|lisbon|poland|warsaw|"
    r"india|bengaluru|bangalore|hyderabad|pune|chennai|mumbai|delhi|gurgaon|noida|singapore|japan|tokyo|australia|sydney|"
    r"melbourne|israel|tel aviv|mexico|brazil|sao paulo|argentina|colombia|costa rica|philippines|manila|china|beijing|"
    r"shanghai|shenzhen|hong kong|taiwan|taipei|korea|seoul|emea|apac|latam|europe|romania|czech|prague|switzerland|"
    r"zurich|sweden|stockholm|denmark|copenhagen|norway|finland|belgium|austria|vienna|italy|milan|uae|dubai|"
    r"south africa|new zealand|vietnam|indonesia|malaysia|thailand|egypt|nigeria|kenya|ukraine|turkey|estonia|greece)\b",
    re.I,
)


def us_status(locs, country=None):
    """Return 'us', 'non-us' or 'unknown' for a list of location strings."""
    if country:
        c = country.strip().lower()
        if c in ("us", "usa", "united states", "united states of america"):
            return "us"
    text = " | ".join(l for l in locs if l)
    if STATE_ABBR.search(text) or STATE_NAME.search(text) or US_WORDS.search(text):
        return "us"
    if country or NON_US.search(text):
        return "non-us"
    return "unknown"


def state_of(locs):
    out = []
    for l in locs:
        m = STATE_ABBR.search(l)
        if m:
            out.append(m.group(1))
            continue
        m = STATE_NAME.search(l)
        if m:
            name = m.group(1).lower()
            out += [k for k, v in STATES.items() if v.lower() == name]
    return sorted(set(out))


# ---------------------------------------------------------------- experience
YOE = re.compile(
    r"(?:(?:at least|minimum(?: of)?|min\.?)\s+(\d{1,2})\s*\+?\s*(?:years?|yrs?)\b"
    r"|(\d{1,2})\s*(?:\+|plus|or more)\s*(?:years?|yrs?)\b"
    r"|(\d{1,2})\s*(?:-|–|to)\s*\d{1,2}\s*\+?\s*(?:years?|yrs?)\b"
    r"|(\d{1,2})\s*(?:years?|yrs?)(?:\s+of)?(?:\s+[\w/&,()-]+){0,6}?\s+(?:experience|exp\b|work(?:ing)? (?:in|as|with|on)))",
    re.I,
)
PREF_HDR = re.compile(r"preferred|nice[- ]to[- ]have|bonus|pluses|desired|ideally|a plus|is a plus", re.I)
REQ_HDR = re.compile(r"required|requirements|minimum|basic qualifications|must have|what you('| wi)ll? (need|bring)|qualifications|you have|who you are", re.I)


def years_required(text):
    """Smallest years-of-experience figure found in a 'required' context, or None.
    'preferred' figures are reported separately."""
    req, pref = [], []
    for m in YOE.finditer(text):
        lo = int(next(g for g in m.groups() if g))
        if lo > 20:
            continue
        window = text[max(0, m.start() - 700): m.start()]
        line_start = text.rfind("\n", 0, m.start())
        same_line = text[line_start + 1: m.end() + 60]
        p = list(PREF_HDR.finditer(window))
        q = list(REQ_HDR.finditer(window))
        is_pref = bool(PREF_HDR.search(same_line)) or (p and (not q or p[-1].start() > q[-1].start()))
        (pref if is_pref else req).append(lo)
    return (min(req) if req else None), (min(pref) if pref else None)


# ---------------------------------------------------------------- collection
def harvest_slugs(blobs):
    gh, lv, ab = set(), set(), set()
    pat = re.compile(
        r"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)"
        r"|jobs\.lever\.co/([A-Za-z0-9_.-]+)|jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)"
    )
    for b in blobs:
        for g, l, a in pat.findall(b):
            if g and g not in ("embed", "jobs"):
                gh.add(g.lower())
            if l:
                lv.add(l.lower())
            if a:
                ab.add(a.lower())
    return gh, lv, ab


def from_simplify(rows, source):
    out = []
    for x in rows or []:
        if not x.get("active") or not x.get("is_visible", True):
            continue
        out.append({
            "source": source,
            "ats": "simplify",
            "company": x.get("company_name", ""),
            "title": x.get("title", ""),
            "locations": x.get("locations") or [],
            "url": x.get("url", ""),
            "posted": x.get("date_posted"),
            "description": "",
            "sponsorship_note": x.get("sponsorship", ""),
        })
    return out


def fetch_greenhouse(slug):
    d = get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
    if not d or "jobs" not in d:
        return slug, None
    jobs = []
    for j in d["jobs"]:
        locs = [(j.get("location") or {}).get("name", "")]
        for m in j.get("metadata") or []:
            if "location" in (m.get("name") or "").lower() and m.get("value"):
                v = m["value"]
                locs += v if isinstance(v, list) else [str(v)]
        ts = j.get("first_published") or j.get("updated_at")
        jobs.append({
            "source": "greenhouse",
            "ats": "greenhouse",
            "ats_id": f"greenhouse:{slug}:{j['id']}",
            "slug": slug,
            "id": j["id"],
            "company": j.get("company_name") or slug,
            "title": j.get("title", ""),
            "locations": [l for l in locs if l],
            "url": j.get("absolute_url", ""),
            "posted": parse_ts(ts),
            "description": None,  # fetched later for survivors only
        })
    return slug, jobs


def greenhouse_detail(job):
    d = get_json(f"https://boards-api.greenhouse.io/v1/boards/{job['slug']}/jobs/{job['id']}")
    if d:
        job["description"] = strip_html(d.get("content", ""))
    return job


def fetch_lever(slug):
    d = get_json(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    if not isinstance(d, list):
        return slug, None
    jobs = []
    for j in d:
        cat = j.get("categories") or {}
        desc = "\n".join(
            [j.get("descriptionPlain") or ""]
            + [f"{l.get('text','')}\n{strip_html(l.get('content',''))}" for l in j.get("lists") or []]
            + [j.get("additionalPlain") or ""]
        )
        jobs.append({
            "source": "lever",
            "ats": "lever",
            "ats_id": f"lever:{slug}:{j.get('id')}",
            "company": slug,
            "title": j.get("text", ""),
            "locations": cat.get("allLocations") or [cat.get("location", "")],
            "country": j.get("country"),
            "commitment": cat.get("commitment", ""),
            "url": j.get("hostedUrl", ""),
            "apply_url": j.get("applyUrl", ""),
            "posted": (j.get("createdAt") or 0) / 1000 or None,
            "description": desc,
            "workplace": j.get("workplaceType"),
        })
    return slug, jobs


def fetch_ashby(slug):
    d = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true")
    if not d or "jobs" not in d:
        return slug, None
    jobs = []
    for j in d["jobs"]:
        if j.get("isListed") is False:
            continue
        locs = [j.get("location", "")] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        addr = ((j.get("address") or {}).get("postalAddress") or {})
        comp = (j.get("compensation") or {}).get("compensationTierSummary")
        jobs.append({
            "source": "ashby",
            "ats": "ashby",
            "ats_id": f"ashby:{slug}:{j.get('id')}",
            "company": slug,
            "title": j.get("title", ""),
            "locations": [l for l in locs if l],
            "country": addr.get("addressCountry"),
            "commitment": j.get("employmentType", ""),
            "url": j.get("jobUrl", ""),
            "apply_url": j.get("applyUrl", ""),
            "posted": parse_ts(j.get("publishedAt")),
            "description": j.get("descriptionPlain") or strip_html(j.get("descriptionHtml", "")),
            "workplace": j.get("workplaceType"),
            "salary": comp,
        })
    return slug, jobs


def parse_ts(s):
    if not s:
        return None
    if isinstance(s, (int, float)):
        return s
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# ---------------------------------------------------------------- filtering
def title_gate(job):
    """Cheap title-only screen. Returns (keep, reason)."""
    t = job["title"]
    if not R["cyber_title"].search(t) or R["not_cyber_title"].search(t):
        return False, "not cyber"
    if R["senior_title"].search(t):
        return False, "senior title"
    is_intern = bool(R["intern_title"].search(t)) or "intern" in (job.get("commitment") or "").lower()
    if is_intern and not CFG["include_internships"]:
        return False, "internship"
    job["is_intern"] = is_intern
    return True, ""


def location_gate(job):
    job["us"] = us_status(job["locations"], job.get("country"))
    job["states"] = state_of(job["locations"])
    loc = " ".join(job["locations"]).lower()
    job["remote"] = "remote" in loc or (job.get("workplace") or "").lower() == "remote"
    if CFG["us_only"] and job["us"] == "non-us":
        return False
    if CFG["us_only"] and job["us"] == "unknown" and not job["remote"] and job["locations"]:
        return False  # e.g. a bare foreign city name
    return True


def evaluate(job):
    job["states"] = state_of(job["locations"])
    text = f"{job['title']}\n{job.get('description') or ''}"
    excl = [k for k, r in HARD.items() if r.search(text)]
    note = (job.get("sponsorship_note") or "").lower()
    if "citizenship" in note:
        excl.append("citizenship")
    if "does not offer sponsorship" in note:
        excl.append("no_sponsorship")
    if not CFG["exclude_no_sponsorship"]:
        excl = [e for e in excl if e != "no_sponsorship"]
    job["excluded_for"] = sorted(set(excl))
    job["flags"] = [k for k, r in SOFT.items() if r.search(text) or (k == "defense_contractor" and r.search(job["company"]))]
    if job.get("board_only"):
        job["flags"].append("board_only")
    job["positives"] = [k for k, r in POS.items() if r.search(job.get("description") or "")]
    req, pref = years_required(job.get("description") or "")
    job["years_required"], job["years_preferred"] = req, pref
    t = job["title"]
    if req is not None and req > CFG["max_years_required"]:
        job["excluded_for"].append(f"requires {req}+ yrs")
    if R["entry_title"].search(t) or (req is not None and req <= 1):
        job["level"] = "entry"
    elif R["mid_title"].search(t):
        job["level"] = "mid-title"
        job["flags"].append("level_ii_title")
    elif req is not None:
        job["level"] = "entry" if req <= CFG["max_years_required"] else "mid"
    else:
        job["level"] = "unstated"
    if job.get("is_intern"):
        job["level"] = "internship"
    age = (NOW - job["posted"]) / 86400 if job.get("posted") else None
    job["age_days"] = round(age, 1) if age is not None else None
    if age is not None and age > CFG["max_age_days"]:
        job["excluded_for"].append("stale")
    return job


def zone_of(job):
    t, d = job["title"], (job.get("description") or "")[:6000]
    scores = {z: 4 * len(r.findall(t)) + min(len(r.findall(d)), 12) for z, r in ZONES.items()}
    best = max(scores, key=scores.get)
    if scores[best] == 0:
        return "General Security", scores
    return best, scores


def score(job):
    s = 50.0
    if job["age_days"] is not None:
        s += 25 * math.exp(-job["age_days"] / 7)  # freshness: ~1 week decay
    s += {"entry": 15, "internship": 10, "unstated": 5, "mid-title": -5}.get(job["level"], 0)
    s += 8 * len(job["positives"]) - 6 * len(job["flags"])
    if job["ats"] in ("greenhouse", "lever", "ashby"):
        s += 5  # direct employer ATS link
    if job.get("linkedin_url"):
        s += 3  # also advertised on LinkedIn: actively recruiting
    if job.get("board_only"):
        s -= 5  # no employer link to verify the job is real
    if job.get("board_only") and not job.get("description"):
        s -= 8  # couldn't check eligibility text
    if job["us"] == "unknown":
        s -= 5
    return round(max(0, min(100, s)), 1)


# ---------------------------------------------------------------- similarity
WORD = re.compile(r"[a-z][a-z0-9+#.-]{2,}")
STOP = set("""the and for with you our are will that this from your have has who all can not but they their them its
into about more what when how any able work team teams role job company including such other also within across
experience years year using use new help strong skills ability join well build both may must based preferred required
we us an as at be by in is it of on or to up""".split())


def tfidf_edges(jobs, k=3, threshold=0.18):
    docs = []
    for j in jobs:
        toks = [w for w in WORD.findall((j["title"] + " ") * 3 + (j.get("description") or "")[:4000].lower()) if w not in STOP]
        docs.append(Counter(w.lower() for w in toks))
    df = Counter()
    for d in docs:
        df.update(d.keys())
    n = len(docs)
    vecs = []
    for d in docs:
        v = {w: (1 + math.log(c)) * math.log((n + 1) / (df[w] + 1)) for w, c in d.items() if df[w] < n * 0.6}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1
        vecs.append({w: x / norm for w, x in v.items()})
    edges = set()
    for i in range(n):
        sims = []
        for j in range(n):
            if i == j:
                continue
            a, b = vecs[i], vecs[j]
            if len(a) > len(b):
                a, b = b, a
            s = sum(x * b.get(w, 0) for w, x in a.items())
            if s >= threshold:
                sims.append((s, j))
        for s, j in sorted(sims, reverse=True)[:k]:
            edges.add((min(i, j), max(i, j), round(s, 3)))
    return [{"source": jobs[a]["key"], "target": jobs[b]["key"], "sim": s} for a, b, s in edges]


# ---------------------------------------------------------------- main
def norm_key(j):
    return re.sub(r"\W+", "", f"{j['company']}|{j['title']}|{','.join(sorted(j['locations']))[:60]}".lower())


def canon_url(u):
    return re.sub(r"[?#].*$", "", (u or "").lower()).rstrip("/")


def main():
    t0 = time.time()
    stats = Counter()
    log("[1/5] GitHub lists ...")
    blobs, raw_jobs = [], []
    for name, url in GITHUB_LISTS.items():
        b = get(url, timeout=60)
        if not b:
            log("   ! could not fetch", name)
            continue
        txt = b.decode("utf-8", "replace")
        blobs.append(txt)
        rows = from_simplify(json.loads(txt), name)
        if name == "simplify_newgrad":
            raw_jobs += rows
        stats[f"src:{name}"] = len(rows)
    for url in SLUG_SOURCES:
        b = get(url, timeout=60)
        if b:
            blobs.append(b.decode("utf-8", "replace"))

    gh, lv, ab = harvest_slugs(blobs)
    gh |= {s.lower() for s in COMPANIES.get("greenhouse", [])}
    lv |= {s.lower() for s in COMPANIES.get("lever", [])}
    ab |= {s.lower() for s in COMPANIES.get("ashby", [])}
    log(f"[2/5] Polling employer boards: {len(gh)} Greenhouse, {len(lv)} Lever, {len(ab)} Ashby ...")
    boards_ok = Counter()
    with cf.ThreadPoolExecutor(max_workers=24) as ex:
        futs = [ex.submit(fetch_greenhouse, s) for s in gh] + [ex.submit(fetch_lever, s) for s in lv] + [ex.submit(fetch_ashby, s) for s in ab]
        for i, f in enumerate(cf.as_completed(futs), 1):
            slug, jobs = f.result()
            if jobs is not None:
                boards_ok[jobs[0]["ats"] if jobs else "empty"] += 1
                raw_jobs += jobs
            if i % 200 == 0:
                log(f"   {i}/{len(futs)} boards")
    stats["boards_live"] = sum(boards_ok.values())
    stats["postings_scanned"] = len(raw_jobs)
    log(f"   {len(raw_jobs)} postings scanned from {stats['boards_live']} live boards")

    log("[2b] LinkedIn and Google Jobs (JSearch) ...")
    leads = load_board_leads()
    if leads:
        ats = [j for j in raw_jobs if j["ats"] in ("greenhouse", "lever", "ashby")]
        matched, board_only = linkedin.merge_leads(leads, ats, stats)
        for j in ats:
            lead = matched.get(j["url"])
            if lead:
                if "linkedin.com" in (lead.get("url") or ""):
                    j["linkedin_url"] = lead["url"]
                j.setdefault("also_on", []).append(lead.get("publisher") or lead.get("via", "linkedin"))
        raw_jobs += board_only
        stats["src:board_leads"] = len(leads)
        log(f"   {len(leads)} board leads: {len(matched)} found on employer sites, {len(board_only)} kept from boards")

    log("[3/5] Title and location screen ...")
    cand = []
    for j in raw_jobs:
        ok, why = title_gate(j)
        if not ok:
            stats[f"drop:{why}"] += 1
            continue
        if not location_gate(j):
            stats["drop:non-US"] += 1
            continue
        cand.append(j)
    log(f"   {len(cand)} cyber, non-senior, US-possible postings")

    need = [j for j in cand if j["ats"] == "greenhouse"]
    log(f"[4/5] Fetching {len(need)} Greenhouse descriptions ...")
    with cf.ThreadPoolExecutor(max_workers=16) as ex:
        list(ex.map(greenhouse_detail, need))

    # dedup: ATS id > canonical URL > company/title/location; prefer ATS records over list rows
    cand.sort(key=lambda j: 0 if j["ats"] != "simplify" else 1)
    seen, kept, by_role = set(), [], {}
    for j in cand:
        keys = {canon_url(j["url"]), norm_key(j)} - {""}
        role = re.sub(r"\W+", "", f"{pretty_company(j['company'])}|{j['title']}".lower())
        if keys & seen:
            stats["drop:duplicate"] += 1
            continue
        seen |= keys
        if role in by_role:  # same role posted per city: merge into one node
            first = by_role[role]
            first["locations"] = list(dict.fromkeys(first["locations"] + j["locations"]))
            first.setdefault("other_urls", []).append(j["url"])
            stats["merged:multi-location"] += 1
            continue
        by_role[role] = j
        kept.append(j)

    log("[5/5] Eligibility filters, zones, similarity ...")
    state_path = ROOT / "data" / "state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    first_run = not state
    final, excluded, audit = [], Counter(), []
    for j in kept:
        evaluate(j)
        if j["excluded_for"]:
            audit.append({"company": pretty_company(j["company"]), "title": j["title"], "url": j["url"],
                          "excluded_for": j["excluded_for"], "evidence": evidence(j)})
            for e in j["excluded_for"]:
                excluded[e if not e.startswith("requires") else "too many years required"] += 1
            continue
        j["zone"], zs = zone_of(j)
        j["key"] = j.get("ats_id") or canon_url(j["url"])
        seen_rec = state.get(j["key"]) or {}
        # first run: back-date to the posting date so the whole backlog isn't flagged "new"
        j["first_seen"] = seen_rec.get("first_seen") or (j["posted"] if first_run and j.get("posted") else NOW)
        state[j["key"]] = {"first_seen": j["first_seen"], "last_seen": NOW}
        if j["age_days"] is None:
            j["age_days"] = round((NOW - j["first_seen"]) / 86400, 1)
        j["score"] = score(j)
        j["company"] = pretty_company(j["company"])
        j["snippet"] = summarize(j.get("description") or "")
        j["skills"] = skills_in(f"{j['title']}\n{j.get('description') or ''}")
        final.append(j)

    # forget jobs unseen for 30 days (a repost after that counts as new)
    state = {k: v for k, v in state.items() if NOW - v.get("last_seen", 0) < 30 * 86400}
    stats["new_this_scan"] = sum(1 for j in final if j["first_seen"] == NOW)
    edges = tfidf_edges(final)
    out_jobs = [{
        "key": j["key"], "company": j["company"], "title": j["title"], "zone": j["zone"],
        "locations": j["locations"][:6], "states": j["states"], "remote": j["remote"], "us": j["us"],
        "url": j["url"], "apply_url": j.get("apply_url") or j["url"], "source": j["source"],
        "posted": datetime.fromtimestamp(j["posted"], timezone.utc).strftime("%Y-%m-%d") if j.get("posted") else None,
        "age_days": j["age_days"], "level": j["level"], "years_required": j["years_required"],
        "years_preferred": j["years_preferred"], "flags": sorted(set(j["flags"])), "positives": j["positives"],
        "salary": j.get("salary"), "linkedin_url": j.get("linkedin_url"), "also_on": sorted(set(j.get("also_on", []))), "other_urls": j.get("other_urls", [])[:8], "score": j["score"], "snippet": j["snippet"], "skills": j["skills"],
        "first_seen": datetime.fromtimestamp(j["first_seen"], timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
    } for j in sorted(final, key=lambda j: -j["score"])]

    payload = {
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "generated_ts": int(NOW),
        "profile": {k: CFG[k] for k in ("max_years_required", "include_internships", "exclude_no_sponsorship", "us_only", "max_age_days")},
        "zones": list(CFG["zones"].keys()) + ["General Security"],
        "stats": {**dict(stats), **{f"excluded:{k}": v for k, v in excluded.items()}, "kept": len(out_jobs), "seconds": round(time.time() - t0)},
        "jobs": out_jobs,
        "links": edges,
        "linkedin": linkedin_status(),
    }
    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "data" / "jobs.json").write_text(json.dumps(payload, indent=1), encoding="utf-8")
    (ROOT / "portal" / "data.js").write_text("window.HUNTR_DATA = " + json.dumps(payload) + ";\n", encoding="utf-8")
    state_path.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")
    (ROOT / "data" / "excluded.json").write_text(json.dumps(audit, indent=1), encoding="utf-8")
    # full posting text for the resume tailor (git-ignored; not needed by the portal itself)
    (ROOT / "data" / "descriptions.json").write_text(
        json.dumps({j["key"]: j.get("description") or "" for j in final}), encoding="utf-8")
    log(f"Done in {payload['stats']['seconds']}s: {len(out_jobs)} jobs kept, {len(edges)} similarity links.")
    log(json.dumps(payload["stats"], indent=1))


def evidence(j):
    """Short quote of the text that triggered each hard exclusion, for auditing."""
    text = f"{j['title']}\n{j.get('description') or ''}"
    out = {}
    for k in j["excluded_for"]:
        r = HARD.get(k)
        m = r.search(text) if r else None
        if m:
            out[k] = re.sub(r"\s+", " ", text[max(0, m.start() - 80): m.end() + 80])
    return out


def load_board_leads():
    """Run the LinkedIn feed (PC only) and the JSearch feed; return all leads inside max_age_days.

    Leads accumulate in data/board_leads.json, so a job found yesterday stays listed even
    though each search only looks at the last 24 hours."""
    p = ROOT / "data" / "board_leads.json"
    try:
        stored = {l.get("id") or l["url"]: l for l in json.loads(p.read_text(encoding="utf-8"))}
    except (OSError, ValueError, KeyError):
        stored = {}
    li = CFG.get("linkedin") or {}
    if li.get("enabled") and not os.environ.get("GITHUB_ACTIONS"):
        log("   LinkedIn public search (slow on purpose) ...")
        for l in linkedin.fetch_leads(li, ROOT, log):
            l.setdefault("first_found", NOW)
            stored[l["id"]] = {**stored.get(l["id"], {}), **l}
    js = CFG.get("jsearch") or {}
    if js.get("enabled"):
        for l in jsearch.fetch_leads(js, ROOT, log):
            l.setdefault("first_found", NOW)
            stored[l["id"]] = {**stored.get(l["id"], {}), **l}
    cutoff = NOW - CFG["max_age_days"] * 86400
    leads = [l for l in stored.values() if (l.get("posted") or l.get("first_found") or NOW) >= cutoff]
    if stored:
        p.write_text(json.dumps(leads), encoding="utf-8")
    return leads


def linkedin_status():
    try:
        s = json.loads((ROOT / "data" / "linkedin_status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {k: s.get(k) for k in ("last_result", "paused_until", "last_ok", "strikes", "disabled")}


def pretty_company(c):
    if c and c.islower():
        return re.sub(r"[-_]+", " ", c).title()
    return c


ROLE_START = re.compile(r"(about the (role|team|job|position)|the role|role overview|what you('ll| will) (do|be doing)|responsibilities|in this role|you will|your impact|the opportunity|position summary|job summary)", re.I)


def summarize(d, n=700):
    """Start the snippet at the role section when one exists, skipping the company blurb."""
    m = ROLE_START.search(d)
    if m and m.start() < len(d) * 0.7:
        d = d[m.start():]
    d = re.sub(r"[ \t]+", " ", d)
    d = re.sub(r"\s*\n\s*", "\n", d).strip()
    return d[:n] + ("…" if len(d) > n else "")


SKILLS = ["Python", "PowerShell", "Bash", "Java", "JavaScript", "SQL", "KQL", "SPL", "Linux", "Windows", "Active Directory",
          "AWS", "Azure", "GCP", "Kubernetes", "Docker", "Terraform", "Splunk", "Sentinel", "CrowdStrike", "SentinelOne",
          "Defender", "Elastic", "Chronicle", "QRadar", "Wireshark", "Zeek", "Suricata", "Snort", "Nmap", "Burp Suite",
          "Metasploit", "Okta", "Entra", "CyberArk", "SailPoint", "Tenable", "Nessus", "Qualys", "Wiz", "SIEM", "SOAR", "EDR",
          "IDS", "Firewall", "TCP/IP", "DNS", "MITRE ATT&CK", "NIST", "ISO 27001", "SOC 2", "FedRAMP", "PCI", "HIPAA", "OWASP",
          "SAST", "DAST", "Threat modeling", "Incident response", "Forensics", "Malware analysis", "Reverse engineering",
          "Penetration testing", "Vulnerability management", "IAM", "Zero trust", "Cryptography", "PKI", "Security+",
          "CySA+", "Network+", "CISSP", "OSCP", "GSEC", "GCIH", "CCNA", "CEH", "LLM"]
SKILL_RX = {k: re.compile(r"(?<![\w])" + re.escape(k).replace(" ", r"[\s-]?") + r"(?![\w])", re.I if len(k) > 3 else 0)
            for k in SKILLS}


def skills_in(d):
    return [k for k, r in SKILL_RX.items() if r.search(d or "")]


if __name__ == "__main__":
    main()
