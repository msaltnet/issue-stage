import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from studio_runner.runtime import read_issues
from studio_runner.workflow import Workflow


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.ledger = self.root / "workflow.sqlite3"
        self.source = self.root / "issues.json"
        self.entries = [{"id": f"sample#{i}", "title": f"Sample {i}", "target": 2, "open": True}
                        for i in (1, 2)]
        self.source.write_text(json.dumps(self.entries))
        self.calls = []
        self.ask = False
        self.revise = False
        self.parallel = None
        self.impl_count = 0

    def execute(self, role, work):
        self.calls.append((role, work))
        if role == "issue_write":
            return {"outcome": "pass", "draft": {"summary": work["issue_id"], "acceptance": ["Works"]}}
        if role == "issue_review" and self.ask and work["issue_id"] == "sample#1" and not work["answer"]:
            return {"outcome": "ask", "note": "Which behavior?"}
        if role == "implement":
            self.impl_count += 1
            return {"outcome": "pass", "sha": str(self.impl_count).zfill(40)}
        if self.parallel and role in {"code_review", "design_review"}:
            self.parallel.wait()
        if role == "code_review" and self.revise and not work["feedback"]:
            return {"outcome": "revise", "note": "Fix first candidate"}
        if role == "qa":
            return {"outcome": "pass", "criteria": {"C1": "pass"}}
        return {"outcome": "pass", "note": "Verified"}

    def engine(self, *, reviews=None):
        return Workflow(self.ledger, self.source, self.execute, reviews=reviews or {})

    def start(self, engine, *ids, budget=3, **policy):
        issues = read_issues(self.source)
        return [engine.start(issue_id, issues[issue_id].revision, budget, **policy) for issue_id in ids]

    def approve(self, engine, task):
        request = engine.inspect(task)
        self.assertEqual(request["state"], "needs_approval")
        engine.respond(task, request["version"], "approve")

    def test_joint_review_pins_evidence_and_rework_to_the_candidate(self):
        def execute(role, work):
            if role == "issue_write":
                method = "Check blank and whitespace input" if work["feedback"] else "Check blank input"
                return {"outcome": "pass", "draft": {
                    "summary": work["title"], "acceptance": [
                        {"criterion": "Blank input shows a hint", "method": method},
                    ],
                }}
            if role == "qa":
                status = "fail" if work["sha"] == "1".zfill(40) else "pass"
                return {"outcome": "revise" if status == "fail" else "pass", "note": "Checked hint",
                        "criteria": {"C1": {"status": status, "note": "Whitespace case",
                                            "evidence": [work["evidence"][-1]["run_id"]]}}}
            return self.execute(role, work)

        self.entries[0]["title"] = "Show a hint for blank searches"
        self.source.write_text(json.dumps(self.entries))
        engine = Workflow(self.ledger, self.source, execute)
        task, = self.start(engine, "sample#1")
        engine.poll(2)
        engine.poll(2)
        first_draft = engine.inspect(task)
        self.assertEqual(first_draft["state"], "needs_approval")
        engine.respond(task, first_draft["version"], "revise", "Include whitespace")
        engine.poll(2)
        engine.poll(2)
        draft = engine.inspect(task)
        self.assertEqual(draft["draft"]["acceptance"][0]["method"], "Check blank and whitespace input")
        self.assertFalse(any(role == "implement" for role, _ in self.calls))
        engine.respond(task, draft["version"], "approve")

        for _ in range(3):
            engine.poll(2)
        first = engine.inspect(task)
        sha = first["candidate"]
        report = engine.review(task, sha, criterion="C1")
        self.assertEqual(report["version"], first["version"])
        self.assertEqual(report["criteria"]["C1"]["status"], "fail")
        self.assertEqual(report["criteria"]["C1"]["evidence"][0]["role"], "code_review")
        self.assertEqual(report["draft_digest"], first["approved_draft"])
        with self.assertRaises(ValueError):
            engine.respond(task, first["version"], "complete", sha=sha)
        engine.respond(task, first["version"], "revise", "Handle spaces too", sha=sha, criterion="C1")
        self.assertEqual(engine.inspect(task)["decisions"][-1]["criterion"], "C1")
        for _ in range(3):
            engine.poll(2)

        engine = Workflow(self.ledger, self.source, execute)
        second = engine.inspect(task)
        self.assertEqual(second["state"], "needs_review")
        rework = [work for role, work in self.calls if role == "implement"][-1]
        self.assertIn("C1", rework["feedback"])
        self.assertIn("Handle spaces too", rework["feedback"])
        history = engine.review(task, sha)
        self.assertEqual(history["criteria"]["C1"]["status"], "fail")
        self.assertFalse(history["current"])
        self.assertIsNone(history["version"])
        self.assertEqual(engine.review(task, second["candidate"])["criteria"]["C1"]["status"], "pass")
        for version, candidate in ((first["version"], sha), (second["version"], sha), (second["version"], None)):
            with self.assertRaises(ValueError):
                engine.respond(task, version, "complete", sha=candidate)
        engine.respond(task, second["version"], "complete", sha=second["candidate"])
        self.assertEqual(engine.inspect(task)["state"], "done")

    def test_missing_or_foreign_qa_evidence_cannot_complete_a_candidate(self):
        for evidence in ([], [9999]):
            with self.subTest(evidence=evidence):
                def execute(role, work):
                    if role == "issue_write":
                        return {"outcome": "pass", "draft": {"summary": "Sample", "acceptance": [
                            {"criterion": "Works", "method": "Run the fixed checks"},
                        ]}}
                    if role == "qa":
                        return {"outcome": "pass", "criteria": {"C1": {
                            "status": "pass", "note": "Claimed success", "evidence": evidence,
                        }}}
                    return self.execute(role, work)

                issue_id = "sample#2" if evidence else "sample#1"
                engine = Workflow(self.ledger, self.source, execute)
                task, = self.start(engine, issue_id)
                engine.poll(2)
                engine.poll(2)
                self.approve(engine, task)
                for _ in range(3):
                    engine.poll(2)
                record = engine.inspect(task)
                report = engine.review(task, record["candidate"], criterion="C1")
                self.assertEqual(report["criteria"]["C1"]["status"], "unverified")
                self.assertEqual(report["criteria"]["C1"]["evidence"], [])
                with self.assertRaises(ValueError):
                    engine.respond(task, record["version"], "complete", sha=record["candidate"])

    def test_failed_fixed_check_is_available_to_qa_and_blocks_acceptance(self):
        def execute(role, work):
            if role == "issue_write":
                return {"outcome": "pass", "draft": {"summary": "Sample", "acceptance": [
                    {"criterion": "Works", "method": "Run the fixed checks"},
                ]}}
            if role == "test":
                return {"outcome": "revise", "note": "Fixed check failed"}
            if role == "qa":
                failed = next(item for item in work["evidence"] if item["role"] == "test")
                return {"outcome": "pass", "criteria": {"C1": {
                    "status": "pass", "note": "Incorrect conclusion", "evidence": [failed["run_id"]],
                }}}
            return self.execute(role, work)

        engine = Workflow(self.ledger, self.source, execute)
        task, = self.start(engine, "sample#1")
        engine.poll(2)
        engine.poll(2)
        self.approve(engine, task)
        for _ in range(3):
            engine.poll(2)
        record = engine.inspect(task)
        report = engine.review(task, record["candidate"], criterion="C1")
        self.assertEqual(report["state"], "needs_review")
        self.assertEqual(report["criteria"]["C1"]["status"], "unverified")
        self.assertEqual(report["criteria"]["C1"]["evidence"][0]["outcome"], "revise")
        with self.assertRaises(ValueError):
            engine.respond(task, report["version"], "complete", sha=report["sha"])

    def test_minimum_runs_on_same_sha_without_reimplementation_and_survives_restart(self):
        engine = self.engine()
        task, = self.start(engine, "sample#1", budget=1, min_cycles=3, max_cycles=5)
        engine.poll(2)
        engine.poll(2)
        self.approve(engine, task)
        for _ in range(3):
            self.assertGreater(engine.poll(2), 0)
        self.assertEqual(engine.inspect(task)["verification"]["passing_cycles"], 1)
        self.assertEqual(engine.inspect(task)["state"], "in_progress")
        engine = self.engine()
        for _ in range(4):
            self.assertGreater(engine.poll(2), 0)
        record = engine.inspect(task)
        self.assertEqual(record["state"], "needs_review")
        self.assertEqual(record["verification"], {
            "min_cycles": 3, "max_cycles": 5, "cycles_started": 3, "passing_cycles": 3,
        })
        self.assertEqual(record["attempts"], 1)
        self.assertEqual({work["sha"] for role, work in self.calls if role == "qa"}, {record["candidate"]})
        self.assertEqual(sum(role == "qa" for role, _ in self.calls), 3)
        self.assertEqual(engine.poll(2), 0)

    def test_prior_passing_round_does_not_count_after_rework(self):
        def execute(role, work):
            if role == "test" and work["sha"] == "1".zfill(40):
                earlier = sum(prior_role == "test" for prior_role, _ in self.calls)
                if earlier == 1:
                    self.calls.append((role, work))
                    return {"outcome": "revise", "note": "Quality target not met"}
            return self.execute(role, work)

        engine = Workflow(self.ledger, self.source, execute)
        task, = self.start(engine, "sample#1", min_cycles=2, max_cycles=4)
        engine.poll(2)
        engine.poll(2)
        self.approve(engine, task)
        for _ in range(10):
            engine.poll(2)
        record = engine.inspect(task)
        self.assertEqual(record["state"], "needs_review")
        self.assertEqual(record["verification"], {
            "min_cycles": 2, "max_cycles": 4, "cycles_started": 4, "passing_cycles": 2,
        })
        self.assertEqual([work["sha"] for role, work in self.calls if role == "qa"],
                         ["1".zfill(40), "2".zfill(40), "2".zfill(40)])

    def test_verification_limit_prevents_another_implementation(self):
        self.revise = True
        engine = self.engine()
        task, = self.start(engine, "sample#1", budget=3, min_cycles=1, max_cycles=1)
        engine.poll(2)
        engine.poll(2)
        self.approve(engine, task)
        engine.poll(2)
        engine.poll(2)
        self.assertEqual(engine.poll(2), 0)
        record = engine.inspect(task)
        self.assertEqual(record["state"], "stopped")
        self.assertIn("Verification cycle limit", record["note"])
        self.assertEqual(record["attempts"], 1)

    def test_last_round_pass_does_not_override_the_minimum(self):
        self.revise = True
        engine = self.engine()
        task, = self.start(engine, "sample#1", min_cycles=2, max_cycles=2)
        engine.poll(2)
        engine.poll(2)
        self.approve(engine, task)
        for _ in range(5):
            engine.poll(2)
        record = engine.inspect(task)
        self.assertEqual(record["state"], "stopped")
        self.assertEqual(record["verification"]["passing_cycles"], 1)
        self.assertEqual(record["verification"]["cycles_started"], 2)
        self.assertEqual(engine.poll(2), 0)

    def test_invalid_verification_bounds_do_not_create_a_task(self):
        engine = self.engine()
        with self.assertRaisesRegex(ValueError, "verification cycles"):
            self.start(engine, "sample#1", min_cycles=3, max_cycles=2)
        self.assertEqual(engine.status(), [])

    def test_existing_ledger_keeps_default_policy_and_queued_checks(self):
        import sqlite3

        engine = self.engine()
        task, = self.start(engine, "sample#1", budget=2)
        engine.poll(2)
        engine.poll(2)
        self.approve(engine, task)
        engine.poll(2)
        with sqlite3.connect(self.ledger) as db:
            db.execute("DROP TABLE workflow_verification_policy")
        engine = self.engine()
        engine.poll(2)
        engine.poll(2)
        record = engine.inspect(task)
        self.assertEqual(record["state"], "needs_review")
        self.assertEqual(record["verification"], {
            "min_cycles": 1, "max_cycles": 2, "cycles_started": 1, "passing_cycles": 1,
        })

    def test_independent_reviews_overlap_and_qa_joins_one_candidate(self):
        engine = self.engine(reviews={"sample#1": ["architecture", "design"]})
        task, = self.start(engine, "sample#1")
        self.assertEqual(engine.poll(2), 1)
        self.assertEqual(engine.poll(2), 1)
        self.assertEqual(engine.poll(2), 0)
        self.approve(engine, task)
        self.assertEqual(engine.poll(2), 2)
        self.assertEqual(engine.poll(2), 1)
        self.parallel = threading.Barrier(2, timeout=5)
        while engine.inspect(task)["state"] == "in_progress":
            self.assertGreater(engine.poll(4), 0)
        record = engine.inspect(task)
        self.assertEqual(record["state"], "needs_review")
        checks = [(role, work["sha"]) for role, work in self.calls if role in
                  {"test", "code_review", "architecture_review", "design_review", "qa"}]
        self.assertEqual(len(checks), 5)
        self.assertEqual({sha for _, sha in checks}, {record["candidate"]})
        engine.respond(task, record["version"], "complete")
        self.assertEqual(engine.inspect(task)["state"], "done")

    def test_human_question_releases_worker_and_rejects_stale_decision(self):
        self.ask = True
        engine = self.engine()
        one, two = self.start(engine, "sample#1", "sample#2")
        engine.poll(2)
        engine.poll(2)
        pending = {row["id"]: row for row in engine.inbox()}
        self.assertEqual(pending[one]["state"], "needs_input")
        self.approve(engine, two)
        engine.poll(2)
        engine.poll(2)
        engine.poll(2)
        self.assertEqual(engine.inspect(two)["state"], "needs_review")
        engine = self.engine()
        engine.respond(one, pending[one]["version"], "answer", "Keep existing behavior")
        with self.assertRaisesRegex(ValueError, "stale"):
            engine.respond(one, pending[one]["version"], "answer", "Conflicting choice")
        engine.poll(2)
        self.assertEqual(engine.inspect(one)["state"], "needs_approval")
        self.approve(engine, one)
        engine.poll(2)
        implementation = [work for role, work in self.calls if role == "implement" and work["task_id"] == one]
        self.assertEqual(implementation[0]["clarifications"], ["Keep existing behavior"])

    def test_rework_invalidates_all_previous_sha_evidence(self):
        self.revise = True
        engine = self.engine()
        task, = self.start(engine, "sample#1")
        engine.poll(2)
        engine.poll(2)
        self.approve(engine, task)
        for _ in range(5):
            engine.poll(2)
        record = engine.inspect(task)
        self.assertEqual(record["state"], "needs_review")
        qa, = [work for role, work in self.calls if role == "qa"]
        self.assertEqual(qa["sha"], "2".zfill(40))
        self.assertEqual({run["sha"] for run in qa["evidence"]}, {qa["sha"]})
        self.assertEqual(len([role for role, _ in self.calls if role == "code_review"]), 2)

    def test_edited_source_stops_stale_approval(self):
        engine = self.engine()
        task, = self.start(engine, "sample#1")
        engine.poll(2)
        engine.poll(2)
        version = engine.inspect(task)["version"]
        self.entries[0]["title"] = "New requirements"
        self.source.write_text(json.dumps(self.entries))
        with self.assertRaisesRegex(ValueError, "source"):
            engine.respond(task, version, "approve")
        self.assertEqual(engine.poll(2), 0)
        self.assertEqual(engine.inspect(task)["state"], "stale")

    def test_pause_and_resume_keep_queued_stage_and_cancel_releases_it(self):
        engine = self.engine()
        task, = self.start(engine, "sample#1")
        engine.control(task, engine.inspect(task)["version"], "pause")
        self.assertEqual(engine.poll(2), 0)
        engine.control(task, engine.inspect(task)["version"], "resume")
        self.assertEqual(engine.poll(2), 1)
        engine.control(task, engine.inspect(task)["version"], "cancel")
        self.assertEqual(engine.poll(2), 0)
        self.assertEqual(engine.inspect(task)["state"], "cancelled")

    def test_qa_cannot_pass_with_unverified_acceptance_criteria(self):
        def execute(role, work):
            if role == "qa":
                return {"outcome": "pass", "criteria": {"C1": "unverified"}}
            return self.execute(role, work)

        engine = Workflow(self.ledger, self.source, execute)
        task, = self.start(engine, "sample#1")
        engine.poll(2)
        engine.poll(2)
        self.approve(engine, task)
        for _ in range(3):
            engine.poll(2)
        self.assertEqual(engine.inspect(task)["state"], "needs_input")

    def test_cancel_during_active_session_discards_only_its_result(self):
        entered = threading.Event()
        finish = threading.Event()

        def execute(role, work):
            if work["issue_id"] == "sample#1":
                entered.set()
                self.assertTrue(finish.wait(timeout=5))
            return self.execute(role, work)

        engine = Workflow(self.ledger, self.source, execute)
        one, two = self.start(engine, "sample#1", "sample#2")
        with ThreadPoolExecutor(max_workers=1) as scheduler:
            pending = scheduler.submit(engine.poll, 2)
            try:
                self.assertTrue(entered.wait(timeout=5))
                engine.control(one, engine.inspect(one)["version"], "cancel")
            finally:
                finish.set()
            self.assertEqual(pending.result(), 2)
        cancelled = engine.inspect(one)
        self.assertEqual(cancelled["state"], "cancelled")
        self.assertIsNone(cancelled["runs"][0]["result"])
        self.assertEqual(engine.inspect(two)["phase"], "issue_review")

    def test_recovered_running_stage_requires_a_versioned_retry_decision(self):
        import sqlite3

        engine = self.engine()
        task, = self.start(engine, "sample#1")
        with sqlite3.connect(self.ledger) as db:
            db.execute("UPDATE workflow_run SET state = 'running' WHERE task_id = ?", (task,))
        engine = self.engine()
        self.assertEqual(engine.poll(2), 0)
        pending, = engine.inbox()
        self.assertIn("Previous worker stopped", pending["note"])
        engine.respond(task, pending["version"], "answer", "Retry")
        self.assertEqual(engine.poll(2), 1)
        self.assertEqual(engine.inspect(task)["phase"], "issue_review")

    def test_cancel_during_source_check_prevents_agent_launch(self):
        engine = self.engine()
        task, = self.start(engine, "sample#1")
        entered = threading.Event()
        finish = threading.Event()
        original_get = engine.get_issue

        def slow_get(issue_id):
            entered.set()
            self.assertTrue(finish.wait(timeout=5))
            return original_get(issue_id)

        engine.get_issue = slow_get
        with ThreadPoolExecutor(max_workers=1) as scheduler:
            pending = scheduler.submit(engine.poll, 1)
            try:
                self.assertTrue(entered.wait(timeout=5))
                engine.control(task, engine.inspect(task)["version"], "cancel")
            finally:
                finish.set()
            pending.result()
        self.assertEqual(self.calls, [])

    def test_task_started_during_poll_is_not_invalidated_by_old_snapshot(self):
        engine = self.engine()
        entered = threading.Event()
        finish = threading.Event()
        original_read = engine.read

        def slow_read():
            old = original_read()
            entered.set()
            self.assertTrue(finish.wait(timeout=5))
            return old

        engine.read = slow_read
        engine.get_issue = lambda issue_id: original_read().get(issue_id)
        with ThreadPoolExecutor(max_workers=1) as scheduler:
            pending = scheduler.submit(engine.poll, 1)
            try:
                self.assertTrue(entered.wait(timeout=5))
                self.entries[0]["title"] = "New version"
                self.source.write_text(json.dumps(self.entries))
                task, = self.start(engine, "sample#1")
            finally:
                finish.set()
            self.assertEqual(pending.result(), 0)
        self.assertEqual(engine.inspect(task)["state"], "refinement")

    def test_an_implementation_retry_requires_remaining_budget(self):
        def execute(role, work):
            if role == "implement":
                return {"outcome": "ask", "note": "Retry the developer"}
            return self.execute(role, work)

        engine = Workflow(self.ledger, self.source, execute)
        task, = self.start(engine, "sample#1", budget=1)
        engine.poll(1)
        engine.poll(1)
        self.approve(engine, task)
        engine.poll(1)
        record = engine.inspect(task)
        self.assertEqual(record["state"], "needs_input")
        engine.respond(task, record["version"], "answer", "Retry")
        self.assertEqual(engine.poll(1), 0)
        self.assertEqual(engine.inspect(task)["state"], "stopped")

    def test_malformed_unicode_is_routed_to_human_input(self):
        def execute(role, work):
            return {"outcome": "ask", "note": "\ud800"}

        engine = Workflow(self.ledger, self.source, execute)
        task, = self.start(engine, "sample#1")
        self.assertEqual(engine.poll(1), 1)
        self.assertEqual(engine.inspect(task)["state"], "needs_input")

    def test_scope_change_restarts_issue_review_and_requires_new_approval(self):
        engine = self.engine()
        task, = self.start(engine, "sample#1")
        engine.poll(2)
        engine.poll(2)
        self.approve(engine, task)
        for _ in range(3):
            engine.poll(2)
        candidate = engine.inspect(task)
        engine.respond(task, candidate["version"], "refine", "Revisit the acceptance criteria")
        review = engine.inspect(task)
        self.assertEqual((review["state"], review["phase"]), ("refinement", "issue_write"))
        self.assertIsNone(review["candidate"])
        self.assertIsNone(review["approved_draft"])
        engine.poll(2)
        engine.poll(2)
        self.assertEqual(engine.inspect(task)["state"], "needs_approval")
        self.assertEqual(engine.poll(2), 0)
