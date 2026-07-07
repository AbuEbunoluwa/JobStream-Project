import os
import hashlib
import datetime
import requests
import yaml

from googleapiclient.discovery import build
from google.oauth2.service_account import Credentials

# --- Google Sheets client ---

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
SPREADSHEET_ID = os.environ.get("JOB_SHEET_ID")  # set in env
SHEET_RANGE = "Jobs!A2"  # assume headers in row 1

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
    # assuming columns: company, title, location, remote_flag,
    # date_posted, source_system, direct_url, job_hash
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
        range=SHEET_RANGE,
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body=body
    ).execute()

# --- Filters ---

ROLE_KEYWORDS = [
    "devops",
    "site reliability",
    "sre",
    "platform engineer",
    "infrastructure engineer",
    "cloud engineer",
    "aws architect",
    "cloud architect",
    "systems engineer",
    "systems reliability",
    "automation engineer",
    "build engineer",
    "reliability engineer"
    "ci/cd engineer",
    "observability engineer",
    "production engineer",
    "operations engineer",
]

RECRUITER_TERMS = [
    "recruiting",
    "staffing",
    "agency",
    "talent partner",
    "search firm",
    "recruitment agency",
]

AGGREGATOR_DOMAINS = [
    "indeed.",
    "ziprecruiter.",
    "monster.",
    "glassdoor.",
    "jobcase.",
]

def is_us_remote(job):
    location = (job.get("location") or "").lower()
    desc = (job.get("description") or "").lower()
    text = location + " " + desc
    remote = any(t in text for t in ["remote", "distributed", "work from home"])
    us = any(t in text for t in ["united states", "usa", "u.s.", "us-based", "u.s.-based"])
    return remote and us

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
# scrapers/workday.py
import requests
import datetime

def scrape_workday_company(cfg):
    wd_cfg = cfg["workday"]
    url = wd_cfg["url"]
    payload = wd_cfg.get("payload", {})
    company_name = cfg["name"]

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (job-scraper)"
    }

    resp = requests.post(url, json=payload, headers=headers, timeout=20)
    resp.raise_for_status()
    data = resp.json()

    jobs = []
    # Workday responses commonly have an array like "jobPostings" or "jobs"
    postings = data.get("jobPostings") or data.get("jobs") or []

    for item in postings:
        # Field names vary per tenant; inspect one JSON sample and adapt
        title = item.get("title") or item.get("positionTitle")
        locations = item.get("locations") or item.get("location", [])
        if isinstance(locations, list):
            location = ", ".join([loc.get("city") or loc.get("displayName") or "" for loc in locations])
        else:
            location = str(locations)

        # Many Workday APIs have "postedOn", "startDate", or "postingDate"
        posted_on = item.get("postedOn") or item.get("startDate") or item.get("postingDate")
        if posted_on and isinstance(posted_on, str):
            date_posted = posted_on
        else:
            # fallback: now
            date_posted = datetime.datetime.utcnow().isoformat()

        # Some Workday APIs provide a URL field; others require constructing it with an ID
        job_id = item.get("id") or item.get("jobPostingId")
        external_path = item.get("externalPath") or ""
        if external_path:
            direct_url = external_path
        elif job_id:
            # You’ll adjust this pattern per tenant (copy from network calls)
            direct_url = f"{url.split('/wday/')[0]}/en-US/careers/job/{job_id}"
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

def scrape_greenhouse_company(cfg):
    slug = cfg["slug"]
    company_name = cfg["name"]
    url = f"https://api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    resp = requests.get(url, timeout=15)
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
    resp = requests.get(url, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    jobs = []
    for item in data:
        title = item.get("text")
        categories = item.get("categories") or {}
        location = categories.get("location")
        created_at = item.get("createdAt")
        # Lever timestamps are ms; convert to ISO if you want:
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

def scrape_company(cfg):
    source = cfg["source"]
    if source == "greenhouse":
        return scrape_greenhouse_company(cfg)
    elif source == "lever":
        return scrape_lever_company(cfg)
    elif source == "workday":
        return scrape_workday_company(cfg)
    else:
        # Workday and custom_html scrapers can be added later
        return []

# --- Main orchestration ---

def load_companies_config(path="config/companies.yaml"):
    with open(path, "r") as f:
        cfg = yaml.safe_load(f)
    return cfg.get("companies", [])

def main():
    companies = load_companies_config()
    all_jobs = []

    for c in companies:
        if c["source"] not in ("greenhouse", "lever"):
            continue  # only handle these now
        try:
            jobs = scrape_company(c)
            all_jobs.extend(jobs)
        except Exception as e:
            print(f"Error scraping {c['name']}: {e}")

    # filtering
    filtered = []
    for j in all_jobs:
        if not is_target_role(j):
            continue
        if not is_us_remote(j):
            continue
        if is_recruiter_or_aggregator(j):
            continue
        filtered.append(j)

    existing_hashes = read_existing_jobs()
    rows_to_append = []
    now_iso = datetime.datetime.utcnow().isoformat()

    for j in filtered:
        job_hash = make_job_hash(j["company"], j["title"], j["direct_url"] or "")
        if job_hash in existing_hashes:
            continue
        row = [
            j["company"],
            j["title"],
            j.get("location") or "",
            "remote-us",
            j.get("date_posted") or "",
            j["source_system"],
            j.get("direct_url") or "",
            job_hash,
        ]
        rows_to_append.append(row)

    append_jobs(rows_to_append)
    print(f"Appended {len(rows_to_append)} new jobs at {now_iso}")

if __name__ == "__main__":
    main()
print(f"NEW_JOBS_COUNT={len(rows_to_append)}")
