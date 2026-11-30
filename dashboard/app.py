"""dashboard/app.py - Flask dashboard + REST API (the UI loads everything via AJAX).

Views: Overview, Jobs, Emails, Logs, Report. Data comes straight from SQLite.
Run it with:  python main.py --dashboard   (dry-run data)   or add --live.
"""
import json

from flask import Flask, Response, jsonify, render_template, request

import config
from database import db_manager as db

try:                                   # optional dependency
    from flask_cors import CORS
except ImportError:
    CORS = None


def _is_dry() -> bool:
    return config.get_db_path() == config.DRYRUN_DB_PATH


def _latest_report() -> str:
    pattern = "report_*_dryrun.html" if _is_dry() else "report_*.html"
    files = sorted(config.REPORT_DIR.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    files = [f for f in files if _is_dry() or not f.name.endswith("_dryrun.html")]
    return files[0].read_text(encoding="utf-8") if files else "<p>No report generated yet.</p>"


def create_app() -> Flask:
    app = Flask(__name__)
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
        rows = db.get_jobs(limit=int(request.args.get("limit", 300)),
                           status=request.args.get("status") or None,
                           portal=request.args.get("portal") or None)
        for r in rows:
            try:
                meta = json.loads(r.get("notes") or "{}")
            except ValueError:
                meta = {}
            r["reason"] = meta.get("reason") or (r.get("notes") or "")
            r["scored_by"] = meta.get("scored_by", "")
            r.pop("job_description", None)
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
        return Response(_latest_report(), mimetype="text/html")

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=config.DASHBOARD_PORT, debug=False)
