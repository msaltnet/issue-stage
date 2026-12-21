import hashlib
import json
import subprocess
import unittest
from unittest.mock import patch

from issue_stage import github_readback as reader


class GitHubReadback(unittest.TestCase):
    def setUp(self):
        revision = hashlib.sha256(json.dumps(["sample", "body"]).encode()).hexdigest()
        override = patch.object(reader, "REVISION", revision)
        override.start()
        self.addCleanup(override.stop)
        ci_override = patch.object(reader, "CI_RUN", 12)
        ci_override.start()
        self.addCleanup(ci_override.stop)
        run = f"({reader.URL}/actions/runs/{reader.RUN})"
        self.pr = dict(number=9, user=dict(login="msaltnet"), body=run, state="open", merged_at=None,
                       head=dict(repo=dict(full_name=reader.REPO), ref=reader.BRANCH, sha=reader.HEAD),
                       base=dict(ref="main", sha=reader.BASE))
        self.comments = [dict(id=11, user=dict(login="msaltnet"), body=(
            f"<!-- issue-stage-run:{reader.RUN} -->\n{run} ({reader.URL}/pull/9) "
            f"`{revision}` `{reader.BASE}` `{reader.HEAD}`"))]
        success = dict(status="completed", conclusion="success")
        self.check = dict(id=42, pull_requests=[], name="simulation", app=dict(slug="github-actions"),
                          head_sha=reader.HEAD, details_url=f"{reader.URL}/actions/runs/12/job/42", **success)
        self.responses = {
            "issues/8": dict(title="sample", body="body", comments=1),
            f"git/ref/heads/{reader.BRANCH}": dict(object=dict(sha=reader.HEAD)),
            f"pulls?state=all&head=msaltnet:{reader.BRANCH}&per_page=100": [self.pr],
            "issues/8/comments?per_page=100": self.comments,
            f"actions/runs/{reader.RUN}": dict(id=reader.RUN, event="push", head_sha=reader.WORKFLOW_HEAD,
                                               head_repository=dict(full_name=reader.REPO), head_branch="pilot/hosted-m2-8",
                                               path=".github/workflows/m2-hosted.yml", **success),
            f"commits/{reader.HEAD}/check-runs?filter=latest&per_page=100":
                dict(total_count=1, check_runs=[self.check]),
            "actions/runs/12": dict(id=12, event="pull_request", pull_requests=[],
                                    head_branch=reader.BRANCH, head_repository=dict(full_name=reader.REPO),
                                    path=".github/workflows/simulation.yml",
                                    head_sha=reader.HEAD, **success),
        }

    def test_only_reads_fixed_repo_and_confirms_twice(self):
        calls = []

        def fetch(command, **kwargs):
            self.assertEqual(command[:-1], ["gh", "api", "--hostname", "github.com", "-X", "GET"])
            prefix = "repos/msaltnet/issue-stage/"
            self.assertTrue(command[-1].startswith(prefix))
            calls.append(command[-1])
            return json.dumps(self.responses[command[-1][len(prefix):]])

        with patch.object(subprocess, "check_output", fetch):
            self.assertEqual(reader.reconcile()["status"], "OBSERVED")
        self.assertEqual(len(calls), 2 * len(self.responses))

    def test_ambiguous_or_missing_summary_holds(self):
        self.comments *= 2
        self.responses["issues/8"]["comments"] = 2
        self.assertEqual(reader.reconcile(self.responses.__getitem__), {"status": "HOLD"})
        self.comments.clear()
        self.responses["issues/8"]["comments"] = 0
        self.assertEqual(reader.reconcile(self.responses.__getitem__), {"status": "HOLD"})

    def test_revision_author_head_and_ci_drift_hold(self):
        for obj, key, value in ((self.responses["issues/8"], "body", "changed"),
                                (self.comments[0]["user"], "login", "someone"),
                                (self.pr["head"], "sha", "b" * 40),
                                (self.check, "conclusion", "failure"),
                                (self.check, "head_sha", reader.WORKFLOW_HEAD),
                                (self.responses["actions/runs/12"], "event", "push")):
            with self.subTest(key=key), patch.dict(obj, {key: value}):
                self.assertEqual(reader.reconcile(self.responses.__getitem__), {"status": "HOLD"})

    def test_same_sha_on_another_pull_cannot_confirm(self):
        ci = self.responses["actions/runs/12"]
        for obj, change in ((ci, {"pull_requests": [{"number": 999}]}),
                            (self.check, {"pull_requests": [{"number": 999}]}),
                            (ci, {"head_branch": "other"}),
                            (ci, {"head_repository": {"full_name": "other/fork"}}),
                            (self.check, {"details_url": f"{reader.URL}/actions/runs/13/job/42"})):
            with self.subTest(change=change), patch.dict(obj, change):
                self.assertEqual(reader.reconcile(self.responses.__getitem__), {"status": "HOLD"})
        ci["pull_requests"] = [{"number": 9}]
        self.assertEqual(reader.reconcile(self.responses.__getitem__)["status"], "OBSERVED")

    def test_second_read_changes_or_is_unavailable(self):
        def changing(path):
            if path == "issues/8":
                self.comments[0]["id"] += 1
            return self.responses[path]

        self.assertEqual(reader.reconcile(changing), {"status": "HOLD"})
        with patch.object(subprocess, "check_output", side_effect=subprocess.TimeoutExpired("gh", 15)):
            self.assertEqual(reader.reconcile(), {"status": "HOLD"})
