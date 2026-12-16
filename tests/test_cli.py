import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class CLITests(unittest.TestCase):
    def test_sample_issue_approval_and_periodic_dispatch(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            issues = directory / "issues.json"
            issues.write_text(json.dumps([
                {"id": "sample#1", "title": "Sample objective", "target": 2, "open": True},
            ]), encoding="utf-8")
            command = [
                sys.executable, "-m", "studio_runner", "--ledger",
                str(directory / "ledger.sqlite3"), "--issues", str(issues),
            ]

            def invoke(*args):
                return json.loads(subprocess.check_output([*command, *args], text=True))

            issue, = invoke("issues")
            self.assertEqual(invoke("poll")["dispatched"], 0)
            invoke("approve", issue["id"], "--revision", issue["revision"], "--budget", "3")
            self.assertEqual(invoke("poll", "--workers", "2", "--interval", "0.01", "--polls", "3")["dispatched"], 2)
            task, = invoke("status")
            self.assertEqual(task["state"], "needs_review")
            self.assertEqual(task["checkpoint"], 2)

    def test_workflow_cli_records_revision_bound_decisions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            issue_file = root / "issues.json"
            issue_file.write_text(json.dumps([
                {"id": "sample#1", "title": "Sample objective", "target": 2, "open": True},
            ]))
            agent = root / "agent"
            agent.write_text(
                "#!/usr/bin/python3\n"
                "import json, sys\n"
                "prompt = sys.stdin.read()\n"
                "if prompt.startswith('Draft an issue'):\n"
                "    result = {'outcome': 'pass', 'draft': {'summary': 'Sample', 'acceptance': [{'criterion': 'Works', 'method': 'Check result'}]}}\n"
                "else:\n"
                "    result = {'outcome': 'pass', 'note': 'Ready for approval'}\n"
                "print(json.dumps({'type': 'result', 'result': json.dumps(result)}))\n"
            )
            agent.chmod(0o700)
            profile = {"kind": "claude", "model": "fixture", "executable": str(agent),
                       "launcher": ["/usr/bin/env"]}
            config = root / "config.json"
            config.write_text(json.dumps({
                "developer": profile, "reviewer": profile, "roles": dict.fromkeys(
                    ("issue_write", "issue_review", "qa"), profile),
                "tasks": {"sample#1": {"repository": str(root), "base": "a" * 40, "objective": "sample",
                                       "files": ["value.txt"], "tests": ["/usr/bin/true"]}},
            }))
            command = [
                sys.executable, "-m", "studio_runner", "--workflow", "--issues", str(issue_file),
                "--ledger", str(root / "workflow.sqlite3"), "--agent-config", str(config),
                "--artifacts", str(root / "artifacts"),
            ]

            def invoke(*args):
                return json.loads(subprocess.check_output([*command, *args], text=True))

            issue, = invoke("issues")
            task_id = str(invoke("start", issue["id"], "--revision", issue["revision"],
                                 "--budget", "2")["task_id"])
            invoke("poll", "--polls", "2", "--interval", "0.01")
            item, = invoke("inbox")
            self.assertEqual(item["state"], "needs_approval")
            self.assertEqual(invoke("inspect", task_id)["draft"]["summary"], "Sample")
            invoke("respond", task_id, "--version", str(item["version"]), "approve")
            record = invoke("inspect", task_id)
            self.assertEqual(record["state"], "in_progress")
            self.assertEqual(record["decisions"][0]["revision"], issue["revision"])
            invoke("pause", task_id, "--version", str(record["version"]))
            self.assertEqual(invoke("poll")["dispatched"], 0)
