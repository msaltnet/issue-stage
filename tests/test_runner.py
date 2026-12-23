"""No GHES, model or Docker credentials needed."""
from copy import deepcopy
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from urllib.error import HTTPError
from unittest.mock import Mock, patch

from issue_stage.runner import api, config, engine, workspace
from issue_stage.runner.__main__ import poll
from issue_stage.snapshot import InvalidSnapshot, load_json


BASE = "a" * 40
FIRST = "b" * 40
SECOND = "c" * 40
CONFIG = Path("deploy/ghes/runner.example.json")


class Enterprise:
    token = "fake"

    def __init__(self):
        self.issue = dict(number=7, state="open", title="Change", body="Untrusted",
                          labels=[dict(name="agent:ready")])
        self.user = dict(login="issue-stage-bot")
        self.base = dict(ref="main", sha=BASE)
        self.head = dict(ref="issue-stage/7", repo=dict(full_name="example/atlas"), sha=None)
        self.pr = []
        self.statuses = []
        self.reviews = []
        self.comments = []
        self.paths = []
        self.lose = None

    def __call__(self, path, payload=None):
        self.paths.append(path)
        if path == "/user":
            return self.user
        path = path.removeprefix("example/atlas/").split("?")[0]
        if payload:
            if path == "pulls":
                assert payload["draft"]
                self.pr.append(dict(number=9, head=self.head, base=self.base, state="open",
                                    body=payload["body"], user=self.user))
            elif path.startswith("statuses/"):
                self.statuses.insert(0, dict(payload, creator=self.user, sha=path.split("/")[-1]))
            elif path == "issues/7/comments":
                self.comments.append(dict(payload, user=self.user))
            else:
                raise AssertionError(path)
            if self.lose == path:
                self.lose = None
                raise TimeoutError()
            return {}
        if path.startswith("commits/"):
            return [s for s in self.statuses if s["sha"] == path.split("/")[1]]
        if path.startswith("git/matching-refs/"):
            return [dict(ref="refs/heads/issue-stage/7", object=self.head)] if self.head["sha"] else []
        return deepcopy({"issues": [self.issue, dict(pull_request={})], "issues/7": self.issue,
                         "git/ref/heads/main": dict(object=self.base), "pulls": self.pr,
                         "pulls/9/reviews": self.reviews, "issues/7/comments": self.comments}[path])


class Runner(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.api = Enterprise()
        self.cfg = config.load(CONFIG)
        self.cfg["runner"]["publish"] = True
        self.project = self.cfg["projects"][0]
        self.approval = dict(revision=api.revision(self.api.issue), files=["src/item.py"],
                             acceptance="AC-1: correct result", base_sha=BASE, max_attempts=2)
        self.project["approvals"]["7"] = self.approval
        mock = patch.object(engine, "Workspace")
        self.work = mock.start().return_value
        self.addCleanup(mock.stop)
        self.work.implement.side_effect = [FIRST, SECOND]
        self.work.push.side_effect = lambda *a: self.api.head.update(
            sha=FIRST if not self.api.head["sha"] else SECOND)

    def cycle(self):
        return poll(self.cfg, self.api, self.root, lambda: True)[0]["results"][-1]["status"]

    def test_restart_review_and_rework(self):
        for expected in ("PUSH", "PR", "STATUS", "COMMENT", "PUBLISHED", "REVIEW"):
            self.assertEqual(self.cycle(), expected)
        self.assertTrue(any("&since=" in p for p in self.api.paths))
        self.api.reviews.append(dict(id=10, state="CHANGES_REQUESTED", commit_id=FIRST,
                                     user=dict(login=self.project["reviewer"]), body="fix"))
        for expected in ("PUSH", "STATUS", "COMMENT", "PUBLISHED", "REVIEW"):
            self.assertEqual(self.cycle(), expected)
        self.api.reviews.append(dict(id=11, state="APPROVED", commit_id=SECOND,
                                     user=dict(login=self.project["reviewer"]), body="ok"))
        for expected in ("STATUS", "COMMENT", "PUBLISHED", "CHECKED", "CHECKED"):
            self.assertEqual(self.cycle(), expected)
        self.assertEqual(self.work.push.call_count, 2)
        self.assertEqual(self.work.check.call_count, 9)
        self.assertEqual(self.api.statuses[0]["state"], "success")
        self.assertEqual(len(self.api.pr), 1)
        self.assertEqual(len(self.api.comments), 3)

    def test_ack_loss_never_repeats_writes(self):
        self.assertEqual(self.cycle(), "PUSH")
        for path in ("pulls", "statuses/" + FIRST, "issues/7/comments"):
            self.api.lose = path
            self.assertEqual(self.cycle(), "HOLD")
        self.assertEqual(self.cycle(), "PUBLISHED")
        for rows in (self.api.pr, self.api.statuses, self.api.comments):
            self.assertEqual(len(rows), 1)

    def test_uncertain_push_holds(self):
        self.work.push.side_effect = TimeoutError()
        self.assertEqual(self.cycle(), "HOLD")
        self.assertEqual(self.cycle(), "HOLD")
        self.work.push.assert_called_once()
        self.assertFalse(self.api.pr)

    def test_observe_only_and_unapproved(self):
        self.cfg["runner"]["publish"] = False
        self.assertEqual(self.cycle(), "DRY_RUN")
        self.cfg["runner"]["publish"] = True
        self.api.issue["body"] = "changed"
        self.assertEqual(self.cycle(), "HOLD")
        self.api.issue["body"] = "Untrusted"
        self.api.issue["labels"] = []
        self.assertEqual(self.cycle(), "HOLD")
        self.work.implement.assert_not_called()

    def test_base_changes_during_checks(self):
        self.work.check.side_effect = lambda _: self.api.base.update(sha=SECOND)
        self.assertEqual(self.cycle(), "HOLD")
        self.work.push.assert_not_called()

    def test_failed_gate_prevents_push(self):
        self.work.check.side_effect = subprocess.CalledProcessError(1, "test")
        self.assertEqual(self.cycle(), "FAILED")
        self.work.push.assert_not_called()

    def test_config_scope(self):
        path = self.root / "policy.json"
        path.write_text(json.dumps(self.cfg))
        self.assertEqual(config.load(path), self.cfg)
        for name in ("../file", ".github/workflows/a.yml", "/tmp/file", "src/../x"):
            self.approval["files"] = [name]
            path.write_text(json.dumps(self.cfg))
            with self.assertRaises(InvalidSnapshot):
                config.load(path)

    def test_real_git_scope_and_candidate(self):
        repo = self.root / "repo"
        repo.mkdir()
        work = workspace.Workspace(self.cfg, self.project, repo, "fake")
        work.git("init", "-q")
        (repo / "base").write_text("initial")
        work.git("add", "base")
        work.git("commit", "-qm", "seed")
        with patch.object(workspace, "isolated", return_value={"escape": "YQ=="}):
            with self.assertRaises(InvalidSnapshot):
                work.implement(self.approval, "test")
        with patch.object(workspace, "isolated", return_value={"src/item.py": "YQ=="}):
            candidate = work.implement(self.approval, "test")
        self.assertEqual(work.git("show", candidate + ":src/item.py"), b"a")

    def test_control_without_token(self):
        command = [sys.executable, "-m", "issue_stage.runner"]
        for action, expected in (("stop", True), ("resume", False)):
            subprocess.check_call(command + [action, "--state-dir", self.root])
            status = subprocess.check_output(command + ["status", "--state-dir", self.root])
            self.assertEqual(json.loads(status)["stopped"], expected)

    def test_authenticated_etag_and_backoff(self):
        with patch.dict(os.environ, GHES_TOKEN="fake"):
            client = api.Client(self.cfg["github"])
        response = BytesIO(b'{"value":1}')
        response.headers = {"ETag": '"tag"'}
        client.opener.open = Mock(side_effect=[response, HTTPError("", 304, "", {}, None),
                                             HTTPError("", 429, "", {"Retry-After": "120"}, None)])
        self.assertEqual(client("repo"), client("repo"))
        request = client.opener.open.call_args.args[0]
        self.assertEqual(request.get_header("If-none-match"), '"tag"')
        self.assertEqual(request.get_header("Authorization"), "Bearer fake")
        for _ in range(2):
            with self.assertRaises(api.Backoff):
                client("repo")
        self.assertEqual(client.opener.open.call_count, 3)

    def test_dismissed_review_replaces_success(self):
        for _ in range(5):
            self.cycle()
        self.api.reviews.append(dict(id=15, state="APPROVED", commit_id=FIRST, body="ok",
                                     user=dict(login=self.project["reviewer"])))
        self.assertEqual(self.cycle(), "STATUS")
        self.assertEqual(self.api.statuses[0]["state"], "success")
        self.api.reviews[0]["state"] = "DISMISSED"
        self.assertEqual(self.cycle(), "STATUS")
        self.assertEqual(self.api.statuses[0]["state"], "pending")
        self.assertEqual(self.cycle(), "COMMENT")
        self.assertEqual(self.cycle(), "PUBLISHED")
        self.assertEqual(self.cycle(), "REVIEW")

    def test_interrupted_review_check_does_not_repeat(self):
        for _ in range(5):
            self.cycle()
        self.api.reviews.append(dict(id=15, state="APPROVED", commit_id=FIRST, body="ok",
                                     user=dict(login=self.project["reviewer"])))
        self.work.check.side_effect = TimeoutError()
        self.assertEqual(self.cycle(), "HOLD")
        self.work.check.reset_mock()
        self.assertEqual(self.cycle(), "HOLD")
        self.work.check.assert_not_called()

    def test_identity_mismatch_no_writer(self):
        self.api.user = dict(login="wrong-account")
        report = poll(self.cfg, self.api, self.root, lambda: True)
        self.assertEqual(report[0]["error"], "identity_unconfirmed")
        self.work.implement.assert_not_called()

    def test_large_inventory_does_not_block_approved_issue(self):
        def large(path, payload=None):
            if "/issues?" in path:
                return [dict(pull_request={})] * 100
            return self.api(path, payload)
        large.token = "fake"
        row = poll(self.cfg, large, self.root, lambda: True)[0]
        self.assertEqual(row["status"], "HOLD")
        self.assertEqual(row["results"][-1]["status"], "PUSH")

    def test_worker_stop_removes_current_container(self):
        enabled = Mock(side_effect=[True, False])
        with patch.object(workspace.subprocess, "Popen") as popen, \
             patch.object(workspace.subprocess, "run") as cleanup:
            child = popen.return_value.__enter__.return_value
            child.poll.return_value = None
            with self.assertRaises(InvalidSnapshot):
                workspace.isolated(self.project, {}, ["test"], [], 10, enabled)
            child.kill.assert_called_once()
            self.assertEqual(cleanup.call_args.args[0][:3], ["docker", "rm", "-f"])

    def test_failed_check_report_does_not_repeat(self):
        self.work.check.side_effect = subprocess.CalledProcessError(1, "test")
        self.assertEqual(self.cycle(), "FAILED")
        self.assertEqual(self.cycle(), "FAILED")
        self.assertEqual(len(self.api.comments), 1)
        self.assertFalse(self.api.pr)

    def test_midnight_schedule(self):
        from datetime import datetime, timezone
        from issue_stage.runner.__main__ import in_window
        self.cfg["schedule"] = dict(timezone="Asia/Seoul", start="22:00", end="07:00")
        for hour, expected in ((12, False), (13, True), (18, True), (22, False)):
            self.assertEqual(in_window(self.cfg, datetime(2026, 12, 1, hour, tzinfo=timezone.utc)), expected)

    def test_stop_while_api_lock_is_contended(self):
        with patch.dict(os.environ, GHES_TOKEN="fake"):
            client = api.Client(self.cfg["github"])
        client.opener.open = Mock()
        client.enabled = lambda: not client.lock.locked()
        with self.assertRaises(InvalidSnapshot):
            client("example/atlas/pulls", dict(draft=True))
        client.opener.open.assert_not_called()

    def test_restart_holds_other_issues_until_workers_gone(self):
        from argparse import Namespace
        from issue_stage.runner.__main__ import run
        path = self.root / "config.json"
        path.write_text(json.dumps(self.cfg))
        args = Namespace(action="once", state_dir=self.root / "state", config=path)
        with patch.dict(os.environ, GHES_TOKEN="fake"), patch("signal.signal"), \
             patch.object(workspace.subprocess, "check_output", return_value=b"old-job\n") as ps, \
             patch("issue_stage.runner.__main__.poll", side_effect=AssertionError("new admission")):
            self.assertEqual(run(args), 1)
            self.assertIn("label=" + workspace.WORKER_LABEL, ps.call_args.args[0])

    def test_stop_before_push(self):
        work = workspace.Workspace(self.cfg, self.project, self.root / "repo", "fake", lambda: False)
        with patch.object(workspace.subprocess, "check_output") as git:
            with self.assertRaises(InvalidSnapshot):
                work.push("issue-stage/7", None)
            git.assert_not_called()
