"""tools/email_writer.py - personalised cold-email text (LLM batch + template fallback)."""
import json
from typing import Dict, List

from agent.llm import LLM, extract_json
from utils.logger import get_logger

log = get_logger("email_writer")


def fallback_email(job: Dict, profile: Dict) -> Dict:
    """Hard-coded template used when the LLM is unavailable (agent must never crash)."""
    matched = job.get("score_breakdown", {}).get("matched_skills") or profile["skills"][:3]
    skills = ", ".join(matched[:3])
    body = (
        f"Hi Hiring Team at {job['company']},\n\n"
        f"I came across the {job['title']} opening and wanted to reach out directly. I'm a "
        f"{profile['experience_level']} with a B.Tech in Data Science and hands-on work in {skills}. "
        f"Right now I'm an AI intern at Technex Cloud Technologies, and I recently built "
        f"{profile['projects'][0]}.\n\n"
        f"I'd love to contribute to {job['company']}. My resume is attached - could we find 10 minutes "
        f"to talk about the role?\n\nThank you for your time,\n{profile['name']}\n{profile['phone']}"
    )
    return {"subject": f"Application: {job['title']} - {profile['name']}", "body": body}


def _prompt(jobs: List[Dict], profile: Dict) -> str:
    items = [{"id": i, "title": j["title"], "company": j["company"],
              "description": (j.get("description") or "")[:300]} for i, j in enumerate(jobs)]
    cand = {k: profile[k] for k in ("name", "experience_level", "skills", "projects", "current_role")}
    return (
        "Write one short, conversational cold email per job from this candidate to the company's HR.\n"
        f"CANDIDATE: {json.dumps(cand)}\nJOBS: {json.dumps(items)}\n\n"
        "Rules: max 110 words each; mention ONE specific detail from that job's description; "
        "mention that the resume is attached; never generic; plain text; sign with the candidate's name.\n"
        'Return a JSON array: [{"id": <int>, "subject": "...", "body": "..."}].\n'
        "Return ONLY valid JSON. No markdown, no explanation."
    )


def generate_email_batch(jobs: List[Dict], profile: Dict) -> Dict[str, Dict]:
    """ONE LLM call for all jobs. Returns {job_hash: {subject, body, source}}."""
    drafts: Dict[str, Dict] = {}
    llm = LLM()
    if llm.available and jobs:
        try:
            for item in extract_json(llm.generate(_prompt(jobs, profile))):
                job = jobs[int(item["id"])]
                drafts[job["job_hash"]] = {"subject": item["subject"], "body": item["body"], "source": "llm"}
        except Exception as exc:
            log.warning("LLM email generation failed (%s) - using templates", exc)
    for job in jobs:
        if job["job_hash"] not in drafts:
            drafts[job["job_hash"]] = {**fallback_email(job, profile), "source": "template"}
    return drafts
