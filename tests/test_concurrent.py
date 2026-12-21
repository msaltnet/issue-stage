import fcntl
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from issue_stage import concurrent as pilot

ROOT = Path(__file__).resolve().parents[1] / "fixtures"


class ConcurrentPilot(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name)
        self.snapshot = self.state / "input.json"
        self.data = pilot.load_json(ROOT / "m4.json")

    def dispatch(self, fail=None):
        self.snapshot.write_text(json.dumps(self.data))
        return pilot.dispatch(self.snapshot, ROOT / "allowlist.json", self.state, fail)

    def test_three_writers_and_pinned_fanouts(self):
        report = self.dispatch()
        self.assertEqual(report["status"], "PASS")
        self.assertGreater(report["three_writer_overlap_ns"], 0)
        self.assertEqual({r["issue"] for r in report["runs"]}, pilot.ISSUES)
        self.assertEqual(len({r["head"] for r in report["runs"]}), 3)
        for run in report["runs"]:
            self.assertEqual(set(run["checks"]), {"ut", "e2e", "docs"})
            for check in run["checks"].values():
                self.assertEqual(check["head"], run["head"])
                self.assertEqual(check["status"], "PASS")

    def test_failure_is_local_and_fresh_retry_recovers(self):
        report = self.dispatch("example/beacon#1")
        self.assertEqual(report["status"], "HOLD")
        runs = {run["issue"]: run for run in report["runs"]}
        failed = runs.pop("example/beacon#1")
        self.assertEqual(failed["checks"]["ut"]["status"], "FAIL")
        self.assertEqual([r["status"] for r in runs.values()], ["PASS", "PASS"])
        retry = self.dispatch()
        self.assertEqual(retry["status"], "PASS")
        self.assertNotIn(failed["head"], [r["head"] for r in retry["runs"]])

    def test_lock_and_active_writer(self):
        fd = os.open(self.state, os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.assertEqual(self.dispatch(), {"status": "BUSY", "runs": []})
        finally:
            os.close(fd)
        self.data["active_runs"] = [dict(issue="example/atlas#1", model="example-local",
                                         branch="issue/1", paths=["catalog"])]
        runs = self.dispatch()["runs"]
        self.assertEqual({r["issue"] for r in runs}, pilot.ISSUES - {"example/atlas#1"})

    def test_capacity_and_emergency_stop(self):
        self.data["capacity"]["models"]["example-local"] = 2
        self.assertEqual(len(self.dispatch()["runs"]), 2)
        self.data["capacity"]["global"] = 1
        self.assertEqual(len(self.dispatch()["runs"]), 1)
        self.data["emergency_stop"] = True
        self.assertEqual(self.dispatch()["runs"], [])

    def test_final_readback_invalidates_batch(self):
        original = pilot.check

        def revoke(workspace, deadline, head, name, gate):
            if name == "atlas" and gate == "ut":
                self.data["emergency_stop"] = True
                temp = self.snapshot.with_suffix(".new")
                temp.write_text(json.dumps(self.data))
                temp.replace(self.snapshot)
            return original(workspace, deadline, head, name, gate)

        with patch.object(pilot, "check", revoke):
            report = self.dispatch()
        self.assertEqual(report["status"], "STALE")
        self.assertNotIn("PASS", {r["status"] for r in report["runs"] if r["issue"] == "example/atlas#1"})
