"""scrapers/base.py - shared helpers so every scraper returns the same job shape."""
import re
from typing import Dict

import requests

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; StudentJobAgent/1.0; academic project)"}
TIMEOUT = 15


def make_job(title: str, company: str, location: str, url: str, portal: str,
             description: str = "", **extra) -> Dict:
    """Uniform job dictionary used by every later pipeline stage."""
    return {
        "title": (title or "").strip(),
        "company": (company or "Unknown").strip(),
        "location": (location or "Not specified").strip(),
        "url": (url or "").strip(),
        "portal": portal,
        "description": clean_text(description),
        **extra,
    }


def clean_text(html_or_text: str) -> str:
    """Remove HTML tags and collapse whitespace."""
    text = re.sub(r"<[^>]+>", " ", html_or_text or "")
    return re.sub(r"\s+", " ", text).strip()


def http_get(url: str, **kwargs) -> requests.Response:
    resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT, **kwargs)
    resp.raise_for_status()
    return resp
