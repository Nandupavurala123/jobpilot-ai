"""Node 04 - score: ONE batched LLM call scores every job 0-10.

If the LLM is unavailable (no key / quota / bad JSON) a transparent heuristic
scorer is used instead, so the pipeline always completes. Every score stores a
breakdown (relevance, skills ratio, seniority penalty) in the `notes` column.
"""
import json
import re

import config
from agent.filter_utils import load_profile
from agent.llm import LLM, extract_json
from agent.nodes.filter_node import _has_term, min_years_required, classify_job
from database import db_manager as db
from utils.logger import get_logger

log = get_logger("score")
_ROLE_HINTS = ["ai", "ml", "machine learning", "data", "python", "qa", "automation",
               "analyst", "nlp", "computer vision", "generative", "llm"]
_LEVEL_HINTS = ["intern", "fresher", "trainee", "junior", "entry", "graduate", "student", "0-2"]


def heuristic_score(job: dict, profile: dict) -> dict:
    """Explainable fallback scorer. Returns score + breakdown."""
    title = (job.get("title") or "").lower()
    text = f"{title} {(job.get('description') or '').lower()}"
    skills = profile.get("skills", [])
    matched = [s for s in skills if _has_term(text, s)]
    ratio = round(len(matched) / max(1, min(len(skills), 5)), 2)
    ratio = min(ratio, 1.0)
    category = classify_job(job)
    role = {"primary": 1.0, "alternative": 0.8, "senior": 0.65, "other": 0.4}[category]
    job["role_category"] = category
    level = 1.0 if any(h in text for h in _LEVEL_HINTS) else 0.5
    years = min_years_required(text)
    penalty = round(min(3.0, max(0, years - profile.get("years_experience", 0) - 1) * 1.0), 1)
    loc = (job.get("location") or "").lower()
    loc_bonus = 0.5 if any(p in loc for p in profile.get("preferences", {}).get("preferred_locations", [])) else 0
    score = 10 * (0.45 * ratio + 0.3 * role + 0.25 * level) + loc_bonus - penalty
    return {"score": round(max(0, min(10, score)), 1),
            "breakdown": {"relevance": round(role * 10, 1), "skills_match_ratio": ratio,
                          "matched_skills": matched, "seniority_penalty": penalty},
            "reason": f"matched skills: {', '.join(matched) or 'none'}"}


def _build_prompt(jobs: list, profile: dict) -> str:
    listing = [{"id": i, "title": j["title"], "company": j["company"], "location": j["location"],
                "description": (j.get("description") or "")[:350],
            "role_category": j.get("role_category", "other")} for i, j in enumerate(jobs)]
    cand = {k: profile.get(k) for k in (
        "experience_level", "skills", "target_roles", "alternative_roles", "preferences", "location"
    )}
    return (
        "You are a recruiter scoring job listings for ONE candidate.\n"
        f"CANDIDATE PROFILE:\n{json.dumps(cand)}\n\n"
        "Score every job from 0 to 10 for how well it fits (skills match, experience level, "
        "primary or alternative role, location/remote preference). Keep senior and other roles in "
        "the results and score them honestly; do not discard a category. Penalise roles that need "
        "more experience.\n"
        f"JOBS:\n{json.dumps(listing)}\n\n"
        'Return a JSON array: [{"id": <int>, "score": <0-10 number>, "reason": "<max 15 words>"}].\n'
        "Return ONLY valid JSON. No markdown, no explanation."
    )


def run(state: dict) -> dict:
    jobs, profile = state.get("new_jobs", []), load_profile()
    if not jobs:
        return {"scored_jobs": [], "jobs_to_apply": [], "scoring_engine": "none"}

    llm, llm_scores, engine = LLM(), {}, "heuristic"
    if llm.available:
        try:
            for item in extract_json(llm.generate(_build_prompt(jobs, profile))):
                llm_scores[int(item["id"])] = item
            engine = f"gemini:{config.GEMINI_MODEL}"
        except Exception as exc:
            log.warning("LLM scoring failed (%s) - using heuristic fallback", exc)
    else:
        log.info("LLM not available (%s) - using heuristic scorer", llm.reason)

    for i, job in enumerate(jobs):
        h = heuristic_score(job, profile)
        if i in llm_scores:
            job["relevance_score"] = round(float(llm_scores[i]["score"]), 1)
            job["score_reason"] = llm_scores[i].get("reason", "")
        else:
            job["relevance_score"], job["score_reason"] = h["score"], h["reason"]
        job["score_breakdown"] = h["breakdown"]
        job["scored_by"] = engine if i in llm_scores else "heuristic"
        db.update_score(job["job_hash"], job["relevance_score"], json.dumps({
            "scored_by": job["scored_by"], "reason": job["score_reason"],
            "role_category": job.get("role_category", "other"),
            "breakdown": h["breakdown"]}))

    scored = sorted(jobs, key=lambda j: j["relevance_score"], reverse=True)
    to_apply = [j for j in scored if j["relevance_score"] >= config.SCORE_THRESHOLD][: config.MAX_APPLY_PER_DAY]
    for j in scored:
        log.info("score %4.1f  %-34s @ %s", j["relevance_score"], j["title"][:34], j["company"])
    log.info("selected %d jobs (threshold %.1f, max %d)", len(to_apply), config.SCORE_THRESHOLD,
             config.MAX_APPLY_PER_DAY)
    return {"scored_jobs": scored, "jobs_to_apply": to_apply, "scoring_engine": engine}
