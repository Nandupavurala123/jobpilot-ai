"""Per-user Gmail OAuth routes for JobPilot AI."""

import secrets
from datetime import datetime, timezone

import requests
from flask import Blueprint, flash, redirect, request, session, url_for
from flask_login import current_user, login_required

from auth.extensions import auth_db
from auth.models import GmailConnection
from auth.mail_models import AgentEvent, GmailMessage, UserJob
from auth.job_alert_parser import classify_alert_source, parse_job_alerts
from auth.job_matching import score_user_jobs
from auth.gmail_service import (
    GMAIL_SCOPES,
    create_oauth_flow,
    encrypt_credentials,
    decrypt_credentials,
    get_gmail_profile,
    fetch_job_alert_messages,
    refresh_credentials,
)

gmail_bp = Blueprint("gmail", __name__, url_prefix="/auth/gmail")


@gmail_bp.route("/connect")
@login_required
def connect():
    try:
        flow = create_oauth_flow()
        authorization_url, state = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
        )
        session["gmail_oauth_state"] = state
        session["gmail_oauth_user_id"] = current_user.id
        return redirect(authorization_url)
    except Exception:
        flash("Unable to start Gmail authorization. Check OAuth configuration.", "error")
        return redirect(url_for("auth.account"))


@gmail_bp.route("/callback")
def callback():
    expected_state = session.pop("gmail_oauth_state", None)
    expected_user_id = session.pop("gmail_oauth_user_id", None)
    returned_state = request.args.get("state", "")

    if not current_user.is_authenticated:
        flash("Please log in again before connecting Gmail.", "error")
        return redirect(url_for("auth.login"))

    if (
        not expected_state
        or not expected_user_id
        or int(expected_user_id) != current_user.id
        or not secrets.compare_digest(expected_state, returned_state)
    ):
        flash("Gmail authorization could not be verified. Please try again.", "error")
        return redirect(url_for("auth.account"))

    if request.args.get("error"):
        flash("Gmail authorization was cancelled or denied.", "error")
        return redirect(url_for("auth.account"))

    try:
        flow = create_oauth_flow(state=expected_state)
        flow.fetch_token(authorization_response=request.url)
        credentials = flow.credentials

        if not credentials.refresh_token:
            flash(
                "Google did not provide offline access. Please reconnect and approve consent.",
                "error",
            )
            return redirect(url_for("auth.account"))

        profile = get_gmail_profile(credentials)
        gmail_address = profile.get("emailAddress", "").strip().lower()

        if not gmail_address:
            raise RuntimeError("Google did not return a Gmail address.")

        connection = GmailConnection.query.filter_by(
            user_id=current_user.id
        ).first()

        if connection is None:
            connection = GmailConnection(user_id=current_user.id)

        connection.gmail_address = gmail_address
        connection.encrypted_credentials = encrypt_credentials(credentials)
        connection.scopes = " ".join(credentials.scopes or GMAIL_SCOPES)
        connection.is_active = True
        # Sending remains disabled until a separate opt-in feature is implemented.
        connection.send_enabled = False

        auth_db.session.add(connection)
        auth_db.session.commit()

        flash("Your Gmail account was securely connected.", "success")

    except Exception as exc:
        import logging
        logging.exception("Gmail OAuth callback failed: %s", type(exc).__name__)
        auth_db.session.rollback()
        flash(
            f"Gmail connection failed ({type(exc).__name__}). Check server logs.",
            "error",
        )

    return redirect(url_for("auth.account"))


@gmail_bp.route("/disconnect", methods=["POST"])
@login_required
def disconnect():
    connection = GmailConnection.query.filter_by(
        user_id=current_user.id,
        is_active=True,
    ).first()

    if connection is None:
        flash("No active Gmail connection was found.", "error")
        return redirect(url_for("auth.account"))

    try:
        credentials = decrypt_credentials(connection.encrypted_credentials)
        token = credentials.refresh_token or credentials.token

        if token:
            response = requests.post(
                "https://oauth2.googleapis.com/revoke",
                data={"token": token},
                timeout=10,
            )
            response.raise_for_status()

        auth_db.session.delete(connection)
        auth_db.session.commit()
        flash("Gmail access revoked and connection removed.", "success")

    except Exception:
        auth_db.session.rollback()
        flash(
            "Unable to confirm Gmail revocation. The saved connection was retained.",
            "error",
        )

    return redirect(url_for("auth.account"))



@gmail_bp.route("/sync", methods=["POST"])
@login_required
def sync():
    """Import the signed-in user's job-alert emails and extract their job links."""
    connection = GmailConnection.query.filter_by(
        user_id=current_user.id, is_active=True
    ).first()
    if connection is None:
        flash("Connect Gmail before syncing job-alert emails.", "error")
        return redirect(url_for("auth.account"))

    try:
        credentials = refresh_credentials(connection)
        messages = fetch_job_alert_messages(credentials, max_results=60)
        imported = jobs_added = 0
        score_ids = []

        for item in messages:
            existing = GmailMessage.query.filter_by(
                user_id=current_user.id,
                gmail_message_id=item["id"],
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
                user_id=current_user.id,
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

            parsed_jobs = parse_job_alerts(
                item.get("html_body", ""),
                item.get("plain_body", ""),
                item.get("subject", ""),
            )
            for job in parsed_jobs:
                exists = UserJob.query.filter_by(
                    user_id=current_user.id, job_url=job["url"]
                ).first()
                if exists:
                    continue
                saved = UserJob(
                    user_id=current_user.id,
                    source="gmail",
                    source_message_id=record.id,
                    job_url=job["url"][:2048],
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

        score_user_jobs(current_user.id, score_ids)
        connection.encrypted_credentials = connection.encrypted_credentials
        auth_db.session.add(AgentEvent(
            user_id=current_user.id,
            event_type="gmail_sync",
            message=f"Gmail sync completed: {imported} new alert emails, {jobs_added} new job links.",
        ))
        auth_db.session.commit()
        flash(
            f"Gmail sync complete: {imported} new alert emails and {jobs_added} new job opportunities.",
            "success",
        )
    except Exception as exc:
        import logging
        logging.exception("Gmail sync failed: %s", type(exc).__name__)
        auth_db.session.rollback()
        flash(
            f"Gmail sync failed ({type(exc).__name__}). Check OAuth permissions and server logs.",
            "error",
        )

    return redirect(url_for("public_home"))
