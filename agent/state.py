"""agent/state.py - the shared contract every graph node reads from and writes to.

Fields up to `report_html` are the ones required by the assignment. The extra
fields (dry_run, errors, ...) are our additions for resilience and reporting.
"""
import time
from typing import Dict, List, TypedDict

import config


class AgentState(TypedDict, total=False):
    # run control (extra)
    dry_run: bool
    started_at: float
    run_date: str
    errors: List[str]
    notes: List[str]
    # Memory
    memory_context: str
    # Scrape
    raw_jobs: List[Dict]
    total_scraped: int
    scrape_summary: Dict
    # Filter
    new_jobs: List[Dict]
    total_new: int
    filter_summary: Dict
    # Score
    scored_jobs: List[Dict]
    jobs_to_apply: List[Dict]
    scoring_engine: str
    # Apply
    application_results: List[Dict]
    total_applied: int
    total_failed: int
    email_queue: List[Dict]
    # Email
    emails_sent: List[Dict]
    total_emailed: int
    # HR drip
    drip_emails_sent: int
    # Report
    reply_summary: Dict
    run_seconds: float
    report_html: str
    report_path: str


def initial_state(dry_run: bool) -> AgentState:
    """Every key starts with a safe empty value so nodes never hit KeyError."""
    return AgentState(
        dry_run=dry_run, started_at=time.time(), run_date=config.today(),
        errors=[], notes=[], memory_context="",
        raw_jobs=[], total_scraped=0, scrape_summary={},
        new_jobs=[], total_new=0, filter_summary={},
        scored_jobs=[], jobs_to_apply=[], scoring_engine="",
        application_results=[], total_applied=0, total_failed=0, email_queue=[],
        emails_sent=[], total_emailed=0, drip_emails_sent=0,
        reply_summary={}, run_seconds=0.0, report_html="", report_path="",
    )
