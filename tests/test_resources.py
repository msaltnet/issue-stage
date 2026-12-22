"""Per-invocation Linux resource observations for the M4 CLI."""
import json
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from issue_stage import concurrent as pilot


class Resources(unittest.TestCase):
    def test_deltas_and_lifetime_peaks(self):
        def usage(user, system, peak):
            return SimpleNamespace(ru_utime=user, ru_stime=system, ru_maxrss=peak)

        samples = [(usage(1, 2, 10), usage(3, 4, 20)),
                   (usage(1.2, 2.1, 13), usage(4, 4.5, 21))]
        with patch.object(pilot, "resource_sample", side_effect=samples), \
             patch.object(pilot, "monotonic_ns", side_effect=[10, 49]), \
             patch.object(pilot, "dispatch", return_value={"status": "HOLD"}):
            report = pilot.measured_dispatch()
        self.assertEqual(report["status"], "HOLD")
        self.assertEqual(report["resources"], dict(
            elapsed_ns=39, dispatcher_cpu_us=300000, children_cpu_us=1500000,
            dispatcher_peak_rss_kib=13, largest_child_peak_rss_kib=21))

    def test_fresh_process_reports_failure_and_retry(self):
        with tempfile.TemporaryDirectory() as state:
            command = [sys.executable, "-m", "issue_stage.concurrent", "--state-dir", state]
            for extra, code, status in [(["--fail-issue", "example/beacon#1"], 1, "HOLD"),
                                        ([], 0, "PASS")]:
                result = subprocess.run(command + extra, capture_output=True, timeout=60)
                self.assertEqual(result.returncode, code, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report["status"], status)
                for key in ("elapsed_ns", "dispatcher_cpu_us", "children_cpu_us",
                            "dispatcher_peak_rss_kib", "largest_child_peak_rss_kib"):
                    self.assertGreater(report["resources"][key], 0)
