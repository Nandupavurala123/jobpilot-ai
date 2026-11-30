"""Node 03 - filter: hash dedup + blacklist + whitelist + senior-role exclusion."""
import re
from collections import Counter
from typing import Tuple

import config
from database import db_manager as db
from utils.logger import get_logger

log = get_logger("filter")

# "5+ years", "7 yrs", "5-8 years" -> rejected; "2-5 years" or "0-2 years" are kept
_YEARS = re.compile(r"(?<![\d.\-])(\d{1,2})\s*(?:\+|-\s*\d{1,2})?\s*(?:years|yrs)", re.I)


def _has_term(text: str, term: str) -> bool:
    """Whole-word match so 'java' does not match 'javascript'."""
    return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text) is not None


def min_years_required(text: str) -> int:
    nums = [int(m.group(1)) for m in _YEARS.finditer(text or "")]
    return max(nums) if nums else 0


def evaluate_job(job: dict) -> Tuple[bool, str]:
    """Return (keep?, reason). Pure function - easy to unit test."""
    title = (job.get("title") or "").lower()
    body = f"{title} {(job.get('description') or '').lower()}"
    for term in config.BLACKLIST:
        if _has_term(title, term):
            return False, f"blacklist:{term}"
    for term in config.SENIOR_TERMS:
        if _has_term(title, term):
            return False, f"senior_title:{term}"
    if min_years_required(body) > config.MAX_YEARS_REQUIRED:
        return False, f"years_required:{min_years_required(body)}"
    if not any(_has_term(body, t) for t in config.WHITELIST):
        return False, "not_in_whitelist"
    if config.LOCATION_FILTER:
        loc = (job.get("location") or "").lower()
        if not any(l in loc for l in config.LOCATION_FILTER) and "remote" not in loc:
            return False, "location"
    return True, "ok"


def run(state: dict) -> dict:
    raw = state.get("raw_jobs", [])
    for j in raw:
        j["job_hash"] = db.job_hash(j["url"])

    # 1) duplicates inside today's batch
    seen, unique = set(), []
    for j in raw:
        if j["job_hash"] not in seen:
            seen.add(j["job_hash"])
            unique.append(j)
    reasons = Counter()
    reasons["duplicate_in_batch"] = len(raw) - len(unique)

    # 2) duplicates from earlier runs (SQLite memory)
    known = db.existing_hashes(j["job_hash"] for j in unique)
    reasons["already_seen_before"] = len(known)

    new_jobs = []
    for j in unique:
        if j["job_hash"] in known:
            continue
        keep, reason = evaluate_job(j)
        if keep:
            db.insert_job(j, status="new")
            new_jobs.append(j)
        else:
            reasons[reason.split(":")[0]] += 1
            db.insert_job(j, status="rejected", notes=f"rejected: {reason}")
            log.info("rejected %-38s (%s)", j["title"][:38], reason)
    log.info("filter: %d scraped -> %d new | rejections: %s", len(raw), len(new_jobs), dict(reasons))
    return {"new_jobs": new_jobs, "total_new": len(new_jobs), "filter_summary": dict(reasons)}
