"""Node 02 - scrape: run all portal scrapers; fall back to sample data in dry-run."""
from scrapers import load_sample_jobs, run_all_scrapers
from utils.logger import get_logger

log = get_logger("scrape")


def run(state: dict) -> dict:
    jobs, summary = run_all_scrapers()
    notes = list(state.get("notes", []))
    if not jobs and state.get("dry_run"):
        jobs = load_sample_jobs()
        summary["sample_fixture"] = {"count": len(jobs), "error": None}
        notes.append("Live portals returned 0 jobs; used offline SAMPLE jobs (dry-run only).")
        log.warning("no live jobs - loaded %d SAMPLE jobs for the dry-run", len(jobs))
    log.info("total scraped: %d", len(jobs))
    return {"raw_jobs": jobs, "total_scraped": len(jobs), "scrape_summary": summary, "notes": notes}
