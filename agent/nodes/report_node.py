"""Node 09 - report: read inbox replies, build the HTML summary, save it and email it."""
from html import escape

import config
from database import db_manager as db
from tools.email_sender import build_html_message, send_email
from tools.inbox_monitor import check_inbox
from utils.logger import get_logger

log = get_logger("report")


def _card(label: str, value) -> str:
    return (f'<td style="padding:12px 16px;background:#f3f4f6;border-radius:8px;text-align:center">'
            f'<div style="font-size:26px;font-weight:700;color:#111827">{escape(str(value))}</div>'
            f'<div style="font-size:12px;color:#6b7280">{escape(label)}</div></td>')


def build_report_html(state: dict, trend: list, replies: dict) -> str:
    dry = bool(state.get("dry_run", True))
    application_label = "Simulated" if dry else "Applied"
    email_label = "Email previews" if dry else "Emailed"
    drip_label = "HR drip previews" if dry else "HR drip"

    top = "".join(
        f"<tr><td>{escape(j['title'])}</td><td>{escape(j['company'])}</td>"
        f"<td style='text-align:center'><b>{j['relevance_score']}</b></td></tr>"
        for j in state.get("scored_jobs", [])[:8]) or "<tr><td colspan=3>No new jobs today</td></tr>"

    outcomes = "".join(
        f"<tr><td>{escape(r['title'])}</td><td>{escape(r['portal'])}</td>"
        f"<td>{escape('simulated' if dry and r['outcome'] == 'applied' else r['outcome'])}</td></tr>"
        for r in state.get("application_results", [])) or "<tr><td colspan=3>None</td></tr>"
    peak = max([d["total_new"] + d["total_applied"] + d["total_emailed"] for d in trend] + [1])
    bars = "".join(
        f"<tr><td style='font-size:12px;color:#6b7280;width:90px'>{d['date'][5:]}</td><td>"
        f"<div style='background:#4f46e5;height:10px;width:{int(260 * (d['total_new'] + d['total_applied'] + d['total_emailed']) / peak)}px'></div></td>"
f"<td style='font-size:12px'>{d['total_applied']} {application_label.lower()} / {d['total_emailed']} {email_label.lower()}</td></tr>"
        for d in trend)
    reply_line = ("Not checked: " + escape(replies["skipped"])) if replies.get("skipped") else \
        f"{replies['positive']} positive, {replies['bounce']} bounces, {replies['auto_reply']} auto-replies"
    errors = "".join(f"<li>{escape(e)}</li>" for e in state.get("errors", [])) or "<li>None</li>"
    notes = "".join(f"<li>{escape(n)}</li>" for n in state.get("notes", []))
    banner = ("<div style='background:#fef3c7;padding:8px 12px;border-radius:6px;margin-bottom:12px'>"
              "<b>DRY-RUN</b> - nothing was actually applied or sent.</div>") if dry else ""
    return f"""<html><body style="font-family:Arial,sans-serif;max-width:680px;margin:auto;color:#111827">
<h2 style="margin-bottom:2px">Daily Job Agent Report</h2>
<div style="color:#6b7280;margin-bottom:14px">{state.get('run_date')} &middot; run time {state.get('run_seconds', 0)}s &middot; scoring: {escape(state.get('scoring_engine', ''))}</div>
{banner}
<table width="100%" cellspacing="8"><tr>{_card('Scraped', state.get('total_scraped', 0))}{_card('New', state.get('total_new', 0))}
{_card(application_label, state.get('total_applied', 0))}{_card(email_label, state.get('total_emailed', 0))}
{_card(drip_label, state.get('drip_emails_sent', 0))}{_card('Failed', state.get('total_failed', 0))}
<h3>Top scored jobs</h3><table width="100%" cellpadding="6" border="0" style="border-collapse:collapse;font-size:14px">
<tr style="background:#eef2ff"><th align="left">Role</th><th align="left">Company</th><th>Score</th></tr>{top}</table>
<h3>Application outcomes</h3><table width="100%" cellpadding="6" style="font-size:14px">
<tr style="background:#eef2ff"><th align="left">Role</th><th align="left">Portal</th><th align="left">Outcome</th></tr>{outcomes}</table>
<h3>7-day trend</h3><table>{bars}</table>
<h3>Recruiter replies (last 24h)</h3><p>{reply_line}</p>
<h3>Errors &amp; notes</h3><ul>{errors}{notes}</ul>
</body></html>"""


def run(state: dict) -> dict:
    dry = state.get("dry_run", True)
    replies = check_inbox(dry)
    html = build_report_html(state, db.get_trend(7), replies)
    suffix = "_dryrun" if dry else ""
    path = config.REPORT_DIR / f"report_{state.get('run_date', config.today())}{suffix}.html"
    path.write_text(html, encoding="utf-8")
    if config.REPORT_TO or dry:
        status, err = send_email(build_html_message(config.REPORT_TO or "me@example.com",
                                                    f"Job Agent Report {state.get('run_date')}", html), dry)
        db.log_email("report", config.REPORT_TO, f"Job Agent Report {state.get('run_date')}",
                     "(HTML report)", status, error=err or "")
        log.info("report email: %s %s", status, err or "")
    log.info("HTML report saved to %s", path)
    return {"report_html": html, "report_path": str(path), "reply_summary": replies}
