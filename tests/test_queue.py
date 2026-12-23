from copy import deepcopy
import unittest

from issue_stage import queue
from issue_stage.snapshot import InvalidSnapshot


class Queue(unittest.TestCase):
    def setUp(self):
        repo = dict(full_name=queue.REPO)
        self.pr = dict(number=22, state="open", draft=True,
                       head=dict(sha="a" * 40, ref="example", repo=repo),
                       base=dict(sha="b" * 40, ref="main", repo=repo))
        self.runs = [dict(path=f".github/workflows/{name}.yml", event="pull_request",
                          head_sha="a" * 40, head_branch="example", head_repository=repo,
                          pull_requests=[dict(number=22, base=dict(sha="b" * 40), head=dict(sha="a" * 40))], id=i, run_attempt=1,
                          status="completed", conclusion="success")
                     for i, name in enumerate(queue.WORKFLOWS, 1)]

    def get(self, path):
        if path.startswith("pulls?"):
            return [self.pr]
        return dict(workflow_runs=self.runs, total_count=len(self.runs))

    def test_ci_success_is_only_review(self):
        result = queue.readback(self.get)
        self.assertFalse(result["approval_evaluated"])
        self.assertEqual(result["pulls"][0]["decision"], "REVIEW")
        self.assertIn("/actions/runs/1/attempts/1", result["pulls"][0]["checks"]["quality"]["url"])

    def test_changed_attempt_is_not_current(self):
        def changed(path):
            result = deepcopy(self.get(path))
            self.runs[0]["run_attempt"] += 1
            return result
        with self.assertRaises(InvalidSnapshot):
            queue.readback(changed)

    def test_wrong_incomplete_and_duplicate_checks_hold(self):
        for change in (dict(head_sha="b" * 40), dict(pull_requests=[]), dict(conclusion="failure"),
                       dict(status="queued")):
            original = self.runs[0]
            self.runs[0] = dict(original, **change)
            self.assertEqual(queue.readback(self.get)["pulls"][0]["decision"], "HOLD")
            self.runs[0] = original
        self.runs.append(self.runs[0])
        self.assertEqual(queue.readback(self.get)["pulls"][0]["decision"], "HOLD")
        self.runs = self.runs[1:-1]
        self.assertEqual(queue.readback(self.get)["pulls"][0]["decision"], "HOLD")

    def test_moved_base_holds(self):
        self.pr["base"]["sha"] = "c" * 40
        self.assertEqual(queue.readback(self.get)["pulls"][0]["decision"], "HOLD")

    def test_missing_base_cannot_match_missing_ci_base(self):
        self.pr["base"]["sha"] = None
        for run in self.runs:
            run["pull_requests"][0]["base"]["sha"] = None
        with self.assertRaises(InvalidSnapshot):
            queue.readback(self.get)
