"""Terminate a real simulation process at durable write boundaries."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from issue_stage.simulation import simulate
from issue_stage.snapshot import InvalidSnapshot


CRASH = """
import os, sys
from pathlib import Path
from issue_stage import recovery, simulation

def interrupt(path, descriptor, data):
    if sys.argv[1] == "CANDIDATE" and data.get("record", {}).get("phase") == "PREPARED":
        os._exit(77)
    original(path, descriptor, data)
    phase = 'PUBLISHED' if path.name == 'state.json' else data.get('record', {}).get('phase')
    if phase == sys.argv[1]:
        os._exit(77)

original = recovery.save_state
recovery.save_state = simulation.save_state = interrupt
simulation.simulate(*map(Path, sys.argv[2:]))
"""


class Recovery(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.state = root / "state.json"
        self.journal = root / "recovery.json"
        self.scenario = root / "scenario.json"
        self.scenario.write_bytes(Path("fixtures/m2-scenario.json").read_bytes())
        self.readback = root / "latest.json"
        snapshot = Path("fixtures/portfolio.json")
        self.readback.write_bytes(snapshot.read_bytes())
        self.args = (self.scenario, root, snapshot, Path("fixtures/allowlist.json"), self.readback)
        writer = patch("issue_stage.simulation.run_candidate", side_effect=AssertionError("duplicate writer"))
        writer.start()
        self.addCleanup(writer.stop)

    def crash(self, phase):
        proc = subprocess.run([sys.executable, "-c", CRASH, phase, *self.args], timeout=15)
        self.assertEqual(proc.returncode, 77)

    def change(self, path, **values):
        path.write_text(json.dumps({**json.loads(path.read_bytes()), **values}))

    def test_unknown_blocks_same_and_new_run(self):
        self.crash("WRITING")
        with self.assertRaisesRegex(InvalidSnapshot, "UNKNOWN"):
            simulate(*self.args)
        self.change(self.scenario, run_id="replacement")
        with self.assertRaisesRegex(InvalidSnapshot, "unresolved run"):
            simulate(*self.args)
        self.assertFalse(self.state.exists())

    def test_prepared_retry_checks_identity_and_emergency_stop_then_recovers(self):
        self.crash("PREPARED")
        self.change(self.scenario, agent_result="fail")
        with self.assertRaisesRegex(InvalidSnapshot, "unresolved run"):
            simulate(*self.args)
        self.change(self.scenario, agent_result="pass")
        self.change(self.readback, emergency_stop=True)
        with self.assertRaises(InvalidSnapshot):
            simulate(*self.args)
        self.assertFalse(self.state.exists())
        self.change(self.readback, emergency_stop=False)
        result = simulate(*self.args)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result, simulate(*self.args))
        stored = json.loads(self.state.read_bytes())
        self.assertEqual(len(stored["run_summaries"]), 1)
        self.assertEqual(stored["draft_pulls"], {result["issue"]: result["draft_pull"]})

    def test_lost_ack_does_not_republish(self):
        self.crash("PUBLISHED")
        with patch("issue_stage.simulation.save_state") as publish:
            result = simulate(*self.args)
            publish.assert_not_called()
        self.assertEqual(json.loads(self.journal.read_bytes())["record"]["phase"], "COMMITTED")
        self.assertEqual(result, simulate(*self.args))
        self.state.unlink()
        with self.assertRaisesRegex(InvalidSnapshot, "published state"):
            simulate(*self.args)

    def test_crash_after_git_before_prepared_blocks_even_if_journal_lost(self):
        self.crash("CANDIDATE")
        with self.assertRaisesRegex(InvalidSnapshot, "UNKNOWN"):
            simulate(*self.args)
        self.journal.unlink()
        with self.assertRaisesRegex(InvalidSnapshot, "missing recovery"):
            simulate(*self.args)

    def test_first_run_journal_loss_does_not_reset_writer(self):
        self.crash("PREPARED")
        self.journal.unlink()
        with self.assertRaisesRegex(InvalidSnapshot, "missing recovery"):
            simulate(*self.args)

    def test_failure_recovers_without_draft(self):
        self.change(self.scenario, agent_result="fail")
        self.crash("PREPARED")
        result = simulate(*self.args)
        self.assertEqual(result["status"], "FAIL")
        self.assertIsNone(result["draft_pull"])

    def test_corrupt_or_missing_journal_blocks_reuse(self):
        self.crash("COMMITTED")
        self.change(self.journal, checksum="broken")
        with self.assertRaisesRegex(InvalidSnapshot, "checksum"):
            simulate(*self.args)
        self.journal.unlink()
        with self.assertRaisesRegex(InvalidSnapshot, "missing recovery"):
            simulate(*self.args)
