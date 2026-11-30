"""Shared Gmail import routine used by the dashboard and scheduled worker."""

from datetime import datetime, timezone

from auth.extensions import auth_db
from auth.models import GmailConnection
from auth.mail_models import AgentEvent, GmailMessage, UserJob
from auth.job_alert_parser import classify_alert_source, parse_job_alerts
from auth.job_matching import score_user_jobs
from auth.gmail_service import fetch_job_alert_messages, refresh_credentials


def sync_user_gmail(user_id: int) -> dict:
    connection = GmailConnection.query.filter_by(
        user_id=user_id, is_active=True
    ).first()
    if connection is None:
        return {"connected": False, "emails_added": 0, "jobs_added": 0}

    messages = fetch_job_alert_messages(refresh_credentials(connection), max_results=100)
    imported = jobs_added = 0
    score_ids = []

    for item in messages:
        existing = GmailMessage.query.filter_by(
            user_id=user_id, gmail_message_id=item["id"]
        ).first()
        if existing:
            continue

        try:
            received_at = datetime.fromtimestamp(
                int(item.get("internal_date") or 0) / 1000,
                tz=timezone.utc,
            )
        except (TypeError, ValueError, OSError):
            received_at = datetime.now(timezone.utc)

        source = classify_alert_source(item.get("sender", ""), item.get("subject", ""))
        body = item.get("plain_body") or item.get("snippet") or ""
        record = GmailMessage(
            user_id=user_id,
            gmail_message_id=item["id"],
            sender=item.get("sender", "")[:320],
            subject=item.get("subject", "")[:998],
            snippet=item.get("snippet", "")[:4000],
            body_text=body[:50000],
            source=source,
            received_at=received_at,
        )
        auth_db.session.add(record)
        auth_db.session.flush()
        imported += 1

        for job in parse_job_alerts(
            item.get("html_body", ""),
            item.get("plain_body", ""),
            item.get("subject", ""),
        ):
            url = job["url"][:2048]
            exists = UserJob.query.filter_by(user_id=user_id, job_url=url).first()
            if exists:
                continue
            saved = UserJob(
                user_id=user_id,
                source="gmail",
                source_message_id=record.id,
                job_url=url,
                job_title=job["title"][:300],
                company=job["company"][:200],
                location=job["location"][:200],
                portal=job["portal"][:60],
                description=job["description"][:10000],
            )
            auth_db.session.add(saved)
            auth_db.session.flush()
            score_ids.append(saved.id)
            jobs_added += 1

    score_user_jobs(user_id, score_ids)
    summary = f"Gmail sync completed: {imported} new alert emails, {jobs_added} new job links."
    auth_db.session.add(AgentEvent(
        user_id=user_id, event_type="gmail_sync", message=summary
    ))
    auth_db.session.commit()
    return {"connected": True, "emails_added": imported, "jobs_added": jobs_added}
