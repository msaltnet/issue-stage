"""Exercise the same worker/fan-in contract used by the three CI jobs."""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from issue_stage import runner_fanout as pilot
from issue_stage.snapshot import InvalidSnapshot, load_json


class RunnerFanout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.identity = pilot.identity("a" * 40, "100", "1")
        cls.outputs = {name: pilot.worker(name, cls.identity) for name in pilot.PROJECTS}

    def test_failure_isolated_and_retry_passes(self):
        pilot.verify(self.outputs, self.identity)
        self.assertEqual(self.outputs["beacon"]["failure"]["status"], "FAIL")
        for record in self.outputs.values():
            self.assertEqual(record["retry"]["status"], "PASS")
        self.assertEqual(len(self.outputs) * pilot.CHECKS_PER_JOB, 6)

    def test_summary_only_after_verification(self):
        output = pilot.summary(self.outputs, self.identity)
        self.assertIn("example/beacon#1 | FAIL | PASS / PASS / PASS", output)
        self.assertEqual(output.count("| REVIEW |"), 3)
        with self.assertRaises(InvalidSnapshot):
            pilot.summary({}, self.identity)

    def test_missing_duplicate_or_wrong_execution_rejected(self):
        for change in ("missing", "duplicate", "sha", "run_id", "attempt"):
            with self.subTest(change=change), self.assertRaises(InvalidSnapshot):
                outputs = deepcopy(self.outputs)
                if change == "missing":
                    del outputs["atlas"]
                elif change == "duplicate":
                    outputs["atlas"] = outputs["canopy"]
                else:
                    outputs["atlas"]["identity"][change] = "2"
                pilot.verify(outputs, self.identity)

    def test_wrong_candidate_gate_or_failure_rejected(self):
        for change in ("candidate", "check", "failure", "snapshot"):
            with self.subTest(change=change), self.assertRaises(InvalidSnapshot):
                outputs = deepcopy(self.outputs)
                proof = outputs["beacon"]
                if change == "candidate":
                    proof["retry"]["head"] = "0" * 40
                elif change == "check":
                    proof["retry"]["checks"]["docs"]["head"] = "1" * 40
                elif change == "failure":
                    proof["failure"] = proof["retry"]
                else:
                    proof["snapshot_digest"] = "f" * 64
                pilot.verify(outputs, self.identity)

    def test_reduced_budget_or_stop_prevents_all_writes(self):
        for change in ("limit", "stop"):
            fixture = load_json(Path("fixtures/m4.json"))
            if change == "limit":
                fixture["capacity"]["global"] = 2
            else:
                fixture["emergency_stop"] = True
            with patch.object(pilot, "load_json", side_effect=[fixture, load_json("fixtures/allowlist.json")]), \
                 patch.object(pilot, "execute", side_effect=AssertionError("unexpected writer")), \
                 self.assertRaises(InvalidSnapshot):
                pilot.worker("atlas", self.identity)
