# Autonomous AI Job Application Agent

A multi-agent pipeline (LangGraph + Gemini + SQLite + Flask) that scrapes job portals, filters and
de-duplicates listings, scores them with an LLM, applies or cold-emails, remembers what it did, and
emails you a daily HTML report. **Dry-run is the default** - nothing is applied or sent unless you
pass `--live`.

## Architecture

```
load_memory -> scrape -> filter --(new jobs?)--> score --(jobs above threshold?)--> apply -> email -> hr_drip
                              \--(no)-----------------------------------------------\--(no)--------^
hr_drip -> save_memory -> report
```

| Node | File | What it does |
|---|---|---|
| load_memory | `agent/nodes/load_memory_node.py` | Loads last 3 run summaries from SQLite |
| scrape | `agent/nodes/scrape_node.py` + `scrapers/` | RemoteOK (JSON API), WeWorkRemotely (RSS+bs4), Internshala (HTML+bs4), optional Playwright. One failing scraper never stops the run |
| filter | `agent/nodes/filter_node.py` | SHA-256 URL dedup, blacklist, whitelist, senior / "5+ years" exclusion |
| score | `agent/nodes/score_node.py` | ONE batched Gemini prompt -> JSON scores 0-10. Heuristic fallback if the LLM is unavailable |
| apply | `agent/nodes/apply_node.py` + `tools/auto_apply.py` | Playwright auto-apply on supported portals, everything else routed to email; never applies twice |
| email | `agent/nodes/email_node.py` + `tools/email_*.py` | HR email waterfall (cache -> Apollo -> patterns -> MX), LLM email, PDF attached, Gmail SMTP SSL 465 |
| hr_drip | `agent/nodes/hr_drip_node.py` | Daily batch from `data/hr_contacts.csv`, each contact once |
| save_memory | `agent/nodes/save_memory_node.py` | Daily summary + stats, prunes memory older than 90 days |
| report | `agent/nodes/report_node.py` | IMAP reply classification, HTML report (saved + emailed) |

Shared state is the `AgentState` TypedDict in `agent/state.py`. Every node is wrapped so a crash is
logged into `state["errors"]` and the graph continues.

## Setup (macOS)

```bash
cd job_agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium            # only needed for auto-apply / Playwright scraper
cp .env.template .env                  # then edit .env
```

Create your private (git-ignored) files, then edit them:

```bash
cp user_profile.example.json user_profile.json     # your real name, email, phone, skills
cp data/hr_contacts.example.csv data/hr_contacts.csv   # your real HR contact list
# put your real resume at data/resume.pdf (a placeholder is generated if missing)
```

If these files are missing, the committed `*.example.*` versions are used, so a fresh clone still runs.

## Usage

```bash
python main.py --run-now                  # one DRY-RUN (default, safe)
python main.py --run-now --live           # real applications and emails
python main.py                            # scheduler, daily at SCHEDULE_TIME (dry-run)
python main.py --live --with-dashboard    # scheduler + dashboard, live
python main.py --dashboard                # dashboard only -> http://127.0.0.1:5000
python -m pytest tests -v                 # 17 automated tests
```

Dry-run uses its own disposable database (`data/job_agent_dryrun.db`, reset on every run unless you
add `--keep-db`) and writes the emails it *would* send to `outputs/emails/*.eml`.

## Environment variables

See `.env.template` - every filter rule, limit and key is configurable. Secrets live only in `.env`
(git-ignored). Use a Gmail **App Password**, never your real password.

## Dashboard

Flask + a small REST API; the page refreshes by AJAX every 15 s. Views: Overview (live metrics,
today vs all-time, success rate, 7-day chart, status breakdown), Jobs (status / portal / score /
applied date), Emails (with full bodies), Logs, Daily report. Dark-mode toggle included.

## Honest status

* Built and tested in a sandbox **without internet access to the job portals and without pip
  install**. All 17 tests pass and the full dry-run works end to end, but the dry-run used the
  labelled sample jobs in `scrapers/sample_jobs.json` (portal shown as `sample:...`).
* **Not yet tested against real services:** the three live scrapers (HTML selectors on real sites
  change - fix `SELECTORS` in `internshala_scraper.py` if needed), Gemini calls, Apollo, Gmail
  SMTP/IMAP, and the Playwright auto-apply form filling.
* LangGraph / APScheduler / colorlog / dnspython / email-validator / google-genai were not installable
  there, so the code imports them when present and otherwise uses a built-in fallback
  (`agent/minigraph.py`, a sleep-loop scheduler, plain logging, an A-record check, a regex). On your
  machine `pip install -r requirements.txt` makes the real libraries take over automatically; the log
  line `graph compiled using engine:` tells you which one is running.
* No stealth / bot-detection evasion is used. Respect each portal's Terms of Service; keep
  `MAX_APPLY_PER_DAY` low while testing.
* Gemini model name in the assignment (`gemini-1.5-flash`) may be retired - change `GEMINI_MODEL`.

## Deploy: VS Code -> GitHub

1. **Open the folder in VS Code:** `File > Open Folder > job_agent`. Accept the recommended Python
   extensions. Press `Cmd+Shift+P` > *Python: Select Interpreter* > pick `.venv`.
2. **Run / debug:** open *Run and Debug* (`Cmd+Shift+D`) and choose
   *Run pipeline now (DRY-RUN, safe)* or *Dashboard*. Tests appear in the Testing sidebar.
3. **Check no secrets will be committed:** `git status` must NOT list `.env`, `user_profile.json`,
   `data/resume.pdf` or `data/hr_contacts.csv` (all are in `.gitignore`).
4. **Create an empty PUBLIC repo on github.com** (no README, no .gitignore, no licence), e.g. `job-agent`.
5. **First commit and push** (in the VS Code terminal):

```bash
git init -b main                      # skip if the folder already has a .git
git config user.name  "Your Name"
git config user.email "your-github-noreply@users.noreply.github.com"
git add .
git status                            # last check for secrets
git commit -m "Autonomous AI Job Application Agent"
git remote add origin https://github.com/<your-username>/job-agent.git
git push -u origin main
```

   (VS Code alternative: *Source Control* sidebar > Commit > *Publish Branch*.)
   GitHub asks for a Personal Access Token instead of a password (Settings > Developer settings).
6. **Turn on the cloud run (optional):** repo > *Settings > Secrets and variables > Actions* > add
   `GEMINI_API_KEY`, `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`, `REPORT_TO`, and optionally
   `USER_PROFILE_JSON` (paste your whole profile file) and `HR_CONTACTS_CSV`.
   The workflow runs the tests on every push and a **dry-run** daily at 09:00 IST. It only goes live if
   you open *Actions > Daily job agent > Run workflow* and tick **live**.
7. **Rotate any secret** you ever pasted somewhere by mistake - git history is permanent.


## Public multi-user workspace

The deployed public mode keeps the original standalone agent available while adding account-isolated workspaces:

- Sign up / sign in, then use the full Overview, Job Explorer, Email Activity, Agent Logs and Daily Report dashboard.
- Each account can connect its own Gmail inbox through Google OAuth. The initial connection requests **read-only** access, encrypts refresh credentials before storage, and imports recent job-alert mail from LinkedIn, Naukri, Foundit/Monster India and Internshala. A separate optional consent flow grants Gmail send scope only when the user requests HR outreach.
- The mail importer extracts recognized job-detail links, stores messages and jobs under the signed-in account, and prevents duplicate imports.
- Job Explorer can run the existing RemoteOK, We Work Remotely and Internshala scrapers through a tenant-safe LangGraph workflow. Gemini scores jobs against the user's own profile; a labelled heuristic fallback is used if Gemini is unavailable.
- A Redis-locked daily scheduler runs Gmail sync and job discovery at `SCHEDULE_TIME` (default 09:00 Asia/Kolkata). Set `JOBPILOT_SCHEDULER_ENABLED=false` to disable it.
- The candidate profile stores skills, preferred locations, experience and a private PDF resume. Auto-apply is off by default. When a user opts in and explicitly approves a job, JobPilot can attempt supported Internshala applications; unsupported portals and forms requiring CAPTCHA, OTP or unexpected answers remain manual.

### Production environment for the public service

Configure these on the existing hosting service (never commit the values). Set the Render build command to `bash build.sh` to install Chromium for the optional approved auto-apply path; keep the existing Gunicorn start command.

- `JOBPILOT_PUBLIC_MODE=true`, `JOBPILOT_ENV=production`
- `SECRET_KEY` (long random secret), `DATABASE_URL` (PostgreSQL)
- `RATELIMIT_STORAGE_URI` (Redis/Valkey URL; also used for the daily scheduler lock)
- `GEMINI_API_KEY` and optionally `GEMINI_MODEL`
- `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`
- `GOOGLE_REDIRECT_URI=https://<your-host>/auth/gmail/callback`
- `GMAIL_TOKEN_ENCRYPTION_KEY` (a Fernet key generated with `Fernet.generate_key()`)

Enable the Gmail API in the Google Cloud project and add the exact redirect URI above to the OAuth web client. Google OAuth consent-screen testing mode may require each test user's Gmail address to be added as a test user. The separate Gmail send scope may require additional Google verification before general public use.

### Operational limitations to verify

- Gmail alert layouts and public job-board HTML selectors change over time; confirm the imported results against the source messages.
- HR outreach is off by default. After a separate Gmail send-scope consent and explicit account opt-in, a user can find an MX-checked suggested HR contact (or enter a recipient), review the job and click Send. Messages include the user-owned resume, have duplicate and daily-send limits, and are recorded in that user's Email Activity. The scheduled worker does not send outreach automatically.
- Live Playwright submission depends on Chromium being installed in the Render build environment and on the portal's current form. If the browser or form is unavailable, the job must be completed manually. Never treat a click as proof of a successful application; verify the portal confirmation.
- The original standalone pipeline's SMTP/IMAP HR outreach and daily report flow remains available locally. The public multi-user worker does not run those legacy single-profile email-sending nodes against a shared mailbox.
