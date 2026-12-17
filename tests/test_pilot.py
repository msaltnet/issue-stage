import base64
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from time import monotonic

from issue_stage.pilot import request_catalog
from issue_stage.snapshot import InvalidSnapshot


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"


class PilotTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.launcher = self.directory / "launcher"

    def install_launcher(self, body):
        self.launcher.write_text("#!/bin/sh\n" + body + "\n")
        self.launcher.chmod(0o700)

    def invoke(self, *options, code=0):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "issue_stage", "pilot",
             str(FIXTURES / "m2-scenario.json"), "--launcher", str(self.launcher), *options],
            cwd=ROOT, capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def test_model_proposal_is_committed_and_fixed_check_binds_to_sha(self):
        self.install_launcher(
            """prompt=$(cat)
case "$prompt" in *'"items":["default"]'*) ;; *) exit 1 ;; esac
printf '%s\\n' '{"items":["default","sample"],"count":2}'"""
        )
        result = self.invoke()
        self.assertEqual(result["provenance"], "local-model-pilot")
        self.assertEqual(result["candidate_sha"], result["check"]["head"])
        self.assertEqual(result["run_id"], result["check"]["run_id"])
        self.assertEqual(result["approved_revision"], result["check"]["revision"])
        self.assertEqual(result["check"]["status"], "PASS")
        bundle = self.directory / "candidate.bundle"
        bundle.write_bytes(base64.b64decode(result["candidate_bundle_base64"], validate=True))
        head = subprocess.check_output(["git", "bundle", "list-heads", str(bundle)], text=True)
        self.assertEqual(head, f"{result['candidate_sha']} HEAD\n")

    def test_wrong_catalog_and_duplicate_keys_do_not_release_bundles(self):
        self.install_launcher("""printf '%s\\n' '{"items":["unrelated","sample"],"count":2}'""")
        failure = self.invoke(code=1)
        self.assertEqual(failure["check"]["status"], "FAIL")
        self.assertIsNone(failure["candidate_bundle_base64"])

        self.install_launcher("""printf '%s\\n' '{"items":["default","sample"],"count":1,"count":2}'""")
        stopped = self.invoke(code=2)
        self.assertEqual(stopped["status"], "STOP")
        self.assertNotIn("candidate_bundle_base64", stopped)

    def test_stale_approval_before_launch_and_readback_drift_after_launch(self):
        self.install_launcher("""printf '%s\\n' '{"items":["default","sample"],"count":2}'""")
        readback = self.directory / "readback.json"
        snapshot = json.loads((FIXTURES / "portfolio.json").read_text())
        project = snapshot["projects"]["example/canopy"]
        project["bases"]["main"] = "7" * 40
        readback.write_text(json.dumps(snapshot))
        stopped = self.invoke("--readback", str(readback), code=2)
        self.assertIn("readback binding", stopped["rationale"])
        self.assertNotIn("candidate_bundle_base64", stopped)

        project["issues"][0]["current"]["revision"] = "unapproved"
        readback.write_text(json.dumps(snapshot))
        self.install_launcher("exit 91")
        stopped = self.invoke("--snapshot", str(readback), code=2)
        self.assertIn("approval_contract_changed", stopped["rationale"])

    def test_launcher_timeout_stops_the_process(self):
        self.install_launcher("sleep 30")
        with self.assertRaisesRegex(InvalidSnapshot, "time limit"):
            request_catalog(self.launcher, {"count": 1, "items": ["default"]}, monotonic() + 0.1)
