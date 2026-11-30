"""Authenticated, tenant-scoped application tracker routes."""

from datetime import datetime, timezone
from urllib.parse import urlparse

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from auth.extensions import auth_db
from auth.application_models import Application

applications_bp = Blueprint("applications", __name__, url_prefix="/applications")

STATUSES = ("Saved", "Applied", "Assessment", "Interview", "Offer", "Rejected")


def _safe_job_url(value):
    value = (value or "").strip()
    if not value:
        return None
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return value[:2048]


@applications_bp.route("/", methods=["GET", "POST"])
@login_required
def index():
    if request.method == "POST":
        company = (request.form.get("company") or "").strip()
        job_title = (request.form.get("job_title") or "").strip()
        status = (request.form.get("status") or "Applied").strip()
        job_url_raw = request.form.get("job_url") or ""
        notes = (request.form.get("notes") or "").strip()

        if not company or not job_title:
            flash("Company and job title are required.", "error")
        elif len(company) > 160 or len(job_title) > 200:
            flash("Company or job title is too long.", "error")
        elif status not in STATUSES:
            flash("Choose a valid application status.", "error")
        elif job_url_raw.strip() and not _safe_job_url(job_url_raw):
            flash("Enter a valid http or https job URL.", "error")
        else:
            record = Application(
                user_id=current_user.id,
                company=company,
                job_title=job_title,
                job_url=_safe_job_url(job_url_raw),
                status=status,
                notes=notes[:5000] or None,
                applied_at=datetime.now(timezone.utc),
            )
            auth_db.session.add(record)
            auth_db.session.commit()
            flash("Application added to your tracker.", "success")
            return redirect(url_for("applications.index"))

    records = (
        Application.query
        .filter_by(user_id=current_user.id)
        .order_by(Application.applied_at.desc(), Application.id.desc())
        .all()
    )
    return render_template(
        "applications/index.html",
        applications=records,
        statuses=STATUSES,
    )


@applications_bp.route("/<int:application_id>/status", methods=["POST"])
@login_required
def update_status(application_id):
    record = Application.query.filter_by(
        id=application_id, user_id=current_user.id
    ).first_or_404()
    status = (request.form.get("status") or "").strip()
    if status not in STATUSES:
        flash("Choose a valid application status.", "error")
    else:
        record.status = status
        auth_db.session.commit()
        flash("Application status updated.", "success")
    return redirect(url_for("applications.index"))


@applications_bp.route("/<int:application_id>/delete", methods=["POST"])
@login_required
def delete(application_id):
    record = Application.query.filter_by(
        id=application_id, user_id=current_user.id
    ).first_or_404()
    auth_db.session.delete(record)
    auth_db.session.commit()
    flash("Application removed.", "success")
    return redirect(url_for("applications.index"))
