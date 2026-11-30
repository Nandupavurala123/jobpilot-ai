"""Authenticated per-user job discovery and approval queue."""

from flask import Blueprint, flash, redirect, request, url_for
from flask_login import current_user, login_required
from urllib.parse import urlparse

import config
from auth.extensions import auth_db
from auth.mail_models import AgentEvent, UserJob, UserProfile, GmailSentEmail
from auth.application_models import Application
from auth.models import GmailConnection
from auth.job_matching import score_user_jobs

agent_bp = Blueprint("agent", __name__, url_prefix="/agent")


@agent_bp.route("/discover", methods=["POST"])
@login_required
def discover():
    """Run the tenant-safe LangGraph discovery and matching workflow."""
    try:
        from auth.tenant_agent import build_tenant_graph
        result = build_tenant_graph().invoke({"user_id": current_user.id})
        summary = result.get("summary", "Job discovery completed.")
        flash(summary, "success" if result.get("added_ids") else "info")
    except Exception as exc:
        import logging
        logging.exception("Per-user LangGraph run failed: %s", type(exc).__name__)
        auth_db.session.rollback()
        flash(f"Job discovery failed ({type(exc).__name__}). Check server logs.", "error")
    return redirect(url_for("public_home"))


@agent_bp.route("/jobs/<int:job_id>/status", methods=["POST"])
@login_required
def update_job_status(job_id):
    from flask import request

    job = UserJob.query.filter_by(id=job_id, user_id=current_user.id).first_or_404()
    status = (request.form.get("status") or "").strip()
    if status not in {"new", "approval_required", "applied", "manual_required", "rejected", "failed"}:
        flash("Invalid job status.", "error")
    else:
        job.status = status
        auth_db.session.add(AgentEvent(
            user_id=current_user.id,
            event_type="job_status",
            message=f"{job.job_title} at {job.company}: status changed to {status}.",
        ))
        auth_db.session.commit()
        flash("Job status updated.", "success")
    return redirect(url_for("public_home"))



@agent_bp.route("/jobs/<int:job_id>/save", methods=["POST"])
@login_required
def save_to_applications(job_id):
    job = UserJob.query.filter_by(id=job_id, user_id=current_user.id).first_or_404()
    existing = Application.query.filter_by(
        user_id=current_user.id, job_url=job.job_url
    ).first()
    if existing is None:
        auth_db.session.add(Application(
            user_id=current_user.id,
            company=job.company,
            job_title=job.job_title,
            job_url=job.job_url,
            status="Saved",
            notes="Saved from JobPilot AI Job Explorer.",
        ))
        job.status = "approval_required"
        auth_db.session.add(AgentEvent(
            user_id=current_user.id,
            event_type="application_saved",
            message=f"Saved {job.job_title} at {job.company} to My Applications.",
        ))
        auth_db.session.commit()
        flash("Opportunity saved to My Applications.", "success")
    else:
        flash("This opportunity is already in My Applications.", "info")
    return redirect(url_for("public_home"))



@agent_bp.route("/jobs/<int:job_id>/approve-and-apply", methods=["POST"])
@login_required
def approve_and_apply(job_id):
    """Submit only after per-user opt-in and an explicit per-job approval click."""
    import os
    import tempfile
    from datetime import datetime, timezone
    from pathlib import Path
    from urllib.parse import urlparse

    from auth.application_models import Application

    job = UserJob.query.filter_by(id=job_id, user_id=current_user.id).first_or_404()
    profile = UserProfile.query.filter_by(user_id=current_user.id).first()

    if not profile or not profile.auto_apply_enabled:
        flash("Enable auto-apply in Account settings before approving submissions.", "error")
        return redirect(url_for("public_home"))

    if job.portal not in config.AUTO_APPLY_PORTALS:
        job.status = "manual_required"
        auth_db.session.add(AgentEvent(
            user_id=current_user.id, event_type="manual_review",
            message=f"{job.job_title} requires manual application; {job.portal} is not an enabled auto-apply portal.",
        ))
        auth_db.session.commit()
        flash("This portal is not supported for auto-apply. The job remains in your manual review queue.", "info")
        return redirect(url_for("public_home"))

    parsed = urlparse(job.job_url)
    host = (parsed.hostname or "").lower()
    if host != "internshala.com" and not host.endswith(".internshala.com"):
        flash("The job URL does not match the supported Internshala portal.", "error")
        return redirect(url_for("public_home"))

    if not profile.full_name or not profile.phone or not profile.resume_data:
        flash("Complete your name, phone and PDF resume in Account settings first.", "error")
        return redirect(url_for("auth.account"))

    duplicate = Application.query.filter_by(
        user_id=current_user.id, job_url=job.job_url
    ).first()
    if duplicate or job.status == "applied":
        flash("Duplicate protection stopped this application; it is already recorded.", "info")
        return redirect(url_for("public_home"))

    local_now = config.now()
    day_start = datetime.combine(
        local_now.date(), datetime.min.time(), tzinfo=local_now.tzinfo
    )
    applied_today = UserJob.query.filter(
        UserJob.user_id == current_user.id,
        UserJob.status == "applied",
        UserJob.applied_date >= day_start,
    ).count()
    if applied_today >= config.MAX_APPLY_PER_DAY:
        job.status = "manual_required"
        auth_db.session.add(AgentEvent(
            user_id=current_user.id, event_type="apply_limit",
            message=f"Daily auto-apply limit ({config.MAX_APPLY_PER_DAY}) reached; {job.job_title} queued for manual application.",
        ))
        auth_db.session.commit()
        flash("Your daily auto-apply limit has been reached. This job remains in the manual queue.", "info")
        return redirect(url_for("public_home"))

    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(prefix="jobpilot_resume_", suffix=".pdf", delete=False) as handle:
            handle.write(profile.resume_data)
            temp_path = handle.name

        from tools.auto_apply import apply
        result = apply(
            {
                "url": job.job_url,
                "title": job.job_title,
                "company": job.company,
                "portal": job.portal,
            },
            {
                "name": profile.full_name,
                "email": current_user.email,
                "phone": profile.phone,
                "resume_path": temp_path,
            },
            dry_run=False,
        )
        outcome = result.get("outcome", "manual_required")
        if outcome == "applied":
            job.status = "applied"
            job.applied_date = datetime.now(timezone.utc)
            auth_db.session.add(Application(
                user_id=current_user.id,
                company=job.company,
                job_title=job.job_title,
                job_url=job.job_url,
                status="Applied",
                notes="Submitted by JobPilot AI on supported portal.",
                applied_at=datetime.now(timezone.utc),
            ))
            flash("Application submitted. Check the portal confirmation and My Applications.", "success")
        elif outcome == "failed":
            job.status = "failed"
            flash("Auto-apply failed. The job remains available for manual application.", "error")
        else:
            job.status = "manual_required"
            flash("The portal needs manual completion. JobPilot did not bypass verification or required questions.", "info")

        auth_db.session.add(AgentEvent(
            user_id=current_user.id,
            event_type="auto_apply",
            message=f"{job.job_title} at {job.company}: {outcome} — {result.get('detail', '')}"[:990],
        ))
        auth_db.session.commit()
    except Exception as exc:
        auth_db.session.rollback()
        flash(f"Auto-apply could not complete ({type(exc).__name__}). Please apply manually.", "error")
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)

    return redirect(url_for("public_home"))



@agent_bp.route("/jobs/<int:job_id>/find-hr", methods=["POST"])
@login_required
def find_hr_contact(job_id):
    job = UserJob.query.filter_by(id=job_id, user_id=current_user.id).first_or_404()
    try:
        from database import db_manager
        from tools.email_finder import find_hr_email
        db_manager.init_db()
        contact = find_hr_email(
            {"company": job.company, "company_domain": ""},
            require_mx=True,
        )
        if contact and contact.get("verified") and contact.get("email"):
            job.hr_email = contact["email"][:320]
            auth_db.session.add(AgentEvent(
                user_id=current_user.id,
                event_type="hr_contact",
                message=f"Found an MX-verified suggested HR contact for {job.company}: {job.hr_email}",
            ))
            auth_db.session.commit()
            flash("Suggested HR address found and MX-checked. Confirm it before sending.", "success")
        else:
            flash("No MX-verified HR address found. Enter a recruiter email you have verified manually.", "info")
    except Exception as exc:
        auth_db.session.rollback()
        flash(f"HR contact lookup failed ({type(exc).__name__}).", "error")
    return redirect(url_for("public_home"))


@agent_bp.route("/jobs/<int:job_id>/email-hr", methods=["POST"])
@login_required
def email_hr(job_id):
    from datetime import datetime, timezone
    from email_validator import validate_email
    from auth.gmail_service import GMAIL_SEND_SCOPE, refresh_credentials, send_gmail_message
    from auth.email_drafter import draft_application_email
    from auth.models import GmailConnection
    from tools.email_finder import mx_valid

    job = UserJob.query.filter_by(id=job_id, user_id=current_user.id).first_or_404()
    connection = GmailConnection.query.filter_by(
        user_id=current_user.id, is_active=True
    ).first()
    profile = UserProfile.query.filter_by(user_id=current_user.id).first()

    if not connection or not connection.send_enabled:
        flash("Enable Gmail sending in Account settings before sending outreach.", "error")
        return redirect(url_for("auth.account"))
    if GMAIL_SEND_SCOPE not in (connection.scopes or ""):
        flash("Reconnect Gmail to grant the send permission before using outreach.", "error")
        return redirect(url_for("auth.account"))
    if not profile or not profile.full_name or not profile.resume_data:
        flash("Complete your name and upload your PDF resume in Account settings first.", "error")
        return redirect(url_for("auth.account"))

    recipient = (request.form.get("to_email") or job.hr_email or "").strip()
    try:
        validate_email(recipient, check_deliverability=False)
    except Exception:
        flash("Enter a valid HR or recruiter email address.", "error")
        return redirect(url_for("public_home"))
    domain = recipient.rsplit("@", 1)[-1].lower()
    if mx_valid(domain) is not True:
        flash("The recipient domain has no verified MX records. No email was sent.", "error")
        return redirect(url_for("public_home"))

    if GmailSentEmail.query.filter_by(
        user_id=current_user.id, user_job_id=job.id
    ).first():
        flash("An outreach email was already sent for this job. Duplicate protection stopped another send.", "info")
        return redirect(url_for("public_home"))

    local_now = config.now()
    day_start = datetime.combine(local_now.date(), datetime.min.time(), tzinfo=local_now.tzinfo)
    sent_today = GmailSentEmail.query.filter(
        GmailSentEmail.user_id == current_user.id,
        GmailSentEmail.sent_at >= day_start,
        GmailSentEmail.status == "sent",
    ).count()
    if sent_today >= config.MAX_EMAILS_PER_DAY:
        flash("Your daily HR outreach email limit has been reached.", "info")
        return redirect(url_for("public_home"))

    try:
        draft = draft_application_email({
            "job_title": job.job_title,
            "company": job.company,
            "description": job.description,
        }, profile)
        credentials = refresh_credentials(connection)
        message_id = send_gmail_message(
            credentials,
            recipient,
            draft["subject"],
            draft["body"],
            attachment_data=profile.resume_data,
            attachment_name=profile.resume_filename or "resume.pdf",
        )
        record = GmailSentEmail(
            user_id=current_user.id,
            user_job_id=job.id,
            recipient=recipient,
            subject=draft["subject"],
            body=draft["body"],
            gmail_message_id=message_id,
            status="sent",
        )
        job.hr_email = recipient
        job.status = "email_sent"
        auth_db.session.add(record)
        auth_db.session.add(AgentEvent(
            user_id=current_user.id,
            event_type="hr_email_sent",
            message=f"Sent a user-approved HR outreach email for {job.job_title} at {job.company}.",
        ))
        auth_db.session.commit()
        flash("HR outreach email sent from your connected Gmail account. Check Email Activity for the record.", "success")
    except Exception as exc:
        auth_db.session.rollback()
        import logging
        logging.exception("Per-user Gmail send failed: %s", type(exc).__name__)
        flash(f"Gmail could not send this email ({type(exc).__name__}). No success was recorded.", "error")
    return redirect(url_for("public_home"))
