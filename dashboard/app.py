"""JobPilot AI: tenant-scoped public workspace and original local dashboard."""

import json
import os
from datetime import datetime, timedelta, timezone
from html import escape

from flask import Flask, Response, abort, jsonify, redirect, render_template, request, url_for

import config
from database import db_manager as db

try:
    from flask_cors import CORS
except ImportError:
    CORS = None


def _is_dry() -> bool:
    return config.get_db_path() == config.DRYRUN_DB_PATH


def _public_report(user_id: int) -> str:
    from auth.mail_models import GmailMessage, GmailSentEmail, UserJob
    jobs = (
        UserJob.query.filter_by(user_id=user_id)
        .order_by(UserJob.relevance_score.desc(), UserJob.created_at.desc())
        .limit(30).all()
    )
    emails = GmailMessage.query.filter_by(user_id=user_id).count()
    sent = GmailSentEmail.query.filter_by(user_id=user_id, status="sent").count()
    rows = "".join(
        "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            escape(job.job_title), escape(job.company), escape(job.portal),
            escape(str(job.relevance_score) if job.relevance_score is not None else "Pending profile")
        )
        for job in jobs
    ) or "<tr><td colspan='4'>No jobs collected yet.</td></tr>"
    return """<!doctype html><html><head><meta charset='utf-8'>
    <title>JobPilot AI daily report</title><style>
    body{{font:14px system-ui;max-width:900px;margin:40px auto;padding:0 18px;color:#172033}}
    table{{width:100%;border-collapse:collapse}}td,th{{padding:10px;border-bottom:1px solid #ddd;text-align:left}}
    </style></head><body><h1>JobPilot AI report</h1>
    <p>Generated: {} UTC · Your workspace only</p>
    <p>Collected opportunities: {} · Imported Gmail alerts: {}</p>
    <table><thead><tr><th>Role</th><th>Company</th><th>Source</th><th>AI score</th></tr></thead>
    <tbody>{}</tbody></table></body></html>""".format(
        datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
        len(jobs), emails + sent, rows
    )


def create_app(public_mode: bool | None = None) -> Flask:
    app = Flask(__name__)

    if public_mode is None:
        public_mode = (
            os.getenv("JOBPILOT_PUBLIC_MODE", "false").lower()
            in {"1", "true", "yes"}
        )

    app.config["JOBPILOT_PUBLIC_MODE"] = public_mode

    if public_mode:
        from flask_login import current_user, login_required
        from auth.routes import auth_bp
        from auth.gmail_routes import gmail_bp
        from auth.agent_routes import agent_bp
        from auth.applications_routes import applications_bp
        from auth.setup import configure_auth
        from auth.extensions import auth_db
        from auth import models, application_models, mail_models
        from auth.mail_models import AgentEvent, GmailMessage, GmailSentEmail, UserJob
        from auth.application_models import Application

        configure_auth(app)
        app.register_blueprint(auth_bp)
        app.register_blueprint(gmail_bp)
        app.register_blueprint(agent_bp)
        app.register_blueprint(applications_bp)

        with app.app_context():
            auth_db.create_all()

        from auth.tenant_scheduler import start_tenant_scheduler
        start_tenant_scheduler(app)

        @app.route("/")
        def public_home():
            if current_user.is_authenticated:
                return render_template("index.html")
            return render_template("public_home.html")

        @app.route("/privacy")
        def privacy_policy():
            return render_template("privacy.html")

        @app.route("/terms")
        def terms_of_service():
            return render_template("terms.html")

        @app.route("/api/overview")
        @login_required
        def public_overview():
            jobs = UserJob.query.filter_by(user_id=current_user.id).all()
            emails = GmailMessage.query.filter_by(user_id=current_user.id).all()
            sent_emails = GmailSentEmail.query.filter_by(user_id=current_user.id, status="sent").all()
            today = config.now().date()
            today_jobs = [j for j in jobs if j.created_at and j.created_at.date() == today]
            applied = sum(1 for j in jobs if j.status == "applied")
            failed = sum(1 for j in jobs if j.status == "failed")
            scores = [j.relevance_score for j in jobs if j.relevance_score is not None]
            by_status = {}
            for job in jobs:
                by_status[job.status] = by_status.get(job.status, 0) + 1
            today_applied = sum(1 for j in today_jobs if j.status == "applied")
            today_emails = (
                sum(1 for m in emails if m.received_at and m.received_at.date() == today)
                + sum(1 for m in sent_emails if m.sent_at and m.sent_at.date() == today)
            )
            latest = AgentEvent.query.filter_by(user_id=current_user.id).order_by(
                AgentEvent.created_at.desc()
            ).first()
            return jsonify({
                "today": {
                    "total_scraped": len(today_jobs), "total_new": sum(1 for j in today_jobs if j.status == "new"),
                    "total_applied": today_applied, "total_emailed": today_emails,
                    "total_drip": 0, "total_failed": sum(1 for j in today_jobs if j.status == "failed"),
                },
                "all_time": {
                    "scraped": len(jobs), "new_jobs": sum(1 for j in jobs if j.status == "new"),
                    "applied": applied, "emailed": len(emails) + len(sent_emails), "drip": 0, "failed": failed,
                },
                "by_status": by_status,
                "success_rate": round(applied * 100 / max(1, len(jobs)), 1),
                "avg_score": round(sum(scores) / len(scores), 1) if scores else 0,
                "last_run_summary": latest.message if latest else "No agent activity yet. Connect Gmail or run job discovery.",
                "dry_run": False,
            })

        @app.route("/api/trend")
        @login_required
        def public_trend():
            days = max(1, min(30, int(request.args.get("days", 7))))
            rows = []
            now = config.now().date()
            for offset in range(days - 1, -1, -1):
                day = now - timedelta(days=offset)
                jobs = UserJob.query.filter_by(user_id=current_user.id).all()
                emails = GmailMessage.query.filter_by(user_id=current_user.id).all()
                sent_emails = GmailSentEmail.query.filter_by(user_id=current_user.id, status="sent").all()
                day_jobs = [j for j in jobs if j.created_at and j.created_at.date() == day]
                rows.append({
                    "date": day.isoformat(),
                    "total_new": len(day_jobs),
                    "total_applied": sum(1 for j in day_jobs if j.status == "applied"),
                    "total_emailed": (
                        sum(1 for m in emails if m.received_at and m.received_at.date() == day)
                        + sum(1 for m in sent_emails if m.sent_at and m.sent_at.date() == day)
                    ),
                })
            return jsonify(rows)

        @app.route("/api/jobs")
        @login_required
        def public_jobs():
            limit = max(1, min(500, int(request.args.get("limit", 300))))
            query = UserJob.query.filter_by(user_id=current_user.id)
            status = request.args.get("status")
            portal = request.args.get("portal")
            if status:
                query = query.filter_by(status=status)
            if portal:
                query = query.filter_by(portal=portal)
            rows = query.order_by(UserJob.relevance_score.desc(), UserJob.created_at.desc()).limit(limit).all()
            return jsonify([{
                "id": j.id, "job_title": j.job_title, "company": j.company,
                "portal": j.portal, "relevance_score": j.relevance_score,
                "status": j.status, "applied_date": j.applied_date.isoformat() if j.applied_date else "",
                "reason": j.ai_reason, "job_url": j.job_url, "source": j.source,
                "role_category": j.role_category, "hr_email": j.hr_email,
            } for j in rows])

        @app.route("/api/emails")
        @login_required
        def public_emails():
            limit = max(1, min(300, int(request.args.get("limit", 200))))
            incoming = GmailMessage.query.filter_by(user_id=current_user.id).order_by(
                GmailMessage.received_at.desc()
            ).limit(limit).all()
            outgoing = GmailSentEmail.query.filter_by(
                user_id=current_user.id, status="sent"
            ).order_by(GmailSentEmail.sent_at.desc()).limit(limit).all()
            rows = [{
                "sent_at": r.received_at.isoformat() if r.received_at else "",
                "kind": r.source, "to_email": r.sender, "subject": r.subject,
                "body": r.body_text or r.snippet, "status": "imported",
            } for r in incoming]
            rows.extend({
                "sent_at": r.sent_at.isoformat() if r.sent_at else "",
                "kind": "hr_outreach", "to_email": r.recipient, "subject": r.subject,
                "body": r.body, "status": "sent",
            } for r in outgoing)
            rows.sort(key=lambda item: item["sent_at"], reverse=True)
            return jsonify(rows[:limit])

        @app.route("/api/logs")
        @login_required
        def public_logs():
            limit = max(1, min(500, int(request.args.get("lines", 250))))
            rows = AgentEvent.query.filter_by(user_id=current_user.id).order_by(
                AgentEvent.created_at.desc()
            ).limit(limit).all()
            return jsonify([
                f"{r.created_at.isoformat() if r.created_at else ''} [{r.event_type}] {r.message}"
                for r in reversed(rows)
            ])

        @app.route("/report/latest")
        @login_required
        def public_report():
            return Response(_public_report(current_user.id), mimetype="text/html")

        @app.route("/report")
        @login_required
        def public_report_alias():
            return Response(_public_report(current_user.id), mimetype="text/html")

        # Public accounts never receive direct access to the legacy single-user
        # SQLite email logs, HR contacts, application outcomes or report files.
        return app

    # Standalone local mode retains the original full single-user dashboard.
    if CORS:
        CORS(app)
    db.init_db()

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/api/overview")
    def overview():
        data = db.get_overview()
        data["dry_run"] = _is_dry()
        mem = db.get_recent_memories(1)
        data["last_run_summary"] = mem[0]["summary"] if mem else "No runs yet"
        return jsonify(data)

    @app.route("/api/trend")
    def trend():
        return jsonify(db.get_trend(int(request.args.get("days", 7))))

    @app.route("/api/jobs")
    def jobs():
        rows = db.get_jobs(
            limit=int(request.args.get("limit", 300)),
            status=request.args.get("status") or None,
            portal=request.args.get("portal") or None,
        )
        for row in rows:
            try:
                meta = json.loads(row.get("notes") or "{}")
            except (ValueError, TypeError):
                meta = {}
            row["reason"] = meta.get("reason") or row.get("notes") or ""
            row["scored_by"] = meta.get("scored_by", "")
            row["role_category"] = meta.get("role_category", "other")
            row.pop("job_description", None)
        return jsonify(rows)

    @app.route("/api/emails")
    def emails():
        return jsonify(db.get_emails(int(request.args.get("limit", 200))))

    @app.route("/api/logs")
    def logs():
        path = config.LOG_DIR / "agent.log"
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []
        return jsonify(lines[-int(request.args.get("lines", 200)):])

    @app.route("/report/latest")
    def report():
        files = sorted(config.REPORT_DIR.glob("report_*.html"), key=lambda p: p.stat().st_mtime, reverse=True)
        return Response(files[0].read_text(encoding="utf-8") if files else "<p>No report generated yet.</p>", mimetype="text/html")

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=config.DASHBOARD_PORT, debug=False)
