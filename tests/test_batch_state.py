"""Exercise durable dispatcher checkpoints across process boundaries."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from issue_stage import concurrent as pilot
from issue_stage.snapshot import InvalidSnapshot


ROOT = Path(__file__).resolve().parents[1] / "fixtures"
CRASH = """
import os, sys
from pathlib import Path
from issue_stage import concurrent as pilot

original = pilot.BatchState.record
def interrupt(self, result):
    original(self, result)
    if result["status"] == sys.argv[1]:
        os._exit(77)
pilot.BatchState.record = interrupt
pilot.dispatch(Path("fixtures/m4.json"), Path("fixtures/allowlist.json"),
               Path(sys.argv[2]), run_id="trial")
"""


class BatchRecovery(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name)
        self.path = self.state / "batch.json"

    def dispatch(self, run_id="trial", fail=None, snapshot=ROOT / "m4.json"):
        return pilot.dispatch(snapshot, ROOT / "allowlist.json", self.state, fail, run_id)

    def crash(self, status):
        proc = subprocess.run([sys.executable, "-c", CRASH, status, self.state], timeout=40)
        self.assertEqual(proc.returncode, 77)
        return json.loads(self.path.read_bytes())["entries"]

    def test_claim_interruption_only_starts_unclaimed_peers(self):
        entries = self.crash("UNKNOWN")
        claimed, = entries
        with patch.object(pilot, "execute", wraps=pilot.execute) as writer:
            result = self.dispatch()
        self.assertEqual({call.args[0]["issue"] for call in writer.call_args_list},
                         pilot.ISSUES - {claimed})
        self.assertEqual(result["reused_issues"], [claimed])
        self.assertEqual(result["status"], "HOLD")
        self.assertCountEqual([r["status"] for r in result["runs"]], ["UNKNOWN", "PASS", "PASS"])
        self.assertEqual(result["three_writer_overlap_ns"], 0)

    def test_completed_peer_survives_process_exit(self):
        entries = self.crash("PASS")
        with patch.object(pilot, "execute", side_effect=AssertionError("duplicate")):
            report = self.dispatch()
        self.assertEqual({run["issue"]: run for run in report["runs"]}, entries)
        self.assertCountEqual([r["status"] for r in report["runs"]], ["PASS", "UNKNOWN", "UNKNOWN"])

    def test_success_reuses_evidence_without_claiming_new_overlap(self):
        first = self.dispatch()
        self.assertEqual(first["status"], "PASS")
        stored = self.path.read_bytes()
        with patch.object(pilot, "execute", side_effect=AssertionError("duplicate")):
            retry = self.dispatch()
        self.assertEqual(retry["runs"], first["runs"])
        self.assertEqual(retry["status"], "HOLD")
        self.assertEqual(retry["three_writer_overlap_ns"], 0)
        self.assertEqual(self.path.read_bytes(), stored)

    def test_failure_is_preserved_and_identity_cannot_be_bypassed(self):
        fail = "example/beacon#1"
        first = self.dispatch(fail=fail)
        self.assertEqual(first["status"], "HOLD")
        with patch.object(pilot, "execute", side_effect=AssertionError("duplicate")):
            self.assertEqual(self.dispatch(fail=fail)["runs"], first["runs"])
            for args in ((None, fail), ("another", fail), ("trial", None)):
                with self.assertRaises(InvalidSnapshot):
                    self.dispatch(*args)
            changed = self.state / "changed.json"
            data = pilot.load_json(ROOT / "m4.json")
            data["emergency_stop"] = True
            changed.write_text(json.dumps(data))
            with self.assertRaises(InvalidSnapshot):
                self.dispatch(fail=fail, snapshot=changed)

    def test_damage_or_loss_blocks_restart(self):
        self.crash("UNKNOWN")
        data = json.loads(self.path.read_bytes())
        data["entries"].clear()
        self.path.write_text(json.dumps(data))
        with self.assertRaisesRegex(InvalidSnapshot, "checksum"):
            self.dispatch()
        self.path.unlink()
        with self.assertRaisesRegex(InvalidSnapshot, "incomplete"):
            self.dispatch()
