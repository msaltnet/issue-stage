from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from issue_stage import concurrent, night
from issue_stage.snapshot import load_json


class Night(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.metrics = self.root / "load.json"
        self.now = datetime(2026, 12, 16, 13)
        self.write()

    def write(self, **values):
        self.metrics.write_text(json.dumps(dict(load_json("fixtures/load.json"), **values)))

    def run_once(self):
        return night.tick(self.root / "state", Path("fixtures/night.json"), self.metrics, lambda: self.now)

    def test_limits_and_freshness(self):
        for changes in (dict(free_ci=9), dict(free_model=3), dict(free_ci=True),
                        dict(priority_busy=True), dict(emergency_stop=True),
                        dict(observed="2026-12-16T13:00:01Z"),
                        dict(observed="2026-12-16T12:58:59Z")):
            with self.subTest(changes=changes):
                self.write(**changes)
                self.assertEqual(self.run_once()["status"], "WAIT")
        self.metrics.unlink()
        self.assertEqual(self.run_once()["status"], "WAIT")
        self.assertFalse((self.root / "state" / "batch.json").exists())

    def test_window_is_half_open(self):
        self.now -= timedelta(seconds=1)
        self.assertEqual(self.run_once()["reason"], "outside_window")
        self.now = datetime(2026, 12, 16, 22)
        self.assertEqual(self.run_once()["reason"], "outside_window")

    def test_resume_after_load_and_no_duplicate(self):
        self.write(priority_busy=True)
        self.assertEqual(self.run_once()["reason"], "priority_busy")
        self.write()
        report = self.run_once()
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(len(report["runs"]), 3)
        with patch.object(concurrent, "execute", side_effect=AssertionError("duplicate writer")):
            self.assertEqual(len(self.run_once()["reused_issues"]), 3)

    def test_load_spike_at_commit_boundary(self):
        original = concurrent.git

        def spike(workspace, deadline, *args):
            if args == ("add", "--", "catalog/items.json"):
                self.write(priority_busy=True)
            if args == ("commit", "-m", "Extend synthetic catalog"):
                self.fail("commit after priority load")
            return original(workspace, deadline, *args)

        with patch.object(concurrent, "git", spike):
            report = self.run_once()
        self.assertEqual(report["status"], "STALE")
        self.assertFalse(any(r.get("head") for r in report["runs"]))

    def test_scheduler_waits_for_window_and_load(self):
        self.now -= timedelta(seconds=30)
        self.write(priority_busy=True)
        delays = []

        def advance(seconds):
            self.now += timedelta(seconds=seconds)
            delays.append(seconds)
            if len(delays) == 2:
                self.write()

        report = night.scheduled(self.root / "state", Path("fixtures/night.json"),
                                 self.metrics, lambda: self.now, sleep=advance)
        self.assertEqual(delays, [30, 30])
        self.assertEqual(report["status"], "PASS")

    def test_schedule_stops_on_emergency(self):
        self.write(emergency_stop=True)
        report = night.scheduled(self.root / "state", Path("fixtures/night.json"),
                                 self.metrics, lambda: self.now, sleep=self.fail)
        self.assertEqual(report["reason"], "emergency_stop")

    def test_emergency_precedes_stale_metrics(self):
        self.write(emergency_stop=True, observed="2026-12-16T11:00:00Z")
        report = night.scheduled(self.root / "state", Path("fixtures/night.json"),
                                 self.metrics, lambda: self.now, sleep=self.fail)
        self.assertEqual(report["reason"], "emergency_stop")

    def test_stop_after_commit_prevents_fanout(self):
        original = concurrent.git

        def stop_after_commit(workspace, deadline, *args):
            result = original(workspace, deadline, *args)
            if args == ("commit", "-m", "Extend synthetic catalog"):
                self.write(emergency_stop=True)
            return result

        with patch.object(concurrent, "git", stop_after_commit), \
             patch.object(concurrent, "check", side_effect=AssertionError("unexpected check")):
            self.assertEqual(self.run_once()["status"], "STALE")

    def test_stop_while_waiting_for_slot(self):
        from time import monotonic
        with patch.object(concurrent, "check", side_effect=AssertionError("unexpected check")):
            result = concurrent.shared_check(self.root, self.root, monotonic() + 1, "a" * 40,
                                             "atlas", "ut", admit=lambda: False)
        self.assertEqual(result["status"], "BLOCKED")
