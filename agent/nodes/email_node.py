"""Node 06 - email: HR discovery -> LLM-written email -> SMTP (or .eml preview in dry-run)."""
import config
from agent.filter_utils import load_profile
from database import db_manager as db
from tools.email_finder import find_hr_email
from tools.email_sender import build_message, ensure_resume, human_pause, send_email
from tools.email_writer import generate_email_batch
from utils.logger import get_logger

log = get_logger("email")


def run(state: dict) -> dict:
    dry, queue, profile = state.get("dry_run", True), state.get("email_queue", []), load_profile()
    if not queue:
        log.info("email queue empty")
        return {"emails_sent": [], "total_emailed": 0}

    drafts = generate_email_batch(queue, profile)          # ONE batched LLM call
    resume = ensure_resume()
    sent_today = db.count_emails_sent_today("job")
    records, failed = [], 0

    for job in queue:
        h = job["job_hash"]
        if sent_today + len([r for r in records if r["status"] == "sent"]) >= config.MAX_EMAILS_PER_DAY:
            db.update_job_status(h, "manual_required")
            log.warning("daily email limit reached - %s left for manual follow-up", job["title"])
            continue
        contact = find_hr_email(job, require_mx=not dry)
        if not contact:
            db.update_job_status(h, "manual_required")
            log.info("no HR email for %s - manual_required", job["company"])
            continue

        draft = drafts[h]
        msg = build_message(contact["email"], draft["subject"], draft["body"], resume)
        status, error = send_email(msg, dry)
        db.log_email("job", contact["email"], draft["subject"], draft["body"], status, h, error or "")
        if status in ("sent", "dry_run"):
            db.update_job_status(h, "email_sent", hr_email=contact["email"])
        else:
            db.update_job_status(h, "failed", hr_email=contact["email"])
            failed += 1
        records.append({"job_hash": h, "company": job["company"], "title": job["title"],
                        "to": contact["email"], "email_source": contact["source"],
                        "verified": contact["verified"], "status": status,
                        "text_source": draft["source"], "subject": draft["subject"]})
        log.info("email %-8s -> %-32s (%s, text by %s)", status, contact["email"], contact["source"],
                 draft["source"])
        if status == "sent":
            human_pause()

    ok = [r for r in records if r["status"] in ("sent", "dry_run")]
    return {"emails_sent": records, "total_emailed": len(ok),
            "total_failed": state.get("total_failed", 0) + failed}
