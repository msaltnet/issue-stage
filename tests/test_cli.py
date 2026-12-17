import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class CLITests(unittest.TestCase):
    def invoke(self, root, *arguments):
        return subprocess.run([sys.executable, "-B", "-m", "issue_stage", "plan", *arguments],
                              cwd=root, capture_output=True, text=True)

    def test_cli_is_deterministic_and_leaves_no_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shutil.copytree(ROOT / "issue_stage", root / "issue_stage", ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(ROOT / "fixtures", root / "fixtures")
            before = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
            first = self.invoke(root, "fixtures/portfolio.json")
            second = self.invoke(root, "fixtures/portfolio.json", "--allowlist", "fixtures/allowlist.json")
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual(first.stdout, second.stdout)
            self.assertEqual(len(json.loads(first.stdout)["run_plans"]), 3)
            after = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
            self.assertEqual(before, after)

    def test_bad_input_stops_without_echoing_json(self):
        with tempfile.TemporaryDirectory() as temporary:
            fixture = Path(temporary) / "malformed.json"
            fixture.write_text('{"duplicate": "PRIVATE_MARKER", "duplicate": true}', encoding="utf-8")
            result = self.invoke(ROOT, str(fixture), "--allowlist", "fixtures/allowlist.json")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertNotIn("PRIVATE_MARKER", result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout),
                         {"decision": "STOP", "rationale": "invalid or missing unique JSON object keys", "run_plans": []})
