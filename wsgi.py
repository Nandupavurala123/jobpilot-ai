"""Production WSGI entry point for JobPilot AI."""

import os

os.environ["JOBPILOT_PUBLIC_MODE"] = "true"
os.environ["JOBPILOT_ENV"] = "production"

from dashboard.app import create_app

app = create_app(public_mode=True)
