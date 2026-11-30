"""agent/graph.py - the LangGraph StateGraph: nodes, edges and conditional routing.

    load_memory -> scrape -> filter --(new jobs?)--> score --(jobs to apply?)--> apply -> email -> hr_drip
                                  \\--(none)---------------------------------\\--(none)-----------^
    hr_drip -> save_memory -> report -> END

Every node is wrapped by `_safe`: if a node raises, the error is recorded in
state["errors"] and the pipeline carries on (error resilience).
"""
import time

from agent.nodes import (apply_node, email_node, filter_node, hr_drip_node, load_memory_node,
                         report_node, save_memory_node, score_node, scrape_node)
from agent.state import AgentState
from utils.logger import get_logger

log = get_logger("graph")

try:                                        # real LangGraph when installed
    from langgraph.graph import END, StateGraph
    ENGINE = "langgraph"
except ImportError:                         # local stand-in with the same API
    from agent.minigraph import END, StateGraph
    ENGINE = "minigraph (LangGraph not installed)"


def _safe(name: str, fn):
    def wrapper(state):
        start = time.time()
        try:
            update = fn(state) or {}
            log.info("node %-12s done in %.1fs", name, time.time() - start)
            return update
        except Exception as exc:
            log.exception("node %s crashed - continuing", name)
            return {"errors": list(state.get("errors", [])) + [f"{name}: {exc.__class__.__name__}: {exc}"]}
    return wrapper


def route_after_filter(state: AgentState) -> str:
    """No new jobs today -> skip score/apply/email, but still run the HR drip."""
    return "score" if state.get("total_new", 0) > 0 else "hr_drip"


def route_after_score(state: AgentState) -> str:
    """Nothing above the score threshold -> nothing to apply to."""
    return "apply" if state.get("jobs_to_apply") else "hr_drip"


def build_graph():
    g = StateGraph(AgentState)
    for name, module in [("load_memory", load_memory_node), ("scrape", scrape_node),
                         ("filter", filter_node), ("score", score_node), ("apply", apply_node),
                         ("email", email_node), ("hr_drip", hr_drip_node),
                         ("save_memory", save_memory_node), ("report", report_node)]:
        g.add_node(name, _safe(name, module.run))

    g.set_entry_point("load_memory")
    g.add_edge("load_memory", "scrape")
    g.add_edge("scrape", "filter")
    g.add_conditional_edges("filter", route_after_filter, {"score": "score", "hr_drip": "hr_drip"})
    g.add_conditional_edges("score", route_after_score, {"apply": "apply", "hr_drip": "hr_drip"})
    g.add_edge("apply", "email")
    g.add_edge("email", "hr_drip")
    g.add_edge("hr_drip", "save_memory")
    g.add_edge("save_memory", "report")
    g.add_edge("report", END)
    log.info("graph compiled using engine: %s", ENGINE)
    return g.compile()
