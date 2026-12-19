#!/usr/bin/env python3
"""huntr resume tailor: builds a one-page resume for one job posting.

It only ever uses what is in config/resume/master_resume.json (built from your resume and CV):
  1. Scores every project, bullet, skill and course against the posting.
  2. Picks the most relevant projects, puts them in the best order and trims to one page.
  3. Optionally asks Claude to rewrite the summary and bullets in the posting's language.
     Every rewritten line is checked: a line that adds a number, tool or skill that is not
     already in your master resume is thrown away and the original line is kept.
  4. Writes a .docx (same layout as your resume) and a report of what changed and why.

Usage:
  py tailor.py JOB_KEY [--no-ai]           (JOB_KEY from data/jobs.json, the portal passes it)
  py tailor.py --text posting.txt --company X --title Y [--no-ai]

Needs: pip install -r requirements.txt   (python-docx; anthropic for the rewrite step)
Claude credentials: "anthropic_api_key" in config/secrets.json, or ANTHROPIC_API_KEY, or `ant auth login`.
"""
import argparse
import copy
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RES_DIR = ROOT / "config" / "resume"
MASTER = RES_DIR / "master_resume.json"
TEMPLATE = RES_DIR / "template.docx"
ZONES = RES_DIR / "zones.json"
OUT_DIR = ROOT / "output" / "resumes"
MODEL = "claude-opus-5-5"

# ---------------------------------------------------------------- concepts
# One regex per concept, matched against both the posting and your resume text.
CONCEPTS = {
    "soc": r"\bsoc\b|security operations|alert|triage|monitor|\bsiem\b|splunk|sentinel|\bedr\b|\bxdr\b|log analysis|logs?\b|tier ?1|event",
    "ir": r"incident (response|handling|management)|\bdfir\b|containment|contain|respond|investigat|root cause|playbook|escalat",
    "forensics": r"forensic|evidence|chain of custody|autopsy|ftk|sleuth kit|disk imag|artifact|memory analysis",
    "network": r"network|tcp/?ip|packet|wireshark|tshark|pcap|firewall|vlan|segment|\bdns\b|\bacl\b|nmap|smtp|protocol|traffic",
    "zerotrust": r"zero trust|800-207|least privilege|microsegment",
    "detection": r"detection|detect|\bids\b|\bips\b|intrusion|anomal|false.?(positive|alarm)|recall",
    "threatintel": r"threat intel|cyber threat|mitre|att&ck|\bttps?\b|threat actor|adversar|\bioc|indicators of compromise|malware famil|threat landscape|atlas",
    "vuln": r"vulnerab|\bcve|cvss|\bkev\b|patch|exploit|remediat|misconfig|scann|nessus|qualys|tenable|hardening|attack surface",
    "risk": r"\brisk|threat model|prioriti|triage heuristic|impact",
    "grc": r"\bgrc\b|governance|compliance|audit|policy|policies|framework|regulat|nist|iso ?27001|soc ?2|hipaa|pci|sox|fedramp|control",
    "resilience": r"resilien|business continuity|disaster recovery|backup|\brto\b|\brpo\b|mttr|recovery",
    "cloud": r"\bcloud|\baws\b|amazon|azure|\bgcp\b|\brds\b|\bec2\b|\bs3\b|\bvpc\b|security group|boto3",
    "iac": r"terraform|infrastructure as code|\biac\b|cloudformation|ansible",
    "devsecops": r"devsecops|ci/?cd|github actions|pipeline|shift.left|checkov|static (scan|analysis)|\bsast\b|automat",
    "appsec": r"appsec|application security|web app|owasp|sql injection|cross-site|\bxss\b|secure (code|coding|sdlc)|code review|api security",
    "iam": r"identity|\biam\b|access (control|management)|authenticat|authori[sz]|\bmfa\b|phishing-resistant|privileged|permission",
    "crypto": r"cryptograph|encrypt|\bpki\b|\btls\b|\bkey (management|establishment|exchange)|aes|openssl|post-quantum|quantum|\bkem\b|hash",
    "ml": r"machine learning|\bml\b|model|classifier|scikit|pytorch|random forest|neural|logistic regression|data science",
    "ai": r"\bai\b|artificial intelligence|\bllm|large language|genai|generative|prompt",
    "privacy": r"privacy|\bpii\b|personally identifiable|\bdlp\b|data loss|data protection|sensitive data|redact",
    "wireless": r"wireless|802\.11|wi-?fi|\brf\b|radio|access point|deauth",
    "offensive": r"penetration|pen ?test|red team|offensive|attack (simulation|chain)|ethical hack|exploit|evasion|credential guess|hydra|bettercap|man-in-the-middle|\bmitm\b",
    "scripting": r"python|scripting|script|\bbash\b|powershell|automat",
    "data": r"data analy|statistic|pandas|dashboard|metric|reporting|quantitative|benchmark|measur",
    "database": r"database|\bsql\b|postgres|\brds\b|\bdbms\b",
    "helpdesk": r"help ?desk|service desk|technical support|troubleshoot|end.?user|endpoint|hardware|ticket|desktop support",
    "writing": r"report|documentation|document|technical writing|written|communicat|present|stakeholder",
    "engineering": r"\bc\+\+|software (develop|engineer)|implement|develop|build|built|architect|engineer",
    "linux": r"linux|kali|unix|command line",
    "ot": r"\bot\b|operational technology|\bics\b|scada|industrial",
    "research": r"research|paper|literature|publication",
}
NAMES = {"soc": "SOC / monitoring", "ir": "incident response", "forensics": "forensics", "network": "network security",
         "zerotrust": "zero trust", "detection": "detection", "threatintel": "threat intel / ATT&CK", "vuln": "vulnerabilities",
         "risk": "risk", "grc": "GRC / compliance", "resilience": "resilience / recovery", "cloud": "cloud (AWS)", "iac": "infrastructure as code",
         "devsecops": "automation / CI/CD", "appsec": "application security", "iam": "identity and access", "crypto": "cryptography",
         "ml": "machine learning", "ai": "AI", "privacy": "privacy / DLP", "wireless": "wireless", "offensive": "offensive testing",
         "scripting": "Python / scripting", "data": "data analysis", "database": "databases", "helpdesk": "IT support",
         "writing": "reporting / communication", "engineering": "building software", "linux": "Linux", "ot": "OT / ICS", "research": "research"}
CRX = {k: re.compile(v, re.I) for k, v in CONCEPTS.items()}
# Concepts that are everywhere in security postings get less say than specific ones.
GENERIC = {"engineering": 0.3, "writing": 0.5, "network": 0.8, "risk": 0.7, "grc": 0.8, "data": 0.6, "scripting": 0.8, "soc": 0.9}
WORD = re.compile(r"[a-z][a-z0-9+#./-]{2,}")
STOP = set("security cyber cybersecurity information systems system analysis analyst engineer the and for with that this from your you are our will have has not but all any can was were their they them its into per via who what when where how than then also such use used using able work working team teams role job new other more most well across including include includes within over under about must should may".split())


def concept_hits(text):
    return {k: len(r.findall(text)) for k, r in CRX.items() if r.search(text)}


def job_weights(title, desc):
    """Concept -> weight from the posting. The title counts three times."""
    hits = concept_hits(desc)
    for k in concept_hits(title):
        hits[k] = hits.get(k, 0) + 3
    return {k: math.log1p(n) * GENERIC.get(k, 1.0) for k, n in hits.items()}


def words(text):
    return {w.strip("./-") for w in WORD.findall(text.lower())} - STOP


def score_text(text, weights, jwords, tags=()):
    c = set(concept_hits(text)) | set(tags)
    s = sum(weights.get(k, 0) for k in c)
    s += 0.15 * len(words(text) & jwords)          # literal word overlap as a tie-breaker
    return round(s, 2)


# ---------------------------------------------------------------- job loading
def load_job(key):
    jobs = json.loads((ROOT / "data" / "jobs.json").read_text(encoding="utf-8"))["jobs"]
    job = next((j for j in jobs if j["key"] == key), None)
    if not job:
        raise SystemExit(f"No job with key {key} in data/jobs.json. Run a scan first.")
    return job


def job_description(job):
    """Full posting text: saved by the scan, else fetched from the employer's board, else the snippet."""
    p = ROOT / "data" / "descriptions.json"
    if p.exists():
        d = json.loads(p.read_text(encoding="utf-8")).get(job["key"])
        if d:
            return d, "saved by the last scan"
    try:
        d = fetch_live(job)
        if d:
            return d, "fetched from the employer's job board"
    except Exception as e:  # network trouble just means we fall back
        print(f"Could not fetch the full posting ({e}); using the snippet.", file=sys.stderr)
    return f"{job.get('snippet') or ''}\nSkills: {', '.join(job.get('skills') or [])}", "short snippet only"


def fetch_live(job):
    import html as h
    key = job["key"]
    def get(u):
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "huntr-resume-tailor/0.1"}), timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))
    strip = lambda s: re.sub(r"\n{3,}", "\n\n", re.sub(r"<[^>]+>", "\n", h.unescape(h.unescape(s or "")))).strip()
    m = re.match(r"(greenhouse|lever|ashby):([^:]+):(.+)$", key)
    if not m:
        return None
    src, slug, jid = m.groups()
    if src == "greenhouse":
        return strip(get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{jid}").get("content"))
    if src == "lever":
        d = get(f"https://api.lever.co/v0/postings/{slug}/{jid}")
        return "\n".join([d.get("descriptionPlain") or ""] + [f"{l.get('text','')}\n{strip(l.get('content'))}" for l in d.get("lists") or []])
    if src == "ashby":
        for j in get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}").get("jobs", []):
            if j.get("id") == jid:
                return j.get("descriptionPlain") or strip(j.get("descriptionHtml"))
    return None


# ---------------------------------------------------------------- selection
CHARS_PER_LINE = {"bullet": 128, "body": 140}   # Calibri 9.5pt on this template, measured
SECTION_LINES = 1.6                              # a section heading with its rule and spacing


def est_lines(text, kind="bullet"):
    return max(1, math.ceil(len(text) / CHARS_PER_LINE[kind]))


def all_text(item):
    return " ".join([item.get("title", ""), item.get("org", ""), item.get("role", "")]
                    + [b["text"] + " " + b.get("alt", "") for b in item.get("bullets", [])])


def plan(master, title, desc, line_budget=None, curated=None):
    """Decide what goes on the page. Pure selection and ordering: no wording changes."""
    W = job_weights(title, desc)
    JW = words(title + " " + desc)
    why = {}
    TAGS = master.get("item_tags", {})
    item_score = lambda it: score_text(it, W, JW, TAGS.get(it, []))

    # projects: score = best bullets + tags, ordered high to low
    projects = []
    for p in master["projects"]:
        bs = [dict(b, score=round(score_text(b["text"] + " " + b.get("alt", ""), W, JW) / math.sqrt(est_lines(b["text"])), 2))
              for b in p["bullets"]]
        head = score_text(p["title"], W, JW, p.get("tags", []))
        top = sorted((b["score"] for b in bs), reverse=True)[:3]
        s = round(head + sum(top) / max(1, len(top)), 2)
        projects.append(dict(p, bullets=bs, score=s))
        why[p["id"]] = sorted({k for k in (set(p.get("tags", [])) | set(concept_hits(all_text(p)))) if W.get(k, 0) > 0},
                              key=lambda k: -W[k])
    projects.sort(key=lambda p: -p["score"])

    exp = []
    for e in master["experience"]:
        bs = [dict(b, score=score_text(b["text"], W, JW)) for b in e["bullets"]]
        keep = sorted(bs, key=lambda b: (not b.get("always"), -b["score"]))[: e.get("max_bullets", 3)]
        keep_ids = {b["id"] for b in keep}
        exp.append(dict(e, bullets=[b for b in bs if b["id"] in keep_ids]))   # keep resume order

    # skills: relevant items first, keep each line to its max
    skills = []
    for g in master["skills"]:
        items = sorted(g["items"], key=lambda it: -item_score(it))
        gs = sum(item_score(it) for it in items[: g.get("max", 8)])
        if g.get("optional") and W.get("cloud", 0) + W.get("iac", 0) + W.get("devsecops", 0) < 2.5:
            continue
        skills.append({"label": g["label"], "items": items[: g.get("max", 8)], "score": round(gs, 2)})
    first = skills[0]                       # "Security domains" stays on top, the rest by relevance
    skills = [first] + sorted(skills[1:], key=lambda g: -g["score"])
    # drop "Docker" etc. from Tools when the Cloud and DevOps line already shows it
    seen = set()
    for g in skills:
        g["items"] = [i for i in g["items"] if i.lower() not in seen]
        seen |= {i.lower() for i in g["items"]}

    edu = []
    for ed in master["education"]:
        cs = sorted(ed["courses"], key=lambda c: -item_score(c))[: ed.get("show_courses", 0)]
        edu.append(dict(ed, courses=cs))

    certs = sorted(master["certifications"], key=lambda c: -sum(W.get(t, 0) for t in c.get("tags", [])))
    certs = [c for c in certs if not c["text"].startswith("AWS") or W.get("cloud", 0) > 0.5]

    # page budget: take the top projects, then trim the least relevant bullets until it fits
    fixed = (3 + SECTION_LINES * 5 + sum(1 + (1 if e["courses"] else 0) for e in edu)
             + sum(est_lines(f"{g['label']}: {', '.join(g['items'])}", "body") for g in skills)
             + sum(1 + sum(est_lines(b["text"]) for b in e["bullets"]) for e in exp) + 3)
    budget = (line_budget or 64) - fixed
    chosen = []
    if curated:   # a ready-made zone resume: projects and bullets were picked by hand
        byid = {p["id"]: p for p in projects}
        for pid, bids in curated.items():
            chosen.append(dict(byid[pid], bullets=[b for b in byid[pid]["bullets"] if b["id"] in bids]))
    for p in ([] if curated else projects[:4]):
        bs = sorted(p["bullets"], key=lambda b: -b["score"])[:3]
        chosen.append(dict(p, bullets=bs))
    cost = lambda: sum(1 + sum(est_lines(b["text"]) for b in p["bullets"]) for p in chosen)
    while cost() > budget:
        # drop the bullet with the least relevance per line, never a project's last bullet
        cands = [(b["score"] / est_lines(b["text"]) - 0.01 * i, pi, b) for pi, p in enumerate(chosen) if len(p["bullets"]) > 1
                 for i, b in enumerate(p["bullets"])]
        if cands:
            _, pi, b = min(cands, key=lambda c: c[0])
            chosen[pi]["bullets"].remove(b)
        elif len(chosen) > 3:
            chosen.pop()
        else:
            break
    for p in chosen:   # bullets back in their natural order
        order = {b["id"]: i for i, b in enumerate(next(x for x in projects if x["id"] == p["id"])["bullets"])}
        p["bullets"].sort(key=lambda b: order[b["id"]])
    budget -= cost()
    return {"weights": W, "projects": chosen, "ranked": projects, "experience": exp, "skills": skills,
            "education": edu, "certs": certs, "why": why, "budget_left": round(budget, 1)}


def clean_title(title):
    """'SOC Support Specialist- Pacific Time Zone' -> 'SOC Support Specialist'; drops levels like II."""
    t = re.split(r"\s+[-–—|/]\s+|[-–—]\s+|\s*[\(\[|]|,\s*(?=(remote|hybrid|on-?site|\w+,? [A-Z]{2}\b))", title)[0]
    t = re.sub(r"\s+(I{1,3}|IV|[1-3])$", "", t.strip())
    t = re.sub(r"^(junior|jr\.?|entry[- ]level)\s+", "", t, flags=re.I)
    return t.strip() or title


def deterministic_summary(master, title, company, W):
    """Summary from facts only: degree + target role named after the posting + top matching strengths."""
    strengths = {
        "forensics": "digital forensics", "ir": "incident response", "soc": "log and alert analysis",
        "network": "network security and segmentation", "threatintel": "threat intelligence (MITRE ATT&CK)",
        "vuln": "vulnerability prioritization", "grc": "risk assessment against NIST frameworks",
        "resilience": "cyber resilience planning", "cloud": "AWS cloud database security testing",
        "devsecops": "security automation in CI/CD", "ml": "machine learning for security",
        "ai": "AI security", "crypto": "applied and post-quantum cryptography", "wireless": "wireless security",
        "offensive": "hands-on attack simulation", "privacy": "data privacy", "appsec": "web application security",
        "detection": "intrusion detection", "iam": "access control",
    }
    top = [strengths[k] for k, _ in sorted(W.items(), key=lambda kv: -kv[1]) if k in strengths][:4]
    role = clean_title(title)
    s = (f"Cybersecurity M.S. candidate at Purdue Indianapolis (transferred from NYU), graduating May 2027 "
         f"and seeking a new-grad {role} role starting summer 2027.")
    if top:
        s += " Hands-on project experience in " + (", ".join(top[:-1]) + ", and " + top[-1] if len(top) > 1 else top[0]) + "."
    return s


# ---------------------------------------------------------------- Claude rewrite
SYSTEM = """You tailor a cybersecurity new-grad resume to one job posting.

Hard rules (a line that breaks one is discarded automatically):
- Use only facts in SOURCE. Never add a tool, technology, certification, number, metric, employer, scope or outcome that SOURCE does not state for that same item.
- You may rephrase, reorder clauses, lead with the part that matters most for this posting, drop less relevant detail, and use the posting's vocabulary where it means the same thing as the source (for example "log analysis" for analysing a packet capture is fine; "Splunk" is not unless SOURCE says Splunk).
- Keep every number exactly as written in SOURCE.
- Do not claim the candidate has done the job's duties; describe what the source item says was done.
- Each bullet must stay under its max_chars. Start bullets with a strong past-tense verb (present tense for the current job).
- Summary: two sentences, under 330 characters, first person implied (no "I"). It must mention the M.S. at Purdue, graduating May 2027, and name the target role in the posting's terms, then the 3 or 4 most relevant strengths drawn from SOURCE.
- If a bullet is already a good fit, return it unchanged."""

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "bullets": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "text": {"type": "string"}}, "required": ["id", "text"], "additionalProperties": False}},
    },
    "required": ["summary", "bullets"], "additionalProperties": False,
}


def claude_client():
    try:
        import anthropic
    except ImportError:
        return None, "the anthropic package is not installed (pip install -r requirements.txt)"
    key = None
    sp = ROOT / "config" / "secrets.json"
    if sp.exists():
        try:
            key = json.loads(sp.read_text(encoding="utf-8")).get("anthropic_api_key")
        except ValueError:
            pass
    try:
        return (anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()), None
    except Exception as e:  # no credentials anywhere
        return None, f"no Claude credentials ({e.__class__.__name__})"


def ai_available():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sp = ROOT / "config" / "secrets.json"
        has = False
        if sp.exists():
            try:
                has = bool(json.loads(sp.read_text(encoding="utf-8")).get("anthropic_api_key"))
            except ValueError:
                pass
        if not has and not (Path.home() / ".config" / "anthropic").exists():
            return False
    try:
        import anthropic  # noqa: F401
        return True
    except ImportError:
        return False


def rewrite_with_claude(p, master, title, company, desc):
    client, err = claude_client()
    if not client:
        return None, err
    items = []
    for e in p["experience"]:
        src = next(x for x in master["experience"] if x["id"] == e["id"])
        items.append({"section": "experience", "heading": f"{e['org']}: {e['role']}",
                      "bullets": [{"id": b["id"], "source": b["text"], "source_long": b.get("alt", ""),
                                   "max_chars": max(len(b["text"]), 250)} for b in e["bullets"]],
                      "other_facts_for_this_item": [b["text"] for b in src["bullets"] if b["id"] not in {x["id"] for x in e["bullets"]}]})
    for pr in p["projects"]:
        src = next(x for x in master["projects"] if x["id"] == pr["id"])
        items.append({"section": "project", "heading": f"{pr['title']} ({pr['context']})",
                      "bullets": [{"id": b["id"], "source": b["text"], "source_long": b.get("alt", ""),
                                   "max_chars": min(len(b["text"]) + 20, 260)} for b in pr["bullets"]],
                      "other_facts_for_this_item": [b["text"] for b in src["bullets"] if b["id"] not in {x["id"] for x in pr["bullets"]}]})
    source = {"facts": master["facts"], "current_summaries": master["summaries"],
              "skills": [g["items"] for g in master["skills"]], "items": items}
    user = (f"JOB POSTING\nTitle: {title}\nCompany: {company}\n\n{desc[:12000]}\n\n"
            f"SOURCE (the only facts you may use)\n{json.dumps(source, ensure_ascii=False, indent=1)}\n\n"
            "Return the summary and one entry per bullet id in SOURCE.items (same ids).")
    try:
        r = client.beta.messages.create(
            model=MODEL, max_tokens=16000, system=SYSTEM,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )
    except Exception as e:
        return None, f"Claude request failed: {e.__class__.__name__}: {str(e)[:200]}"
    if r.stop_reason == "refusal":
        return None, "Claude declined this request; kept the original wording"
    if r.stop_reason == "max_tokens":
        return None, "Claude's answer was cut off; kept the original wording"
    text = next((b.text for b in r.content if b.type == "text"), "")
    try:
        return json.loads(text), None
    except ValueError:
        return None, "Claude returned something that was not JSON; kept the original wording"


# ---------------------------------------------------------------- fact guard
NUM = re.compile(r"\d+(?:[.,]\d+)*")
TERM = re.compile(r"\b(?:[A-Z][A-Za-z0-9+#./&-]*[A-Z0-9][A-Za-z0-9+#./&-]*|[A-Z][a-z]+[A-Z][A-Za-z]*|[A-Za-z]+\d[A-Za-z0-9]*)\b")
SKILL_WORDS = re.compile(r"\b(splunk|sentinel|qradar|crowdstrike|sentinelone|defender|elastic|chronicle|zeek|suricata|snort|burp|metasploit|okta|entra|cyberark|sailpoint|tenable|nessus|qualys|wiz|soar|kql|spl|powershell|java|javascript|go|rust|kubernetes|azure|gcp|ansible|cloudformation|jira|servicenow|active directory|cissp|oscp|cysa|gsec|gcih|ccna|ceh|network\+|sox|hipaa|pci|fedramp|iso ?27001|soc ?2|yara|sigma|volatility|ghidra|ida)\b", re.I)


def norm(s):
    return re.sub(r"\s+", " ", s.replace("’", "'").replace("–", "-").replace("—", "-")).lower()


def guard(new, sources, corpus):
    """Return a list of problems; empty means the line only uses facts it is allowed to use."""
    problems = []
    src = norm(" ".join(sources))
    src_nums = set(NUM.findall(src))
    for n in NUM.findall(new):
        if n not in src_nums and n.replace(",", "") not in {x.replace(",", "") for x in src_nums}:
            problems.append(f"number {n} is not in the source line")
    c = norm(corpus)
    for t in set(TERM.findall(new)):
        if norm(t) not in c and not all(norm(x) in c for x in re.split(r"[-/]", t) if len(x) > 1):
            problems.append(f"'{t}' does not appear anywhere in your master resume")
    for m in SKILL_WORDS.finditer(new):
        if norm(m.group(0)) not in c:
            problems.append(f"skill '{m.group(0)}' is not in your master resume")
    return sorted(set(problems))


def apply_rewrite(p, master, ai, max_lines_growth=0):
    corpus = json.dumps(master, ensure_ascii=False)
    changes, rejected = [], []
    by_id = {b["id"]: b["text"].strip() for b in ai.get("bullets", []) if b.get("text")}
    for sec in p["experience"] + p["projects"]:
        src_item = next(x for x in master["experience"] + master["projects"] if x["id"] == sec["id"])
        item_sources = [b["text"] + " " + b.get("alt", "") for b in src_item["bullets"]] + [src_item.get("title", ""), src_item.get("org", "")]
        for b in sec["bullets"]:
            new = by_id.get(b["id"])
            if not new or new == b["text"]:
                continue
            probs = guard(new, item_sources, corpus)
            if est_lines(new) > est_lines(b["text"]) + max_lines_growth:
                probs.append("longer than the original by a full line")
            if probs:
                rejected.append({"id": b["id"], "proposed": new, "kept": b["text"], "why": probs})
            else:
                changes.append({"id": b["id"], "before": b["text"], "after": new})
                b["text"] = new
    return changes, rejected


# ---------------------------------------------------------------- .docx output
def build_docx(p, summary, out_path):
    from docx import Document
    doc = Document(str(TEMPLATE))
    body = doc.element.body
    paras = list(doc.paragraphs)
    find = lambda pred: next(x for x in paras if pred(x))
    name_p, contact_p = paras[0], paras[1]
    ex = {
        "summary": paras[2],
        "heading": find(lambda x: x.text.strip() == "EDUCATION"),
        "entry": find(lambda x: x.text.startswith("Purdue University —")),
        "label": find(lambda x: x.text.startswith("Relevant coursework")),
        "plain": find(lambda x: x.text.startswith("Applied Cryptography")),
        "bullet": find(lambda x: x.style.name == "List Paragraph"),
    }
    ex = {k: copy.deepcopy(v._p) for k, v in ex.items()}
    sect = body.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}sectPr")
    for el in list(body):
        if el is not name_p._p and el is not contact_p._p and el is not sect:
            body.remove(el)

    from docx.oxml.ns import qn
    W = lambda t: qn("w:" + t)

    def rpr_of(p_el, which):
        runs = p_el.findall(W("r"))
        for r in runs:
            rp = r.find(W("rPr"))
            b = rp is not None and rp.find(W("b")) is not None
            i = rp is not None and rp.find(W("i")) is not None
            if (which == "bold" and b) or (which == "italic" and i) or (which == "plain" and not b and not i):
                return copy.deepcopy(rp) if rp is not None else None
        return None

    def make(kind, parts):
        """parts: list of (text, style) with style in plain/bold/italic; a leading tab is kept as a tab."""
        p_el = copy.deepcopy(ex[kind])
        for child in list(p_el):
            if child.tag != W("pPr"):
                p_el.remove(child)
        for text, style in parts:
            r = p_el.makeelement(W("r"), {})
            rp = rpr_of(ex[kind], style)
            if rp is None and style != "plain":
                rp = r.makeelement(W("rPr"), {})
                rp.append(rp.makeelement(W("b" if style == "bold" else "i"), {}))
            if rp is not None:
                r.append(rp)
            if text.startswith("\t"):
                r.append(r.makeelement(W("tab"), {}))
                text = text[1:]
            t = r.makeelement(W("t"), {qn("xml:space"): "preserve"})
            t.text = text
            r.append(t)
            p_el.append(r)
        sect.addprevious(p_el)

    make("summary", [(summary, "plain")])
    make("heading", [("EDUCATION", "bold")])
    for i, ed in enumerate(p["education"]):
        make("entry", [(ed["school"], "bold"), (f" — {ed['degree']}", "plain"), ("\t" + ed["date"], "italic")])
        if ed["courses"]:
            if ed.get("courses_label"):
                make("label", [(ed["courses_label"], "bold"), (", ".join(ed["courses"]), "plain")])
            else:
                make("plain", [(", ".join(ed["courses"]) + ".", "plain")])
    make("heading", [("TECHNICAL SKILLS", "bold")])
    for g in p["skills"]:
        make("label", [(g["label"] + ": ", "bold"), (", ".join(g["items"]), "plain")])
    make("heading", [("SECURITY PROJECTS", "bold")])
    for pr in p["projects"]:
        make("entry", [(pr["title"], "bold"), ("\t" + pr["context"], "italic")])
        for b in pr["bullets"]:
            make("bullet", [(b["text"], "plain")])
    make("heading", [("EXPERIENCE", "bold")])
    for e in p["experience"]:
        make("entry", [(e["org"], "bold"), (f" — {e['role']}", "plain"), ("\t" + e["date"], "italic")])
        for b in e["bullets"]:
            make("bullet", [(b["text"], "plain")])
    make("heading", [("CERTIFICATIONS AND INTERESTS", "bold")])
    make("label", [("Certification: ", "bold"), ("; ".join(c["text"] for c in p["certs"]), "plain")])
    make("label", [("Activities: ", "bold"), (", ".join(p["activities"]), "plain")])
    make("label", [("Languages: ", "bold"), (", ".join(p["languages"]), "plain")])
    doc.save(str(out_path))


def find_soffice():
    for c in [shutil.which("soffice"), shutil.which("libreoffice"),
              r"C:\Program Files\LibreOffice\program\soffice.exe", r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"]:
        if c and Path(c).exists():
            return c
    return None


def to_pdf(docx_path):
    """PDF via LibreOffice (if installed) or Microsoft Word (Windows). Returns (pdf_path, pages) or (None, None)."""
    out = docx_path.with_suffix(".pdf")
    so = find_soffice()
    try:
        if so:
            subprocess.run([so, "--headless", "--convert-to", "pdf", "--outdir", str(docx_path.parent), str(docx_path)],
                           capture_output=True, timeout=120)
        elif os.name == "nt":
            ps = (f"$w=New-Object -ComObject Word.Application;$w.Visible=$false;"
                  f"$d=$w.Documents.Open('{docx_path}');$d.SaveAs([ref]'{out}',[ref]17);$d.Close();$w.Quit()")
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=120)
    except Exception:
        return None, None
    if not out.exists():
        return None, None
    try:
        import pypdf
        pages = len(pypdf.PdfReader(str(out)).pages)
    except Exception:
        pages = len(re.findall(rb"/Type\s*/Page[^s]", out.read_bytes())) or None
    return out, pages


# ---------------------------------------------------------------- ready-made zone wording
def load_zones():
    return {k: v for k, v in json.loads(ZONES.read_text(encoding="utf-8")).items() if not k.startswith("_")} if ZONES.exists() else {}


def zone_for(title, desc):
    """Best portal zone for a posting typed in by hand (jobs from the scan already carry one)."""
    zones = json.loads((ROOT / "config" / "profile.json").read_text(encoding="utf-8"))["zones"]
    text = f"{title} {title} {title}\n{desc}"
    best = max(zones, key=lambda z: len(re.findall(zones[z], text, re.I)))
    return best if re.search(zones[best], text, re.I) else "General Security"


def zone_wording(zone, role):
    z = load_zones().get(zone) or load_zones().get("General Security")
    if not z:
        return None
    return {"summary": z["summary"].replace("{role}", role),
            "bullets": [{"id": k, "text": v} for k, v in z.get("rewrites", {}).items()]}


def zone_resume_path(zone):
    return OUT_DIR / "zones" / f"Rangari_Amey_{slug(zone)}.docx"


def build_zone(zone, force=False, log=lambda *a: print(*a, file=sys.stderr)):
    """Ready-made one-page resume for a zone. Rebuilt only when the master resume or zones.json changed."""
    z = load_zones()[zone]
    out = zone_resume_path(zone)
    rep_p = out.with_suffix(".json")
    newest = max(MASTER.stat().st_mtime, ZONES.stat().st_mtime, TEMPLATE.stat().st_mtime, Path(__file__).stat().st_mtime)
    if not force and rep_p.exists() and out.exists() and out.stat().st_mtime > newest:
        return json.loads(rep_p.read_text(encoding="utf-8"))
    # ordering text for skills and courses: the zone's own wording
    desc = " ".join([zone, z["role"], z["summary"]] + list(z.get("rewrites", {}).values()))
    return tailor(z["role"], zone, desc, use_ai=False, desc_source="ready-made zone resume", zone=zone,
                  curated=z["projects"], out=out, log=log)


# ---------------------------------------------------------------- main entry
def slug(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")[:40]


def tailor(title, company, desc, use_ai=True, job_key=None, desc_source="given", log=lambda *a: print(*a, file=sys.stderr),
           zone=None, curated=None, out=None):
    if not MASTER.exists() or not TEMPLATE.exists():
        raise SystemExit("Missing config/resume/master_resume.json or template.docx (see README, Resume tailor).")
    master = json.loads(MASTER.read_text(encoding="utf-8"))
    budget = 64
    ai, ai_note, wording = None, None, None
    for attempt in range(4):
        p = plan(master, title, desc, line_budget=budget, curated=curated)
        p["activities"], p["languages"] = master["activities"], master["languages"]
        summary = deterministic_summary(master, title, company, p["weights"])
        changes, rejected = [], []
        if attempt == 0:
            if use_ai:
                log("Asking Claude to rewrite the summary and bullets ...")
                ai, ai_note = rewrite_with_claude(p, master, title, company, desc)
                wording = "Claude" if ai else None
            if not ai:   # no key, or Claude failed: use the ready-made wording for this zone
                zone = zone or zone_for(title, desc)
                ai = zone_wording(zone, title if curated else clean_title(title))
                wording = f"ready-made {zone} wording" if ai else None
        if ai:
            changes, rejected = apply_rewrite(p, master, ai)
            probs = guard(ai.get("summary", ""), [json.dumps(master, ensure_ascii=False), title, company],
                          json.dumps(master, ensure_ascii=False) + " " + title + " " + company)
            if ai.get("summary") and not probs and len(ai["summary"]) <= 420:
                changes.insert(0, {"id": "summary", "before": summary, "after": ai["summary"]})
                summary = ai["summary"]
            elif ai.get("summary"):
                rejected.insert(0, {"id": "summary", "proposed": ai["summary"], "kept": summary,
                                    "why": probs or ["longer than 420 characters"]})
        if out is None:
            out = OUT_DIR / f"Rangari_Amey_{slug(company)}_{slug(title)}.docx"
        out.parent.mkdir(parents=True, exist_ok=True)
        build_docx(p, summary, out)
        pdf, pages = to_pdf(out)
        if pages is None or pages <= 1:
            break
        log(f"Came out at {pages} pages, trimming ...")
        budget -= 3
    report = {
        "job": {"key": job_key, "title": title, "company": company, "description_source": desc_source},
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "docx": str(out.relative_to(ROOT)).replace("\\", "/"),
        "pdf": str(pdf.relative_to(ROOT)).replace("\\", "/") if pdf else None,
        "pages": pages,
        "ai": {"requested": use_ai, "used": bool(use_ai and not ai_note), "note": ai_note},
        "zone": zone, "wording": wording or "your original wording",
        "zone_resume": str(zone_resume_path(zone).relative_to(ROOT)).replace("\\", "/") if zone and zone in load_zones() else None,
        "posting_focus": [NAMES[k] for k, _ in sorted(p["weights"].items(), key=lambda kv: -kv[1])][:8],
        "projects_used": [{"title": x["title"], "score": x["score"], "matches": [NAMES[k] for k in p["why"][x["id"]][:5]]} for x in p["projects"]],
        "projects_left_out": [{"title": x["title"], "score": x["score"]} for x in p["ranked"] if x["id"] not in {y["id"] for y in p["projects"]}],
        "skills_order": [g["label"] for g in p["skills"]],
        "coursework": p["education"][0]["courses"],
        "summary": summary,
        "changes": changes,
        "rejected_rewrites": rejected,
    }
    out.with_suffix(".json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("key", nargs="?", help="job key from data/jobs.json")
    ap.add_argument("--text", help="file with the posting text (instead of a key)")
    ap.add_argument("--title", default="Security Analyst")
    ap.add_argument("--company", default="Company")
    ap.add_argument("--no-ai", action="store_true", help="don't call Claude (ready-made zone wording is used instead)")
    ap.add_argument("--zones", action="store_true", help="build the ready-made resume for every zone")
    a = ap.parse_args()
    if a.zones:
        for z in load_zones():
            r = build_zone(z, force=True)
            print(f"{z}: {r['docx']} ({r['pages'] or '?'} page) rejected={len(r['rejected_rewrites'])}")
        return
    if a.key:
        job = load_job(a.key)
        desc, src = job_description(job)
        r = tailor(job["title"], job["company"], desc, not a.no_ai, job["key"], src, zone=job.get("zone"))
    elif a.text:
        r = tailor(a.title, a.company, Path(a.text).read_text(encoding="utf-8"), not a.no_ai, None, "file")
    else:
        ap.error("give a job key or --text FILE")
    print(json.dumps({k: r[k] for k in ("docx", "pdf", "pages", "ai", "projects_used", "rejected_rewrites")}, indent=1))


if __name__ == "__main__":
    main()
