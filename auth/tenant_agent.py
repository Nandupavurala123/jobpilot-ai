"""Tenant-safe LangGraph workflow for public JobPilot accounts.

The original single-profile graph remains available in local standalone mode.
This graph reuses the existing portal scrapers and Gemini matcher while writing
all discovered jobs and execution events to the signed-in user's records.
"""

from typing import TypedDict

import config
from auth.extensions import auth_db
from auth.mail_models import AgentEvent, UserJob
from auth.job_matching import score_user_jobs


class TenantAgentState(TypedDict, total=False):
    user_id: int
    scraped: int
    added_ids: list[int]
    skipped: int
    scraper_summary: dict
    score_count: int
    summary: str


def discover_node(state: TenantAgentState) -> dict:
    from database import db_manager
    from scrapers import run_all_scrapers
    from agent.nodes.filter_node import evaluate_job
    from urllib.parse import urlparse

    user_id = state["user_id"]
    db_manager.init_db()
    jobs, scraper_summary = run_all_scrapers()
    added_ids, skipped = [], 0

    for item in jobs[:250]:
        url = (item.get("url") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            skipped += 1
            continue
        keep, _reason = evaluate_job(item)
        if not keep:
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
        f"LangGraph job discovery finished: {state.get('scraped', 0)} listings "
        f"collected, {len(state.get('added_ids', []))} new opportunities saved, "
        f"{state.get('skipped', 0)} filtered."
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
