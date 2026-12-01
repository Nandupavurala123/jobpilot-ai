"""Tenant-safe LangGraph workflow for public JobPilot accounts.

Each account gets its own discovery run, preference-ranked opportunities,
matching scores, and activity records. Shared public scraper results are never
written into the legacy single-user jobs database by this workflow.
"""

import re
from typing import TypedDict
from urllib.parse import urlparse

from auth.extensions import auth_db
from auth.mail_models import AgentEvent, UserJob, UserProfile
from auth.job_matching import score_user_jobs


class TenantAgentState(TypedDict, total=False):
    user_id: int
    scraped: int
    added_ids: list[int]
    skipped: int
    scraper_summary: dict
    score_count: int
    summary: str


def _csv_values(value: str | None) -> list[str]:
    return [part.strip().casefold() for part in (value or "").split(",") if part.strip()]


def _preference_score(item: dict, profile: UserProfile | None) -> int:
    """Rank public listings using only the currently signed-in user's profile."""
    if profile is None:
        return 0

    title = str(item.get("title") or "").casefold()
    description = str(item.get("description") or "").casefold()
    location = str(item.get("location") or "").casefold()
    role_text = f"{title} {description}"

    skills = _csv_values(profile.skills)
    roles = _csv_values(profile.target_roles)
    alternatives = _csv_values(profile.alternative_roles)
    locations = _csv_values(profile.preferred_locations)

    score = 0
    for skill in skills:
        if re.search(r"(?<![a-z0-9])" + re.escape(skill) + r"(?![a-z0-9])", role_text):
            score += 4 if skill in title else 2
    for role in roles:
        if role in title:
            score += 8
        elif role in description:
            score += 3
    for role in alternatives:
        if role in title:
            score += 3
    for preferred in locations:
        if preferred in location:
            score += 5

    # A profile with no preferences should not silently lose all discovery results.
    return score


def discover_node(state: TenantAgentState) -> dict:
    from scrapers import run_all_scrapers

    user_id = state["user_id"]
    profile = UserProfile.query.filter_by(user_id=user_id).first()
    # Build search terms exclusively from the signed-in account's own profile.
    search_terms = []
    if profile:
        for field in (profile.target_roles, profile.alternative_roles, profile.skills):
            for term in (field or "").split(","):
                cleaned = term.strip()
                if cleaned and cleaned.casefold() not in {x.casefold() for x in search_terms}:
                    search_terms.append(cleaned)
    locations = [x.strip() for x in (profile.preferred_locations or "").split(",") if x.strip()] if profile else []
    jobs, scraper_summary = run_all_scrapers(
        search_terms=search_terms[:8], locations=locations[:5]
    )

    # Rank before limiting so the saved opportunities reflect this account's
    # skills, target roles, alternatives and location preferences.
    ranked_jobs = sorted(
        enumerate(jobs),
        key=lambda pair: (_preference_score(pair[1], profile), -pair[0]),
        reverse=True,
    )

    added_ids: list[int] = []
    skipped = 0
    considered = 0

    for _, item in ranked_jobs:
        if considered >= 250:
            break
        url = (item.get("url") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            skipped += 1
            continue

        existing = UserJob.query.filter_by(
            user_id=user_id, job_url=url[:2048]
        ).first()
        if existing:
            continue

        record = UserJob(
            user_id=user_id,
            source="scraper",
            job_url=url[:2048],
            job_title=(item.get("title") or "Untitled opportunity")[:300],
            company=(item.get("company") or "Unknown")[:200],
            location=(item.get("location") or "Not specified")[:200],
            portal=(item.get("portal") or "unknown")[:60],
            description=(item.get("description") or "")[:10000],
        )
        auth_db.session.add(record)
        auth_db.session.flush()
        added_ids.append(record.id)
        considered += 1

    auth_db.session.commit()
    return {
        "scraped": len(jobs),
        "added_ids": added_ids,
        "skipped": skipped,
        "scraper_summary": scraper_summary,
    }


def score_node(state: TenantAgentState) -> dict:
    count = score_user_jobs(state["user_id"], state.get("added_ids", []))
    auth_db.session.commit()
    return {"score_count": count}


def report_node(state: TenantAgentState) -> dict:
    summary = (
        f"Personalized discovery finished: {state.get('scraped', 0)} public "
        f"listings checked, {len(state.get('added_ids', []))} new opportunities "
        f"saved to this account, {state.get('skipped', 0)} invalid listings filtered."
    )
    sources = state.get("scraper_summary", {})
    source_text = ", ".join(
        f"{name}={data.get('count', 0)}" for name, data in sources.items()
    )
    auth_db.session.add(AgentEvent(
        user_id=state["user_id"],
        event_type="job_discovery",
        message=(summary + " Sources: " + source_text)[:1000],
    ))
    auth_db.session.commit()
    return {"summary": summary}


def build_tenant_graph():
    try:
        from langgraph.graph import END, StateGraph
        graph = StateGraph(TenantAgentState)
        graph.add_node("discover", discover_node)
        graph.add_node("score", score_node)
        graph.add_node("report", report_node)
        graph.set_entry_point("discover")
        graph.add_edge("discover", "score")
        graph.add_edge("score", "report")
        graph.add_edge("report", END)
        return graph.compile()
    except ImportError:
        class SequentialGraph:
            def invoke(self, state):
                for node in (discover_node, score_node, report_node):
                    state.update(node(state))
                return state
        return SequentialGraph()
