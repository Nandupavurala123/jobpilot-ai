"""Node 07 - hr_drip: fixed daily batch from a CSV contact list, each contact exactly once."""
import pandas as pd

import config
from agent.filter_utils import load_profile
from database import db_manager as db
from tools.email_finder import is_valid_format, mx_valid
from tools.email_sender import build_message, ensure_resume, human_pause, send_email
from utils.logger import get_logger

log = get_logger("hr_drip")


def _load_csv() -> int:
    """Import new CSV rows into drip_outreach (UNIQUE email => never duplicated)."""
    if not config.HR_CSV_PATH.exists():
        log.warning("HR contact CSV not found at %s", config.HR_CSV_PATH)
        return 0
    df = pd.read_csv(config.HR_CSV_PATH).fillna("")
    df.columns = [c.strip().lower() for c in df.columns]
    return db.import_drip_contacts(df.to_dict("records"))


def _compose(contact: dict, profile: dict) -> tuple:
    name = (contact.get("name") or "").split(" ")[0] or "there"
    subject = f"Fresher AI/ML opportunities at {contact.get('company') or 'your company'}"
    body = (f"Hi {name},\n\nI'm {profile['name']}, a {profile['experience_level']} (B.Tech, Data Science) "
            f"currently working as an AI intern. I'm looking for entry-level roles in AI/ML, data analysis "
            f"or QA automation and thought {contact.get('company') or 'your team'} might have a fit. "
            f"My resume is attached.\n\nIf there is any suitable opening, I'd be grateful if you could "
            f"point me to the right person.\n\nThank you,\n{profile['name']}\n{profile['phone']}")
    return subject, body


def run(state: dict) -> dict:
    dry, profile = state.get("dry_run", True), load_profile()
    imported = _load_csv()
    batch = db.get_pending_drip(config.DRIP_BATCH_SIZE)
    log.info("drip: %d new contacts imported, %d in today's batch", imported, len(batch))
    resume, sent = ensure_resume(), 0

    for c in batch:
        email = c["email"]
        domain = email.split("@")[-1]
        if not is_valid_format(email) or (not dry and mx_valid(domain) is not True):
            db.mark_drip(email, "invalid")
            db.log_email("drip", email, "", "", "skipped", error="invalid address or domain")
            continue
        subject, body = _compose(c, profile)
        status, error = send_email(build_message(email, subject, body, resume), dry)
        db.log_email("drip", email, subject, body, status, error=error or "")
        if status == "sent":
            db.mark_drip(email, "sent")
            sent += 1
            human_pause()
        elif status == "dry_run":
            sent += 1                      # dry-run: counted, but contact stays 'pending'
        else:
            db.mark_drip(email, "failed")
        log.info("drip %-8s -> %s", status, email)
    return {"drip_emails_sent": sent}
