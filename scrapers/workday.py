import datetime

import requests


def scrape_workday_company(cfg, session=None):
    """Scrape a Workday-hosted careers site.

    Workday's response structure varies per company tenant, so field
    names are checked with multiple fallbacks. Inspect one real JSON
    response from the target tenant (via browser dev tools -> Network
    tab on their careers page) and adjust field lookups as needed.
    """
    http = session or requests

    wd_cfg = cfg["workday"]
    url = wd_cfg["url"]
    payload = wd_cfg.get("payload", {})
    company_name = cfg["name"]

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
        if posted_on and isinstance(posted_on, str):
            date_posted = posted_on
        else:
            date_posted = datetime.datetime.utcnow().isoformat()

        job_id = item.get("id") or item.get("jobPostingId")
        external_path = item.get("externalPath") or ""

        if external_path:
            direct_url = external_path
        elif job_id:
            direct_url = f"{url.split('/wday/')[0]}/en-US/careers/job/{job_id}"
        else:
            direct_url = ""

        description = item.get("description") or ""

        jobs.append(
            {
                "company": company_name,
                "title": title,
                "location": location,
                "description": description,
                "date_posted": date_posted,
                "source_system": "workday",
                "direct_url": direct_url,
            }
        )

    return jobs
