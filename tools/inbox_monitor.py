"""tools/inbox_monitor.py - read Gmail via IMAP and classify replies (bonus feature)."""
import email
import imaplib
from datetime import timedelta
from email.header import decode_header, make_header
from typing import Dict

import config
from utils.logger import get_logger

log = get_logger("inbox")

_RULES = [  # order matters: bounces and auto-replies must win over "positive" words
    ("bounce", ["mailer-daemon", "delivery status notification", "undeliverable", "address not found",
                "delivery has failed"]),
    ("auto_reply", ["out of office", "automatic reply", "auto-reply", "autoreply", "on vacation"]),
    ("positive", ["interview", "shortlisted", "schedule a call", "like to discuss", "next steps",
                  "happy to connect", "interested in your profile", "please share your availability"]),
]


def classify_text(sender: str, subject: str, body: str = "") -> str:
    blob = f"{sender} {subject} {body[:500]}".lower()
    for label, words in _RULES:
        if any(w in blob for w in words):
            return label
    return "other"


def check_inbox(dry_run: bool) -> Dict:
    """Count replies of the last 24h by class. Skips quietly without credentials / in dry-run."""
    counts = {"positive": 0, "bounce": 0, "auto_reply": 0, "other": 0}
    if dry_run:
        return {**counts, "skipped": "dry-run (inbox not read)"}
    if not (config.GMAIL_ADDRESS and config.GMAIL_APP_PASSWORD):
        return {**counts, "skipped": "no Gmail credentials"}
    try:
        since = (config.now() - timedelta(days=1)).strftime("%d-%b-%Y")
        with imaplib.IMAP4_SSL(config.IMAP_HOST) as imap:
            imap.login(config.GMAIL_ADDRESS, config.GMAIL_APP_PASSWORD)
            imap.select("INBOX", readonly=True)
            _, data = imap.search(None, f'(SINCE "{since}")')
            for num in data[0].split()[-100:]:
                _, msg_data = imap.fetch(num, "(RFC822.HEADER)")
                msg = email.message_from_bytes(msg_data[0][1])
                subject = str(make_header(decode_header(msg.get("Subject", ""))))
                counts[classify_text(msg.get("From", ""), subject)] += 1
        return counts
    except Exception as exc:
        log.warning("inbox check failed: %s", exc)
        return {**counts, "skipped": f"error: {exc.__class__.__name__}"}
