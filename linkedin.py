"""LinkedIn support for huntr: match LinkedIn listings to the employer's own posting, and drop junk.

LinkedIn listings are used as *leads*. Each one is looked up in the employer job boards that
aggregate.py already scanned (Greenhouse, Lever, Ashby, ~100k postings). If the same role is
found there, the employer's apply link replaces the LinkedIn link and the posting is marked
"verified on employer site". If not, it is kept with its LinkedIn link, flagged, and ranked lower,
because roles missing from the employer's own site are the usual ghost / reposted / scraped ones.

Feeds (alert emails or public search) only need to produce dicts with:
    title, company, location, url (LinkedIn job URL), posted (unix ts or None), description ("" if unknown)
"""
import re
from collections import defaultdict

# Recruiters, staffing agencies and job-spam outfits that flood LinkedIn. They can't sign an
# I-983 for STEM OPT, and their posts are often duplicates of the client's own posting.
STAFFING = re.compile(
    r"\b(jobot|cybercoders|dice|robert half|teksystems|insight global|actalent|randstad|apex systems|kforce|"
    r"motion recruitment|aerotek|adecco|manpower|kelly services|hays|beacon hill|collabera|mindlance|"
    r"diverse lynx|infosys bpm|tata consultancy|cognizant|wipro|hcl|capgemini|accenture federal|"
    r"talentbridge|akkodis|modis|vaco|lhh|harnham|jobs via dice|jobs via efinancialcareers|"
    r"clearancejobs|cleared ?jobs|clickjobs|jooble|lensa|jobright|hirenza|haystack|crossover|"
    r"recruit\w*|staffing|talent (partners|solutions|group)|consulting group llc)\b",
    re.I,
)
CONFIDENTIAL = re.compile(r"^(confidential|stealth|undisclosed|company confidential)", re.I)

SUFFIX = re.compile(r"\b(inc|incorporated|llc|l\.l\.c|ltd|corp|corporation|co|company|plc|gmbh|technologies|technology|labs?|hq|the)\b\.?", re.I)
STOP = set("a an and the of for in at to with - , ( ) / remote hybrid onsite on-site us usa".split())


def norm_company(c):
    c = SUFFIX.sub(" ", (c or "").lower())
    return re.sub(r"[^a-z0-9]+", "", c)


def title_tokens(t):
    t = re.sub(r"\b(sr|snr)\b\.?", "senior", (t or "").lower())
    t = re.sub(r"\b(jr)\b\.?", "junior", t)
    t = re.sub(r"\(.*?\)|-\s*(remote|hybrid|onsite).*$", " ", t)
    return {w for w in re.findall(r"[a-z0-9+#]+", t) if w not in STOP}


def similarity(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


class EmployerIndex:
    """Company -> employer-board postings, for matching LinkedIn leads."""

    def __init__(self, ats_jobs):
        self.by_company = defaultdict(list)
        self.by_url = {}
        for j in ats_jobs:
            for u in (j.get("url"), j.get("apply_url")):
                if u:
                    self.by_url[re.sub(r"[?#].*$", "", u.lower()).rstrip("/")] = j
            for name in {j.get("company"), j.get("slug")}:
                key = norm_company(name)
                if key:
                    self.by_company[key].append(j)

    def find(self, lead, threshold=0.75):
        key = norm_company(lead.get("company"))
        cands = self.by_company.get(key, [])
        if not cands and len(key) >= 5:  # "Acme Security" vs board slug "acme"
            cands = [j for k, js in self.by_company.items() if len(k) >= 4 and (key.startswith(k) or k.startswith(key)) for j in js]
        lt = title_tokens(lead.get("title"))
        best, best_s = None, 0.0
        for j in cands:
            s = similarity(lt, title_tokens(j.get("title")))
            if s > best_s:
                best, best_s = j, s
        return (best, round(best_s, 2)) if best_s >= threshold else (None, round(best_s, 2))


def junk_reason(lead):
    c = lead.get("company") or ""
    if not c.strip() or CONFIDENTIAL.search(c):
        return "confidential employer"
    if STAFFING.search(c):
        return "staffing or recruiter post"
    return None


def merge_leads(leads, ats_jobs, stats):
    """Return (matched_keys, unmatched_leads).

    matched_keys: canonical URLs of employer postings that LinkedIn also listed, so the portal can
    show a LinkedIn badge on them. unmatched_leads: LinkedIn-only postings, normalised to the
    aggregator's job shape and flagged.
    """
    idx = EmployerIndex(ats_jobs)
    matched, unmatched, seen = {}, [], set()
    for lead in leads:
        dedup = (norm_company(lead.get("company")), " ".join(sorted(title_tokens(lead.get("title")))))
        if dedup in seen:
            stats["linkedin:duplicate"] += 1
            continue
        seen.add(dedup)
        why = junk_reason(lead)
        if why:
            stats[f"linkedin:dropped {why}"] += 1
            continue
        ext = lead.get("apply_url") or ""
        if re.search(r"linkedin\.com|indeed\.com|ziprecruiter|glassdoor|monster\.com|simplyhired", ext):
            ext = ""  # a job board, not the employer
        hit, score = idx.find(lead)
        if not hit and ext:
            hit = idx.by_url.get(re.sub(r"[?#].*$", "", ext.lower()).rstrip("/"))
        if hit:
            matched[hit.get("url")] = lead
            stats["linkedin:matched to employer site"] += 1
            continue
        stats["linkedin:not on employer site"] += 1
        via = lead.get("via", "linkedin")
        li = lead.get("url", "") if "linkedin.com" in lead.get("url", "") else None
        unmatched.append({
            "source": via,
            "ats": via,
            "company": lead.get("company", ""),
            "title": lead.get("title", ""),
            "locations": [lead.get("location", "")] if lead.get("location") else [],
            "url": lead.get("url", ""),
            "apply_url": ext or lead.get("url", ""),
            "linkedin_url": li,
            "also_on": [lead.get("publisher") or ("LinkedIn" if li else via)],
            "posted": lead.get("posted"),
            "description": lead.get("description") or "",
            "board_only": not ext,  # only on a job board (e.g. LinkedIn Easy Apply): no employer link to verify against
        })
    return matched, unmatched


# ---------------------------------------------------------------- logged-out public search feed
import html as _html
import json
import random
import time
import urllib.parse
import urllib.request
import urllib.error

SEARCH = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
DETAIL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{}"
US_GEO = "103644278"
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0 Safari/537.36")


class Blocked(Exception):
    pass


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept-Language": "en-US,en;q=0.9"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            final = r.geturl()
            body = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code in (429, 999, 403):  # 999 is LinkedIn's bot-block status
            raise Blocked(f"HTTP {e.code}")
        if e.code == 404:
            return ""
        raise
    if "authwall" in final or "/login" in final or "checkpoint/challenge" in final:
        raise Blocked("sent to the sign-in wall")
    return body


def _text(s):
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


CARD = re.compile(r'<li>(.*?)</li>', re.S)


def parse_cards(fragment):
    out = []
    for c in CARD.findall(fragment):
        jid = re.search(r"jobPosting:(\d+)", c)
        title = re.search(r'base-search-card__title[^>]*>(.*?)</h3>', c, re.S)
        comp = re.search(r'base-search-card__subtitle[^>]*>(.*?)</h4>', c, re.S)
        loc = re.search(r'job-search-card__location[^>]*>(.*?)</span>', c, re.S)
        when = re.search(r'<time[^>]*datetime="([\d-]+)"', c)
        if not (jid and title):
            continue
        posted = None
        if when:
            try:
                posted = time.mktime(time.strptime(when.group(1), "%Y-%m-%d"))
            except ValueError:
                pass
        out.append({"id": jid.group(1), "title": _text(title.group(1)), "company": _text(comp.group(1) if comp else ""),
                    "location": _text(loc.group(1) if loc else ""), "posted": posted,
                    "url": f"https://www.linkedin.com/jobs/view/{jid.group(1)}"})
    return out


def parse_detail(page):
    desc = re.search(r'show-more-less-html__markup[^>]*>(.*?)</div>', page, re.S)
    d = desc.group(1) if desc else ""
    d = re.sub(r"<\s*(br|/p|/li)\s*/?>", "\n", d, flags=re.I)
    apply_url = None
    m = re.search(r'<code id="applyUrl"[^>]*><!--"(.*?)"--></code>', page, re.S)
    if m:
        raw = _html.unescape(m.group(1))
        q = urllib.parse.parse_qs(urllib.parse.urlparse(raw).query)
        apply_url = (q.get("url") or [raw])[0]
    level = re.search(r'Seniority level\s*</h3>\s*<span[^>]*>(.*?)</span>', page, re.S)
    return {"description": _text_keep_lines(d), "apply_url": apply_url, "seniority": _text(level.group(1)) if level else ""}


def _text_keep_lines(s):
    s = _html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    return re.sub(r"[ \t]+", " ", s).strip()


def fetch_leads(cfg, root, log=print):
    """Run the logged-out searches. Returns list of leads (may be partial if LinkedIn blocks mid-run).

    Writes data/linkedin_status.json. When blocked, LinkedIn is skipped until paused_until:
    1 day after the first block, then 2, 4 ... up to 7 days; a clean run resets it.
    """
    status_p = root / "data" / "linkedin_status.json"
    cache_p = root / "data" / "linkedin_cache.json"
    try:
        status = json.loads(status_p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        status = {}
    try:
        cache = json.loads(cache_p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    now = time.time()

    def save():
        status_p.write_text(json.dumps(status, indent=1), encoding="utf-8")
        cutoff = now - 30 * 86400
        keep = {k: v for k, v in cache.items() if v.get("cached_at", 0) > cutoff}
        cache_p.write_text(json.dumps(keep), encoding="utf-8")

    if status.get("disabled"):
        log("   LinkedIn search is switched off after repeated blocks (set strikes to 0 and disabled to false in data/linkedin_status.json to retry)")
        return []
    if status.get("paused_until", 0) > now:
        status["last_result"] = "paused"
        log(f"   LinkedIn paused until {time.strftime('%Y-%m-%d %H:%M', time.localtime(status['paused_until']))} after a block")
        save()
        return []

    lo, hi = cfg.get("delay_seconds", [3, 7])
    leads, seen, requests = [], set(), 0
    try:
        for kw in cfg["searches"]:
            for page in range(cfg.get("max_pages", 1)):
                q = urllib.parse.urlencode({"keywords": kw, "location": "United States", "geoId": US_GEO,
                                            "f_TPR": f"r{int(cfg.get('posted_within_hours', 24) * 3600)}",
                                            "f_E": cfg.get("experience_levels", "2"), "start": page * 25})
                time.sleep(random.uniform(lo, hi))
                cards = parse_cards(_get(f"{SEARCH}?{q}"))
                requests += 1
                for c in cards:
                    if c["id"] not in seen:
                        seen.add(c["id"])
                        leads.append(c)
                if len(cards) < 25:
                    break
        details = 0
        for lead in leads:
            hit = cache.get(lead["id"])
            if not hit and details < cfg.get("max_detail_fetches", 60) and TITLE_HINT.search(lead["title"]):
                time.sleep(random.uniform(lo, hi))
                hit = parse_detail(_get(DETAIL.format(lead["id"])))
                hit["cached_at"] = now
                cache[lead["id"]] = hit
                details += 1
                requests += 1
            if hit:
                lead.update({k: hit[k] for k in ("description", "apply_url", "seniority") if k in hit})
        status.update({"strikes": 0, "paused_until": 0, "last_result": "ok", "last_ok": now, "last_requests": requests})
        log(f"   LinkedIn: {len(leads)} listings from {requests} requests")
    except Blocked as e:
        strikes = status.get("strikes", 0) + 1
        pause_days = min(7, 2 ** (strikes - 1))
        status.update({"strikes": strikes, "paused_until": now + pause_days * 86400, "last_result": f"blocked ({e})",
                       "last_blocked": now, "last_requests": requests})
        if strikes >= cfg.get("disable_after_blocks", 2) and requests == 0:
            status["disabled"] = True  # refused on the first request again: LinkedIn rejects scripted access, stop trying
            status["last_result"] = "switched off: LinkedIn refused scripted access twice"
        log(f"   LinkedIn blocked us ({e}) after {requests} requests; pausing it for {pause_days} day(s). Other sources unaffected.")
    except Exception as e:  # network trouble etc.: keep what we have, don't count as a block
        status.update({"last_result": f"error ({type(e).__name__})"})
        log(f"   LinkedIn error: {e}")
    save()
    return leads


# Only spend detail requests on titles that might pass the cyber screen.
TITLE_HINT = re.compile(r"secur|cyber|soc\b|threat|vulnerab|incident|penetration|pentest|grc|identity|iam\b|detection|forensic|malware|appsec|red team", re.I)
