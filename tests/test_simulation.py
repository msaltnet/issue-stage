import base64
from copy import deepcopy
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from issue_stage.simulation import simulate
from issue_stage.snapshot import InvalidSnapshot


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
ISSUE = "example/canopy#1"


class SimulationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.state_dir = self.directory / "state"
        self.state_path = self.state_dir / "state.json"
        self.scenario_path = self.directory / "scenario.json"
        self.snapshot_path = self.directory / "snapshot.json"
        self.readback_path = self.directory / "readback.json"
        self.scenario = json.loads((FIXTURES / "m2-scenario.json").read_text())
        self.snapshot = json.loads((FIXTURES / "portfolio.json").read_text())

    def simulate(self, *, code=0, readback=None):
        self.scenario_path.write_text(json.dumps(self.scenario))
        self.snapshot_path.write_text(json.dumps(self.snapshot))
        command = [sys.executable, "-B", "-m", "issue_stage", "simulate", str(self.scenario_path),
                   "--snapshot", str(self.snapshot_path), "--allowlist", str(FIXTURES / "allowlist.json"),
                   "--state-dir", str(self.state_dir)]
        if readback is not None:
            self.readback_path.write_text(json.dumps(readback))
            command.extend(["--readback", str(self.readback_path)])
        execution = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=5)
        self.assertEqual(execution.returncode, code, execution.stdout + execution.stderr)
        self.assertEqual(execution.stderr, "")
        self.stdout = execution.stdout
        return json.loads(execution.stdout)

    def test_success_stores_inspectable_candidate_check_and_draft(self):
        result = self.simulate()
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["provenance"], "offline-simulation")
        self.assertEqual(result["approved_revision"], self.scenario["approved_revision"])
        self.assertIsNone(result["expected_head"])
        self.assertIsNone(result["readback_head"])
        self.assertEqual(result["changed_paths"], ["catalog/items.json"])
        base = self.snapshot["projects"]["example/canopy"]["bases"]["main"]
        self.assertEqual(result["synthetic_snapshot_base_sha"], base)
        self.assertNotEqual(result["local_baseline_sha"], base)
        state = json.loads(self.state_path.read_bytes())
        summary = state["run_summaries"][self.scenario["run_id"]]
        draft = state["draft_pulls"][ISSUE]
        self.assertEqual(draft, result["draft_pull"])
        self.assertTrue(draft["draft"])
        self.assertEqual(draft["head"], summary["candidate_sha"])
        self.assertEqual(draft["run_id"], summary["run_id"])
        self.assertEqual(summary["check"]["head"], draft["head"])
        self.assertEqual(summary["check"]["revision"], draft["approved_revision"])
        self.assertEqual(summary["check"]["run_id"], draft["run_id"])

        bundle = self.directory / "candidate.bundle"
        bundle.write_bytes(base64.b64decode(summary["candidate_bundle_base64"], validate=True))
        repo = self.directory / "inspect"
        subprocess.run(
            ["git", "-c", f"core.hooksPath={os.devnull}", "clone", "--template=", "-q", str(bundle), str(repo)],
            cwd=self.directory, capture_output=True, check=True, timeout=5,
        )
        for ref, expected in (("HEAD", draft["head"]), ("HEAD^", result["local_baseline_sha"])):
            actual = subprocess.check_output(["git", "rev-parse", ref], cwd=repo, text=True, timeout=5)
            self.assertEqual(actual.strip(), expected)
        self.assertEqual(json.loads((repo / "catalog/items.json").read_text()),
                         {"count": 2, "items": ["default", "sample"]})

    def test_retry_reuses_records_and_conflicting_runs_preserve_state(self):
        first = self.simulate()
        first_stdout = self.stdout
        stored = self.state_path.read_bytes()
        self.assertEqual(self.simulate(), first)
        self.assertEqual(self.stdout, first_stdout)
        self.assertEqual(self.state_path.read_bytes(), stored)
        self.scenario["agent_result"] = "fail"
        self.assertIn("Run ID reused", self.simulate(code=2)["rationale"])
        self.scenario["run_id"] = "another-run"
        self.assertIn("local draft already exists", self.simulate(code=2)["rationale"])
        self.assertEqual(self.state_path.read_bytes(), stored)

    def test_failed_check_preserves_one_summary_without_publishing_draft(self):
        self.scenario["agent_result"] = "fail"
        failure = self.simulate(code=1)
        self.assertEqual(failure["check"]["status"], "FAIL")
        self.assertEqual(failure["check"]["head"], failure["candidate_sha"])
        self.assertIsNone(failure["draft_pull"])
        state = json.loads(self.state_path.read_bytes())
        self.assertEqual(state["draft_pulls"], {})
        self.assertEqual(list(state["run_summaries"]), [self.scenario["run_id"]])
        self.assertIsNone(state["run_summaries"][self.scenario["run_id"]]["candidate_bundle_base64"])
        self.assertEqual(self.simulate(code=1), failure)
        self.scenario.update(run_id="corrected-run", agent_result="pass")
        self.assertEqual(self.simulate()["status"], "PASS")
        self.scenario.update(run_id="m2-canopy-1", agent_result="fail")
        self.assertEqual(self.simulate(code=1), failure)

    def test_stale_approval_and_out_of_scope_patch_stop_before_publication(self):
        issue = self.snapshot["projects"]["example/canopy"]["issues"][0]
        issue["current"]["revision"] = "changed"
        self.assertIn("approval_contract_changed", self.simulate(code=2)["rationale"])
        issue["approval"]["contract"] = deepcopy(issue["current"])
        self.scenario["approved_revision"] = "changed"
        for contract in (issue["current"], issue["approval"]["contract"]):
            contract["scope"]["paths"] = ["catalog-other"]
        self.assertIn("fake patch scope", self.simulate(code=2)["rationale"])
        self.assertFalse(self.state_path.exists())

    def test_readback_checks_base_and_new_draft_without_touching_existing_state(self):
        self.scenario.update(run_id="first-fails", agent_result="fail")
        self.simulate(code=1)
        stored = self.state_path.read_bytes()
        self.scenario.update(run_id="second", agent_result="pass")
        readback = deepcopy(self.snapshot)
        readback["projects"]["example/canopy"]["bases"]["main"] = "7" * 40
        self.assertIn("readback binding", self.simulate(code=2, readback=readback)["rationale"])

        readback = deepcopy(self.snapshot)
        project = readback["projects"]["example/canopy"]
        issue = project["issues"][0]
        issue["pr"] = {
            "number": 1, "issue": ISSUE, "draft": True, "open": True,
            "branch": "issue/1", "base": "main", "head": "7" * 40,
            "base_sha": project["bases"]["main"], "changed_paths": ["catalog/items.json"],
            "reported_head": None, "reported_revision": None, "merge": None, "checks": {},
        }
        self.assertEqual(self.simulate(code=2, readback=readback)["status"], "STOP")
        self.assertEqual(self.state_path.read_bytes(), stored)

    def test_readback_admits_irrelevant_snapshot_drift_and_rejects_selected_revision_drift(self):
        readback = deepcopy(self.snapshot)
        readback["projects"]["example/canopy"]["issues"][1]["wait_age"] += 1
        readback["captured_at"] = readback["evaluation_time"]
        result = self.simulate(readback=readback)
        self.assertNotEqual(result["snapshot_digest"], result["readback_snapshot_digest"])
        stored = self.state_path.read_bytes()

        selected = readback["projects"]["example/canopy"]["issues"][0]
        selected["current"]["revision"] = "canopy-1-r2"
        selected["approval"]["contract"] = deepcopy(selected["current"])
        self.assertIn("approved revision binding", self.simulate(code=2, readback=readback)["rationale"])
        self.assertEqual(self.state_path.read_bytes(), stored)

    def test_malformed_scenario_and_inconsistent_stored_head_are_rejected(self):
        self.scenario["expected_head"] = "not-a-sha"
        self.assertIn("expected HEAD", self.simulate(code=2)["rationale"])
        self.assertFalse(self.state_path.exists())
        self.scenario["expected_head"] = None
        self.simulate()
        state = json.loads(self.state_path.read_bytes())
        state["draft_pulls"][ISSUE]["head"] = "3" * 40
        self.state_path.write_text(json.dumps(state))
        stored = self.state_path.read_bytes()
        self.assertIn("stored draft HEAD", self.simulate(code=2)["rationale"])
        self.assertEqual(self.state_path.read_bytes(), stored)

    def test_inconsistent_stored_check_is_rejected(self):
        self.simulate()
        state = json.loads(self.state_path.read_bytes())
        summary = state["run_summaries"][self.scenario["run_id"]]
        check = summary["check"]
        for key, value in (("name", "other-check"), ("status", "FAIL"), ("head", "3" * 40),
                           ("revision", "different-revision"), ("run_id", "different-run")):
            with self.subTest(key=key):
                summary["check"] = {**check, key: value}
                self.state_path.write_text(json.dumps(state))
                stored = self.state_path.read_bytes()
                self.assertIn("stored check evidence binding", self.simulate(code=2)["rationale"])
                self.assertEqual(self.state_path.read_bytes(), stored)

    def test_corrupt_stored_bundle_blocks_retry(self):
        self.simulate()
        state = json.loads(self.state_path.read_bytes())
        summary = state["run_summaries"][self.scenario["run_id"]]
        bundle = base64.b64decode(summary["candidate_bundle_base64"], validate=True)
        for contents, reason in (
            ("!*", "invalid base64"),
            (base64.b64encode(bundle[:-1]).decode("ascii"), "stored candidate bundle digest"),
        ):
            with self.subTest(reason=reason):
                summary["candidate_bundle_base64"] = contents
                self.state_path.write_text(json.dumps(state))
                stored = self.state_path.read_bytes()
                self.assertIn(reason, self.simulate(code=2)["rationale"])
                self.assertEqual(self.state_path.read_bytes(), stored)

    def test_elapsed_budget_blocks_publication(self):
        sample = FIXTURES / "portfolio.json"
        with (patch("issue_stage.simulation.monotonic", side_effect=[0, 61]),
              patch("issue_stage.simulation.run_candidate", return_value=("a" * 40, "b" * 40, True, b"bundle"))):
            with self.assertRaisesRegex(InvalidSnapshot, "time budget elapsed"):
                simulate(FIXTURES / "m2-scenario.json", self.state_dir, sample,
                         FIXTURES / "allowlist.json", sample)
        self.assertFalse(self.state_path.exists())

    def test_another_state_writer_blocks_the_run(self):
        self.state_dir.mkdir()
        directory = os.open(self.state_dir, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, directory)
        fcntl.flock(directory, fcntl.LOCK_EX)
        self.assertIn("already in use", self.simulate(code=2)["rationale"])
        self.assertFalse(self.state_path.exists())
