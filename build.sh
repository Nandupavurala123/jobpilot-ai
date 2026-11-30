#!/usr/bin/env bash
set -euo pipefail

python -m pip install --upgrade pip
python -m pip install -r requirements.txt

# Needed only for the optional, explicitly approved Playwright auto-apply path.
python -m playwright install --with-deps chromium
