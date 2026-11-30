"""config.py - single source of truth for every setting in the project.

All values come from environment variables (loaded from a .env file), with safe
defaults. Nothing secret is ever hard-coded here.
"""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


# ---------- tiny helpers to read typed env vars ----------
def _str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def _csv(name: str, default: str) -> list:
    raw = os.getenv(name, default)
    return [p.strip().lower() for p in raw.split(",") if p.strip()]


# ---------- folders ----------
DATA_DIR = BASE_DIR / "data"
LOG_DIR = BASE_DIR / "logs"
OUTPUT_DIR = BASE_DIR / "outputs"
REPORT_DIR = OUTPUT_DIR / "reports"
EMAIL_PREVIEW_DIR = OUTPUT_DIR / "emails"
for _d in (DATA_DIR, LOG_DIR, REPORT_DIR, EMAIL_PREVIEW_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# user_profile.json holds personal data and is git-ignored; the committed
# user_profile.example.json is used when your own file does not exist yet.
PROFILE_PATH = BASE_DIR / "user_profile.json"
if not PROFILE_PATH.exists():
    PROFILE_PATH = BASE_DIR / "user_profile.example.json"
RESUME_PATH = Path(_str("RESUME_PATH", str(DATA_DIR / "resume.pdf")))
HR_CSV_PATH = Path(_str("HR_CSV_PATH", str(DATA_DIR / "hr_contacts.csv")))
if not HR_CSV_PATH.exists():                     # fall back to the committed fake demo contacts
    HR_CSV_PATH = DATA_DIR / "hr_contacts.example.csv"
SAMPLE_JOBS_PATH = BASE_DIR / "scrapers" / "sample_jobs.json"

# ---------- database (dry-run uses a separate, disposable file) ----------
LIVE_DB_PATH = DATA_DIR / "job_agent.db"
DRYRUN_DB_PATH = DATA_DIR / "job_agent_dryrun.db"
_active_db = LIVE_DB_PATH


def set_dry_run_mode(dry_run: bool) -> None:
    """Point the app at the dry-run DB (disposable) or the live DB."""
    global _active_db
    _active_db = DRYRUN_DB_PATH if dry_run else LIVE_DB_PATH


def get_db_path() -> Path:
    """JOB_AGENT_DB env var wins (used by tests / dashboard --db)."""
    override = os.getenv("JOB_AGENT_DB")
    return Path(override) if override else _active_db


# ---------- time ----------
TIMEZONE = _str("TIMEZONE", "Asia/Kolkata")
try:
    from zoneinfo import ZoneInfo

    _TZ = ZoneInfo(TIMEZONE)
except Exception:  # tzdata missing -> fixed IST offset
    _TZ = timezone(timedelta(hours=5, minutes=30))


def now() -> datetime:
    return datetime.now(_TZ)


def now_iso() -> str:
    return now().strftime("%Y-%m-%d %H:%M:%S")


def today() -> str:
    return now().strftime("%Y-%m-%d")


# ---------- LLM (Gemini) ----------
GEMINI_API_KEY = _str("GEMINI_API_KEY")
GEMINI_MODEL = _str("GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_MAX_RPM = _int("GEMINI_MAX_RPM", 12)       # free tier = 15, stay below
LLM_MAX_RETRIES = _int("LLM_MAX_RETRIES", 4)
LLM_BACKOFF_START = _float("LLM_BACKOFF_START", 5.0)  # 5 -> 10 -> 20 -> 40 s

# ---------- scraping ----------
SEARCH_KEYWORDS = _csv("SEARCH_KEYWORDS", "python,machine learning,data,ai,qa automation,software developer,technical support,it support,cloud engineer,devops,cybersecurity,web developer,database developer,sales,bpo,process associate,business associate,non voice")
LOCATION_FILTER = _csv("LOCATION_FILTER", "")          # empty = no location filter
ENABLE_PLAYWRIGHT_SCRAPER = _str("ENABLE_PLAYWRIGHT_SCRAPER", "false").lower() == "true"
MAX_JOBS_PER_PORTAL = _int("MAX_JOBS_PER_PORTAL", 60)
API_CACHE_HOURS = _int("API_CACHE_HOURS", 12)

# ---------- filter rules (all configurable) ----------
BLACKLIST = _csv("BLACKLIST", "")
WHITELIST = _csv(
    "WHITELIST",
    "python,machine learning,ml,ai,artificial intelligence,data,nlp,deep learning,llm,"
    "generative,selenium,automation,qa,testing,sql,analyst,computer vision",
)
SENIOR_TERMS = _csv("SENIOR_TERMS", "senior,sr,lead,director,vp,vice president,cto,head of,principal,staff")
MAX_YEARS_REQUIRED = _int("MAX_YEARS_REQUIRED", 4)     # above this -> senior category, not dropped

# ---------- scoring / applying ----------
SCORE_THRESHOLD = _float("SCORE_THRESHOLD", 6.0)
MAX_APPLY_PER_DAY = _int("MAX_APPLY_PER_DAY", 5)
AUTO_APPLY_PORTALS = _csv("AUTO_APPLY_PORTALS", "internshala")

# ---------- email ----------
GMAIL_ADDRESS = _str("GMAIL_ADDRESS")
GMAIL_APP_PASSWORD = _str("GMAIL_APP_PASSWORD")
SMTP_HOST = _str("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = _int("SMTP_PORT", 465)
IMAP_HOST = _str("IMAP_HOST", "imap.gmail.com")
REPORT_TO = _str("REPORT_TO", GMAIL_ADDRESS)
MAX_EMAILS_PER_DAY = _int("MAX_EMAILS_PER_DAY", 10)
DRIP_BATCH_SIZE = _int("DRIP_BATCH_SIZE", 5)
EMAIL_DELAY_MIN = _int("EMAIL_DELAY_MIN", 15)
EMAIL_DELAY_MAX = _int("EMAIL_DELAY_MAX", 30)
APOLLO_API_KEY = _str("APOLLO_API_KEY")
HR_LOCAL_PARTS = _csv("HR_LOCAL_PARTS", "hr,careers,jobs,recruiting,talent")

# ---------- scheduler / dashboard ----------
SCHEDULE_TIME = _str("SCHEDULE_TIME", "09:00")          # HH:MM in TIMEZONE
DASHBOARD_PORT = _int("DASHBOARD_PORT", 5050)
