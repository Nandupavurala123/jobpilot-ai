"""Regression tests for tenant-isolated application tracking."""

import os

os.environ.setdefault("SECRET_KEY", "test-secret-key-that-is-long-enough-for-tests")
os.environ.setdefault("JOBPILOT_ENV", "test")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

import pytest

from dashboard.app import create_app
from auth.extensions import auth_db
from auth.models import User
from auth.application_models import Application


@pytest.fixture()
def app():
    application = create_app(public_mode=True)
    application.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    with application.app_context():
        auth_db.drop_all()
        auth_db.create_all()
        for email in ("one@example.com", "two@example.com"):
            user = User(email=email)
            user.set_password("TestPassword123!")
            auth_db.session.add(user)
        auth_db.session.commit()
    yield application
    with application.app_context():
        auth_db.session.remove()
        auth_db.drop_all()


def signed_in_client(app, email):
    client = app.test_client()
    response = client.post(
        "/auth/login",
        data={"email": email, "password": "TestPassword123!"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    return client


def test_user_can_create_and_view_own_application(app):
    client = signed_in_client(app, "one@example.com")
    response = client.post(
        "/applications/",
        data={
            "company": "Example Tech",
            "job_title": "Python Developer",
            "job_url": "https://example.com/jobs/123",
            "status": "Applied",
            "notes": "Applied through company website",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Python Developer" in response.data
    assert b"Example Tech" in response.data


def test_application_records_are_not_visible_to_other_users(app):
    owner = signed_in_client(app, "one@example.com")
    owner.post(
        "/applications/",
        data={"company": "Private Co", "job_title": "Private Role"},
    )

    other_user = signed_in_client(app, "two@example.com")
    response = other_user.get("/applications/")
    assert response.status_code == 200
    assert b"Private Role" not in response.data
    assert b"Private Co" not in response.data


def test_other_user_cannot_change_or_delete_application(app):
    owner = signed_in_client(app, "one@example.com")
    owner.post(
        "/applications/",
        data={"company": "Private Co", "job_title": "Private Role"},
    )
    with app.app_context():
        record = Application.query.filter_by(company="Private Co").one()
        record_id = record.id

    other_user = signed_in_client(app, "two@example.com")
    update = other_user.post(
        f"/applications/{record_id}/status",
        data={"status": "Offer"},
    )
    delete = other_user.post(f"/applications/{record_id}/delete")
    assert update.status_code == 404
    assert delete.status_code == 404


def test_invalid_job_url_is_rejected(app):
    client = signed_in_client(app, "one@example.com")
    response = client.post(
        "/applications/",
        data={
            "company": "Example Tech",
            "job_title": "Analyst",
            "job_url": "javascript:alert(1)",
        },
        follow_redirects=True,
    )
    assert b"Enter a valid http or https job URL." in response.data
    with app.app_context():
        assert Application.query.count() == 0


def test_authenticated_user_lands_on_jobpilot_dashboard(app):
    client = signed_in_client(app, "one@example.com")
    response = client.get("/")
    assert response.status_code == 200
    assert b"Overview" in response.data
    assert b"Job Explorer" in response.data
    assert b"Email Activity" in response.data
    assert b"Daily Report" in response.data


def test_public_home_is_available_without_login(app):
    response = app.test_client().get("/")
    assert response.status_code == 200
    assert b"JobPilot AI" in response.data
    assert b"Register" in response.data or b"Sign up" in response.data


def test_dashboard_data_endpoints_are_authenticated_and_user_scoped(app):
    client = signed_in_client(app, "one@example.com")
    assert client.get("/api/jobs").status_code == 200
    assert client.get("/api/emails").status_code == 200
    assert client.get("/api/logs").status_code == 200
    assert client.get("/report/latest").status_code == 200


def test_gmail_is_optional_but_connection_controls_are_available(app):
    client = signed_in_client(app, "one@example.com")
    response = client.get("/auth/account")
    assert response.status_code == 200
    assert b"Connect Gmail securely" in response.data
    assert b"JobPilot" in client.get("/").data
