"""scrapers/internshala_scraper.py - static HTML portal (requests + BeautifulSoup).

NOTE: CSS selectors on real portals change over time. If this returns 0 jobs,
inspect the page in the browser and update SELECTORS - the error handling in
scrapers/__init__.py guarantees a broken scraper never stops the pipeline.
"""
from typing import List, Dict
import re

from bs4 import BeautifulSoup

import config
from scrapers.base import http_get, make_job

PORTAL = "internshala"
BASE = "https://internshala.com"
SELECTORS = {
    "card": "div.individual_internship",
    "title": ".job-internship-name, .profile, h3",
    "company": ".company-name, .company_name",
    "location": ".locations, .location_link",
}


def scrape(search_terms=None, locations=None) -> List[Dict]:
    jobs: List[Dict] = []
    # If a new account has not filled its profile yet, retain the project's
    # generic defaults rather than silently disabling this portal.
    keywords = search_terms or config.SEARCH_KEYWORDS
    for kw in keywords[:6]:
        slug = re.sub(r"[^a-z0-9-]+", "-", str(kw).casefold()).strip("-")
        if not slug:
            continue
        soup = BeautifulSoup(http_get(f"{BASE}/internships/{slug}-internship").text, "html.parser")
        for card in soup.select(SELECTORS["card"]):
            title = card.select_one(SELECTORS["title"])
            link = card.select_one("a[href*='/internship/detail']") or card.find("a", href=True)
            if not title or not link:
                continue
            company = card.select_one(SELECTORS["company"])
            loc = card.select_one(SELECTORS["location"])
            location_text = loc.get_text(strip=True) if loc else ""
            places = [str(place).strip().casefold() for place in (locations or []) if str(place).strip()]
            if places and location_text and not any(place in location_text.casefold() for place in places):
                continue
            href = link["href"]
            jobs.append(make_job(
                title.get_text(strip=True),
                company.get_text(" ", strip=True).replace("Actively hiring", "").strip() if company else "",
                location_text, href if href.startswith("http") else BASE + href, PORTAL,
                card.get_text(" ", strip=True)))
            if len(jobs) >= config.MAX_JOBS_PER_PORTAL:
                return jobs
    return jobs
