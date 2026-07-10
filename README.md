# Remote Job Scraper

Scrapes DevOps/SRE/Platform engineering job postings directly from company
career sites (Greenhouse, Lever, Workday APIs), filters for relevant remote
roles, and logs new listings to a Google Sheet.

## What it does

- Pulls live job postings from each configured company's ATS API
- Filters by role (DevOps, SRE, Platform Engineer, Cloud Engineer, etc.)
- Classifies each posting as `us_remote`, `international_remote`, or
  `onsite_or_unclear` based on location/description text
- Deduplicates against existing sheet rows using a hash of company + title + URL
- Appends only new matches to Google Sheets

## Setup

1. Clone the repo and create a virtual environment:
```bash
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
```

2. Create a Google Cloud service account with access to the Sheets API,
   download its JSON key, and save it in the project root (this file is
   gitignored and must never be committed).

3. Share your target Google Sheet with the service account's email
   (found in the key file's `client_email` field), granting Editor access.

4. Set environment variables, either via `.env` (recommended) or `export`:
5. Fill in `config/companies.yaml` with the companies you want to track.
   Each entry needs a `source` (`greenhouse`, `lever`, or `workday`) plus
   the relevant identifier (`slug`, `lever_company`, or a `workday` block
   with `url`, `careers_base`, and `payload`).

## Running it

```bash
python3 main.py
```

Optional: set `GEO_FILTER` to `us_only`, `international_only`, or `both`
(default) to control which remote-classified jobs get kept.

## Known limitations

- Workday tenant structures vary, so each company's `url`, `payload`, and
  `careers_base` must be pulled manually from that company's live careers
  page (browser DevTools → Network tab → filter for `wday/cxs`).
- `custom_html` source companies (non-ATS career pages) are configured
  but not yet scraped — no parser exists for them yet.
- Role/geo classification is keyword-based and text-only; it can miss or
  misclassify postings with unusual phrasing.
