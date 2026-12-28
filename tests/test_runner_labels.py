"""Label-driven authorization against a synthetic GHES event stream."""
import json
from pathlib import Path
import unittest

import test_runner as fixture
from issue_stage.runner import config
from issue_stage.snapshot import InvalidSnapshot


class Enterprise(fixture.Enterprise):
    def __init__(self):
        super().__init__()
        self.issue.update(body="## Goal\nFix item\n## Scope\n- src/item.py\n"
                         "## Acceptance Criteria\n- AC-1: Empty list works", labels=[])
        self.events = []
        self.label("agent:ready")

    def label(self, name="agent:approved", actor=42, remove=False):
        if remove:
            self.issue["labels"].remove(dict(name=name))
        else:
            self.issue["labels"].append(dict(name=name))
        i = len(self.events) + 1
        self.events.append(dict(id=i, event="unlabeled" if remove else "labeled", label=dict(name=name),
                                actor=dict(id=actor, login="director", type="User"),
                                created_at=f"2026-01-01T00:00:{2*i:02d}Z"))

    def __call__(self, path, payload=None):
        if path.split("?")[0].endswith("/events"):
            return self.events
        if payload and path.endswith("/comments"):
            stamp = f"2026-01-01T00:00:{2*len(self.events)+1:02d}Z"
            payload = dict(payload, created_at=stamp, updated_at=stamp)
        return super().__call__(path, payload)


class LabelRunner(unittest.TestCase):
    cycle = fixture.Runner.cycle

    def setUp(self):
        fixture.Runner.setUp(self)
        self.api = Enterprise()
        self.project.pop("approvals")
        self.project["label_approval"] = dict(approver_ids=[42], allowed_files=["src/item.py"],
                                              max_attempts=2)

    def approve(self):
        self.assertEqual(self.cycle(), "PLANNED")
        self.api.label()

    def test_full_flow_without_per_issue_config(self):
        self.cfg["runner"]["publish"] = False
        self.assertEqual(self.cycle(), "PENDING")
        self.assertFalse(self.api.comments)
        self.cfg["runner"]["publish"] = True
        self.assertEqual(self.cycle(), "PLANNED")
        self.assertEqual(self.cycle(), "PENDING")
        self.assertEqual(len(self.api.comments), 1)
        self.assertIn(fixture.BASE, self.api.comments[0]["body"])
        self.api.label()
        self.cfg["runner"]["publish"] = False
        self.assertEqual(self.cycle(), "DRY_RUN")
        self.work.implement.assert_not_called()
        self.cfg["runner"]["publish"] = True
        for expected in ("PUSH", "PR", "STATUS", "COMMENT", "PUBLISHED", "REVIEW"):
            self.assertEqual(self.cycle(), expected)
        self.assertFalse(any("&since=" in p for p in self.api.paths))
        self.work.push.assert_called_once()

    def test_missing_plan_or_untrusted_actor(self):
        self.api.label()
        self.assertEqual(self.cycle(), "HOLD")
        self.api.label(remove=True)
        self.assertEqual(self.cycle(), "PLANNED")
        self.api.label(actor=1)
        self.assertEqual(self.cycle(), "HOLD")
        self.api.events[-1]["actor"].update(id=42, login="issue-stage-bot")
        self.assertEqual(self.cycle(), "HOLD")
        self.api.events.pop()
        self.assertEqual(self.cycle(), "HOLD")
        self.work.implement.assert_not_called()

    def test_revision_base_and_scope(self):
        original = self.api.issue["body"]
        for bad in ("../item.py", "src/other.py", "src/*", "tests/test.py"):
            self.api.issue["body"] = original.replace("src/item.py", bad)
            self.assertEqual(self.cycle(), "HOLD")
        self.api.issue["body"] = original
        self.approve()
        self.api.issue["title"] = "changed"
        self.assertEqual(self.cycle(), "HOLD")
        self.api.issue["title"] = "Change"
        self.api.base.update(sha=fixture.SECOND)
        self.assertEqual(self.cycle(), "HOLD")
        self.work.implement.assert_not_called()

    def test_stop_requires_new_approval(self):
        self.approve()
        self.api.label("agent:stop")
        self.assertEqual(self.cycle(), "STOPPED")
        self.api.label("agent:stop", remove=True)
        self.assertEqual(self.cycle(), "HOLD")
        self.api.label(remove=True)
        self.approve()
        self.assertEqual(self.cycle(), "PUSH")

    def test_revoked_during_checks(self):
        self.approve()
        def revoke(gate):
            if gate == "ut":
                self.api.label(remove=True)
        self.work.check.side_effect = revoke
        self.assertEqual(self.cycle(), "HOLD")
        self.work.push.assert_not_called()

    def test_no_duplicate_on_uncertain_plan_post(self):
        self.api.lose = "issues/7/comments"
        self.assertEqual(self.cycle(), "HOLD")
        self.assertEqual(self.cycle(), "PENDING")
        self.api.comments.clear()
        self.assertEqual(self.cycle(), "HOLD")
        self.assertFalse(self.api.comments)

    def test_old_or_edited_plan(self):
        self.approve()
        self.api.events[-1]["created_at"] = self.api.comments[0]["created_at"]
        self.assertEqual(self.cycle(), "HOLD")
        self.api.events[-1]["created_at"] = "2026-01-01T00:01:00Z"
        self.api.comments[0]["updated_at"] = "2026-01-01T00:00:59Z"
        self.assertEqual(self.cycle(), "HOLD")
        self.work.implement.assert_not_called()

    def test_container_guard_detects_stop(self):
        self.approve()
        def during_work(*args):
            self.api.label("agent:stop")
            guard = fixture.engine.Workspace.call_args.args[-1]
            guard()
            self.fail("stop ignored")
        self.work.implement.side_effect = during_work
        self.assertEqual(self.cycle(), "HOLD")
        self.work.implement.assert_called_once()
        self.work.push.assert_not_called()
        self.assertEqual(self.cycle(), "STOPPED")

    def test_documented_setup_and_issue(self):
        guide = Path("docs/label-approval.md").read_text()
        self.api.issue["body"] = guide.split("```markdown\n")[1].split("```")[0]
        snippet = guide.split("```json\n")[1].split("```")[0]
        self.project.update(json.loads("{" + snippet + "}"))
        path = self.root / "runner.json"
        path.write_text(json.dumps(self.cfg))
        self.cfg = config.load(path)
        self.assertEqual(self.cycle(), "PLANNED")
        self.api.label(actor=12345)
        self.assertEqual(self.cycle(), "PUSH")

    def test_reassignment_cannot_reuse_previous_grant(self):
        self.approve()
        self.api.label("agent:ready", remove=True)
        self.api.label("agent:ready")
        self.assertEqual(self.cycle(), "HOLD")
        self.work.implement.assert_not_called()

    def test_config_rejects_mixed_authority(self):
        path = self.root / "runner.json"
        path.write_text(json.dumps(self.cfg))
        self.assertEqual(config.load(path), self.cfg)
        self.project["approvals"] = {"7": self.approval}
        path.write_text(json.dumps(self.cfg))
        with self.assertRaises(InvalidSnapshot):
            config.load(path)
