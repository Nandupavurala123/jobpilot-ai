"""Daily multi-user Gmail sync and job discovery scheduler.

A Redis lock prevents duplicate scheduled runs when Gunicorn starts more than
one worker or Render restarts an instance.
"""

import logging
import os

import config

_scheduler = None


def start_tenant_scheduler(app) -> None:
    global _scheduler
    enabled = os.getenv(
        "JOBPILOT_SCHEDULER_ENABLED",
        "true" if os.getenv("JOBPILOT_ENV", "development").lower() == "production" else "false",
    ).lower() in {"1", "true", "yes"}
    if not enabled or _scheduler is not None:
        return

    try:
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.triggers.cron import CronTrigger
    except ImportError:
        logging.exception("APScheduler is unavailable; daily user automation is disabled.")
        return

    def run_all_users():
        with app.app_context():
            redis_url = os.getenv("RATELIMIT_STORAGE_URI", "").strip()
            if not redis_url:
                logging.error("Daily tenant job skipped: Redis URL is not configured.")
                return
            try:
                import redis
                client = redis.Redis.from_url(redis_url, socket_connect_timeout=5)
                lock = client.lock("jobpilot:daily-tenant-run", timeout=14400)
                if not lock.acquire(blocking=False):
                    logging.info("Another JobPilot worker owns the daily-run lock.")
                    return
            except Exception:
                logging.exception("Daily tenant job could not acquire its Redis lock.")
                return

            try:
                from auth.models import User
                from auth.extensions import auth_db
                from auth.gmail_sync import sync_user_gmail
                from auth.tenant_agent import build_tenant_graph

                users = User.query.filter_by(is_active=True).all()
                logging.info("Starting scheduled JobPilot run for %d accounts.", len(users))
                for user in users:
                    user_id = user.id
                    try:
                        result = sync_user_gmail(user_id)
                        logging.info(
                            "Gmail sync user_id=%s emails=%s jobs=%s connected=%s",
                            user_id, result.get("emails_added", 0),
                            result.get("jobs_added", 0), result.get("connected", False),
                        )
                    except Exception:
                        auth_db.session.rollback()
                        logging.exception("Scheduled Gmail sync failed for user_id=%s", user_id)

                    try:
                        build_tenant_graph().invoke({"user_id": user_id})
                    except Exception:
                        auth_db.session.rollback()
                        logging.exception("Scheduled job discovery failed for user_id=%s", user_id)
            finally:
                try:
                    lock.release()
                except Exception:
                    logging.exception("Could not release daily-run Redis lock.")

    try:
        hour, minute = (int(part) for part in config.SCHEDULE_TIME.split(":"))
    except (ValueError, AttributeError):
        hour, minute = 9, 0

    _scheduler = BackgroundScheduler(timezone=config.TIMEZONE)
    _scheduler.add_job(
        run_all_users,
        CronTrigger(hour=hour, minute=minute, timezone=config.TIMEZONE),
        id="jobpilot_daily_tenant_run",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    _scheduler.start()
    logging.info("JobPilot per-user scheduler enabled at %s %s.", config.SCHEDULE_TIME, config.TIMEZONE)
