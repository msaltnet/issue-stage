import json
import multiprocessing
import tempfile
import threading
import unittest
from pathlib import Path

from studio_runner.runtime import FixtureEngine, Runner, read_issues


class ParallelFixture(FixtureEngine):
    def __init__(self):
        self.barrier = threading.Barrier(2, timeout=5)

    def improve(self, ticket, checkpoint):
        self.barrier.wait()
        return super().improve(ticket, checkpoint)


class CrashFixture(FixtureEngine):
    def improve(self, ticket, checkpoint):
        if checkpoint:
            import os

            os._exit(71)
        return super().improve(ticket, checkpoint)


def crash_after_checkpoint(database, source):
    Runner(database, source, engine=CrashFixture()).poll(1)
    Runner(database, source, engine=CrashFixture()).poll(1)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / "issues.json"
        self.database = Path(directory.name) / "ledger.sqlite3"
        self.issues = [
            {"id": "sample#1", "title": "Increase sample coverage", "target": 2, "open": True},
            {"id": "sample#2", "title": "Improve sample validation", "target": 2, "open": True},
        ]
        self.write_source()
        self.runner = Runner(self.database, self.source)

    def write_source(self):
        self.source.write_text(json.dumps(self.issues), encoding="utf-8")

    def approve(self, *issue_ids, budget=3):
        issues = read_issues(self.source)
        for issue_id in issue_ids:
            self.runner.approve(issue_id, issues[issue_id].revision, budget)

    def test_unapproved_issue_is_never_dispatched(self):
        self.assertEqual(self.runner.poll(2), 0)
        self.assertEqual(self.runner.status(), [])

    def test_parallel_issues_are_dispatched_once_per_poll(self):
        self.approve("sample#1", "sample#2")
        runner = Runner(self.database, self.source, engine=ParallelFixture())
        self.assertEqual(runner.poll(2), 2)
        self.assertEqual(runner.poll(2), 2)
        self.assertEqual(runner.poll(2), 0)
        for task in runner.status():
            self.assertEqual(task["state"], "needs_review")
            self.assertEqual(task["attempts"], 2)
            self.assertEqual([e["candidate"] for e in task["evidence"]], [1, 2])
            self.assertEqual(len(task["evidence"][-1]["candidate_digest"]), 64)
            self.assertFalse(task["evidence"][0]["tests_passed"])
            self.assertTrue(task["evidence"][-1]["tests_passed"])
            self.assertTrue(task["evidence"][-1]["review_accepted"])

    def test_changed_requirements_block_followup(self):
        self.approve("sample#1")
        self.runner.poll(1)
        self.issues[0]["target"] = 3
        self.write_source()
        self.assertEqual(self.runner.poll(1), 0)
        task, = self.runner.status()
        self.assertEqual((task["state"], task["attempts"], task["checkpoint"]), ("held", 1, 1))

    def test_changed_requirements_during_run_discard_candidate(self):
        self.approve("sample#1")
        outer = self

        class ChangedFixture(FixtureEngine):
            def improve(self, ticket, checkpoint):
                outer.issues[0]["open"] = False
                outer.write_source()
                return 1

        runner = Runner(self.database, self.source, engine=ChangedFixture())
        runner.poll(1)
        task, = runner.status()
        self.assertEqual((task["state"], task["checkpoint"]), ("held", 0))

    def test_process_death_consumes_attempt_and_resumes_from_checkpoint(self):
        self.approve("sample#1")
        process = multiprocessing.get_context("spawn").Process(
            target=crash_after_checkpoint, args=(self.database, self.source)
        )
        process.start()
        self.addCleanup(process.close)
        process.join(10)
        if process.is_alive():
            process.kill()
            process.join()
        self.assertEqual(process.exitcode, 71)
        task, = self.runner.status()
        self.assertEqual((task["state"], task["attempts"], task["checkpoint"]), ("running", 2, 1))
        self.runner.poll(1)
        task, = self.runner.status()
        self.assertEqual((task["state"], task["attempts"], task["checkpoint"]), ("needs_review", 3, 2))
        self.assertEqual([e["outcome"] for e in task["evidence"]], ["queued", "interrupted", "needs_review"])

    def test_budget_exhaustion_stops_further_work(self):
        self.approve("sample#1", budget=1)
        self.runner.poll(1)
        self.assertEqual(self.runner.poll(1), 0)
        task, = self.runner.status()
        self.assertEqual((task["state"], task["reason"]), ("stopped", "budget_exhausted"))

    def test_stale_revision_cannot_be_approved(self):
        old_revision = read_issues(self.source)["sample#1"].revision
        self.issues[0]["target"] = 3
        self.write_source()
        with self.assertRaises(ValueError):
            self.runner.approve("sample#1", old_revision, 3)

    def test_second_scheduler_cannot_recover_active_work(self):
        self.approve("sample#1")
        outer = self

        class BusyFixture(FixtureEngine):
            def improve(self, ticket, checkpoint):
                with outer.assertRaisesRegex(RuntimeError, "scheduler"):
                    Runner(outer.database, outer.source).poll(1)
                return 1

        Runner(self.database, self.source, engine=BusyFixture()).poll(1)
        task, = self.runner.status()
        self.assertEqual(task["attempts"], 1)

    def test_reapproval_of_reopened_issue_preserves_progress_and_budget(self):
        self.approve("sample#1")
        self.runner.poll(1)
        self.issues[0]["open"] = False
        self.write_source()
        self.runner.poll(1)
        self.issues[0]["open"] = True
        self.write_source()
        self.assertEqual(self.runner.poll(1), 0)
        self.approve("sample#1")
        self.assertEqual(self.runner.poll(1), 1)
        task, = self.runner.status()
        self.assertEqual((task["state"], task["attempts"], task["checkpoint"]), ("needs_review", 2, 2))

    def test_reverted_requirements_allow_fresh_approval_with_retained_history(self):
        self.approve("sample#1")
        self.runner.poll(1)
        self.issues[0]["target"] = 3
        self.write_source()
        self.approve("sample#1")
        self.runner.poll(1)
        self.issues[0]["target"] = 2
        self.write_source()
        self.approve("sample#1")
        self.runner.poll(1)
        task, = self.runner.status()
        self.assertEqual([e["approval"] for e in task["evidence"]], [1, 2, 3])

    def test_ledger_rejects_a_different_issue_source(self):
        self.approve("sample#1")
        other = self.source.with_name("other.json")
        other.write_bytes(self.source.read_bytes())
        with self.assertRaisesRegex(ValueError, "issue source"):
            Runner(self.database, other)
