"""Node 05 - apply: auto-apply on supported portals, route everything else to email."""
import config
from agent.filter_utils import load_profile
from database import db_manager as db
from tools import auto_apply
from utils.logger import get_logger

log = get_logger("apply")


def run(state: dict) -> dict:
    dry, profile = state.get("dry_run", True), load_profile()
    results, email_queue, applied, failed = [], [], 0, 0

    for job in state.get("jobs_to_apply", []):
        h, portal = job["job_hash"], job["portal"].split(":")[-1]   # "sample:internshala" -> "internshala"
        base = {"job_hash": h, "title": job["title"], "company": job["company"],
                "portal": job["portal"], "score": job["relevance_score"], "simulated": dry}

        if db.get_status(h) in ("applied", "email_sent"):            # strict duplicate protection
            results.append({**base, "outcome": "skipped_duplicate", "detail": "already processed"})
            continue

        if portal in config.AUTO_APPLY_PORTALS:
            res = auto_apply.apply(job, profile, dry)
            if res["outcome"] == "applied":
                db.update_job_status(h, "applied")
                applied += 1
            else:                                                    # failed / manual -> try email channel
                if res["outcome"] == "failed":
                    failed += 1
                db.update_job_status(h, res["outcome"])
                email_queue.append(job)
            results.append({**base, **res})
        else:
            email_queue.append(job)
            results.append({**base, "outcome": "routed_to_email",
                            "detail": f"portal '{portal}' has no auto-apply support"})
        log.info("%-34s -> %s", job["title"][:34], results[-1]["outcome"])

    log.info("apply: %d applied, %d failed, %d routed to email", applied, failed, len(email_queue))
    return {"application_results": results, "total_applied": applied,
            "total_failed": failed, "email_queue": email_queue}
