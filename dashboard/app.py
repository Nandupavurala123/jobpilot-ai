"""JobPilot AI dashboard with isolated public authentication mode."""

import json
import os

from flask import (
    Flask, Response, abort, jsonify, redirect,
    render_template, request, url_for
)

import config
from database import db_manager as db

try:
    from flask_cors import CORS
except ImportError:
    CORS = None


def _is_dry() -> bool:
    return config.get_db_path() == config.DRYRUN_DB_PATH


def _latest_report() -> str:
    pattern = "report_*_dryrun.html" if _is_dry() else "report_*.html"
    files = sorted(
        config.REPORT_DIR.glob(pattern),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    files = [
        f for f in files
        if _is_dry() or not f.name.endswith("_dryrun.html")
    ]
    return (
        files[0].read_text(encoding="utf-8")
        if files else "<p>No report generated yet.</p>"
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
        from auth.routes import auth_bp
        from auth.applications_routes import applications_bp
        from auth.setup import configure_auth

        configure_auth(app)
        app.register_blueprint(auth_bp)
        app.register_blueprint(applications_bp)

        # Gmail integration is deliberately not registered in the public MVP.
        # Users can use the dashboard and private application tracker without OAuth.
        from auth.extensions import auth_db
        from auth import models, application_models

        with app.app_context():
            auth_db.create_all()

        @app.route("/")
        def public_home():
            from flask_login import current_user

            if current_user.is_authenticated:
                return render_template("public_dashboard.html")
            return redirect(url_for("auth.login"))

        # Legacy endpoints use a single-user SQLite database. Never expose them
        # to public accounts because they may contain personal email/job data.
        @app.route("/api/<path:unused>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
        @app.route("/report/<path:unused>", methods=["GET"])
        def blocked_legacy_data(unused):
            abort(404)

        @app.route("/report", methods=["GET"])
        def blocked_legacy_report():
            abort(404)

        return app

    # Local standalone mode: preserve the original full dashboard.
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
        data["last_run_summary"] = (
            mem[0]["summary"] if mem else "No runs yet"
        )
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

            row["reason"] = (
                meta.get("reason") or row.get("notes") or ""
            )
            row["scored_by"] = meta.get("scored_by", "")
            row.pop("job_description", None)

        return jsonify(rows)

    @app.route("/api/emails")
    def emails():
        return jsonify(db.get_emails(int(request.args.get("limit", 200))))

    @app.route("/api/logs")
    def logs():
        path = config.LOG_DIR / "agent.log"
        lines = (
            path.read_text(encoding="utf-8", errors="replace").splitlines()
            if path.exists() else []
        )
        return jsonify(lines[-int(request.args.get("lines", 200)):])

    @app.route("/report/latest")
    def report():
        return Response(_latest_report(), mimetype="text/html")

    return app


if __name__ == "__main__":
    create_app().run(
        host="127.0.0.1",
        port=config.DASHBOARD_PORT,
        debug=False,
    )
