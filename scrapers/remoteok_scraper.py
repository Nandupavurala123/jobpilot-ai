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


def scrape() -> List[Dict]:
    data = db.cache_get("remoteok_api", config.API_CACHE_HOURS)
    if data is None:
        data = http_get(API_URL).json()
        db.cache_set("remoteok_api", data)
    jobs = []
    for item in data[1:]:                      # element 0 is a legal notice
        if not isinstance(item, dict) or not item.get("url"):
            continue
        tags = " ".join(item.get("tags", []) or [])
        jobs.append(make_job(
            title=item.get("position", ""), company=item.get("company", ""),
            location=item.get("location") or "Remote", url=item["url"], portal=PORTAL,
            description=f"{tags}. {item.get('description', '')}"))
        if len(jobs) >= config.MAX_JOBS_PER_PORTAL:
            break
    return jobs
