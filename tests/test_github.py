import tempfile
import unittest
from pathlib import Path

from studio_runner.github import PublicGitHubIssues
from studio_runner.runtime import Runner


class PublicGitHubTests(unittest.TestCase):
    def setUp(self):
        self.rows = {
            number: {"id": 1000 + number, "number": number,
                     "title": f"Sample {number}", "body": "Original",
                     "state": "open", "repository_url": "https://api.github.com/repos/example/sample"}
            for number in (1, 2)
        }
        self.requests = []

        def fetch(url):
            self.requests.append(url)
            return self.rows[int(url.rsplit("/", 1)[-1])]

        self.source = PublicGitHubIssues("example/sample", [1, 2], fetch=fetch)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.runner = Runner(Path(directory.name) / "ledger.sqlite3", self.source)

    def test_selected_open_issues_use_exact_public_api_paths_and_run_once(self):
        issues = self.source.read()
        self.assertEqual(list(issues), ["example/sample#1", "example/sample#2"])
        self.assertEqual(self.requests, [
            "https://api.github.com/repos/example/sample/issues/1",
            "https://api.github.com/repos/example/sample/issues/2",
        ])
        self.assertEqual(self.runner.poll(2), 0)
        for issue in issues.values():
            self.runner.approve(issue.id, issue.revision, 2)
        self.assertEqual([self.runner.poll(2) for _ in range(3)], [2, 2, 0])
        self.assertEqual([task["state"] for task in self.runner.status()], ["needs_review"] * 2)

    def test_body_change_invalidates_approval(self):
        issue = self.source.read()["example/sample#1"]
        self.runner.approve(issue.id, issue.revision, 2)
        self.rows[1]["body"] = "Changed requirements"
        self.assertEqual(self.runner.poll(2), 0)
        task, = self.runner.status()
        self.assertEqual(task["reason"], "requirements_changed")

    def test_closed_issue_cannot_be_approved(self):
        self.rows[1]["state"] = "closed"
        issue = self.source.read()["example/sample#1"]
        with self.assertRaisesRegex(ValueError, "open issue"):
            self.runner.approve(issue.id, issue.revision, 2)

    def test_pull_requests_are_rejected(self):
        self.rows[1]["pull_request"] = {}
        with self.assertRaisesRegex(ValueError, "pull request"):
            self.source.read()

    def test_cross_repository_issue_is_rejected(self):
        self.rows[1]["repository_url"] = "https://api.github.com/repos/example/other"
        with self.assertRaisesRegex(ValueError, "identity"):
            self.source.read()

    def test_rejects_arbitrary_host_or_path(self):
        with self.assertRaises(ValueError):
            PublicGitHubIssues("https://example.com/owner/repo", [1])

    def test_failed_read_leaves_approved_task_unclaimed(self):
        issue = self.source.get("example/sample#1")
        self.runner.approve(issue.id, issue.revision, 2)

        def unavailable(url):
            raise OSError("Public GitHub API rate limit exhausted")

        self.source.fetch = unavailable
        with self.assertRaisesRegex(OSError, "rate limit"):
            self.runner.poll(2)
        task, = self.runner.status()
        self.assertEqual((task["state"], task["attempts"]), ("queued", 0))
