import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from studio_runner.agents import AgentCLI, run_process
from studio_runner.git_engine import GitEngine
from studio_runner.runtime import Runner, read_issues


class AgentPipelineTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        (self.repo / "value.txt").write_text("0\n")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.issues = self.root / "issues.json"
        self.issues.write_text(json.dumps([{"id": "sample#1", "title": "Fixture", "target": 2, "open": True}]))
        self.ledger = self.root / "ledger.sqlite3"
        self.config = {
            "developer": {"kind": "opencode", "model": "local/sample"},
            "reviewer": {"kind": "claude", "model": "sample"},
            "tasks": {"sample#1": {
                "repository": str(self.repo), "base": self.base,
                "objective": "Set the sample value", "files": ["value.txt"],
                "tests": ["/usr/bin/true"],
            }},
        }
        self.prompts = []
        self.review = [{"accept": False, "feedback": "Use the exact value."},
                       {"accept": True, "feedback": ""}]
        self.edits = [{"files": {"value.txt": "1\n"}}, {"files": {"value.txt": "2\n"}}]

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], text=True)

    def complete(self, profile, message):
        self.prompts.append((profile["kind"], message))
        return (self.edits if profile["kind"] == "opencode" else self.review).pop(0)

    def test_review_retry_uses_tested_candidate_and_feedback_after_restart(self):
        def run_tests(workspace, argv):
            self.assertIn((workspace / "value.txt").read_text(), ("1\n", "2\n"))
            return True

        def runner():
            engine = GitEngine(self.config, self.root / "artifacts", complete=self.complete, test=run_tests)
            return Runner(self.ledger, self.issues, engine=engine)

        runner().approve("sample#1", read_issues(self.issues)["sample#1"].revision, 3)
        self.assertEqual(runner().poll(1), 1)
        first, = runner().status()
        self.assertEqual(first["state"], "queued")
        self.assertNotEqual(first["evidence"][0]["candidate"], 0)
        self.assertEqual(runner().poll(1), 1)
        final, = runner().status()
        self.assertEqual(final["state"], "needs_review")
        self.assertTrue(final["evidence"][-1]["tests_passed"])
        self.assertTrue(final["evidence"][-1]["review_accepted"])
        self.assertIn("Use the exact value.", self.prompts[2][1])
        self.assertEqual((self.repo / "value.txt").read_text(), "0\n")
        self.assertEqual(len(list((self.root / "artifacts").glob("*.bundle"))), 2)

    def test_out_of_scope_model_edit_is_rejected_without_test_execution(self):
        self.edits = [{"files": {"../escape": "forbidden"}}]
        engine = GitEngine(self.config, self.root / "artifacts", complete=self.complete,
                           test=lambda *_: self.fail("unverified candidate was executed"))
        runner = Runner(self.ledger, self.issues, engine=engine)
        runner.approve("sample#1", read_issues(self.issues)["sample#1"].revision, 2)
        runner.poll(1)
        task, = runner.status()
        self.assertEqual((task["state"], task["reason"]), ("stopped", "agent_output_rejected"))

    def test_cli_adapters_decode_native_output(self):
        doc = '```json\n{"accept":true,"feedback":""}\n```'
        event = json.dumps({"type": "text", "part": {"text": doc}})
        for kind, data, flag in (
            ("opencode", event, "--standalone"),
            ("claude", json.dumps({"type": "result", "result": doc, "is_error": False}), "--tools"),
        ):
            with self.subTest(kind=kind):
                def execute(argv, **kwargs):
                    self.assertIn(flag, argv)
                    self.assertEqual(kwargs["stdin"], "prompt")
                    if kind == "opencode":
                        config_path = kwargs["cwd"] / ".config" / "opencode" / "opencode.json"
                        policies = json.loads(config_path.read_text())["policies"]
                        self.assertIn({"action": "tool.use", "resource": "*", "effect": "deny"}, policies)
                        self.assertEqual(policies[-1], {"action": "provider.use", "resource": "local", "effect": "allow"})
                    return data

                model = "local/sample" if kind == "opencode" else "sample"
                answer = AgentCLI(execute=execute)({"kind": kind, "model": model}, "prompt")
                self.assertEqual(answer, {"accept": True, "feedback": ""})

    def test_test_runner_sees_checkout_bytes_for_the_committed_revision(self):
        (self.repo / ".gitattributes").write_text("value.txt text eol=lf\n")
        self.git("add", ".gitattributes")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "lf")
        self.config["tasks"]["sample#1"]["base"] = self.git("rev-parse", "HEAD").strip()
        self.edits = [{"files": {"value.txt": "1\r\n"}}]
        self.review = [{"accept": True, "feedback": ""}]

        def verifier(workspace, argv):
            self.assertEqual((workspace / "value.txt").read_bytes(), b"1\n")
            return True

        engine = GitEngine(self.config, self.root / "artifacts", complete=self.complete, test=verifier)
        issue = read_issues(self.issues)["sample#1"]
        self.assertTrue(engine.cycle(issue, None, None, "").review_accepted)

    def test_trusted_verifier_is_required_before_live_developer(self):
        from unittest.mock import patch
        from studio_runner.agents import AgentError

        engine = GitEngine(self.config, self.root / "artifacts", complete=self.complete)
        issue = read_issues(self.issues)["sample#1"]
        with patch("studio_runner.git_engine.run_process", side_effect=AgentError("process_failed")):
            result = engine.cycle(issue, None, None, "")
        self.assertEqual(result.reason, "test_sandbox_unavailable")
        self.assertEqual(self.prompts, [])

    def test_terminated_agent_resumes_without_interrupting_other_issue(self):
        first, = json.loads(self.issues.read_text())
        second = dict(first, id="sample#2")
        self.issues.write_text(json.dumps([first, second]))
        self.config["tasks"]["sample#1"]["objective"] = "task one"
        self.config["tasks"]["sample#2"] = dict(self.config["tasks"]["sample#1"], objective="task two")
        barrier = threading.Barrier(2, timeout=5)
        killed = threading.Event()

        def complete(profile, prompt):
            data = json.loads(prompt.split("\n", 1)[1])
            if profile["kind"] == "claude":
                accepted = "+2" in data["diff"]
                return {"accept": accepted, "feedback": "Use value 2" if not accepted else ""}
            if data["current_files"]["value.txt"] == "0\n":
                return {"files": {"value.txt": "1\n"}}
            self.assertEqual(data["review_feedback"], "Use value 2")
            if not killed.is_set():
                barrier.wait()
            if data["objective"] == "task one" and not killed.is_set():
                killed.set()
                run_process([sys.executable, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"],
                            cwd=self.root, env={})
            return {"files": {"value.txt": "2\n"}}

        def runner():
            engine = GitEngine(self.config, self.root / "artifacts", complete=complete, test=lambda *_: True)
            return Runner(self.ledger, self.issues, engine=engine)

        scheduler = runner()
        for issue in read_issues(self.issues).values():
            scheduler.approve(issue.id, issue.revision, 3)
        self.assertEqual(scheduler.poll(2), 2)
        self.assertEqual(scheduler.poll(2), 2)
        interrupted, completed = scheduler.status()
        self.assertEqual((interrupted["state"], interrupted["reason"]), ("queued", "process_interrupted"))
        self.assertEqual(completed["state"], "needs_review")
        self.assertEqual(runner().poll(2), 1)
        recovered, completed = scheduler.status()
        self.assertEqual((recovered["state"], recovered["attempts"]), ("needs_review", 3))
        self.assertEqual(completed["attempts"], 2)

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_BWRAP") == "1", "requires Linux namespaces")
    def test_external_cli_processes_and_sandboxed_candidate(self):
        adapter = self.root / "fake-agent"
        adapter.write_text(
            "#!/usr/bin/python3\n"
            "import json, sys\n"
            "prompt = sys.stdin.read()\n"
            "if '--standalone' in sys.argv:\n"
            "    result = json.dumps({'files': {'value.txt': '2\\n'}})\n"
            "    print(json.dumps({'type': 'text', 'part': {'text': result}}))\n"
            "elif prompt.startswith('Draft an issue'):\n"
            "    result = json.dumps({'outcome': 'pass', 'draft': {'summary': 'Set value', 'acceptance': [{'criterion': 'Value is 2', 'method': 'Run value test'}]}})\n"
            "    print(json.dumps({'type': 'result', 'result': result}))\n"
            "elif prompt.startswith('Reconcile every'):\n"
            "    evidence = json.loads(prompt.split('\\n', 1)[1])['evidence']\n"
            "    assert len(evidence) == 2 and len({item['sha'] for item in evidence}) == 1\n"
            "    result = json.dumps({'outcome': 'pass', 'criteria': {'C1': {'status': 'pass', 'note': 'Checked value', 'evidence': [evidence[0]['run_id']]}}})\n"
            "    print(json.dumps({'type': 'result', 'result': result}))\n"
            "elif 'outcome (pass, revise, or ask)' in prompt:\n"
            "    result = json.dumps({'outcome': 'pass', 'note': 'Verified'})\n"
            "    print(json.dumps({'type': 'result', 'result': result}))\n"
            "elif '--bare' in sys.argv and '2' in prompt:\n"
            "    result = json.dumps({'accept': True, 'feedback': ''})\n"
            "    print(json.dumps({'type': 'result', 'is_error': False, 'result': result}))\n"
            "else:\n"
            "    raise SystemExit(3)\n",
            encoding="utf-8",
        )
        adapter.chmod(0o700)
        for role in ("developer", "reviewer"):
            self.config[role].update(executable=str(adapter), launcher=["/usr/bin/env"])
        self.config["tasks"]["sample#1"]["tests"] = [
            "/usr/bin/python3", "-c",
            "from pathlib import Path; "
            "assert Path('value.txt').read_bytes() == b'2\\n'; "
            "assert not Path('/proc/net/route').read_text().splitlines()[1:]; "
            "assert 'ro,' in next(line for line in Path('/proc/self/mountinfo').read_text().splitlines() if line.split()[4] == '/workspace')",
        ]
        config = self.root / "agent.json"
        config.write_text(json.dumps(self.config))
        args = [
            sys.executable, "-m", "studio_runner", "--issues", str(self.issues),
            "--ledger", str(self.ledger), "--agent-config", str(config), "--artifacts",
            str(self.root / "artifacts"),
        ]
        revision = read_issues(self.issues)["sample#1"].revision
        subprocess.check_call([*args, "approve", "sample#1", "--revision", revision, "--budget", "2"],
                              stdout=subprocess.DEVNULL)
        subprocess.check_call([*args, "poll"], stdout=subprocess.DEVNULL)
        task, = json.loads(subprocess.check_output([*args, "status"]))
        self.assertEqual(task["state"], "needs_review", task)
        self.assertTrue(task["checkpoint"].startswith("git:"))
        self.assertEqual((self.repo / "value.txt").read_text(), "0\n")

        workflow_config = self.root / "workflow.json"
        workflow_config.write_text(json.dumps(dict(self.config, roles=dict.fromkeys(
            ("issue_write", "issue_review", "qa"), self.config["reviewer"]
        ))))
        workflow = [sys.executable, "-m", "studio_runner", "--workflow", "--issues", str(self.issues),
                    "--ledger", str(self.root / "workflow.sqlite3"), "--agent-config", str(workflow_config),
                    "--artifacts", str(self.root / "workflow-artifacts")]

        def invoke(*params):
            return json.loads(subprocess.check_output([*workflow, *params]))

        task_id = str(invoke("start", "sample#1", "--revision", revision, "--budget", "2",
                             "--min-cycles", "2", "--max-cycles", "3")["task_id"])
        self.assertEqual(invoke("poll", "--polls", "2", "--interval", "0.01")["dispatched"], 2)
        waiting, = invoke("inbox")
        invoke("respond", task_id, "--version", str(waiting["version"]), "approve")
        self.assertEqual(invoke("poll", "--polls", "5", "--interval", "0.01")["dispatched"], 7)
        result = invoke("inspect", task_id)
        self.assertEqual(result["state"], "needs_review", result)
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(result["verification"]["passing_cycles"], 2)
        self.assertEqual([run["sha"] for run in result["runs"] if run["role"] == "qa"],
                         [result["candidate"]] * 2)
        sha = result["candidate"]
        review = invoke("review", task_id, "--sha", sha, "--criterion", "C1")
        self.assertEqual(review["criteria"]["C1"]["status"], "pass")
        self.assertEqual(invoke("respond", task_id, "--version", str(review["version"]),
                                "complete", "--sha", sha)["state"], "done")

    def test_workflow_git_stages_use_distinct_sessions_and_the_candidate_bundle(self):
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO
        from unittest.mock import patch

        from studio_runner.__main__ import main
        from studio_runner.workflow_agents import GitStages

        calls = []
        private_arg = "fixture-config-only"
        test_command = ["/usr/bin/true", private_arg]
        self.config["tasks"]["sample#1"]["tests"] = test_command

        def complete(profile, prompt):
            self.assertNotIn(private_arg, prompt)
            body = json.loads(prompt.split("\n", 1)[1])
            model = profile["model"]
            calls.append((model, body))
            if model == "writer":
                return {"outcome": "pass", "draft": {"summary": "Set value", "acceptance": [
                    {"criterion": "Value is 2", "method": "Run the fixed value check"},
                ]}}
            if model == "local/sample":
                self.assertEqual(body["current_files"], {"value.txt": "0\n"})
                self.assertNotIn("files", body)
                return {"files": {"value.txt": "2\n"}}
            if model == "qa":
                self.assertEqual(body["acceptance_checklist"]["C1"]["method"], "Run the fixed value check")
                fixed_test = next(item for item in body["evidence"] if item["role"] == "test")
                return {"outcome": "pass", "criteria": {"C1": {
                    "status": "pass", "note": "Test verified the value", "evidence": [fixed_test["run_id"]],
                }}}
            return {"outcome": "pass", "note": "Checked"}

        cfg = dict(self.config, roles={
            "issue_write": {"kind": "claude", "model": "writer"},
            "issue_review": {"kind": "claude", "model": "triage"},
            "qa": {"kind": "claude", "model": "qa"},
        })
        def test(workspace, argv):
            self.assertEqual(argv, test_command)
            self.assertEqual((workspace / "value.txt").read_bytes(), b"2\n")
            return True

        stages = GitStages(cfg, self.root / "artifacts", complete=complete, test=test)
        config = self.root / "workflow.json"
        config.write_text(json.dumps(cfg))
        command = ["studio_runner", "--workflow", "--issues", str(self.issues), "--ledger", str(self.ledger),
                   "--agent-config", str(config), "--artifacts", str(self.root / "artifacts")]

        def invoke(*args):
            output = StringIO()
            with patch("sys.argv", [*command, *args]), patch("studio_runner.__main__.GitStages", return_value=stages):
                with redirect_stdout(output):
                    main()
            return json.loads(output.getvalue())

        issue, = invoke("issues")
        task = str(invoke("start", issue["id"], "--revision", issue["revision"], "--budget", "2")["task_id"])
        invoke("poll", "--polls", "2", "--interval", ".01")
        draft = invoke("inspect", task)
        self.assertEqual(draft["scope"]["files"], ["value.txt"])
        invoke("respond", task, "--version", str(draft["version"]), "approve")
        invoke("poll", "--polls", "3", "--interval", ".01")
        record = invoke("inspect", task)
        self.assertEqual(record["state"], "needs_review", record)
        report = invoke("review", task, "--sha", record["candidate"], "--criterion", "C1", "--diff")
        fixed_test = report["criteria"]["C1"]["evidence"][0]
        self.assertEqual((fixed_test["role"], fixed_test["outcome"]), ("test", "pass"))
        self.assertIn("+2", report["diff"])
        done = invoke("respond", task, "--version", str(report["version"]), "complete", "--sha", report["sha"])
        self.assertEqual(done["state"], "done")
        bundle = self.root / "artifacts" / f"{record['candidate']}.bundle"
        self.assertTrue(bundle.is_file())
        self.assertNotIn(private_arg, json.dumps(done))
        bundle.unlink()
        err = StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as failure:
            invoke("review", task, "--sha", report["sha"], "--diff")
        self.assertEqual(failure.exception.code, 1)
        self.assertIn("candidate diff is unavailable", err.getvalue())
        self.assertEqual(invoke("review", task, "--sha", report["sha"])["criteria"]["C1"]["status"], "pass")
        self.assertEqual([model for model, _ in calls], ["writer", "triage", "local/sample", "sample", "qa"])
        self.assertEqual({item["sha"] for item in calls[-1][1]["evidence"]}, {record["candidate"]})
        self.assertEqual((self.repo / "value.txt").read_bytes(), b"0\n")

    def test_issue_reviewer_does_not_receive_previous_agent_verdict(self):
        from studio_runner.workflow_agents import GitStages

        prompts = {}

        def complete(profile, prompt):
            prompts[profile["model"]] = json.loads(prompt.split("\n", 1)[1])
            return {"outcome": "ask", "note": "Sample"}

        config = dict(self.config, roles={
            "issue_write": {"kind": "claude", "model": "writer"},
            "issue_review": {"kind": "claude", "model": "triage"},
            "qa": {"kind": "claude", "model": "qa"},
        })
        stages = GitStages(config, self.root / "artifacts", complete=complete)
        work = {
            "issue_id": "sample#1", "title": "Sample", "revision": "source-v1",
            "draft": {"summary": "Set the value", "acceptance": ["Full content is 2"]},
            "answer": "Use exact equality", "clarifications": ["Use exact equality"],
            "feedback": "Prior reviewer rejected the previous draft", "plans": [],
        }
        stages("issue_review", work)
        stages("issue_write", work)
        self.assertNotIn("review_feedback", prompts["triage"])
        self.assertEqual(prompts["triage"]["draft"], work["draft"])
        self.assertEqual(prompts["triage"]["director_answer"], work["answer"])
        self.assertEqual(prompts["writer"]["review_feedback"], work["feedback"])
