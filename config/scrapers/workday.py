def scrape_workday_company(cfg, session=None):
    session = session or requests
    wd_cfg = cfg["workday"]
    url = wd_cfg["url"]
    payload = wd_cfg.get("payload", {})
    company_name = cfg["name"]
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (job-scraper)"
    }
    resp = session.post(url, json=payload, headers=headers, timeout=20)
    resp.raise_for_status()
    # ...(rest unchanged)
