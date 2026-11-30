"""tools/email_finder.py - HR email discovery waterfall.

Order:  1) SQLite cache -> 2) Apollo API (if key) -> 3) pattern generation
        (hr@, careers@, ...) -> 4) MX validation of the company domain.
In live mode an address is only used when the domain has valid mail records.
"""
import re
import socket
from typing import Dict, Optional

import requests

import config
from database import db_manager as db
from utils.logger import get_logger

log = get_logger("email_finder")
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def is_valid_format(email: str) -> bool:
    try:  # preferred library when installed
        from email_validator import validate_email
        validate_email(email, check_deliverability=False)
        return True
    except ImportError:
        return bool(_EMAIL_RE.match(email or ""))
    except Exception:
        return False


def mx_valid(domain: str) -> Optional[bool]:
    """True = mail records exist, False = domain has none, None = could not check."""
    try:
        import dns.exception
        import dns.resolver
    except ImportError:  # dnspython missing: weaker check - does the domain resolve at all?
        try:
            socket.getaddrinfo(domain, None)
            return True
        except OSError:
            return None
    try:
        return len(dns.resolver.resolve(domain, "MX", lifetime=5)) > 0
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return False
    except Exception:
        return None


def guess_domain(job: Dict) -> str:
    if job.get("company_domain"):
        return job["company_domain"].lower()
    slug = re.sub(r"[^a-z0-9]", "", (job.get("company") or "").lower())
    return f"{slug}.com" if slug else ""


def _apollo_lookup(company: str, domain: str) -> Optional[Dict]:
    """Optional paid-API step. Free-tier friendly: cached for 24h. (Not tested live.)"""
    if not config.APOLLO_API_KEY:
        return None
    key = f"apollo:{domain}"
    cached = db.cache_get(key, 24)
    if cached is not None:
        return cached or None
    try:
        resp = requests.post(
            "https://api.apollo.io/api/v1/mixed_people/search",
            headers={"X-Api-Key": config.APOLLO_API_KEY, "Content-Type": "application/json"},
            json={"q_organization_domains": domain, "person_titles": ["recruiter", "hr", "talent"],
                  "per_page": 1}, timeout=15)
        resp.raise_for_status()
        people = resp.json().get("people", [])
        found = {"email": people[0].get("email"), "name": people[0].get("name", "")} if people else {}
    except Exception as exc:
        log.warning("Apollo lookup failed for %s: %s", domain, exc)
        return None
    db.cache_set(key, found)
    return found or None


def find_hr_email(job: Dict, require_mx: bool) -> Optional[Dict]:
    """Return {email, source, verified, domain, name} or None."""
    domain, company = guess_domain(job), job.get("company", "")
    if not domain:
        return None

    cached = db.get_hr_contact(domain)                                  # 1) cache
    if cached:
        return {"email": cached["hr_email"], "source": f"{cached['source']} (cached)",
                "verified": bool(cached["verified"]), "domain": domain, "name": cached["hr_name"]}

    mx = mx_valid(domain)                                               # 4) validate domain once
    if mx is False or (require_mx and mx is not True):
        log.info("no valid mail records for %s - skipping", domain)
        return None

    api = _apollo_lookup(company, domain)                               # 2) API
    if api and api.get("email") and is_valid_format(api["email"]):
        db.save_hr_contact(company, domain, api["email"], "apollo", mx is True, api.get("name", ""))
        return {"email": api["email"], "source": "apollo", "verified": mx is True,
                "domain": domain, "name": api.get("name", "")}

    for local in config.HR_LOCAL_PARTS:                                 # 3) patterns
        email = f"{local}@{domain}"
        if is_valid_format(email):
            db.save_hr_contact(company, domain, email, "pattern", mx is True)
            return {"email": email, "source": "pattern", "verified": mx is True,
                    "domain": domain, "name": ""}
    return None
