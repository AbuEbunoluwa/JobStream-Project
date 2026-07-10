from main import scrape_greenhouse_company, is_target_role, classify_geo

jobs = scrape_greenhouse_company({"name": "Stripe", "slug": "stripe"})
matches = [j for j in jobs if is_target_role(j)]
print(f"Total jobs: {len(jobs)} | Matching role keywords: {len(matches)}")
for j in matches[:5]:
    print(j["title"], "|", classify_geo(j), "|", j["direct_url"])
