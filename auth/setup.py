"""Initialize secure authentication services for JobPilot AI."""

import os
from pathlib import Path

from flask import Flask
from flask_login import LoginManager
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_migrate import Migrate
from flask_wtf.csrf import CSRFProtect
from dotenv import load_dotenv

from auth.extensions import auth_db

login_manager = LoginManager()
csrf = CSRFProtect()
migrate = Migrate()

limiter = Limiter(
    key_func=get_remote_address,
    default_limits=[],
)


def configure_auth(app: Flask) -> None:
    """Configure account storage and authentication extensions."""

    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    secret_key = os.getenv("SECRET_KEY", "").strip()
    environment = os.getenv("JOBPILOT_ENV", "development").lower()

    if not secret_key:
        raise RuntimeError("SECRET_KEY must be configured.")

    if environment == "production" and len(secret_key) < 32:
        raise RuntimeError("Production SECRET_KEY is too short.")

    rate_limit_storage = os.getenv(
        "RATELIMIT_STORAGE_URI", ""
    ).strip()

    if environment == "production" and not rate_limit_storage:
        raise RuntimeError(
            "RATELIMIT_STORAGE_URI is required in production. "
            "Configure a Redis connection."
        )

    database_url = os.getenv("DATABASE_URL", "").strip()

    if database_url.startswith("postgres://"):
        database_url = database_url.replace(
            "postgres://", "postgresql+psycopg://", 1
        )

    if database_url.startswith("postgresql://"):
        database_url = database_url.replace(
            "postgresql://", "postgresql+psycopg://", 1
        )

    if not database_url:
        if environment == "production":
            raise RuntimeError("DATABASE_URL is required in production.")

        instance_dir = Path(__file__).resolve().parents[1] / "instance"
        instance_dir.mkdir(parents=True, exist_ok=True)
        database_url = f"sqlite:///{instance_dir / 'jobpilot_auth.sqlite3'}"

    app.config.update(
        SECRET_KEY=secret_key,
        SQLALCHEMY_DATABASE_URI=database_url,
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=(environment == "production"),
        REMEMBER_COOKIE_HTTPONLY=True,
        REMEMBER_COOKIE_SECURE=(environment == "production"),
        WTF_CSRF_ENABLED=True,
        WTF_CSRF_TIME_LIMIT=3600,
        RATELIMIT_STORAGE_URI=rate_limit_storage or "memory://",
    )

    auth_db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    migrate.init_app(app, auth_db)
    limiter.init_app(app)

    login_manager.login_view = "auth.login"
    login_manager.login_message = "Please log in to access JobPilot AI."
    login_manager.login_message_category = "info"

    from auth.models import User

    @login_manager.user_loader
    def load_user(user_id: str):
        try:
            return auth_db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None
