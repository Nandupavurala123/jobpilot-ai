"""tools/auto_apply.py - Playwright browser auto-apply for supported portals.

DRY-RUN: never opens a browser; returns a simulated 'applied'.
LIVE:    opens the job page, looks for an Apply button, fills basic fields from the
         profile, uploads the resume and submits. Randomised human-like delays are
         used between actions. If anything unexpected is found (login wall, extra
         required questions) it stops and returns 'manual_required' rather than guess.
No stealth / bot-detection evasion is used. Live path is UNTESTED against real portals.
"""
import random
import time
from typing import Dict

from utils.logger import get_logger

log = get_logger("auto_apply")


def human_delay(low: float = 1.5, high: float = 4.5) -> None:
    time.sleep(random.uniform(low, high))


def apply(job: Dict, profile: Dict, dry_run: bool) -> Dict:
    if dry_run:
        return {"outcome": "applied", "detail": "simulated (dry-run, no browser opened)"}
    try:
        from playwright.sync_api import sync_playwright
        from tools.email_sender import ensure_resume
    except ImportError:
        return {"outcome": "failed", "detail": "playwright not installed"}
    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(headless=True)
            except Exception:
                return {
                    "outcome": "manual_required",
                    "detail": "Playwright Chromium is unavailable; install the browser or apply manually",
                }
            page = browser.new_page()
            page.goto(job["url"], wait_until="domcontentloaded", timeout=30000)
            human_delay()
            button = page.get_by_role("button", name="Apply").first
            if button.count() == 0:
                browser.close()
                return {"outcome": "manual_required", "detail": "no Apply button found"}
            button.click()
            human_delay()
            for selector, value in (("input[name*='name' i]", profile["name"]),
                                    ("input[type='email']", profile["email"]),
                                    ("input[type='tel']", profile["phone"])):
                field = page.query_selector(selector)
                if field:
                    field.fill(value)
                    human_delay(0.5, 1.5)
            # Never bypass CAPTCHA/OTP or other human verification.
            if page.query_selector("iframe[src*='captcha'], [class*='captcha' i], input[autocomplete='one-time-code'], input[name*='otp' i]"):
                browser.close()
                return {"outcome": "manual_required", "detail": "CAPTCHA or OTP verification requires the user"}
            upload = page.query_selector("input[type='file']")
            resume = profile.get("resume_path") or ensure_resume()
            if upload and resume:
                upload.set_input_files(str(resume))
                human_delay()
            if page.query_selector("input[required]:not([value]), textarea[required]"):
                browser.close()
                return {"outcome": "manual_required", "detail": "extra required questions on form"}
            submit = page.get_by_role("button", name="Submit").first
            if submit.count() == 0:
                browser.close()
                return {"outcome": "manual_required", "detail": "no Submit button found"}
            submit.click()
            human_delay()
            confirmation = page.locator("body").inner_text(timeout=5000).lower()
            success_phrases = (
                "application submitted", "successfully applied",
                "thank you for applying", "your application has been submitted",
            )
            if not any(phrase in confirmation for phrase in success_phrases):
                browser.close()
                return {
                    "outcome": "manual_required",
                    "detail": "submit was clicked but the portal did not show a clear confirmation",
                }
            browser.close()
        return {"outcome": "applied", "detail": "portal displayed an application confirmation"}
    except Exception as exc:
        log.warning("auto-apply error for %s: %s", job.get("title"), exc)
        return {"outcome": "failed", "detail": f"{exc.__class__.__name__}: {str(exc)[:120]}"}
