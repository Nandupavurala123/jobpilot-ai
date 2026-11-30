"""database/db_manager.py - ALL SQLite access lives in this file.

Required tables: applications, hr_contacts, daily_stats, drip_outreach.
Extra tables (our additions): emails_log, memory, api_cache.
"""
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import timedelta
from typing import Dict, Iterable, List, Optional, Set

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_hash TEXT UNIQUE NOT NULL,          -- SHA-256[:16] of job URL
    job_url TEXT,
    job_title TEXT,
    company TEXT,
    location TEXT,
    portal TEXT,
    job_description TEXT,
    status TEXT DEFAULT 'new',              -- new | applied | email_sent | failed | manual_required | rejected
    applied_date TEXT,
    hr_email TEXT,
    email_sent INTEGER DEFAULT 0,
    relevance_score REAL DEFAULT 0,
    notes TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS hr_contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company TEXT,
    company_domain TEXT,
    hr_name TEXT,
    hr_email TEXT,
    source TEXT,                            -- apollo | snov | tavily | pattern
    verified INTEGER DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(company_domain, hr_email)
);
CREATE TABLE IF NOT EXISTS daily_stats (
    date TEXT PRIMARY KEY,
    total_scraped INTEGER DEFAULT 0,
    total_new INTEGER DEFAULT 0,
    total_applied INTEGER DEFAULT 0,
    total_emailed INTEGER DEFAULT 0,
    total_failed INTEGER DEFAULT 0,
    total_drip INTEGER DEFAULT 0,
    run_time_seconds REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS drip_outreach (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT UNIQUE NOT NULL,
    name TEXT,
    company TEXT,
    designation TEXT,
    sent_date TEXT,
    status TEXT DEFAULT 'pending'           -- pending | sent | invalid | failed
);
CREATE TABLE IF NOT EXISTS emails_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT,                              -- job | drip | report
    job_hash TEXT,
    to_email TEXT,
    subject TEXT,
    body TEXT,
    status TEXT,                            -- sent | dry_run | failed | skipped
    error TEXT,
    sent_at TEXT
);
CREATE TABLE IF NOT EXISTS memory (
    run_date TEXT PRIMARY KEY,
    summary TEXT,
    payload TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS api_cache (
    cache_key TEXT PRIMARY KEY,
    response TEXT,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_app_status ON applications(status);
CREATE INDEX IF NOT EXISTS idx_app_portal ON applications(portal);
"""


@contextmanager
def get_conn():
    """Open a connection, commit on success, roll back on error, always close."""
    conn = sqlite3.connect(str(config.get_db_path()))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(SCHEMA)


def reset_db() -> None:
    """Delete the active DB file and recreate it (used for repeatable dry-runs)."""
    path = config.get_db_path()
    if path.exists():
        path.unlink()
    init_db()


# ---------------------------------------------------------------- jobs
def job_hash(url: str) -> str:
    """SHA-256 of the normalised URL, first 16 hex chars."""
    norm = (url or "").strip().lower().split("#")[0].rstrip("/")
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def existing_hashes(hashes: Iterable[str]) -> Set[str]:
    hashes = list(hashes)
    if not hashes:
        return set()
    found: Set[str] = set()
    with get_conn() as conn:
        for i in range(0, len(hashes), 500):  # SQLite variable limit safety
            chunk = hashes[i:i + 500]
            q = ",".join("?" * len(chunk))
            rows = conn.execute(f"SELECT job_hash FROM applications WHERE job_hash IN ({q})", chunk)
            found.update(r["job_hash"] for r in rows)
    return found


def insert_job(job: Dict, status: str = "new", notes: str = "") -> bool:
    """Insert a job; returns False if the hash already exists (UNIQUE protection)."""
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT OR IGNORE INTO applications
               (job_hash, job_url, job_title, company, location, portal,
                job_description, status, notes, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (job["job_hash"], job.get("url"), job.get("title"), job.get("company"),
             job.get("location"), job.get("portal"), (job.get("description") or "")[:4000],
             status, notes, config.now_iso()),
        )
        return cur.rowcount == 1


def update_score(h: str, score: float, notes: str = "") -> None:
    with get_conn() as conn:
        conn.execute("UPDATE applications SET relevance_score=?, notes=? WHERE job_hash=?",
                     (float(score), notes, h))


def update_job_status(h: str, status: str, hr_email: Optional[str] = None,
                      notes: Optional[str] = None) -> None:
    sets, vals = ["status=?"], [status]
    if status == "applied":
        sets.append("applied_date=?")
        vals.append(config.now_iso())
    if status == "email_sent":
        sets.append("email_sent=1")
    if hr_email:
        sets.append("hr_email=?")
        vals.append(hr_email)
    if notes is not None:
        sets.append("notes=?")
        vals.append(notes)
    vals.append(h)
    with get_conn() as conn:
        conn.execute(f"UPDATE applications SET {', '.join(sets)} WHERE job_hash=?", vals)


def get_status(h: str) -> Optional[str]:
    with get_conn() as conn:
        row = conn.execute("SELECT status FROM applications WHERE job_hash=?", (h,)).fetchone()
    return row["status"] if row else None


def get_jobs(limit: int = 200, status: Optional[str] = None, portal: Optional[str] = None) -> List[Dict]:
    q, args = "SELECT * FROM applications WHERE 1=1", []
    if status:
        q += " AND status=?"
        args.append(status)
    if portal:
        q += " AND portal=?"
        args.append(portal)
    q += " ORDER BY relevance_score DESC, id DESC LIMIT ?"
    args.append(limit)
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(q, args)]


# ---------------------------------------------------------------- hr contacts
def get_hr_contact(domain: str) -> Optional[Dict]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM hr_contacts WHERE company_domain=? ORDER BY verified DESC, id DESC LIMIT 1",
            (domain,)).fetchone()
    return dict(row) if row else None


def save_hr_contact(company: str, domain: str, email: str, source: str,
                    verified: bool = False, name: str = "") -> None:
    with get_conn() as conn:
        conn.execute(
            """INSERT OR IGNORE INTO hr_contacts
               (company, company_domain, hr_name, hr_email, source, verified, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (company, domain, name, email, source, int(verified), config.now_iso()))


# ---------------------------------------------------------------- emails log
def log_email(kind: str, to_email: str, subject: str, body: str, status: str,
              job_hash_: str = "", error: str = "") -> None:
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO emails_log (kind, job_hash, to_email, subject, body, status, error, sent_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (kind, job_hash_, to_email, subject, body, status, error, config.now_iso()))


def count_emails_sent_today(kind: Optional[str] = None) -> int:
    q = "SELECT COUNT(*) c FROM emails_log WHERE status='sent' AND substr(sent_at,1,10)=?"
    args: list = [config.today()]
    if kind:
        q += " AND kind=?"
        args.append(kind)
    with get_conn() as conn:
        return conn.execute(q, args).fetchone()["c"]


def get_emails(limit: int = 200) -> List[Dict]:
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM emails_log ORDER BY id DESC LIMIT ?", (limit,))]


# ---------------------------------------------------------------- drip
def import_drip_contacts(rows: List[Dict]) -> int:
    """Insert CSV contacts; UNIQUE(email) guarantees nobody is added twice."""
    added = 0
    with get_conn() as conn:
        for r in rows:
            cur = conn.execute(
                "INSERT OR IGNORE INTO drip_outreach (email, name, company, designation) VALUES (?,?,?,?)",
                (r["email"].strip().lower(), r.get("name", ""), r.get("company", ""), r.get("designation", "")))
            added += cur.rowcount
    return added


def get_pending_drip(n: int) -> List[Dict]:
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM drip_outreach WHERE status='pending' ORDER BY id ASC LIMIT ?", (n,))]


def mark_drip(email: str, status: str) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE drip_outreach SET status=?, sent_date=? WHERE email=?",
                     (status, config.now_iso(), email))


# ---------------------------------------------------------------- stats
_STAT_COLS = ["total_scraped", "total_new", "total_applied", "total_emailed",
              "total_failed", "total_drip", "run_time_seconds"]


def add_daily_stats(run_date: str, **fields) -> None:
    """Accumulate today's numbers (so two runs in one day add up)."""
    vals = [fields.get(c, 0) for c in _STAT_COLS]
    updates = ", ".join(f"{c}=daily_stats.{c}+excluded.{c}" for c in _STAT_COLS)
    with get_conn() as conn:
        conn.execute(
            f"""INSERT INTO daily_stats (date, {', '.join(_STAT_COLS)})
                VALUES (?, {','.join('?' * len(_STAT_COLS))})
                ON CONFLICT(date) DO UPDATE SET {updates}""", [run_date] + vals)


def get_overview() -> Dict:
    today = config.today()
    with get_conn() as conn:
        t = conn.execute("SELECT * FROM daily_stats WHERE date=?", (today,)).fetchone()
        allt = conn.execute(
            "SELECT COALESCE(SUM(total_scraped),0) scraped, COALESCE(SUM(total_new),0) new_jobs,"
            " COALESCE(SUM(total_applied),0) applied, COALESCE(SUM(total_emailed),0) emailed,"
            " COALESCE(SUM(total_failed),0) failed, COALESCE(SUM(total_drip),0) drip FROM daily_stats").fetchone()
        by_status = {r["status"]: r["c"] for r in conn.execute(
            "SELECT status, COUNT(*) c FROM applications GROUP BY status")}
        by_portal = {r["portal"]: r["c"] for r in conn.execute(
            "SELECT portal, COUNT(*) c FROM applications GROUP BY portal")}
        avg = conn.execute(
            "SELECT AVG(relevance_score) a FROM applications WHERE relevance_score>0").fetchone()["a"]
    ok = by_status.get("applied", 0) + by_status.get("email_sent", 0)
    bad = by_status.get("failed", 0)
    return {
        "today": dict(t) if t else {c: 0 for c in _STAT_COLS},
        "all_time": dict(allt),
        "by_status": by_status,
        "by_portal": by_portal,
        "success_rate": round(100 * ok / (ok + bad), 1) if (ok + bad) else 0.0,
        "avg_score": round(avg or 0, 2),
        "date": today,
    }


def get_trend(days: int = 7) -> List[Dict]:
    """Last N calendar days, zero-filled so charts have no gaps."""
    start = config.now().date() - timedelta(days=days - 1)
    wanted = [(start + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)]
    with get_conn() as conn:
        rows = {r["date"]: dict(r) for r in conn.execute(
            "SELECT * FROM daily_stats WHERE date>=?", (wanted[0],))}
    empty = {c: 0 for c in _STAT_COLS}
    return [{**empty, **rows.get(d, {}), "date": d} for d in wanted]


# ---------------------------------------------------------------- memory & cache
def save_memory(run_date: str, summary: str, payload: Dict) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO memory (run_date, summary, payload, created_at) VALUES (?,?,?,?)",
            (run_date, summary, json.dumps(payload), config.now_iso()))


def get_recent_memories(n: int = 3) -> List[Dict]:
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM memory ORDER BY run_date DESC LIMIT ?", (n,))]


def prune_memory(keep_days: int = 90) -> int:
    """Memory pruning strategy: drop summaries and cache rows older than N days."""
    cutoff = (config.now() - timedelta(days=keep_days)).strftime("%Y-%m-%d")
    with get_conn() as conn:
        a = conn.execute("DELETE FROM memory WHERE run_date<?", (cutoff,)).rowcount
        b = conn.execute("DELETE FROM api_cache WHERE substr(created_at,1,10)<?", (cutoff,)).rowcount
    return a + b


def cache_get(key: str, max_age_hours: int) -> Optional[object]:
    with get_conn() as conn:
        row = conn.execute("SELECT response, created_at FROM api_cache WHERE cache_key=?", (key,)).fetchone()
    if not row:
        return None
    from datetime import datetime
    created = datetime.strptime(row["created_at"], "%Y-%m-%d %H:%M:%S")
    age = config.now().replace(tzinfo=None) - created
    return json.loads(row["response"]) if age <= timedelta(hours=max_age_hours) else None


def cache_set(key: str, value: object) -> None:
    with get_conn() as conn:
        conn.execute("INSERT OR REPLACE INTO api_cache (cache_key, response, created_at) VALUES (?,?,?)",
                     (key, json.dumps(value), config.now_iso()))
