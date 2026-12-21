import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from issue_stage import concurrent as pilot
from issue_stage.recovery import digest
from issue_stage.snapshot import InvalidSnapshot


class SharedClaims(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.claims = self.root / "claims"
        self.claims.mkdir()
        self.args = Path("fixtures/m4.json"), Path("fixtures/allowlist.json"), self.root / "one"

    def test_independent_processes_with_identical_run_ids(self):
        command = [sys.executable, "-m", "issue_stage.concurrent", "--run-id", "same",
                   "--claims-dir", str(self.claims), "--state-dir"]
        with subprocess.Popen([*command, self.root / "a"], stdout=subprocess.PIPE) as first, \
                subprocess.Popen([*command, self.root / "b"], stdout=subprocess.PIPE) as second:
            reports = [json.loads(child.communicate(timeout=45)[0]) for child in (first, second)]
        for issue in pilot.ISSUES:
            runs = [run for report in reports for run in report["runs"] if run["issue"] == issue]
            self.assertCountEqual([run["status"] for run in runs], ["PASS", "CLAIMED_ELSEWHERE"])
            self.assertEqual(sum("writer_start_ns" in run for run in runs), 1)
        with patch.object(pilot, "execute", side_effect=AssertionError("duplicate")):
            retry = pilot.dispatch(*self.args, run_id="new", claims_dir=self.claims)
        self.assertEqual({run["status"] for run in retry["runs"]}, {"CLAIMED_ELSEWHERE"})

    def test_lost_owner_before_commit_stops_only_affected_writer(self):
        original = pilot.git

        def replace_claim(workspace, deadline, *args):
            if args == ("add", "--", "catalog/items.json") and workspace.name.startswith("m4-atlas-"):
                (self.claims / digest("example/atlas#1")).write_bytes(b"different owner")
            return original(workspace, deadline, *args)

        with patch.object(pilot, "git", replace_claim):
            result = pilot.dispatch(*self.args, run_id="trial", claims_dir=self.claims)
        self.assertEqual({r["issue"]: r["status"] for r in result["runs"]},
                         {"example/atlas#1": "STALE", "example/beacon#1": "PASS",
                          "example/canopy#1": "PASS"})

    def test_invalid_or_changed_namespace_stops(self):
        with self.assertRaises(InvalidSnapshot):
            pilot.dispatch(*self.args, claims_dir=self.claims)
        with self.assertRaises(InvalidSnapshot):
            pilot.dispatch(*self.args, run_id="trial", claims_dir=self.root / "absent")
        pilot.dispatch(*self.args, run_id="trial", claims_dir=self.claims)
        for changed in (None, self.root):
            with self.assertRaises(InvalidSnapshot):
                pilot.dispatch(*self.args, run_id="trial", claims_dir=changed)
