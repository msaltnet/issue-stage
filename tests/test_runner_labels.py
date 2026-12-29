"""Who may start work, and what makes an earlier decision stop counting."""
import json
from pathlib import Path

from fake_github import BODY, DIRECTOR, Fixture
from issue_stage.runner import config


class Authority(Fixture):
    def waits(self, number=7):
        self.assertEqual(self.settle(number), "PLANNED")
        self.assertNotIn("implement", self.hub.kinds())

    def test_ready_by_anyone_else_waits_for_an_approver(self):
        for number, who in ((7, dict(actor=1, login="visitor")), (8, dict(login="issue-stage-bot")), (9, dict(kind="Bot"))):
            self.hub.issues.clear()
            self.hub.issue(number, **who)
            self.waits(number)
            self.assertEqual(self.hub.jobs, [])
        self.hub.label(9, "human:approved", actor=1, login="visitor")
        self.waits(9)
        self.hub.unlabel(9, "human:approved")
        self.hub.label(9, "human:approved")
        self.assertEqual(self.settle(9), "DONE")

    def test_approval_before_the_plan_does_not_count(self):
        self.policy["auto_approve"] = False
        self.hub.issue(7)
        self.hub.label(7, "human:approved")
        self.waits()
        self.hub.unlabel(7, "human:approved")
        self.hub.label(7, "human:approved")
        self.assertEqual(self.settle(), "NEEDS_REVIEW" if not self.policy["auto_merge"] else "DONE")

    def test_text_changed_after_ready_is_not_delegated(self):
        self.hub.issue(7)
        self.hub.rewrite(7, BODY + " and more")
        self.waits()
        self.assertEqual(self.hub.jobs, [])
        self.hub.issue(8)
        self.hub.events[8].append(dict(id=self.hub.next(), event="renamed", created_at=self.hub.stamp()))
        self.waits(8)

    def test_unknown_edit_time_is_not_delegated(self):
        self.hub.issue(7)
        self.hub.graphql = lambda *a: dict(repository=dict(issue=None))
        self.waits()

    def test_edited_plan_is_replaced(self):
        self.policy["auto_approve"] = False
        self.hub.issue(7)
        self.waits()
        self.hub.comments[7][0]["updated_at"] = self.hub.stamp()
        self.hub.label(7, "human:approved")
        self.waits()
        self.assertEqual(len(self.hub.said("plan")), 2)

    def test_human_approval_survives_a_base_change(self):
        self.policy["auto_approve"] = False
        numbers = 7, 8, 9
        for number in numbers:
            self.hub.issue(number)
            self.assertEqual(self.settle(number), "PLANNED")
        self.hub.edit = lambda n: {"src/item.py": f"one\nchange {n}\nthree\n"}
        for number in numbers:
            self.hub.label(number, "human:approved")
        for _ in range(4):
            self.cycle()
            self.hub.tick(30)
        for number in numbers:
            self.assertEqual(self.hub.issues[number]["state"], "closed")
            self.assertEqual(len(self.hub.said("plan", number)), 1)
        # The later ones started on a base their approver had not seen, and say so.
        self.assertNotIn("계획 이후", self.hub.said("start", 7)[0]["body"])
        self.assertIn("계획 이후", self.hub.said("start", 9)[0]["body"])

    def test_waiting_plan_is_not_repeated_for_every_base_commit(self):
        self.hub.plans = [dict(needs_human=True, reason="unclear", summary="s")]
        self.hub.issue(7)
        self.waits()
        self.hub.commit("main", {"src/other.py": "new\n"})
        self.waits()
        self.assertEqual(self.hub.kinds(), ["plan"])
        self.assertEqual(len(self.hub.said("plan")), 1)

    def test_automatic_approval_is_judged_again_on_a_new_base(self):
        self.hub.issue(7)
        self.hub.plans = [dict(needs_human=False, reason="safe", summary="s"),
                          dict(needs_human=True, reason="changed", summary="s")]
        self.hub.on_job = lambda kind: len(self.hub.jobs) == 1 and self.hub.commit("main", {"src/other.py": "new\n"})
        self.waits()
        self.assertEqual(self.hub.kinds(), ["plan", "plan"])
        self.assertNotIn("agent:auto-approved", self.hub.labels())

    def test_approval_does_not_survive_an_edit_with_a_base_change(self):
        self.policy["auto_approve"] = False
        self.hub.issue(7)
        self.waits()
        self.hub.label(7, "human:approved")
        self.hub.commit("main", {"src/other.py": "new\n"})
        self.hub.rewrite(7, BODY + " and more")
        self.waits()

    def test_reassignment_cannot_reuse_an_approval(self):
        self.policy["auto_approve"] = False
        self.hub.issue(7)
        self.waits()
        self.hub.label(7, "human:approved")
        self.hub.unlabel(7, "human:ready")
        self.hub.label(7, "human:ready")
        self.waits()

    def test_policy_change_needs_a_new_plan_but_keeps_the_pr(self):
        self.hub.issue(7)
        self.hub.verdicts = [dict(verdict="pass", needs_human=True, reason="x", findings=[])] * 2
        self.settle()
        self.policy["max_attempts"] = 3
        self.context = self.runner()
        self.assertEqual(self.settle(), "NEEDS_REVIEW")
        self.assertEqual(len(self.hub.said("plan")), 2)
        self.assertEqual(len(self.hub.pulls), 1)
        self.assertEqual(self.hub.kinds().count("implement"), 1)

    def test_scope_and_form(self):
        bad = [BODY.replace("src/item.py", path) for path in ("../item.py", "src/other.py", "src/*", "tests/test.py")]
        bad += ["", None, BODY.replace("AC-1", "AC-2"), BODY.replace("## Goal\nFix item\n", ""), BODY + "\n## Goal\nagain"]
        for number, body in enumerate(bad, 60):
            self.hub.issues.clear()
            self.hub.issue(number, body)
            self.assertEqual(self.settle(number), "BLOCKED", body)
            self.assertIn("양식", self.hub.said("blocked", number)[0]["body"])
        self.assertEqual(self.hub.jobs, [])
        self.hub.issue(80, "")
        self.settle(80)
        self.hub.rewrite(80, BODY)
        self.hub.unlabel(80, "agent:blocked")
        self.hub.unlabel(80, "human:ready")
        self.hub.label(80, "human:ready")
        self.assertEqual(self.settle(80), "DONE")

    def test_retired_labels_do_not_start_work(self):
        self.hub.issue(7, ready=False)
        self.hub.label(7, "agent:ready")
        self.hub.label(7, "agent:approved")
        self.assertIsNone(self.cycle())
        self.assertEqual(self.hub.writes, [])

    def test_labels_deleted_from_the_repository_leave_no_event(self):
        self.hub.issue(7)
        for name in ("agent:stop", "human:approved"):
            self.hub.label(7, name)
            self.hub.issues[7]["labels"] = [row for row in self.hub.issues[7]["labels"] if row["name"] != name]
        # The stop came after human:ready, so an approver has to ask again.
        self.waits()
        self.hub.unlabel(7, "human:ready")
        self.hub.label(7, "human:ready")
        self.assertEqual(self.settle(), "DONE")

    def test_label_without_history_is_not_an_approval(self):
        self.policy["auto_approve"] = False
        self.hub.issue(7)
        self.waits()
        self.hub.issues[7]["labels"].append(dict(name="human:approved"))
        self.assertEqual(self.cycle(), "HOLD")
        self.assertFalse(self.hub.said("start"))

    def test_changes_outside_the_scope_never_reach_the_branch(self):
        self.hub.issue(7)
        self.hub.edit = lambda n: {"src/other.py": "x"}
        self.assertEqual(self.settle(), "BLOCKED")
        self.assertIsNone(self.hub.ref("refs/heads/issue-stage/7"))

    def test_documented_setup_and_issue(self):
        guide = Path("docs/label-approval.md").read_text()
        body = guide.split("```markdown\n")[1].split("```")[0]
        snippet = guide.split("```json\n")[1].split("```")[0]
        raw = json.loads(Path("deploy/ghes/runner.example.json").read_text())
        raw["projects"][0].pop("approvals")
        raw["projects"][0].update(json.loads("{" + snippet + "}"))
        path = self.root / "runner.json"
        path.write_text(json.dumps(raw))
        self.policy.clear()
        self.policy.update(config.load(path)["projects"][0]["label_approval"], approver_ids=[DIRECTOR])
        self.hub.issue(7, body)
        self.assertEqual(self.settle(), "DONE")
