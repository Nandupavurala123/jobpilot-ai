"""Node 01 - load_memory: read recent session summaries from SQLite."""
from database import db_manager as db
from utils.logger import get_logger

log = get_logger("load_memory")


def run(state: dict) -> dict:
    memories = db.get_recent_memories(3)
    ov = db.get_overview()
    lines = [f"[{m['run_date']}] {m['summary']}" for m in memories]
    lines.append(f"All-time so far: {ov['all_time']['applied']} applied, "
                 f"{ov['all_time']['emailed']} emailed, {ov['all_time']['scraped']} scraped.")
    context = "\n".join(lines)
    log.info("loaded %d past session summaries", len(memories))
    return {"memory_context": context}
