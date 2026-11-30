"""Registration, login and logout routes."""

from urllib.parse import urlparse

from flask import (
    Blueprint,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy.exc import IntegrityError

from auth.extensions import auth_db
from auth.forms import LoginForm, RegisterForm
from auth.models import User, GmailConnection
from auth.mail_models import UserProfile, AgentEvent, UserJob
from auth.setup import limiter

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


def _safe_next_url(target):
    """Allow only relative local redirects."""
    if not target:
        return None

    parsed = urlparse(target)

    if parsed.scheme or parsed.netloc or not parsed.path.startswith("/"):
        return None

    if target.startswith("//"):
        return None

    return target


@auth_bp.route("/register", methods=["GET", "POST"])
@limiter.limit("3 per hour", methods=["POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("public_home"))

    form = RegisterForm()

    if form.validate_on_submit():
        email = form.email.data.strip().lower()

        if User.query.filter_by(email=email).first():
            flash("An account with this email already exists.", "error")
            return render_template("auth/register.html", form=form)

        user = User(email=email)
        user.set_password(form.password.data)

        try:
            auth_db.session.add(user)
            auth_db.session.commit()
        except IntegrityError:
            auth_db.session.rollback()
            flash("Unable to create this account. Please try again.", "error")
            return render_template("auth/register.html", form=form)

        session.clear()
        login_user(user)
        flash("Your JobPilot AI account has been created.", "success")
        return redirect(url_for("public_home"))

    return render_template("auth/register.html", form=form)


@auth_bp.route("/login", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("public_home"))

    form = LoginForm()

    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        user = User.query.filter_by(email=email).first()

        if user and user.is_active and user.check_password(form.password.data):
            session.clear()
            login_user(user, remember=form.remember.data)
            flash("Welcome back to JobPilot AI.", "success")

            destination = _safe_next_url(request.args.get("next"))
            return redirect(destination or url_for("public_home"))

        flash("Invalid email or password.", "error")

    return render_template("auth/login.html", form=form)


@auth_bp.route("/account")
@login_required
def account():
    profile = UserProfile.query.filter_by(user_id=current_user.id).first()
    if profile is None:
        profile = UserProfile(user_id=current_user.id)
        auth_db.session.add(profile)
        auth_db.session.commit()
    gmail_connection = GmailConnection.query.filter_by(
        user_id=current_user.id, is_active=True
    ).first()
    return render_template(
        "auth/account.html",
        profile=profile,
        gmail_connection=gmail_connection,
    )


@auth_bp.route("/profile", methods=["POST"])
@login_required
def save_profile():
    profile = UserProfile.query.filter_by(user_id=current_user.id).first()
    if profile is None:
        profile = UserProfile(user_id=current_user.id)
        auth_db.session.add(profile)

    full_name = (request.form.get("full_name") or "").strip()
    skills = (request.form.get("skills") or "").strip()
    target_roles = (request.form.get("target_roles") or "").strip()
    alternative_roles = (request.form.get("alternative_roles") or "").strip()
    locations = (request.form.get("preferred_locations") or "").strip()
    phone = (request.form.get("phone") or "").strip()
    upload = request.files.get("resume")
    resume_data = None
    resume_filename = ""
    if upload and upload.filename:
        resume_data = upload.read(5 * 1024 * 1024 + 1)
        resume_filename = upload.filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1][:255]
    try:
        years = int(request.form.get("years_experience") or 0)
    except (TypeError, ValueError):
        years = -1

    invalid_resume = bool(resume_data is not None and (
        len(resume_data) > 5 * 1024 * 1024 or not resume_data.startswith(b"%PDF-")
    ))
    if (
        len(full_name) > 160 or len(phone) > 40 or len(skills) > 2000
        or len(target_roles) > 2000 or len(alternative_roles) > 1000
        or len(locations) > 500 or not 0 <= years <= 50 or invalid_resume
    ):
        flash("Check your profile details. Resume must be a valid PDF under 5 MB.", "error")
    else:
        profile.full_name = full_name
        profile.phone = phone
        profile.skills = skills
        profile.target_roles = target_roles
        profile.alternative_roles = alternative_roles
        profile.preferred_locations = locations
        profile.years_experience = years
        profile.auto_apply_enabled = request.form.get("auto_apply_enabled") == "on"
        gmail_connection = GmailConnection.query.filter_by(
            user_id=current_user.id, is_active=True
        ).first()
        if gmail_connection:
            gmail_connection.send_enabled = request.form.get("send_email_enabled") == "on"
        if resume_data is not None:
            profile.resume_data = resume_data
            profile.resume_filename = resume_filename
        auth_db.session.add(AgentEvent(
            user_id=current_user.id,
            event_type="profile",
            message="Candidate profile updated; personalized matching refreshed.",
        ))
        auth_db.session.flush()
        from auth.job_matching import score_user_jobs
        ids = [row.id for row in UserJob.query.filter_by(user_id=current_user.id).all()]
        score_user_jobs(current_user.id, ids)
        auth_db.session.commit()
        flash("Your profile was saved and job matching was refreshed.", "success")

    return redirect(url_for("auth.account"))


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("auth.login"))
