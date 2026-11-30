from dashboard.app import create_app

app = create_app(public_mode=True)
client = app.test_client()

checks = [
    ("Sign Up page", "/auth/register", 200),
    ("Login page", "/auth/login", 200),
    ("Account requires login", "/auth/account", 302),
    ("Shared jobs API blocked", "/api/jobs", 404),
    ("Shared overview API blocked", "/api/overview", 404),
    ("Shared report blocked", "/report/latest", 404),
]

print("\n========== PUBLIC MODE TEST ==========")

for name, path, expected in checks:
    response = client.get(path)
    passed = response.status_code == expected
    print(f"{'PASS' if passed else 'FAIL'} - {name}: HTTP {response.status_code} (expected {expected})")

print("\nPublic mode:", app.config["JOBPILOT_PUBLIC_MODE"])
