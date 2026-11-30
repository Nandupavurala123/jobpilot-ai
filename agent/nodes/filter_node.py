"""Node 03 - deduplicate and classify jobs without silently dropping role groups."""

import json
import re
from collections import Counter
from functools import lru_cache
from typing import Tuple

import config
from database import db_manager as db
from utils.logger import get_logger

log = get_logger("filter")

_YEARS = re.compile(r"(?<![\d.\-])(\d{1,2})\s*(?:\+|\-\s*\d{1,2})?\s*(?:years|yrs)", re.I)

# These are valid role families the user explicitly wants retained for sorting.
ROLE_FAMILIES_TO_KEEP = {
    "sales", "bpo", "telecaller", "call center", "customer support",
    "non-voice", "process associate", "business associate",
    "java", "php", "wordpress",
}


def _has_term(text: str, term: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text) is not None


def min_years_required(text: str) -> int:
    nums = [int(match.group(1)) for match in _YEARS.finditer(text or "")]
    return max(nums) if nums else 0


@lru_cache(maxsize=1)
def _profile_roles() -> tuple[list[str], list[str]]:
    try:
        profile = json.loads(config.PROFILE_PATH.read_text(encoding="utf-8"))
        return (
            [str(x).lower() for x in profile.get("target_roles", [])],
            [str(x).lower() for x in profile.get("alternative_roles", [])],
        )
    except Exception:
        return [], []


def classify_job(job: dict) -> str:
    title = (job.get("title") or "").lower()
    body = f"{title} {(job.get('description') or '').lower()}"
    target_roles, alternative_roles = _profile_roles()

    if any(_has_term(title, term) for term in config.SENIOR_TERMS):
        return "senior"
    if min_years_required(body) > config.MAX_YEARS_REQUIRED:
        return "senior"
    if any(_has_term(title, term) for term in alternative_roles):
        return "alternative"
    if any(_has_term(title, term) for term in target_roles):
        return "primary"
    if any(_has_term(body, term) for term in config.WHITELIST):
        return "primary"
    return "other"


def evaluate_job(job: dict) -> Tuple[bool, str]:
    """Keep valid listings and classify them; only explicit hard exclusions apply."""
    title = (job.get("title") or "").lower()
    location = (job.get("location") or "").lower()

    for term in config.BLACKLIST:
        if term in ROLE_FAMILIES_TO_KEEP:
            continue
        if _has_term(title, term):
            return False, f"blacklist:{term}"

    if config.LOCATION_FILTER:
        if not any(loc in location for loc in config.LOCATION_FILTER) and "remote" not in location:
            return False, "location"

    category = classify_job(job)
    job["role_category"] = category
    return True, category


def run(state: dict) -> dict:
    raw = state.get("raw_jobs", [])
    for job in raw:
        job["job_hash"] = db.job_hash(job["url"])

    seen, unique = set(), []
    for job in raw:
        if job["job_hash"] not in seen:
            seen.add(job["job_hash"])
            unique.append(job)
    reasons = Counter()
    reasons["duplicate_in_batch"] = len(raw) - len(unique)

    known = db.existing_hashes(job["job_hash"] for job in unique)
    reasons["already_seen_before"] = len(known)

    new_jobs = []
    for job in unique:
        if job["job_hash"] in known:
            continue
        keep, reason = evaluate_job(job)
        if keep:
            db.insert_job(job, status="new", notes=json.dumps({
                "role_category": job.get("role_category", "other")
            }))
            new_jobs.append(job)
        else:
            reasons[reason.split(":")[0]] += 1
            db.insert_job(job, status="rejected", notes=f"rejected: {reason}")
            log.info("rejected %-38s (%s)", job.get("title", "")[:38], reason)
    log.info(
        "filter: %d scraped -> %d new | rejections: %s",
        len(raw), len(new_jobs), dict(reasons)
    )
    return {
        "new_jobs": new_jobs,
        "total_new": len(new_jobs),
        "filter_summary": dict(reasons),
    }
