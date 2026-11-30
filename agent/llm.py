"""agent/llm.py - thin Gemini wrapper: rate limiting, 429 back-off, JSON parsing.

If the key is missing or google-genai is not installed, `available` is False and
callers use their built-in fallback (heuristic scoring / email template).
The agent therefore never crashes because of the LLM.
"""
import json
import re
import time
from typing import Optional

import config
from utils.logger import get_logger

log = get_logger("llm")


def extract_json(text: str):
    """Strip ```json fences, then parse the first JSON array/object in the text."""
    if not text:
        raise ValueError("empty LLM response")
    cleaned = re.sub(r"```(?:json)?", "", text).strip()
    starts = [i for i in (cleaned.find("["), cleaned.find("{")) if i != -1]
    if not starts:
        raise ValueError("no JSON found in LLM response")
    cleaned = cleaned[min(starts):]
    end = max(cleaned.rfind("]"), cleaned.rfind("}"))
    return json.loads(cleaned[:end + 1])


class LLM:
    def __init__(self):
        self.client = None
        self.reason = ""
        self._calls = []          # timestamps of recent calls (rate limiter)
        if not config.GEMINI_API_KEY:
            self.reason = "GEMINI_API_KEY not set"
            return
        try:
            from google import genai
            self.client = genai.Client(api_key=config.GEMINI_API_KEY)
        except Exception as exc:  # ImportError or bad key format
            self.reason = f"google-genai unavailable ({exc.__class__.__name__})"

    @property
    def available(self) -> bool:
        return self.client is not None

    def _throttle(self) -> None:
        """Stay under GEMINI_MAX_RPM calls per rolling 60 seconds."""
        now = time.time()
        self._calls = [t for t in self._calls if now - t < 60]
        if len(self._calls) >= config.GEMINI_MAX_RPM:
            wait = 60 - (now - self._calls[0]) + 0.5
            log.info("rate limiter: sleeping %.1fs", wait)
            time.sleep(wait)
        self._calls.append(time.time())

    def generate(self, prompt: str) -> Optional[str]:
        """Return model text, or None on failure. Retries 429s: 5s -> 10s -> 20s -> 40s."""
        if not self.available:
            return None
        delay = config.LLM_BACKOFF_START
        for attempt in range(config.LLM_MAX_RETRIES + 1):
            self._throttle()
            try:
                resp = self.client.models.generate_content(model=config.GEMINI_MODEL, contents=prompt)
                return resp.text
            except Exception as exc:
                msg = str(exc)
                rate_limited = "429" in msg or "RESOURCE_EXHAUSTED" in msg
                if rate_limited and attempt < config.LLM_MAX_RETRIES:
                    log.warning("429 from Gemini, retry %d in %.0fs", attempt + 1, delay)
                    time.sleep(delay)
                    delay *= 2
                    continue
                log.error("Gemini call failed: %s", msg[:200])
                return None
        return None
