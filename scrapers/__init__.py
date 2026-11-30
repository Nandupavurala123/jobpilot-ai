"""scrapers package - registry plus `run_all_scrapers` with per-scraper isolation."""
import json
from typing import Dict, List, Tuple

import config
from scrapers import (internshala_scraper, playwright_scraper, remoteok_scraper,
                      weworkremotely_scraper)
from utils.logger import get_logger

log = get_logger("scrapers")

SCRAPERS = [remoteok_scraper, weworkremotely_scraper, internshala_scraper, playwright_scraper]


def run_all_scrapers(search_terms=None, locations=None) -> Tuple[List[Dict], Dict]:
    """Run each portal with account preferences; isolate portal failures."""
    all_jobs: List[Dict] = []
    summary: Dict = {}
    for module in SCRAPERS:
        name = module.PORTAL
        try:
            jobs = module.scrape(search_terms=search_terms, locations=locations)
            summary[name] = {"count": len(jobs), "error": None}
            all_jobs.extend(jobs)
            log.info("scraper %-15s -> %d jobs", name, len(jobs))
        except Exception as exc:
            summary[name] = {"count": 0, "error": f"{exc.__class__.__name__}: {str(exc)[:120]}"}
            log.warning("scraper %-15s FAILED: %s", name, summary[name]["error"])
    return all_jobs, summary


def load_sample_jobs() -> List[Dict]:
    """Offline fixtures used ONLY in dry-run when live portals are unreachable."""
    with open(config.SAMPLE_JOBS_PATH, encoding="utf-8") as fh:
        return json.load(fh)
