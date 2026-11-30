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
    GMAIL_READ_SCOPES,
    GMAIL_SCOPES,
    GMAIL_SEND_SCOPE,
    create_oauth_flow,
    encrypt_credentials,
    decrypt_credentials,
    get_gmail_profile,
    fetch_job_alert_messages,
    refresh_credentials,
)

gmail_bp = Blueprint("gmail", __name__, url_prefix="/auth/gmail")


def _start_gmail_oauth(include_send=False):
    try:
        flow = create_oauth_flow(include_send=include_send)
        authorization_url, state = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
        )
        session["gmail_oauth_state"] = state
        session["gmail_oauth_user_id"] = current_user.id
        session["gmail_oauth_send"] = bool(include_send)
        return redirect(authorization_url)
    except Exception:
        flash("Unable to start Gmail authorization. Check OAuth configuration.", "error")
        return redirect(url_for("auth.account"))


@gmail_bp.route("/connect")
@login_required
def connect():
    return _start_gmail_oauth(include_send=False)


@gmail_bp.route("/connect/send")
@login_required
def connect_send():
    return _start_gmail_oauth(include_send=True)


@gmail_bp.route("/callback")
def callback():
    expected_state = session.pop("gmail_oauth_state", None)
    expected_user_id = session.pop("gmail_oauth_user_id", None)
    include_send = session.pop("gmail_oauth_send", False)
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
        flow = create_oauth_flow(state=expected_state, include_send=include_send)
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

        was_send_enabled = bool(connection and connection.send_enabled)
        if connection is None:
            connection = GmailConnection(user_id=current_user.id)

        connection.gmail_address = gmail_address
        connection.encrypted_credentials = encrypt_credentials(credentials)
        granted_scopes = credentials.scopes or (
            GMAIL_SCOPES if include_send else GMAIL_READ_SCOPES
        )
        connection.scopes = " ".join(granted_scopes)
        connection.is_active = True
        connection.send_enabled = bool(
            was_send_enabled and include_send and GMAIL_SEND_SCOPE in granted_scopes
        )

        auth_db.session.add(connection)
        auth_db.session.commit()

        # Import the user's recent job-alert mail immediately after OAuth.
        # Keep the connection even if the first sync fails; users can retry
        # from Account settings without repeating Google's consent flow.
        try:
            from auth.gmail_sync import sync_user_gmail

            sync_result = sync_user_gmail(current_user.id)
            flash(
                "Gmail connected. Imported "
                f"{sync_result['emails_added']} new alert emails and "
                f"{sync_result['jobs_added']} job opportunities.",
                "success",
            )
        except Exception as sync_exc:
            import logging
            logging.exception(
                "Initial Gmail sync failed for user_id=%s: %s",
                current_user.id,
                type(sync_exc).__name__,
            )
            auth_db.session.rollback()
            flash(
                "Gmail is connected, but the first email sync failed. "
                "Open Account settings and retry Sync job-alert emails.",
                "warning",
            )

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
    """Import recent job-alert messages belonging to the signed-in user."""
    connection = GmailConnection.query.filter_by(
        user_id=current_user.id, is_active=True
    ).first()
    if connection is None:
        flash("Connect Gmail before syncing job-alert emails.", "error")
        return redirect(url_for("auth.account"))

    try:
        from auth.gmail_sync import sync_user_gmail
        result = sync_user_gmail(current_user.id)
        flash(
            f"Gmail sync complete: {result['emails_added']} new alert emails "
            f"and {result['jobs_added']} new job opportunities.",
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
