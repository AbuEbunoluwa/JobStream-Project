import os
import time
import hashlib
import datetime
import requests
import yaml

from dotenv import load_dotenv
load_dotenv()

from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from googleapiclient.discovery import build
from google.oauth2.service_account import Credentials


# --- HTTP session with retries (shared across all scrapers) ---
def build_session():
    session = requests.Session()
    retries = Retry(
        total=3,
        backoff_factor=1.5,  # waits 1.5s, 3s, 4.5s between retries
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "POST"],
    )
    adapter = HTTPAdapter(max_retries=retries)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


SESSION = build_session()


# --- Google Sheets client ---
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
SPREADSHEET_ID = os.environ.get("JOB_SHEET_ID")
SHEET_APPEND_RANGE = "Jobs!A2:H"  # bounded range avoids ambiguous append behavior


def get_sheets_service():
    creds = Credentials.from_service_account_file(
        os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"),
        scopes=SCOPES,
    )
    return build("sheets", "v4", credentials=creds)


def read_existing_jobs():
    service = get_sheets_service()
    result = service.spreadsheets().values().get(
        spreadsheetId=SPREADSHEET_ID,
        range="Jobs!A2:H"
    ).execute()
    values = result.get("values", [])
    existing_hashes = set()
    for row in values:
        if len(row) >= 8:
            existing_hashes.add(row[7])
    return existing_hashes


def append_jobs(rows):
    if not rows:
        return
    service = get_sheets_service()
    body = {"values": rows}
    service.spreadsheets().values().append(
        spreadsheetId=SPREADSHEET_ID,
        range=SHEET_APPEND_RANGE,
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body=body
    ).execute()


# --- Filters ---
ROLE_KEYWORDS = [
    "devops", "site reliability", "sre", "platform engineer",
    "infrastructure engineer", "cloud engineer", "aws architect",
    "cloud architect", "systems engineer", "system engineer",
    "systems reliability", "automation engineer", "build engineer",
    "reliability engineer"
]

RECRUITER_TERMS = [
    "recruiting", "staffing", "agency", "talent partner",
    "search firm", "recruitment agency",
]

AGGREGATOR_DOMAINS = [
    "indeed.", "ziprecruiter.", "monster.", "glassdoor.", "jobcase.",
]

# Geo/remote classification terms.
# NOTE: these replace the old is_us_remote() function, which bundled
# "is this remote at all" and "is this US-tied" into a single boolean --
# that silently dropped internationally-open remote roles (e.g. "Remote
# (Worldwide)" or "Remote (Nigeria)") because they never matched a US token.
US_TERMS = ["united states", "usa", "u.s.", "us-based", "u.s.-based", "u.s.a"]
REMOTE_TERMS = ["remote", "distributed", "work from home", "wfh"]
INTL_REMOTE_TERMS = [
    "remote - worldwide", "remote (worldwide)", "work from anywhere",
    "global remote", "anywhere in the world", "international remote",
    "remote, global", "open to candidates worldwide",
]
US_RESTRICTIVE_TERMS = [
    "must be based in the united states", "must reside in the us",
    "us citizens only", "us work authorization required",
]


def classify_geo(job):
    """Returns one of: 'us_remote', 'international_remote', 'onsite_or_unclear'."""
    location = (job.get("location") or "").lower()
    desc = (job.get("description") or "").lower()
    text = f"{location} {desc}"

    is_remote = any(t in text for t in REMOTE_TERMS)
    if not is_remote:
        return "onsite_or_unclear"

    is_us = any(t in text for t in US_TERMS)
    is_us_restricted = any(t in text for t in US_RESTRICTIVE_TERMS)
    is_explicit_intl = any(t in text for t in INTL_REMOTE_TERMS)

    if is_us_restricted:
        return "us_remote"
    if is_explicit_intl and not is_us_restricted:
        return "international_remote"
    if is_us:
        return "us_remote"
    # Remote, but no explicit geo scope stated in text -- don't discard it
    # silently; treat as international/unscoped so a human can still see it
    # in the sheet rather than it vanishing at filter time.
    return "international_remote"


def is_recruiter_or_aggregator(job):
    company = (job.get("company") or "").lower()
    title = (job.get("title") or "").lower()
    desc = (job.get("description") or "").lower()
    url = (job.get("direct_url") or "").lower()

    if any(t in company for t in RECRUITER_TERMS):
        return True
    if any(t in title for t in RECRUITER_TERMS):
        return True
    if "recruiting on behalf" in desc or "third-party recruiter" in desc:
        return True
    if any(d in url for d in AGGREGATOR_DOMAINS):
        return True
    return False


def is_target_role(job):
    title = (job.get("title") or "").lower()
    return any(k in title for k in ROLE_KEYWORDS)


def make_job_hash(company, title, url):
    base = f"{company}|{title}|{url}"
    return hashlib.sha1(base.encode("utf-8")).hexdigest()


# --- Scrapers ---
def scrape_greenhouse_company(cfg):
    slug = cfg["slug"]
    company_name = cfg["name"]
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    resp = SESSION.get(url, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    jobs = []
    for item in data.get("jobs", []):
        title = item.get("title")
        location = item.get("location", {}).get("name") if isinstance(item.get("location"), dict) else item.get("location")
        absolute_url = item.get("absolute_url")
        content = item.get("content") or ""
        updated_at = item.get("updated_at") or item.get("created_at")
        jobs.append({
            "company": company_name,
            "title": title,
            "location": location,
            "description": content,
            "date_posted": updated_at,
            "source_system": "greenhouse",
            "direct_url": absolute_url,
        })
    return jobs


def scrape_lever_company(cfg):
    site = cfg["lever_company"]
    company_name = cfg["name"]
    url = f"https://api.lever.co/v0/postings/{site}?mode=json"
    resp = SESSION.get(url, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    jobs = []
    for item in data:
        title = item.get("text")
        categories = item.get("categories") or {}
        location = categories.get("location")
        created_at = item.get("createdAt")
        if created_at:
            try:
                dt = datetime.datetime.utcfromtimestamp(created_at / 1000.0)
                posted = dt.isoformat()
            except Exception:
                posted = None
        else:
            posted = None

        desc = item.get("description") or ""
        apply_url = item.get("hostedUrl") or item.get("applyUrl")
        jobs.append({
            "company": company_name,
            "title": title,
            "location": location,
            "description": desc,
            "date_posted": posted,
            "source_system": "lever",
            "direct_url": apply_url,
        })
    return jobs


def scrape_workday_company(cfg, session=None):
    """Scrape a Workday-hosted careers site.

    Workday's response structure varies per company tenant, so field
    names are checked with multiple fallbacks. Inspect one real JSON
    response from the target tenant (browser dev tools -> Network tab
    on their careers page) if a new tenant doesn't parse cleanly.
    """
    http = session or requests
    wd_cfg = cfg["workday"]
    url = wd_cfg["url"]
    payload = wd_cfg.get("payload", {})
    company_name = cfg["name"]

    # externalPath from Workday's API is a relative path (e.g.
    # "/job/Remote/DevOps-Engineer_JR-104829"), not a usable URL on its
    # own. Require an explicit careers_base per company in companies.yaml
    # instead of guessing it from the POST url -- tenant URL patterns
    # (wd1 vs wd3 vs wd5, /en-US/ vs not) are inconsistent enough that
    # guessing silently breaks for some companies.
    careers_base = wd_cfg.get("careers_base")
    if not careers_base:
        careers_base = url.split("/wday/")[0]
        print(f"Warning: no careers_base set for {company_name}, guessing '{careers_base}'")

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (job-scraper)",
    }

    resp = http.post(url, json=payload, headers=headers, timeout=20)
    resp.raise_for_status()
    data = resp.json()

    jobs = []
    postings = data.get("jobPostings") or data.get("jobs") or []

    for item in postings:
        title = item.get("title") or item.get("positionTitle")

        locations = item.get("locations") or item.get("location", [])
        if isinstance(locations, list):
            location = ", ".join(
                loc.get("city") or loc.get("displayName") or ""
                for loc in locations
                if isinstance(loc, dict)
            )
        else:
            location = str(locations) if locations else ""

        posted_on = (
            item.get("postedOn") or item.get("startDate") or item.get("postingDate")
        )
        # Don't fabricate a date -- if Workday didn't give us a clean
        # string (some tenants return epoch ints or nothing), leave it
        # blank rather than logging "now" as if that's when it was posted.
        date_posted = posted_on if isinstance(posted_on, str) else None

        job_id = item.get("id") or item.get("jobPostingId")
        external_path = item.get("externalPath") or ""

        if external_path:
            direct_url = careers_base.rstrip("/") + "/" + external_path.lstrip("/")
        elif job_id:
            direct_url = f"{careers_base.rstrip('/')}/job/{job_id}"
        else:
            direct_url = ""

        description = item.get("description") or ""

        jobs.append({
            "company": company_name,
            "title": title,
            "location": location,
            "description": description,
            "date_posted": date_posted,
            "source_system": "workday",
            "direct_url": direct_url,
        })

    return jobs


def scrape_company(cfg):
    source = cfg["source"]
    if source == "greenhouse":
        return scrape_greenhouse_company(cfg)
    elif source == "lever":
        return scrape_lever_company(cfg)
    elif source == "workday":
        return scrape_workday_company(cfg, session=SESSION)
    else:
        return []


# --- Main orchestration ---
def load_companies_config(path="config/companies.yaml"):
    with open(path, "r") as f:
        cfg = yaml.safe_load(f)
    return cfg.get("companies", [])


def main():
    # Controls which geo-classified jobs get kept: "us_only",
    # "international_only", or "both" (default -- keep everything remote).
    geo_filter = os.environ.get("GEO_FILTER", "both")

    companies = load_companies_config()
    all_jobs = []

    for c in companies:
        if c["source"] not in ("greenhouse", "lever", "workday"):
            continue
        try:
            jobs = scrape_company(c)
            print(f"{c['name']} ({c['source']}): {len(jobs)} jobs")
            all_jobs.extend(jobs)
        except Exception as e:
            print(f"Error scraping {c['name']}: {e}")
        time.sleep(0.5)  # be polite to target APIs, avoid rate limiting

    filtered = []
    role_drops = geo_drops = recruiter_drops = 0

    for j in all_jobs:
        if not is_target_role(j):
            role_drops += 1
            continue

        geo = classify_geo(j)
        if geo == "onsite_or_unclear":
            geo_drops += 1
            continue
        if geo_filter == "us_only" and geo != "us_remote":
            geo_drops += 1
            continue
        if geo_filter == "international_only" and geo != "international_remote":
            geo_drops += 1
            continue

        if is_recruiter_or_aggregator(j):
            recruiter_drops += 1
            continue

        j["geo_type"] = geo
        filtered.append(j)

    print(f"Total scraped: {len(all_jobs)}")
    print(f"Dropped by role filter: {role_drops}")
    print(f"Dropped by geo filter: {geo_drops}")
    print(f"Dropped by recruiter/aggregator filter: {recruiter_drops}")
    print(f"Passed all filters: {len(filtered)}")

    existing_hashes = read_existing_jobs()
    rows_to_append = []
    now_iso = datetime.datetime.now(datetime.UTC).isoformat()

    for j in filtered:
        job_hash = make_job_hash(j["company"], j["title"], j["direct_url"] or "")
        if job_hash in existing_hashes:
            continue
        row = [
            j["company"], j["title"], j.get("location") or "",
            j["geo_type"], j.get("date_posted") or "", j["source_system"],
            j.get("direct_url") or "", job_hash,
        ]
        rows_to_append.append(row)
    print(f"After dedup against existing sheet rows: {len(rows_to_append)} new")
    append_jobs(rows_to_append)
    print(f"Appended {len(rows_to_append)} new jobs at {now_iso}")


    if __name__ == "__main__":
        main()
