"""Authenticated per-user job discovery and approval queue."""

from flask import Blueprint, flash, redirect, url_for
from flask_login import current_user, login_required
from urllib.parse import urlparse

import config
from auth.extensions import auth_db
from auth.mail_models import AgentEvent, UserJob, UserProfile
from auth.application_models import Application
from auth.job_matching import score_user_jobs

agent_bp = Blueprint("agent", __name__, url_prefix="/agent")


@agent_bp.route("/discover", methods=["POST"])
@login_required
def discover():
    """Run the existing public scrapers and save results only to this user's workspace."""
    try:
        from database import db_manager
        from scrapers import run_all_scrapers
        from agent.nodes.filter_node import evaluate_job

        db_manager.init_db()
        jobs, summary = run_all_scrapers()
        added_ids = []
        skipped = 0

        for item in jobs[:250]:
            url = (item.get("url") or "").strip()
            parsed = urlparse(url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                skipped += 1
                continue
            keep, reason = evaluate_job(item)
            if not keep:
                skipped += 1
                continue
            existing = UserJob.query.filter_by(
                user_id=current_user.id, job_url=url[:2048]
            ).first()
            if existing:
                continue
            record = UserJob(
                user_id=current_user.id,
                source="scraper",
                job_url=url[:2048],
                job_title=(item.get("title") or "Untitled opportunity")[:300],
                company=(item.get("company") or "Unknown")[:200],
                location=(item.get("location") or "Not specified")[:200],
                portal=(item.get("portal") or "unknown")[:60],
                description=(item.get("description") or "")[:10000],
            )
            auth_db.session.add(record)
            auth_db.session.flush()
            added_ids.append(record.id)

        score_user_jobs(current_user.id, added_ids)
        summary_text = (
            f"Job discovery finished: {len(jobs)} listings collected, "
            f"{len(added_ids)} new opportunities saved, {skipped} filtered."
        )
        auth_db.session.add(AgentEvent(
            user_id=current_user.id,
            event_type="job_discovery",
            message=summary_text + " Sources: " + ", ".join(
                f"{name}={data.get('count', 0)}" for name, data in summary.items()
            ),
        ))
        auth_db.session.commit()
        flash(summary_text, "success" if added_ids else "info")
    except Exception as exc:
        import logging
        logging.exception("Per-user job discovery failed: %s", type(exc).__name__)
        auth_db.session.rollback()
        flash(f"Job discovery failed ({type(exc).__name__}). Check server logs.", "error")
    return redirect(url_for("public_home"))


@agent_bp.route("/jobs/<int:job_id>/status", methods=["POST"])
@login_required
def update_job_status(job_id):
    from flask import request

    job = UserJob.query.filter_by(id=job_id, user_id=current_user.id).first_or_404()
    status = (request.form.get("status") or "").strip()
    if status not in {"new", "approval_required", "applied", "manual_required", "rejected"}:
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
    if not parsed.hostname or not parsed.hostname.endswith("internshala.com"):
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
