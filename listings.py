"""Read public vacancy IDs and publish a small, application-free JSON feed."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html import unescape
from http.client import HTTPException
import json
from pathlib import Path
import re
import sys
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from boards import BOARDS, PUBLIC_API

FEED = Path("text_storage/listings.json")
SOURCES = dict(BOARDS)
ENDPOINTS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}",
    "lever": "https://api.lever.co/v0/postings/{}?mode=json",
}
UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", re.I)
ROLE = re.compile(
    r"engineer|developer|researcher|scientist|trader|trading|quantitative|\bquant\b|"
    r"software|infrastructure|inference|designer|platform|backend|frontend|full[ -]?stack|"
    r"machine learning|\bswe\b|\bintern(?:ship)?\b|\bco[- ]?op\b|"
    r"\b(?:new|university|recent|fresh)[ -]grad(?:uate)?\b|\bgraduate (?:program|analyst|trainee)",
    re.I,
)
NOISE = re.compile(
    r"cookie|privacy|copyright|sign in|log in|certificate|err_cert|accept all|equal opportunity|"
    r"all rights|^students (?:and|&) new|^internships?$|^new grad(?:uate)?s?$", re.I,
)


def is_role(line: str) -> bool:
    return (6 <= len(line) <= 180 and len(line.split()) >= 2 and
            sum(c.isalpha() for c in line) >= len(line) * 0.4 and
            not NOISE.search(line) and bool(ROLE.search(line)))


def clean(value) -> str:
    if not isinstance(value, str):
        return ""
    text = " ".join(unescape(value).split())
    return "" if re.search(r"[<>@\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]|https?://", text, re.I) else text[:180]


def posting_url(provider: str, slug: str, job_id: str) -> str | None:
    # Construct links from local board names and validated posting IDs only.
    # A provider-supplied redirect URL, signature or private query cannot leak.
    if provider == "greenhouse" and re.fullmatch(r"[0-9]{4,16}", job_id):
        if slug == "janestreet":
            return f"https://www.janestreet.com/join-jane-street/apply/{job_id}/"
        return f"https://job-boards.greenhouse.io/{slug}/jobs/{job_id}"
    if provider == "ashby" and UUID.fullmatch(job_id):
        return f"https://jobs.ashbyhq.com/{slug}/{job_id}"
    if provider == "lever" and UUID.fullmatch(job_id):
        return f"https://jobs.lever.co/{slug}/{job_id}"
    return None


def listing(company, role, url, location=""):
    job = {"company": company, "board": SOURCES[company], "role": role, "url": url}
    if location:
        job["location"] = location
    return job


def employment_label(provider, row, role):
    # Some boards publish identical titles for internship, graduate and
    # experienced positions. Use explicit metadata, never infer from the ID.
    if provider == "greenhouse":
        kind = next((entry.get("value") for entry in row.get("metadata") or []
                     if isinstance(entry, dict) and entry.get("name") == "Employment Type"), "")
    elif provider == "lever":
        kind = (row.get("categories") or {}).get("commitment")
    else:
        kind = row.get("employmentType")
    kind = clean(kind)
    if re.search(r"\bintern(?:ship)?\b", kind, re.I) and not re.search(r"\bintern(?:ship)?\b", role, re.I):
        return role + " - " + ("Summer Internship" if kind == "Summer Internship" else "Internship")
    if re.search(r"\bnew[ -]?grad(?:uate)?\b", kind, re.I) and not re.search(r"\bgrad(?:uate)?\b", role, re.I):
        return role + " - New Grad"
    if kind == "Full-Time: Experienced" and "experienced" not in role.lower():
        return role + " - Experienced"
    return role


def api_jobs(company: str, payload) -> list[dict]:
    provider, slug = PUBLIC_API[company].split(":")
    records = payload if provider == "lever" else payload["jobs"]
    if not isinstance(records, list):
        raise ValueError("Invalid listing response")
    jobs = []
    for row in records:
        if not isinstance(row, dict) or row.get("isListed") is False:
            continue
        role = clean(row.get("text" if provider == "lever" else "title"))
        if not role:
            continue
        role = employment_label(provider, row, role)
        if not is_role(role):
            continue
        location = row.get("location")
        if provider == "greenhouse":
            location = (location or {}).get("name")
        elif provider == "lever":
            location = (row.get("categories") or {}).get("location")
        elif provider == "ashby":
            others = [x.get("location") for x in row.get("secondaryLocations") or [] if isinstance(x, dict)]
            location = ", ".join(filter(None, map(clean, [location, *others])))
        job_id = str(row.get("id") or "")
        if provider == "ashby" and not job_id:
            job_id = urlsplit(row.get("jobUrl") or "").path.rstrip("/").split("/")[-1]
        url = posting_url(provider, slug, job_id)
        if url:
            jobs.append(listing(company, role, url, clean(location)))
    return jobs


def fetch_api(company: str) -> list[dict]:
    provider, slug = PUBLIC_API[company].split(":")
    req = Request(ENDPOINTS[provider].format(slug), headers={
        "User-Agent": "JustApply/1.0 (+https://github.com/Nimastic/JustApply)",
        "Accept": "application/json",
    })
    try:
        with urlopen(req, timeout=20) as response:
            return api_jobs(company, json.loads(response.read(32 * 1024 * 1024)))
    except (OSError, HTTPException, KeyError, ValueError, TypeError, AttributeError) as exc:
        print(f"{company}: public API unavailable ({exc})", file=sys.stderr)
        return []


def public_boards() -> dict[str, list[dict]]:
    with ThreadPoolExecutor(max_workers=3) as pool:
        return dict(zip(PUBLIC_API, pool.map(fetch_api, PUBLIC_API)))


def rendered_url(company: str, href: str) -> str | None:
    """Accept only direct posting paths on this board, never board/search links."""
    if not href or len(href) > 1500 or re.search(r"[\s\\@]|%40|%2f|%5c", href, re.I):
        return None
    source = urlsplit(SOURCES[company])
    try:
        target = urlsplit(urljoin(SOURCES[company], href))
    except ValueError:
        return None
    if target.scheme != "https" or target.netloc.removeprefix("www.") != source.netloc.removeprefix("www."):
        return None
    path = target.path.rstrip("/")
    if source.path.rstrip("/") == path or not re.fullmatch(r"/[A-Za-z0-9._/-]+", path):
        return None
    if source.hostname == "www.janestreet.com":
        match = re.fullmatch(r"/join-jane-street/(?:apply|position)/(\d+)", path)
        return posting_url("greenhouse", "janestreet", match[1]) if match else None
    match = re.search(r"/(?:jobs?|careers?|positions?|opportunities|openings?|jobs?[-_]details?|"
                      r"vacancies|apply|open-roles?|roles?|recruiting)/(.+)", path, re.I)
    if not match or not (re.search(r"\d{4}", match[1]) or is_role(path.split("/")[-1].replace("-", " "))):
        return None
    if re.search(r"/(?:search|redirect|login|logout|auth|sign-in|register|unsubscribe|"
                 r"token|session|secret|private|reset|invite|password|confirm|verify|\.{1,2})(?:/|$)", path, re.I):
        return None
    return target._replace(query="", fragment="").geturl()


def rendered_jobs(company: str, soup) -> list[dict]:
    result = {}
    for link in soup.select("a[href]"):
        url = rendered_url(company, link["href"])
        if not url:
            continue
        labels = [*link.stripped_strings, link.get_text(" ", strip=True), link.get("aria-label")]
        role = next((text for text in map(clean, labels) if is_role(text)), "")
        if role:
            source = "Jane Street" if company.startswith("Jane Street ") else company
            result[url] = listing(source, role, url)
    return list(result.values())


def snapshot(results: dict[str, list[dict]], previous=(), now=None) -> dict:
    moment = now or datetime.now(timezone.utc)
    stamp = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    before = {job["url"]: job for job in previous}
    active = {}
    for jobs in results.values():
        for job in jobs:
            url = job["url"]
            first_seen = before.get(url, {}).get("firstSeen", stamp)
            active.setdefault(url, {**job, "firstSeen": first_seen, "lastSeen": stamp})
    # Only a nonempty structured response is authoritative. A browser may have
    # returned one page, a login screen or a transient error. Keep the genuine
    # lastSeen timestamp so consumers can skip old records in the meantime.
    for url, job in before.items():
        name = job["company"]
        if url in active or name not in SOURCES or (name in PUBLIC_API and results.get(name)):
            continue
        grace = 2 if results.get(name) else 7
        if job["lastSeen"] > (moment - timedelta(days=grace)).strftime("%Y-%m-%dT%H:%M:%SZ"):
            active[url] = job
    return {"version": 1, "generatedAt": stamp, "jobs": [active[k] for k in sorted(active)]}


def write_feed(data: dict):
    FEED.parent.mkdir(parents=True, exist_ok=True)
    temporary = FEED.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf8")
    temporary.replace(FEED)
