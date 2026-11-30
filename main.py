"""main.py - entry point: CLI, scheduler and dashboard launcher.

Examples
    python main.py --run-now                 # one dry-run (DEFAULT, nothing is sent)
    python main.py --run-now --live          # real applications / emails
    python main.py                           # scheduler: runs daily at SCHEDULE_TIME (dry-run)
    python main.py --live --with-dashboard   # scheduler + dashboard, live mode
    python main.py --dashboard               # dashboard only (dry-run data; add --live for live data)
"""
import argparse
import sys
import threading
import time
from datetime import timedelta

import config
from database import db_manager as db
from utils.logger import get_logger

log = get_logger("main")


def run_pipeline(dry_run: bool = True, keep_db: bool = False) -> dict:
    """Run the whole LangGraph pipeline once and return the final state."""
    from agent.graph import build_graph
    from agent.state import initial_state

    config.set_dry_run_mode(dry_run)
    if dry_run and not keep_db:
        db.reset_db()                     # dry-runs are repeatable: start from a clean disposable DB
    else:
        db.init_db()
    log.info("=== pipeline start | mode=%s | db=%s ===", "DRY-RUN" if dry_run else "LIVE", config.get_db_path().name)
    final = build_graph().invoke(initial_state(dry_run))
    log.info("=== pipeline finished in %.1fs ===", final.get("run_seconds", 0))
    return final


def print_summary(s: dict) -> None:
    line = "=" * 64
    print(f"\n{line}\n RUN SUMMARY  ({'DRY-RUN' if s['dry_run'] else 'LIVE'})  {s['run_date']}\n{line}")
    for label, key in [("Scraped", "total_scraped"), ("New after filter", "total_new"),
                       ("Applied", "total_applied"), ("Emailed", "total_emailed"),
                       ("HR drip", "drip_emails_sent"), ("Failed", "total_failed")]:
        print(f" {label:<18}: {s.get(key, 0)}")
    print(f" {'Scoring engine':<18}: {s.get('scoring_engine')}")
    print(f" {'Run time':<18}: {s.get('run_seconds')}s")
    print(f" {'Report':<18}: {s.get('report_path')}")
    for n in s.get("notes", []):
        print(f" NOTE: {n}")
    for e in s.get("errors", []):
        print(f" ERROR: {e}")
    print(line)


def start_dashboard_thread() -> None:
    from dashboard.app import create_app
    app = create_app()
    threading.Thread(target=lambda: app.run(host="127.0.0.1", port=config.DASHBOARD_PORT,
                                            use_reloader=False), daemon=True).start()
    log.info("dashboard running at http://127.0.0.1:%d", config.DASHBOARD_PORT)


def start_scheduler(dry_run: bool, keep_db: bool) -> None:
    hh, mm = (int(x) for x in config.SCHEDULE_TIME.split(":"))
    try:                                                       # preferred: APScheduler
        from apscheduler.schedulers.blocking import BlockingScheduler
        from apscheduler.triggers.cron import CronTrigger
        sched = BlockingScheduler(timezone=config.TIMEZONE)
        sched.add_job(run_pipeline, CronTrigger(hour=hh, minute=mm, timezone=config.TIMEZONE),
                      kwargs={"dry_run": dry_run, "keep_db": True})
        log.info("APScheduler: daily run at %s %s (Ctrl+C to stop)", config.SCHEDULE_TIME, config.TIMEZONE)
        sched.start()
    except ImportError:                                        # fallback: simple sleep loop
        log.warning("APScheduler not installed - using built-in fallback loop")
        while True:
            nxt = config.now().replace(hour=hh, minute=mm, second=0, microsecond=0)
            if nxt <= config.now():
                nxt += timedelta(days=1)
            log.info("next run at %s", nxt.strftime("%Y-%m-%d %H:%M"))
            while config.now() < nxt:
                time.sleep(min(30, max(1, (nxt - config.now()).total_seconds())))
            print_summary(run_pipeline(dry_run, keep_db=True))


def main() -> int:
    ap = argparse.ArgumentParser(description="Autonomous AI Job Application Agent")
    ap.add_argument("--run-now", action="store_true", help="run the pipeline once, immediately")
    ap.add_argument("--dry-run", action="store_true", help="no emails / applications (this is the default)")
    ap.add_argument("--live", action="store_true", help="REAL mode: actually apply and send emails")
    ap.add_argument("--dashboard", action="store_true", help="start only the Flask dashboard")
    ap.add_argument("--with-dashboard", action="store_true", help="also serve the dashboard")
    ap.add_argument("--keep-db", action="store_true", help="do not reset the dry-run database")
    args = ap.parse_args()
    if args.live and args.dry_run:
        ap.error("choose either --live or --dry-run, not both")
    dry_run = not args.live
    config.set_dry_run_mode(dry_run)
    db.init_db()

    if args.dashboard:
        from dashboard.app import create_app
        create_app().run(host="127.0.0.1", port=config.DASHBOARD_PORT)
        return 0
    if args.with_dashboard:
        start_dashboard_thread()
    if args.run_now:
        print_summary(run_pipeline(dry_run, args.keep_db))
        if args.with_dashboard:
            input("Dashboard is running - press Enter to quit...")
        return 0
    start_scheduler(dry_run, args.keep_db)
    return 0


if __name__ == "__main__":
    sys.exit(main())
