"""Secure per-user Gmail OAuth and credential encryption."""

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
GMAIL_SCOPES = [GMAIL_READ_SCOPE]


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


def create_oauth_flow(state=None):
    client_config, redirect_uri = _oauth_settings()
    if redirect_uri.startswith("http://localhost") or redirect_uri.startswith("http://127.0.0.1"):
        os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"

    flow = Flow.from_client_config(
        client_config,
        scopes=GMAIL_SCOPES,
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
