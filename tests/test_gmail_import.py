"""Tests for Gmail alert parsing and tenant isolation."""

import os

os.environ.setdefault("SECRET_KEY", "test-secret-key-that-is-long-enough-for-tests")
os.environ.setdefault("JOBPILOT_ENV", "test")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

import pytest

from dashboard.app import create_app
from auth.extensions import auth_db
from auth.models import User
from auth.mail_models import GmailMessage, UserJob, UserProfile
from auth.job_matching import _role_category
from auth.job_alert_parser import parse_job_alerts, classify_alert_source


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


def login(app, email):
    client = app.test_client()
    response = client.post(
        "/auth/login",
        data={"email": email, "password": "TestPassword123!"},
    )
    assert response.status_code == 302
    return client


def test_linkedin_and_naukri_job_alert_links_are_extracted():
    html = """
    <html><body>
      <a href="https://www.linkedin.com/jobs/view/123456/">Python Developer</a>
      <a href="https://www.naukri.com/job-listings-data-analyst-987">Data Analyst</a>
      <a href="https://www.linkedin.com/help/linkedin">Help center</a>
      <a href="https://example.com/unrelated">Click here</a>
    </body></html>
    """
    jobs = parse_job_alerts(html, subject="Recommended jobs")
    assert len(jobs) == 2
    assert jobs[0]["portal"] == "linkedin"
    assert jobs[0]["title"] == "Python Developer"
    assert jobs[1]["portal"] == "naukri"


def test_alert_sender_classification():
    assert classify_alert_source("jobs-noreply@linkedin.com", "Jobs you may like") == "linkedin"
    assert classify_alert_source("alerts@naukri.com", "Recommended for you") == "naukri"
    assert classify_alert_source("no-reply@foundit.in", "New jobs") == "foundit"


def test_gmail_messages_and_jobs_are_private_per_account(app):
    with app.app_context():
        first = User.query.filter_by(email="one@example.com").one()
        auth_db.session.add(GmailMessage(
            user_id=first.id,
            gmail_message_id="message-private-1",
            sender="alerts@naukri.com",
            subject="Private job alert",
            body_text="private inbox content",
            source="naukri",
        ))
        auth_db.session.add(UserJob(
            user_id=first.id,
            source="gmail",
            job_url="https://www.naukri.com/job-listings-private-1",
            job_title="Private candidate opportunity",
            company="Private Company",
            portal="naukri",
            description="private job description",
        ))
        auth_db.session.commit()

    other = login(app, "two@example.com")
    emails = other.get("/api/emails")
    jobs = other.get("/api/jobs")
    assert emails.status_code == 200
    assert jobs.status_code == 200
    assert b"private inbox content" not in emails.data
    assert b"Private candidate opportunity" not in jobs.data


def test_gmail_sync_requires_connection(app):
    client = login(app, "one@example.com")
    response = client.post("/auth/gmail/sync")
    assert response.status_code == 302
    assert "/auth/account" in response.headers["Location"]


def test_user_can_open_full_jobpilot_dashboard(app):
    client = login(app, "one@example.com")
    response = client.get("/")
    assert response.status_code == 200
    assert b"Overview" in response.data
    assert b"Job Explorer" in response.data
    assert b"Email Activity" in response.data
    assert b"Daily Report" in response.data



def test_role_categories_keep_primary_alternative_senior_and_other():
    profile = UserProfile(
        user_id=1,
        skills="Python, SQL",
        target_roles="Data Analyst, Python Developer",
        alternative_roles="BPO, Process Associate",
    )
    assert _role_category(UserJob(job_title="Python Developer"), profile) == "primary"
    assert _role_category(UserJob(job_title="Process Associate"), profile) == "alternative"
    assert _role_category(UserJob(job_title="Senior Data Analyst"), profile) == "senior"
    assert _role_category(UserJob(job_title="Graphic Designer"), profile) == "other"
