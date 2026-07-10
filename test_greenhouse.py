from main import scrape_greenhouse_company

jobs = scrape_greenhouse_company({"name": "Stripe", "slug": "stripe"})
print(f"Total jobs found: {len(jobs)}")
for j in jobs[:3]:
    print(j["title"], "|", j["location"], "|", j["direct_url"])
