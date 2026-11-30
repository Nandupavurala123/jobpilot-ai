"""Secure per-user Gmail OAuth and credential encryption."""

import base64
import json
import os
from pathlib import Path

from cryptography.fernet import Fernet
from dotenv import load_dotenv
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

GMAIL_READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
GMAIL_READ_SCOPES = [GMAIL_READ_SCOPE]
GMAIL_SCOPES = [GMAIL_READ_SCOPE, GMAIL_SEND_SCOPE]


def _oauth_settings():
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", "").strip()

    if not all([client_id, client_secret, redirect_uri]):
        raise RuntimeError("Google OAuth settings are incomplete.")

    return {
        "web": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [redirect_uri],
        }
    }, redirect_uri


def create_oauth_flow(state=None, include_send=False):
    client_config, redirect_uri = _oauth_settings()
    if redirect_uri.startswith("http://localhost") or redirect_uri.startswith("http://127.0.0.1"):
        os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"

    flow = Flow.from_client_config(
        client_config,
        scopes=GMAIL_SCOPES if include_send else GMAIL_READ_SCOPES,
        state=state,
    )
    flow.redirect_uri = redirect_uri
    return flow


def _fernet():
    key = os.getenv("GMAIL_TOKEN_ENCRYPTION_KEY", "").strip()
    if not key:
        raise RuntimeError("Gmail token encryption key is missing.")
    try:
        return Fernet(key.encode())
    except Exception as exc:
        raise RuntimeError("Gmail token encryption key is invalid.") from exc


def encrypt_credentials(credentials):
    """Encrypt the complete OAuth credential JSON before database storage."""
    payload = credentials.to_json().encode("utf-8")
    return _fernet().encrypt(payload).decode("utf-8")


def decrypt_credentials(encrypted_value):
    """Decrypt credentials belonging to the requested user's connection."""
    payload = _fernet().decrypt(encrypted_value.encode("utf-8"))
    return Credentials.from_authorized_user_info(
        json.loads(payload.decode("utf-8")),
        scopes=GMAIL_SCOPES,
    )


def get_gmail_profile(credentials):
    """Return the email address of the Gmail account that authorized access."""
    service = build(
        "gmail",
        "v1",
        credentials=credentials,
        cache_discovery=False,
    )
    return service.users().getProfile(userId="me").execute()


def refresh_credentials(connection):
    """Refresh an expired user's token and save its encrypted replacement."""
    credentials = decrypt_credentials(connection.encrypted_credentials)

    if credentials.expired:
        if not credentials.refresh_token:
            raise RuntimeError("Gmail authorization expired. Reconnect Gmail.")
        credentials.refresh(Request())
        connection.encrypted_credentials = encrypt_credentials(credentials)

    return credentials



def _decode_body(data: str) -> str:
    if not data:
        return ""
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding).decode("utf-8", errors="replace")


def _collect_parts(payload: dict) -> tuple[str, str]:
    """Return plain-text and HTML bodies from a Gmail MIME payload."""
    plain, html = [], []

    def visit(part):
        mime = (part.get("mimeType") or "").lower()
        body = part.get("body") or {}
        data = _decode_body(body.get("data", ""))
        if mime == "text/plain" and data:
            plain.append(data)
        elif mime == "text/html" and data:
            html.append(data)
        for child in part.get("parts", []) or []:
            visit(child)

    visit(payload or {})
    return "\n".join(plain), "\n".join(html)


def fetch_job_alert_messages(credentials, max_results: int = 60) -> list[dict]:
    """Fetch recent job-alert emails only; caller must scope storage by user_id."""
    service = build("gmail", "v1", credentials=credentials, cache_discovery=False)
    query = (
        "newer_than:45d -in:sent -in:spam -in:trash "
        "{from:(linkedin.com) from:(naukri.com) from:(foundit.in) "
        "from:(monsterindia.com) from:(internshala.com) "
        "subject:(application) subject:(interview) subject:(assessment) "
        "subject:(offer) subject:(recruiter) subject:(hiring)}"
    )
    results = []
    page_token = None
    while len(results) < max_results:
        params = {
            "userId": "me",
            "q": query,
            "maxResults": min(100, max_results - len(results)),
        }
        if page_token:
            params["pageToken"] = page_token
        listing = service.users().messages().list(**params).execute()
        for item in listing.get("messages", []) or []:
            message = service.users().messages().get(
                userId="me", id=item["id"], format="full"
            ).execute()
            payload = message.get("payload", {}) or {}
            headers = {
                (h.get("name") or "").lower(): h.get("value", "")
                for h in payload.get("headers", []) or []
            }
            plain, html = _collect_parts(payload)
            results.append({
                "id": message.get("id", item["id"]),
                "sender": headers.get("from", "")[:320],
                "subject": headers.get("subject", "")[:998],
                "snippet": message.get("snippet", "")[:4000],
                "plain_body": plain[:50000],
                "html_body": html[:100000],
                "internal_date": message.get("internalDate"),
            })
            if len(results) >= max_results:
                break
        page_token = listing.get("nextPageToken")
        if not page_token:
            break
    return results



def send_gmail_message(
    credentials, recipient: str, subject: str, body: str,
    attachment_data: bytes | None = None, attachment_name: str = "resume.pdf",
) -> str:
    """Send one user-approved email from the connected Gmail account."""
    from email.message import EmailMessage

    message = EmailMessage()
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)
    if attachment_data:
        message.add_attachment(
            attachment_data,
            maintype="application",
            subtype="pdf",
            filename=attachment_name or "resume.pdf",
        )
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii").rstrip("=")
    service = build("gmail", "v1", credentials=credentials, cache_discovery=False)
    result = service.users().messages().send(
        userId="me", body={"raw": raw}
    ).execute()
    return result.get("id", "")
