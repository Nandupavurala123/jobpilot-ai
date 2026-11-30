"""tools/email_sender.py - MIME messages, resume PDF attachment, Gmail SMTP SSL (port 465).

In dry-run nothing is sent: the message is written to outputs/emails/*.eml so you
can open and inspect exactly what WOULD have been delivered.
"""
import random
import re
import smtplib
import ssl
import time
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Optional, Tuple

import config
from utils.logger import get_logger

log = get_logger("email_sender")


def ensure_resume() -> Optional[Path]:
    """Return the resume path; build a simple placeholder PDF from the profile if missing."""
    if config.RESUME_PATH.exists():
        return config.RESUME_PATH
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas
        from agent.filter_utils import load_profile
        p = load_profile()
        c = canvas.Canvas(str(config.RESUME_PATH), pagesize=A4)
        y = 800
        c.setFont("Helvetica-Bold", 18); c.drawString(50, y, p["name"]); y -= 22
        c.setFont("Helvetica", 10); c.drawString(50, y, f"{p['email']} | {p['phone']} | {p['location']}"); y -= 30
        for heading, lines in (("EXPERIENCE", [p["current_role"]]), ("EDUCATION", p["education"]),
                               ("SKILLS", [", ".join(p["skills"])]), ("PROJECTS", p["projects"])):
            c.setFont("Helvetica-Bold", 12); c.drawString(50, y, heading); y -= 16
            c.setFont("Helvetica", 10)
            for line in lines:
                c.drawString(60, y, line[:110]); y -= 14
            y -= 10
        c.save()
        log.warning("resume.pdf not found - generated a PLACEHOLDER at %s. Replace it with your real resume.",
                    config.RESUME_PATH)
        return config.RESUME_PATH
    except Exception as exc:
        log.error("could not create placeholder resume: %s", exc)
        return None


def build_message(to: str, subject: str, body: str, attach: Optional[Path] = None) -> MIMEMultipart:
    """Multipart message: plain-text body + PDF attachment."""
    msg = MIMEMultipart()
    msg["From"] = config.GMAIL_ADDRESS or "me@example.com"
    msg["To"], msg["Subject"] = to, subject
    msg.attach(MIMEText(body, "plain", "utf-8"))
    if attach and Path(attach).exists():
        part = MIMEApplication(Path(attach).read_bytes(), _subtype="pdf")
        part.add_header("Content-Disposition", "attachment", filename=Path(attach).name)
        msg.attach(part)
    return msg


def build_html_message(to: str, subject: str, html: str) -> MIMEMultipart:
    msg = MIMEMultipart("alternative")
    msg["From"], msg["To"], msg["Subject"] = config.GMAIL_ADDRESS or "me@example.com", to, subject
    msg.attach(MIMEText("Open this email in an HTML-capable client to see the report.", "plain"))
    msg.attach(MIMEText(html, "html", "utf-8"))
    return msg


def send_email(msg: MIMEMultipart, dry_run: bool) -> Tuple[str, Optional[str]]:
    """Returns (status, error). status in {'sent', 'dry_run', 'failed'}."""
    if dry_run:
        safe = re.sub(r"[^a-z0-9]+", "_", msg["To"].lower())
        path = config.EMAIL_PREVIEW_DIR / f"{config.now().strftime('%H%M%S')}_{safe}.eml"
        path.write_text(msg.as_string(), encoding="utf-8")
        return "dry_run", None
    if not (config.GMAIL_ADDRESS and config.GMAIL_APP_PASSWORD):
        return "failed", "GMAIL_ADDRESS / GMAIL_APP_PASSWORD not configured"
    try:
        with smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, context=ssl.create_default_context()) as s:
            s.login(config.GMAIL_ADDRESS, config.GMAIL_APP_PASSWORD)
            s.send_message(msg)
        return "sent", None
    except Exception as exc:
        return "failed", f"{exc.__class__.__name__}: {str(exc)[:150]}"


def human_pause() -> None:
    """15-30 s between live emails to respect Gmail's rate limits."""
    time.sleep(random.uniform(config.EMAIL_DELAY_MIN, config.EMAIL_DELAY_MAX))
