"""Node 08 - save_memory: persist today's summary + daily stats, prune old memory."""
import time

import config
from database import db_manager as db
from utils.logger import get_logger

log = get_logger("save_memory")


def run(state: dict) -> dict:
    run_seconds = round(time.time() - state.get("started_at", time.time()), 1)
    tag = " [dry-run]" if state.get("dry_run") else ""
    summary = (f"{state.get('total_scraped', 0)} scraped, {state.get('total_new', 0)} new, "
               f"{state.get('total_applied', 0)} applied, {state.get('total_emailed', 0)} emailed, "
               f"{state.get('drip_emails_sent', 0)} drip, {state.get('total_failed', 0)} failed{tag}")
    payload = {"top_jobs": [f"{j['title']} @ {j['company']} ({j['relevance_score']})"
                            for j in state.get("jobs_to_apply", [])],
               "errors": state.get("errors", [])}
    db.save_memory(state.get("run_date", config.today()), summary, payload)
    db.add_daily_stats(state.get("run_date", config.today()),
                       total_scraped=state.get("total_scraped", 0), total_new=state.get("total_new", 0),
                       total_applied=state.get("total_applied", 0), total_emailed=state.get("total_emailed", 0),
                       total_failed=state.get("total_failed", 0), total_drip=state.get("drip_emails_sent", 0),
                       run_time_seconds=run_seconds)
    pruned = db.prune_memory(90)
    log.info("memory saved: %s (pruned %d old rows)", summary, pruned)
    return {"run_seconds": run_seconds}
