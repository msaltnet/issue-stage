import itertools
import unittest
from copy import deepcopy
from pathlib import Path

from issue_stage.quality import FANOUT, GATES, evaluate
from issue_stage.snapshot import InvalidSnapshot, load_json


class QualityTest(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / "fixtures/m3"
        self.policy, self.data, self.current = (
            load_json(root / f"{name}.json") for name in ("policy", "snapshot", "readback"))
        self.jobs = self.data["jobs"]

    def decision(self):
        self.current["jobs"] = deepcopy(self.jobs)
        return evaluate(self.policy, self.data, lambda: self.current)

    def test_barrier_in_all_orders_and_idempotent_replay(self):
        for order in itertools.permutations(FANOUT):
            pending = {name: self.jobs.pop(name) for name in order}
            for name in order:
                self.assertEqual(self.decision()["stage"], "REVIEWED")
                self.jobs[name] = pending[name]
            result = self.decision()
            self.assertEqual(result["stage"], "VERIFIED")
            self.assertEqual(result["decision"], "NEEDS_REVIEW")
            self.assertEqual(result, self.decision())
            self.assertEqual(set(result["acceptance"]), set(self.policy["acceptance"]))

    def test_no_partial_pass(self):
        for gate in GATES:
            for status in ("SKIPPED", "UNKNOWN", "PENDING", "RUNNING", "BLOCKED",
                           "STALE", "TIMEOUT", "FAIL"):
                with self.subTest(gate=gate, status=status):
                    self.jobs[gate]["status"] = status
                    result = self.decision()
                    self.assertNotEqual(result["stage"], "VERIFIED")
                    self.assertNotEqual(result["decision"], "NEEDS_REVIEW")
            self.jobs[gate]["status"] = "PASS"

    def test_identity_and_review_dependency(self):
        for gate in GATES:
            for key in self.data["candidate"]:
                job = self.jobs[gate]
                old = job["candidate"][key]
                job["candidate"][key] = "other"
                self.assertEqual(self.decision()["reason"], "stale_evidence")
                job["candidate"][key] = old
        self.jobs["review"]["job"] = "rerun"
        self.assertEqual(self.decision()["reason"], "stale_evidence")

    def test_final_readback_and_changed_results(self):
        for key in self.current["candidate"]:
            old = self.current["candidate"][key]
            self.current["candidate"][key] = "new"
            self.assertEqual(self.decision()["reason"], "stale_candidate")
            self.current["candidate"][key] = old
        self.current["jobs"]["ut"]["status"] = "FAIL"
        result = evaluate(self.policy, self.data, lambda: self.current)
        self.assertEqual(result["reason"], "refresh_jobs")

    def test_review_ac_audit_and_job_integrity(self):
        self.jobs["review"]["actor"] = self.policy["writer"]
        self.assertEqual(self.decision()["decision"], "BLOCKED")
        self.jobs["review"].update(actor="qa", blocking=1)
        self.assertEqual(self.decision()["decision"], "BLOCKED")
        self.jobs["review"]["blocking"] = 0
        self.current.pop("report")
        self.assertEqual(self.decision()["decision"], "REPORT")
        self.jobs["ut"]["criteria"] = []
        self.assertEqual(self.decision()["decision"], "NEEDS_INPUT")
        self.jobs["docs"]["job"] = self.jobs["ut"]["job"]
        with self.assertRaises(InvalidSnapshot):
            self.decision()

    def test_stop_conditions(self):
        for key in ("scope", "baseline", "no_regression", "integrity", "authorized"):
            self.data[key] = False
            self.assertIn(self.decision()["decision"], ("BLOCKED", "NEEDS_INPUT"))
            self.data[key] = True
        for key in ("stagnation", "attempts", "seconds", "tokens"):
            self.data[key] = self.policy[key]
            expected = "STAGNATED" if key == "stagnation" else "PAUSED"
            self.assertEqual(self.decision()["decision"], expected)
            self.data[key] = 0

    def test_final_guards_audit_and_types(self):
        self.current["integrity"] = False
        self.assertEqual(self.decision()["decision"], "BLOCKED")
        self.current["integrity"] = True
        self.current["seconds"] = self.policy["seconds"]
        self.assertEqual(self.decision()["decision"], "PAUSED")
        self.current["seconds"] = 30
        self.current["jobs"]["review"]["blocking"] = False
        result = evaluate(self.policy, self.data, lambda: self.current)
        self.assertEqual(result["reason"], "refresh_jobs")
        self.current["report"].pop("risks")
        self.assertEqual(self.decision()["decision"], "REPORT")
        self.jobs["docs"].update(status="FAIL", review_job="old")
        self.assertEqual(self.decision()["reason"], "stale_evidence")
