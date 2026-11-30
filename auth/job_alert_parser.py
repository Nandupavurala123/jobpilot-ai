"""Parse supported job-alert emails into normalized, safe job links."""

import re
from html import unescape
from urllib.parse import parse_qs, unquote, urlparse

from bs4 import BeautifulSoup


SOURCE_DOMAINS = {
    "linkedin.com": "linkedin",
    "naukri.com": "naukri",
    "foundit.in": "foundit",
    "monsterindia.com": "foundit",
    "internshala.com": "internshala",
    "indeed.com": "indeed",
    "remoteok.com": "remoteok",
    "wellfound.com": "wellfound",
    "workatastartup.com": "workatastartup",
}


def source_for(value: str) -> str:
    host = (urlparse(value).hostname or "").lower()
    for domain, source in SOURCE_DOMAINS.items():
        if host == domain or host.endswith("." + domain):
            return source
    return ""


def _unwrap(value: str) -> str:
    value = unescape(value or "").strip()
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"}:
        return ""
    # Only unwrap common email-tracking query parameters when the destination
    # itself is a recognized job-board URL. Never follow arbitrary redirects.
    query = parse_qs(parsed.query)
    for key in ("url", "u", "redirect", "redirect_url", "target", "dest"):
        for candidate in query.get(key, []):
            candidate = unquote(candidate)
            if source_for(candidate):
                return candidate
    return value if source_for(value) else ""


def _is_job_url(url: str) -> bool:
    path = (urlparse(url).path or "").lower()
    patterns = (
        r"/jobs?/view/", r"/comm/jobs/view/", r"/job-listings?",
        r"/job-detail", r"/jobs?/", r"/internship/detail/",
        r"/viewjob", r"/remote-jobs?/", r"/jobs/",
    )
    return any(re.search(pattern, path) for pattern in patterns)


def parse_job_alerts(html_body: str, plain_body: str = "", subject: str = "") -> list[dict]:
    """Extract job-detail links from a supported provider alert message."""
    soup = BeautifulSoup(html_body or "", "html.parser")
    jobs, seen = [], set()

    for anchor in soup.find_all("a", href=True):
        url = _unwrap(anchor.get("href", ""))
        title = re.sub(r"\s+", " ", anchor.get_text(" ", strip=True)).strip()
        if not url or not _is_job_url(url) or len(title) < 5 or len(title) > 220:
            continue
        lowered = title.lower()
        if any(word in lowered for word in ("unsubscribe", "view in browser", "privacy", "help center")):
            continue
        key = url.split("#", 1)[0].rstrip("/").lower()
        if key in seen:
            continue
        seen.add(key)
        context = anchor.parent.get_text(" ", strip=True) if anchor.parent else ""
        context = re.sub(r"\s+", " ", context).strip()
        company = ""
        match = re.search(r"(?:at|@|by)\s+([A-Z][A-Za-z0-9& .'-]{1,70})", context)
        if match:
            company = match.group(1).strip(" .-")
        jobs.append({
            "title": title,
            "company": company or "See original listing",
            "location": "See original listing",
            "url": url,
            "portal": source_for(url),
            "description": context[:3000],
        })

    if not jobs and plain_body:
        for raw_url in re.findall(r"https?://[^\s<>\"']+", plain_body):
            url = _unwrap(raw_url.rstrip(".,);]"))
            if not url or not _is_job_url(url):
                continue
            key = url.split("#", 1)[0].rstrip("/").lower()
            if key in seen:
                continue
            seen.add(key)
            jobs.append({
                "title": (subject or "Job opportunity")[:220],
                "company": "See original listing",
                "location": "See original listing",
                "url": url,
                "portal": source_for(url),
                "description": (plain_body or "")[:3000],
            })
    return jobs[:50]


def classify_alert_source(sender: str, subject: str) -> str:
    text = f"{sender} {subject}".lower()
    if "linkedin" in text:
        return "linkedin"
    if "naukri" in text:
        return "naukri"
    if "foundit" in text or "monsterindia" in text:
        return "foundit"
    if "internshala" in text:
        return "internshala"
    if any(term in text for term in ("application", "interview", "assessment", "offer", "recruiter", "hiring")):
        return "recruiter_reply"
    return "email"
