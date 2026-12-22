"""Exercise both sides of the durable writer-start boundary."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from issue_stage import concurrent as pilot
from issue_stage.recovery import digest
from issue_stage.snapshot import InvalidSnapshot, load_json


POLICY = Path("fixtures/allowlist.json")
ISSUE = "example/atlas#1"
CRASH = """
import os
from pathlib import Path
import sys
from issue_stage import concurrent as pilot

original = pilot.SharedCapacity.start_writer
def interrupt(self, *args):
    if sys.argv[4] == "between":
        self.save = lambda *args: os._exit(73)
        original(self, *args)
        raise AssertionError("ledger update missing")
    if sys.argv[4] == "after":
        original(self, *args)
    os._exit(73)
pilot.SharedCapacity.start_writer = interrupt
pilot.dispatch(Path(sys.argv[1]), Path("fixtures/allowlist.json"), Path(sys.argv[2]),
               run_id="trial", claims_dir=Path(sys.argv[3]))
"""


class PrestartRelease(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.claims = self.root / "claims"
        self.claims.mkdir()
        self.snapshot = self.root / "input.json"
        data = load_json("fixtures/m4.json")
        data["capacity"]["global"] = 1
        self.snapshot.write_text(json.dumps(data))
        self.claim = self.claims / digest(ISSUE)

    def crash(self, when="before"):
        child = subprocess.run([sys.executable, "-c", CRASH, self.snapshot,
                                self.root / "state", self.claims, when], timeout=30)
        self.assertEqual(child.returncode, 73)
        self.assertIn(ISSUE, self.reservations())

    def reservations(self):
        return load_json(self.claims / "capacity.json")["reservations"]

    def dispatch(self, directory="state"):
        return pilot.dispatch(self.snapshot, POLICY, self.root / directory,
                              run_id="trial", claims_dir=self.claims)

    def test_prestart_recovery_preserves_claim_and_frees_capacity_once(self):
        self.crash()
        token = self.claim.read_bytes()
        with patch.object(pilot, "execute", side_effect=AssertionError("duplicate")):
            self.assertEqual(self.dispatch("other")["recovered_reservations"], [])
            self.assertIn(ISSUE, self.reservations())
            report = self.dispatch()
            self.assertEqual(report["recovered_reservations"], [ISSUE])
            self.assertEqual(report["runs"][0]["status"], "RESERVED")
            self.assertEqual(report["status"], "HOLD")
            self.assertEqual(self.dispatch()["recovered_reservations"], [])
        self.assertEqual(self.claim.read_bytes(), token)
        self.assertEqual(self.reservations(), {})
        data = load_json(self.snapshot)
        data["projects"]["example/beacon"]["issues"][0]["priority"] = 100
        self.snapshot.write_text(json.dumps(data))
        self.assertEqual(self.dispatch("waiter")["runs"][0]["status"], "PASS")

    def test_crash_between_unknown_and_ledger_save_stays_charged(self):
        self.crash("between")
        self.assertIs(self.reservations()[ISSUE]["prestart"], True)
        report = self.dispatch()
        self.assertEqual(report["runs"][0]["status"], "UNKNOWN")
        self.assertEqual(report["recovered_reservations"], [])
        self.assertIn(ISSUE, self.reservations())

    def test_start_boundary_blocks_recovery(self):
        self.crash("after")
        self.assertEqual(self.dispatch()["recovered_reservations"], [])
        self.assertIn(ISSUE, self.reservations())

    def test_stale_prestart_copy_cannot_release_started_writer(self):
        original = pilot.SharedCapacity.start_writer

        def start(capacity, issue, batch):
            shutil.copytree(self.root / "state", self.root / "copy")
            original(capacity, issue, batch)
            raise RuntimeError("interrupted")

        with patch.object(pilot.SharedCapacity, "start_writer", start):
            with self.assertRaises(RuntimeError):
                self.dispatch()
        self.assertEqual(self.dispatch("copy")["recovered_reservations"], [])
        self.assertIn(ISSUE, self.reservations())

    def test_three_reservations_recovered_together_without_replay(self):
        self.snapshot.write_bytes(Path("fixtures/m4.json").read_bytes())
        self.crash()
        with patch.object(pilot, "execute", side_effect=AssertionError("duplicate")):
            report = self.dispatch()
        self.assertCountEqual(report["recovered_reservations"], pilot.ISSUES)
        self.assertEqual(self.reservations(), {})

    def test_changed_claim_stops_recovery(self):
        self.crash()
        self.claim.write_bytes(b"changed")
        with self.assertRaises(InvalidSnapshot):
            self.dispatch()
        self.assertIn(ISSUE, self.reservations())
