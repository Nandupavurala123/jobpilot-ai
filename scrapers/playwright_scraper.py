"""scrapers/playwright_scraper.py - headless-browser scraper for JavaScript-rendered pages.

Disabled by default (ENABLE_PLAYWRIGHT_SCRAPER=true to turn on). It uses a plain
headless Chromium with a normal user agent - no stealth / bot-detection evasion.
Configure the target with PLAYWRIGHT_URL and PLAYWRIGHT_LINK_SELECTOR in .env.
Only use it on pages whose Terms of Service allow automated access.
"""
import os
from typing import List, Dict
from urllib.parse import urljoin

import config
from scrapers.base import HEADERS, make_job

PORTAL = "playwright"


def scrape(search_terms=None, locations=None) -> List[Dict]:
    if not config.ENABLE_PLAYWRIGHT_SCRAPER:
        return []
    url = os.getenv("PLAYWRIGHT_URL", "")
    selector = os.getenv("PLAYWRIGHT_LINK_SELECTOR", "a")
    if not url:
        raise RuntimeError("PLAYWRIGHT_URL is not set")
    from playwright.sync_api import sync_playwright

    terms = [str(term).strip().casefold() for term in (search_terms or []) if str(term).strip()]
    jobs: List[Dict] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_context(user_agent=HEADERS["User-Agent"]).new_page()
            page.goto(url, wait_until="networkidle", timeout=30000)
            for a in page.query_selector_all(selector):
                href = a.get_attribute("href")
                title = (a.inner_text() or "").strip()
                if not href or not title:
                    continue
                if terms and not any(term in title.casefold() for term in terms):
                    continue
                # A generic link selector does not expose a reliable location
                # field; location filtering requires a portal-specific selector.
                jobs.append(make_job(
                    title, "", "", urljoin(page.url, href), PORTAL, title
                ))
                if len(jobs) >= config.MAX_JOBS_PER_PORTAL:
                    break
        finally:
            browser.close()
    return jobs
