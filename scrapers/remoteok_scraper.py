"""scrapers/remoteok_scraper.py - public JSON API (no login, no browser).

The response is cached in SQLite so the API is called at most once per
API_CACHE_HOURS (protects the portal and our quota).
"""
from typing import List, Dict

import config
from database import db_manager as db
from scrapers.base import http_get, make_job

PORTAL = "remoteok"
API_URL = "https://remoteok.com/api"


def scrape(search_terms=None, locations=None) -> List[Dict]:
    data = db.cache_get("remoteok_api", config.API_CACHE_HOURS)
    if data is None:
        data = http_get(API_URL).json()
        db.cache_set("remoteok_api", data)
    terms = [str(term).strip().casefold() for term in (search_terms or []) if str(term).strip()]
    places = [str(place).strip().casefold() for place in (locations or []) if str(place).strip()]
    jobs = []
    for item in data[1:]:                      # element 0 is a legal notice
        if not isinstance(item, dict) or not item.get("url"):
            continue
        tags = " ".join(item.get("tags", []) or [])
        searchable = " ".join(str(item.get(k) or "") for k in ("position", "description", "company")) + " " + tags
        searchable = searchable.casefold()
        location = str(item.get("location") or "Remote")
        if terms and not any(term in searchable for term in terms):
            continue
        if places and not any(place in location.casefold() for place in places) and "remote" not in location.casefold():
            continue
        jobs.append(make_job(
            title=item.get("position", ""), company=item.get("company", ""),
            location=location, url=item["url"], portal=PORTAL,
            description=f"{tags}. {item.get('description', '')}"))
        if len(jobs) >= config.MAX_JOBS_PER_PORTAL:
            break
    return jobs
