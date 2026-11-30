import os
import re

os.environ["DATABASE_URL"] = "sqlite:///:memory:"

from dashboard.app import create_app
from auth.extensions import auth_db
from auth.models import User

app = create_app(public_mode=True)
app.config["TESTING"] = True
client = app.test_client()

with app.app_context():
    auth_db.create_all()

def get_csrf(path):
    response = client.get(path)
    match = re.search(
        r'name="csrf_token"[^>]*value="([^"]+)"',
        response.get_data(as_text=True),
    )
    return match.group(1) if match else None

print("\n========== AUTHENTICATION FLOW TEST ==========")

# CSRF protection
response = client.post("/auth/register", data={})
print("PASS - CSRF protection" if response.status_code == 400
      else f"FAIL - CSRF protection: HTTP {response.status_code}")

# Registration
token = get_csrf("/auth/register")
response = client.post(
    "/auth/register",
    data={
        "csrf_token": token,
        "email": "demo@example.com",
        "password": "SecureDemoPass123!",
        "confirm_password": "SecureDemoPass123!",
    },
)

print("PASS - Account registration" if response.status_code == 302
      else f"FAIL - Registration: HTTP {response.status_code}")

with app.app_context():
    user = User.query.filter_by(email="demo@example.com").first()
    print("PASS - Password securely hashed" if user and
          user.password_hash != "SecureDemoPass123!"
          else "FAIL - Password hashing")

# Logout
response = client.get("/auth/account")
account_token = re.search(
    r'name="csrf_token"[^>]*value="([^"]+)"',
    response.get_data(as_text=True),
)

if account_token:
    response = client.post(
        "/auth/logout",
        data={"csrf_token": account_token.group(1)},
    )
    print("PASS - Logout" if response.status_code == 302
          else f"FAIL - Logout: HTTP {response.status_code}")
else:
    print("FAIL - Logout CSRF token")

# Login
token = get_csrf("/auth/login")
response = client.post(
    "/auth/login",
    data={
        "csrf_token": token,
        "email": "demo@example.com",
        "password": "SecureDemoPass123!",
    },
)

print("PASS - Login" if response.status_code == 302
      else f"FAIL - Login: HTTP {response.status_code}")

# Duplicate registration using a separate logged-out session
duplicate_client = app.test_client()
duplicate_page = duplicate_client.get("/auth/register")

match = re.search(
    r'name="csrf_token"[^>]*value="([^"]+)"',
    duplicate_page.get_data(as_text=True),
)
duplicate_token = match.group(1) if match else None

if duplicate_token:
    response = duplicate_client.post(
        "/auth/register",
        data={
            "csrf_token": duplicate_token,
            "email": "demo@example.com",
            "password": "SecureDemoPass123!",
            "confirm_password": "SecureDemoPass123!",
        },
    )

    print(
        "PASS - Duplicate account rejected"
        if response.status_code == 200
        and b"already exists" in response.data
        else f"FAIL - Duplicate registration: HTTP {response.status_code}"
    )
else:
    print("FAIL - Could not obtain duplicate-registration CSRF token")

print("\n========== TEST COMPLETE ==========")
