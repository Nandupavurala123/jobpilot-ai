"""Authenticated per-user job discovery and approval queue."""

from flask import Blueprint, flash, redirect, url_for
from flask_login import current_user, login_required
from urllib.parse import urlparse

import config
from auth.extensions import auth_db
from auth.mail_models import AgentEvent, UserJob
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
