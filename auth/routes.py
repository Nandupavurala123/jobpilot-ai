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
from auth.models import User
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
        return redirect(url_for("auth.account"))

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
        return redirect(url_for("auth.account"))

    return render_template("auth/register.html", form=form)


@auth_bp.route("/login", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("auth.account"))

    form = LoginForm()

    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        user = User.query.filter_by(email=email).first()

        if user and user.is_active and user.check_password(form.password.data):
            session.clear()
            login_user(user, remember=form.remember.data)
            flash("Welcome back to JobPilot AI.", "success")

            destination = _safe_next_url(request.args.get("next"))
            return redirect(destination or url_for("auth.account"))

        flash("Invalid email or password.", "error")

    return render_template("auth/login.html", form=form)


@auth_bp.route("/account")
@login_required
def account():
    from auth.models import GmailConnection
    gmail_connection = GmailConnection.query.filter_by(
        user_id=current_user.id,
        is_active=True,
    ).first()
    return render_template(
        "auth/account.html",
        gmail_connection=gmail_connection,
    )


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("auth.login"))
