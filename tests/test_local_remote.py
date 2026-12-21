"""Exercise real local Git transactions without network or external projects."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from issue_stage import concurrent, local_remote
from issue_stage.snapshot import InvalidSnapshot


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CRASH = """
import os, sys
from pathlib import Path
from issue_stage import concurrent, local_remote

original = local_remote.push
def interrupt(*args):
    if sys.argv[1] == "after":
        original(*args)
    os._exit(77)

local_remote.push = interrupt
state = Path(sys.argv[2])
concurrent.dispatch(state / "snapshot.json", Path("fixtures/allowlist.json"),
                    state, run_id="trial", local_remote=True)
"""


class LocalRemote(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name)
        self.snapshot = self.state / "snapshot.json"
        self.data = json.loads((FIXTURES / "m4.json").read_bytes())
        self.snapshot.write_text(json.dumps(self.data))

    def dispatch(self, **kwargs):
        return concurrent.dispatch(self.snapshot, FIXTURES / "allowlist.json", self.state,
                                   run_id="trial", local_remote=True, **kwargs)

    def crash(self, when):
        self.data["capacity"]["global"] = 1
        self.snapshot.write_text(json.dumps(self.data))
        proc = subprocess.run([sys.executable, "-c", CRASH, when, self.state], timeout=40,
                              env={**os.environ, "TMPDIR": str(self.state)})
        self.assertEqual(proc.returncode, 77)
        stored = (self.state / "batch.json").read_bytes()
        with patch.object(concurrent, "execute", side_effect=AssertionError("duplicate writer")), \
                patch.object(local_remote, "push", side_effect=AssertionError("duplicate push")):
            report = self.dispatch()
        self.assertEqual((self.state / "batch.json").read_bytes(), stored)
        self.assertEqual(report["status"], "HOLD")
        self.assertEqual(report["three_writer_overlap_ns"], 0)
        return report["runs"][0]

    def test_crash_after_atomic_push_recovers_evidence(self):
        run = self.crash("after")
        self.assertEqual(run["publication"], "CONFIRMED")
        self.assertEqual(run["status"], "PASS")
        remote = local_remote.remote_path(self.state, run["issue"])
        actual = subprocess.check_output(["git", "rev-parse", "refs/heads/issue/1"], cwd=remote)
        self.assertEqual(actual.decode().strip(), run["head"])
        self.assertEqual({check["head"] for check in run["checks"].values()}, {run["head"]})

    def test_crash_before_push_stays_unknown(self):
        run = self.crash("before")
        self.assertEqual(run["publication"], "UNKNOWN")
        self.assertEqual(run["status"], "HOLD")

    def test_lost_response_and_later_ref_drift(self):
        original = local_remote.push

        def lose_ack(*args):
            original(*args)
            raise InvalidSnapshot("simulated timeout")

        with patch.object(local_remote, "push", lose_ack):
            report = self.dispatch()
        self.assertEqual(len(report["runs"]), 3)
        self.assertEqual({r["publication"] for r in report["runs"]}, {"CONFIRMED"})
        binding = json.loads((self.state / "batch-required").read_bytes())["binding"]
        subprocess.run(["git", "update-ref", "-d", "refs/issue-stage/" + binding],
                       cwd=self.state / "atlas.git", check=True)
        subprocess.run(["git", "update-ref", "refs/heads/issue/1", "refs/heads/main"],
                       cwd=self.state / "beacon.git", check=True)
        with patch.object(local_remote, "push", side_effect=AssertionError("duplicate push")):
            retry = self.dispatch()
        self.assertEqual({r["issue"]: r["publication"] for r in retry["runs"]},
                         {"example/atlas#1": "CONFLICT", "example/beacon#1": "CONFLICT",
                          "example/canopy#1": "CONFIRMED"})

    def test_failed_checks_and_existing_directories_are_not_published(self):
        (self.state / "atlas.git").mkdir()
        report = self.dispatch(fail_issue="example/beacon#1")
        self.assertEqual({r["issue"]: r["status"] for r in report["runs"]},
                         {"example/atlas#1": "BLOCKED", "example/beacon#1": "FAIL",
                          "example/canopy#1": "PASS"})
        self.assertFalse((self.state / "beacon.git").exists())
        self.assertEqual(list((self.state / "atlas.git").iterdir()), [])

    def test_mode_requires_bound_run_id(self):
        args = self.snapshot, FIXTURES / "allowlist.json", self.state
        with self.assertRaises(InvalidSnapshot):
            concurrent.dispatch(*args, local_remote=True)
        self.dispatch()
        with self.assertRaises(InvalidSnapshot):
            concurrent.dispatch(*args, run_id="trial")
