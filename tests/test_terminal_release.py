"""Crash after durable result but before shared reservation release."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from issue_stage import concurrent as pilot
from issue_stage.recovery import digest
from issue_stage.snapshot import InvalidSnapshot, load_json


ISSUE = "example/atlas#1"
POLICY = Path("fixtures/allowlist.json")
CRASH = """
import os
from pathlib import Path
import sys
from issue_stage import concurrent as pilot

pilot.SharedCapacity.release = lambda *args: os._exit(73)
pilot.dispatch(*map(Path, sys.argv[1:4]), claims_dir=Path(sys.argv[4]), run_id="trial",
               fail_issue=sys.argv[5] or None, local_remote=sys.argv[6] == "True")
"""


class TerminalRelease(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.claims = self.root / "claims"
        self.claims.mkdir()
        self.claim = self.claims / digest(ISSUE)
        data = load_json("fixtures/m4.json")
        data["capacity"]["global"] = 1
        self.snapshot = self.root / "input.json"
        self.snapshot.write_text(json.dumps(data))
        data["projects"]["example/beacon"]["issues"][0]["priority"] = 100
        self.other = self.root / "other.json"
        self.other.write_text(json.dumps(data))

    def crash(self, fail=None, remote=False):
        self.options = dict(run_id="trial", claims_dir=self.claims,
                            fail_issue=fail, local_remote=remote)
        result = subprocess.run([sys.executable, "-c", CRASH, self.snapshot, POLICY,
                                 self.root / "state", self.claims, fail or "", str(remote)], timeout=45)
        self.assertEqual(result.returncode, 73)
        self.assertIn(ISSUE, self.reservations())

    def reservations(self):
        return load_json(self.claims / "capacity.json")["reservations"]

    def resume(self, directory="state"):
        with patch.object(pilot, "execute", side_effect=AssertionError("duplicate writer")):
            return pilot.dispatch(self.snapshot, POLICY, self.root / directory, **self.options)

    def competing_status(self):
        return pilot.dispatch(self.other, POLICY, self.root / "other", run_id="other",
                              claims_dir=self.claims)["runs"][0]["status"]

    def test_only_owner_recovers_once_and_unblocks_waiter(self):
        self.crash()
        token = self.claim.read_bytes()
        self.assertEqual(self.resume("different")["runs"][0]["status"], "CLAIMED_ELSEWHERE")
        self.assertEqual(self.competing_status(), "WAIT")
        report = self.resume()
        self.assertEqual(report["recovered_reservations"], [ISSUE])
        self.assertEqual(report["status"], "HOLD")
        self.assertEqual(self.reservations(), {})
        self.assertEqual(self.resume()["recovered_reservations"], [])
        self.assertEqual(self.competing_status(), "PASS")
        self.assertEqual(self.claim.read_bytes(), token)

    def test_failure_is_terminal(self):
        self.crash(fail=ISSUE)
        report = self.resume()
        self.assertEqual(report["runs"][0]["status"], "FAIL")
        self.assertEqual(report["recovered_reservations"], [ISSUE])

    def test_publishing_stays_charged_even_after_readback(self):
        self.crash(remote=True)
        self.assertEqual(self.resume()["recovered_reservations"], [])
        self.assertIn(ISSUE, self.reservations())

    def test_legacy_checkpoint_without_fingerprint_stays_charged(self):
        self.crash()
        path = self.root / "state" / "batch.json"
        data = load_json(path)
        del data["entries"][ISSUE]["claim_digest"]
        binding = load_json(path.parent / "batch-required")["binding"]
        data["checksum"] = digest([binding, data["entries"]])
        path.write_text(json.dumps(data))
        self.assertEqual(self.resume()["recovered_reservations"], [])
        self.assertIn(ISSUE, self.reservations())

    def test_unknown_stays_charged(self):
        with patch.object(pilot, "execute", side_effect=RuntimeError("interrupted")):
            with self.assertRaises(RuntimeError):
                pilot.dispatch(self.snapshot, POLICY, self.root / "state",
                               run_id="trial", claims_dir=self.claims)
        self.options = dict(run_id="trial", claims_dir=self.claims)
        self.assertEqual(self.resume()["recovered_reservations"], [])
        self.assertEqual(self.competing_status(), "WAIT")

    def test_replaced_claim_stops_recovery(self):
        self.crash()
        self.claim.write_bytes(b"0" * 64)
        with self.assertRaises(InvalidSnapshot):
            self.resume()
        self.assertIn(ISSUE, self.reservations())
