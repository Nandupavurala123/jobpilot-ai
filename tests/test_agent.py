"""Automated tests. Run from the project root:  python -m pytest tests -v   (or: python -m unittest)

Every test uses a temporary SQLite file, so your real data is never touched.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_TMP = tempfile.mkdtemp()
os.environ["JOB_AGENT_DB"] = os.path.join(_TMP, "test.db")

import config  # noqa: E402
from agent.graph import build_graph, route_after_filter, route_after_score  # noqa: E402
from agent.llm import extract_json  # noqa: E402
from agent.nodes.filter_node import evaluate_job, min_years_required  # noqa: E402
from agent.nodes.score_node import heuristic_score  # noqa: E402
from agent.filter_utils import load_profile  # noqa: E402
from agent.state import initial_state  # noqa: E402
from database import db_manager as db  # noqa: E402
from tools.inbox_monitor import classify_text  # noqa: E402


class TestFilter(unittest.TestCase):
    def test_it_and_alternative_roles_are_retained(self):
        # Java, sales, BPO and support roles remain visible for AI ranking.
        self.assertTrue(evaluate_job({"title": "Java Developer", "description": "software"})[0])
        self.assertTrue(evaluate_job({"title": "Sales Associate", "description": "business development"})[0])
        self.assertTrue(evaluate_job({"title": "BPO Process Associate", "description": "non voice"})[0])

    def test_senior_and_years_are_classified_not_rejected(self):
        self.assertEqual(evaluate_job({"title": "Lead Data Scientist", "description": "python"}), (True, "senior"))
        self.assertEqual(evaluate_job({"title": "Data Analyst", "description": "needs 5+ years of sql"}), (True, "senior"))
        self.assertTrue(evaluate_job({"title": "Data Analyst", "description": "2-5 years sql python"})[0])
        self.assertEqual(min_years_required("7 yrs experience"), 7)

    def test_unmatched_roles_are_kept_as_other(self):
        self.assertEqual(evaluate_job({"title": "Marketing Manager", "description": "brands"}), (True, "other"))


class TestDatabase(unittest.TestCase):
    def setUp(self):
        db.reset_db()

    def test_hash_stable_and_trailing_slash(self):
        self.assertEqual(db.job_hash("https://a.com/x"), db.job_hash("https://A.com/x/"))
        self.assertEqual(len(db.job_hash("https://a.com/x")), 16)

    def test_unique_constraint_blocks_duplicates(self):
        job = {"job_hash": db.job_hash("https://a.com/1"), "url": "https://a.com/1", "title": "t"}
        self.assertTrue(db.insert_job(job))
        self.assertFalse(db.insert_job(job))

    def test_drip_contact_added_once(self):
        row = {"email": "A@x.example", "name": "A"}
        self.assertEqual(db.import_drip_contacts([row, row]), 1)
        self.assertEqual(db.import_drip_contacts([row]), 0)

    def test_stats_accumulate(self):
        db.add_daily_stats("2026-01-01", total_applied=2)
        db.add_daily_stats("2026-01-01", total_applied=3)
        self.assertEqual(db.get_overview()["all_time"]["applied"], 5)

    def test_all_required_tables_exist(self):
        with db.get_conn() as c:
            names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"applications", "hr_contacts", "daily_stats", "drip_outreach"} <= names)


class TestLLMHelpers(unittest.TestCase):
    def test_extract_json_strips_fences(self):
        self.assertEqual(extract_json('```json\n[{"id": 0, "score": 7}]\n```')[0]["score"], 7)

    def test_extract_json_rejects_garbage(self):
        with self.assertRaises(ValueError):
            extract_json("no json here")

    def test_heuristic_prefers_fresher_ai_role(self):
        p = load_profile()
        good = heuristic_score({"title": "Machine Learning Intern", "description": "python nlp freshers"}, p)
        bad = heuristic_score({"title": "Data Analyst", "description": "needs 8 years experience"}, p)
        self.assertGreater(good["score"], bad["score"])


class TestInbox(unittest.TestCase):
    def test_classification(self):
        self.assertEqual(classify_text("MAILER-DAEMON@x", "Delivery Status Notification"), "bounce")
        self.assertEqual(classify_text("hr@x", "Out of office until Monday"), "auto_reply")
        self.assertEqual(classify_text("hr@x", "Shortlisted - please share your availability"), "positive")
        self.assertEqual(classify_text("a@x", "Newsletter"), "other")


class TestGraph(unittest.TestCase):
    def setUp(self):
        db.reset_db()

    def test_routing_functions(self):
        self.assertEqual(route_after_filter({"total_new": 0}), "hr_drip")
        self.assertEqual(route_after_filter({"total_new": 3}), "score")
        self.assertEqual(route_after_score({"jobs_to_apply": []}), "hr_drip")
        self.assertEqual(route_after_score({"jobs_to_apply": [1]}), "apply")

    def test_full_dry_run_then_second_run_has_no_new_jobs(self):
        graph = build_graph()
        first = graph.invoke(initial_state(True))
        self.assertGreater(first["total_new"], 0)
        self.assertEqual(first["errors"], [])
        self.assertTrue(Path(first["report_path"]).exists())
        # Cross-session memory: same jobs must not be processed again,
        # and the pipeline must jump from filter straight to hr_drip.
        graph2 = build_graph()
        second = graph2.invoke(initial_state(True))
        self.assertEqual(second["total_new"], 0)
        if hasattr(graph2, "trace"):            # trace is available with the local engine
            self.assertNotIn("score", graph2.trace)
            self.assertIn("hr_drip", graph2.trace)
        # the first run's summary was saved and is loaded as context for the second run
        self.assertIn("[dry-run]", second["memory_context"])

    def test_node_crash_does_not_stop_pipeline(self):
        import agent.nodes.scrape_node as sn
        original = sn.run
        sn.run = lambda state: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            final = build_graph().invoke(initial_state(True))
        finally:
            sn.run = original
        self.assertTrue(any("scrape" in e for e in final["errors"]))
        self.assertTrue(final["report_path"])   # pipeline still reached the report node

    def test_no_real_email_in_dry_run(self):
        final = build_graph().invoke(initial_state(True))
        self.assertTrue(all(e["status"] == "dry_run" for e in final["emails_sent"]))
        self.assertEqual(db.count_emails_sent_today(), 0)


class TestDashboardAPI(unittest.TestCase):
    def test_endpoints(self):
        db.reset_db()
        build_graph().invoke(initial_state(True))
        from dashboard.app import create_app
        client = create_app().test_client()
        for path in ("/", "/api/overview", "/api/trend", "/api/jobs", "/api/emails", "/api/logs", "/report/latest"):
            self.assertEqual(client.get(path).status_code, 200, path)
        self.assertGreater(len(client.get("/api/jobs").get_json()), 0)
        self.assertEqual(len(client.get("/api/trend?days=7").get_json()), 7)


if __name__ == "__main__":
    unittest.main()
