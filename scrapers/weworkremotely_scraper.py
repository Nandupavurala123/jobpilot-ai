"""scrapers/weworkremotely_scraper.py - static RSS/HTML portal via requests + BeautifulSoup."""
from typing import List, Dict

from bs4 import BeautifulSoup

import config
from scrapers.base import http_get, make_job

PORTAL = "weworkremotely"
FEEDS = [
    "https://weworkremotely.com/categories/remote-programming-jobs.rss",
    "https://weworkremotely.com/categories/remote-data-jobs.rss",
]


def scrape() -> List[Dict]:
    jobs: List[Dict] = []
    for feed in FEEDS:
        soup = BeautifulSoup(http_get(feed).content, "xml")
        for item in soup.find_all("item"):
            raw_title = item.title.get_text(strip=True) if item.title else ""
            company, _, role = raw_title.partition(":")      # "Company: Role"
            if not role:
                company, role = "Unknown", raw_title
            link = item.link.get_text(strip=True) if item.link else ""
            region = item.region.get_text(strip=True) if item.find("region") else "Remote"
            desc = item.description.get_text() if item.description else ""
            jobs.append(make_job(role, company, region, link, PORTAL, desc))
            if len(jobs) >= config.MAX_JOBS_PER_PORTAL:
                return jobs
    return jobs
