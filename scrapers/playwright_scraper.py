"""scrapers/playwright_scraper.py - headless-browser scraper for JavaScript-rendered pages.

Disabled by default (ENABLE_PLAYWRIGHT_SCRAPER=true to turn on). It uses a plain
headless Chromium with a normal user agent - no stealth / bot-detection evasion.
Configure the target with PLAYWRIGHT_URL and PLAYWRIGHT_LINK_SELECTOR in .env.
Only use it on pages whose Terms of Service allow automated access.
"""
import os
from typing import List, Dict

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
    from playwright.sync_api import sync_playwright   # imported lazily (heavy)

    jobs: List[Dict] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_context(user_agent=HEADERS["User-Agent"]).new_page()
        page.goto(url, wait_until="networkidle", timeout=30000)
        for a in page.query_selector_all(selector)[: config.MAX_JOBS_PER_PORTAL]:
            href, text = a.get_attribute("href"), (a.inner_text() or "").strip()
            if href and text:
                jobs.append(make_job(text, "", "", page.url.rstrip("/") + href if href.startswith("/") else href,
                                     PORTAL, text))
        browser.close()
    return jobs
