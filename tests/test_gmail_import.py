"""Tests for Gmail alert parsing and tenant isolation."""

import os

os.environ.setdefault("SECRET_KEY", "test-secret-key-that-is-long-enough-for-tests")
os.environ.setdefault("JOBPILOT_ENV", "test")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

import pytest

from dashboard.app import create_app
from auth.extensions import auth_db
from auth.models import User
from auth.mail_models import GmailMessage, GmailSentEmail, UserJob, UserProfile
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
    assert classify_alert_source("recruiter@example.com", "Interview invitation") == "recruiter_reply"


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



def test_hr_outreach_requires_gmail_send_opt_in(app):
    with app.app_context():
        user = User.query.filter_by(email="one@example.com").one()
        job = UserJob(
            user_id=user.id,
            source="scraper",
            job_url="https://www.internshala.com/job/detail/example",
            job_title="Python Intern",
            company="Example",
            portal="internshala",
        )
        auth_db.session.add(job)
        auth_db.session.commit()
        job_id = job.id

    client = login(app, "one@example.com")
    response = client.post(
        f"/agent/jobs/{job_id}/email-hr",
        data={"to_email": "recruiter@example.com"},
    )
    assert response.status_code == 302
    assert "/auth/account" in response.headers["Location"]
    with app.app_context():
        assert GmailSentEmail.query.count() == 0


def test_gmail_oauth_scopes_separate_read_and_send(monkeypatch):
    from types import SimpleNamespace
    from auth import gmail_service

    monkeypatch.setattr(
        gmail_service,
        "_oauth_settings",
        lambda: ({
            "web": {
                "client_id": "client-id",
                "client_secret": "client-secret",
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": ["https://example.test/callback"],
            }
        }, "https://example.test/callback"),
    )
    monkeypatch.setattr(
        gmail_service.Flow,
        "from_client_config",
        lambda config, scopes, state=None: SimpleNamespace(scopes=scopes),
    )
    read_flow = gmail_service.create_oauth_flow()
    send_flow = gmail_service.create_oauth_flow(include_send=True)
    assert gmail_service.GMAIL_SEND_SCOPE not in read_flow.scopes
    assert gmail_service.GMAIL_SEND_SCOPE in send_flow.scopes



def test_gmail_oauth_callback_starts_first_sync(monkeypatch, app):
    from types import SimpleNamespace
    from auth import gmail_routes
    from auth.models import GmailConnection

    client = login(app, "one@example.com")
    with app.app_context():
        user_id = User.query.filter_by(email="one@example.com").one().id

    credentials = SimpleNamespace(
        refresh_token="refresh-token",
        scopes=["https://www.googleapis.com/auth/gmail.readonly"],
    )

    class FakeFlow:
        def __init__(self):
            self.credentials = credentials

        def fetch_token(self, authorization_response):
            assert "code=oauth-test-code" in authorization_response

    monkeypatch.setattr(
        gmail_routes, "create_oauth_flow",
        lambda state=None, include_send=False: FakeFlow(),
    )
    monkeypatch.setattr(
        gmail_routes, "get_gmail_profile",
        lambda credentials: {"emailAddress": "one@gmail.com"},
    )
    monkeypatch.setattr(
        gmail_routes, "encrypt_credentials",
        lambda credentials: "encrypted-test-credentials",
    )
    sync_calls = []
    monkeypatch.setattr(
        "auth.gmail_sync.sync_user_gmail",
        lambda uid: (
            sync_calls.append(uid)
            or {"connected": True, "emails_added": 4, "jobs_added": 7}
        ),
    )

    with client.session_transaction() as session:
        session["gmail_oauth_state"] = "csrf-state"
        session["gmail_oauth_user_id"] = user_id
        session["gmail_oauth_send"] = False

    response = client.get(
        "/auth/gmail/callback?state=csrf-state&code=oauth-test-code"
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/auth/account")
    assert sync_calls == [user_id]

    with app.app_context():
        connection = GmailConnection.query.filter_by(user_id=user_id).one()
        assert connection.gmail_address == "one@gmail.com"
        assert connection.is_active is True


def test_profile_records_are_independent_per_account(app):
    with app.app_context():
        first = User.query.filter_by(email="one@example.com").one()
        second = User.query.filter_by(email="two@example.com").one()
        auth_db.session.add_all([
            UserProfile(user_id=first.id, skills="Python, SQL", target_roles="Data Analyst"),
            UserProfile(user_id=second.id, skills="Java, Selenium", target_roles="QA Engineer"),
        ])
        auth_db.session.commit()
        first_profile = UserProfile.query.filter_by(user_id=first.id).one()
        second_profile = UserProfile.query.filter_by(user_id=second.id).one()
        assert first_profile.skills == "Python, SQL"
        assert second_profile.skills == "Java, Selenium"
        assert first_profile.target_roles != second_profile.target_roles


def test_other_user_cannot_change_another_users_job(app):
    with app.app_context():
        owner = User.query.filter_by(email="one@example.com").one()
        job = UserJob(
            user_id=owner.id,
            source="scraper",
            job_url="https://example.com/private-job",
            job_title="Private Python Role",
            company="Private Company",
            portal="remoteok",
        )
        auth_db.session.add(job)
        auth_db.session.commit()
        job_id = job.id

    other = login(app, "two@example.com")
    response = other.post(
        f"/agent/jobs/{job_id}/status",
        data={"status": "applied"},
    )
    assert response.status_code == 404
    assert b"Private Python Role" not in other.get("/api/jobs").data
    with app.app_context():
        assert UserJob.query.filter_by(id=job_id).one().status == "new"
