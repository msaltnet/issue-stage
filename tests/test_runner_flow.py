"""One Issue from assignment to merge, with every branch a person or an agent can choose."""
from unittest.mock import patch

from fake_github import BODY, BOT, Fixture
from issue_stage.runner import engine

SETTLE = engine.CI_SETTLE

PLAN_HUMAN = dict(needs_human=True, reason="touches permissions", summary="edit")
REVIEW_HUMAN = dict(verdict="pass", needs_human=True, reason="look at the screen", findings=[])
REVIEW_CHANGES = dict(verdict="changes", needs_human=False, reason="bug", findings=["src/item.py: fails on empty"])


class Flow(Fixture):
    def setUp(self):
        super().setUp()
        self.hub.issue(7)

    def head(self):
        return self.hub.ref("refs/heads/issue-stage/7")

    def test_delegated_task_is_merged_without_a_person(self):
        self.assertEqual(self.cycle(), "DONE")
        self.assertEqual(self.hub.labels(), {"human:ready", "agent:done", "agent:auto-approved", "agent:auto-merge"})
        self.assertEqual(self.hub.issues[7]["state"], "closed")
        self.assertIsNone(self.head())
        self.assertIn("change", self.hub.git("show", "origin/main:src/item.py"))
        self.assertEqual(self.hub.kinds()[0], "plan")
        self.assertEqual(sorted(self.hub.kinds()[2:5]), ["docs", "e2e", "ut"])
        self.assertEqual(self.hub.kinds()[5:], ["review"])
        self.assertIn("+change", self.hub.jobs[-1][1]["diff"])

    def test_plan_waits_for_approval_when_the_agent_asks(self):
        self.hub.plans = [PLAN_HUMAN]
        self.assertEqual(self.settle(), "PLANNED")
        self.assertEqual(self.hub.stage(), "planned")
        self.assertNotIn("agent:auto-approved", self.hub.labels())
        self.assertIn("touches permissions", self.hub.comments[7][0]["body"])
        self.assertEqual(self.hub.kinds(), ["plan"])
        self.assertEqual(self.cycle(), "PLANNED")
        self.assertEqual(self.hub.kinds(), ["plan"])
        self.hub.label(7, "human:approved")
        self.assertEqual(self.cycle(), "DONE")
        self.assertNotIn("agent:auto-approved", self.hub.labels())

    def test_unusable_answers_ask_a_person(self):
        for answer in (None, {}, dict(needs_human="no", reason="x"), dict(needs_human=False)):
            self.hub.issue(8)
            self.hub.issues.pop(7, None)
            self.hub.plans = [answer]
            self.assertEqual(self.settle(8), "PLANNED", answer)
        self.assertFalse(self.hub.pulls)

    def test_unusable_reviews_ask_a_person(self):
        for answer in (None, dict(verdict="great", needs_human=False, reason="x", findings=[]),
                       dict(verdict="pass", needs_human=0, reason="x", findings=[]),
                       dict(verdict="changes", needs_human=False, reason="x", findings=[])):
            self.hub.issues.clear()
            self.hub.issue(20 + len(self.hub.pulls))
            number = max(self.hub.issues)
            self.hub.verdicts = [answer]
            self.assertEqual(self.settle(number), "NEEDS_REVIEW", answer)

    def test_person_reviews_and_merges(self):
        self.hub.verdicts = [REVIEW_HUMAN]
        self.assertEqual(self.settle(), "NEEDS_REVIEW")
        self.assertEqual(self.hub.stage(), "needs-review")
        head = self.head()
        self.assertEqual(self.hub.statuses[head][0]["state"], "pending")
        self.hub.review("APPROVED", login="someone-else")
        self.assertEqual(self.settle(), "NEEDS_REVIEW")
        self.hub.review("APPROVED")
        count = len(self.hub.jobs)
        self.assertEqual(self.settle(), "CHECKED")
        self.assertEqual(sorted(self.hub.kinds()[count:]), ["docs", "e2e", "ut"])
        self.assertEqual(self.hub.statuses[head][0]["state"], "success")
        self.assertNotIn("agent:auto-merge", self.hub.labels())
        self.assertEqual(self.settle(), "CHECKED")
        self.hub.merge(self.hub.pulls[900])
        self.assertEqual(self.cycle(), "DONE")
        self.assertEqual(self.hub.issues[7]["state"], "closed")

    def test_withdrawn_approval_returns_to_review(self):
        self.hub.verdicts = [REVIEW_HUMAN]
        self.settle()
        review = self.hub.review("APPROVED")
        self.assertEqual(self.settle(), "CHECKED")
        review["state"] = "DISMISSED"
        self.assertEqual(self.settle(), "NEEDS_REVIEW")
        self.assertEqual(self.hub.statuses[self.head()][0]["state"], "pending")

    def test_human_change_request_is_reworked_and_reviewed_by_a_person_again(self):
        self.hub.verdicts = [REVIEW_HUMAN]
        self.settle()
        review = self.hub.review("CHANGES_REQUESTED", "handle zero")
        self.hub.inline[review["id"]] = [dict(path="src/item.py", line=2, body="this line")]
        old = self.head()
        self.assertEqual(self.settle(), "NEEDS_REVIEW")
        self.assertNotEqual(self.head(), old)
        task = next(task for kind, task in self.hub.jobs if kind == "rework")
        self.assertEqual(task["feedback"], ["handle zero", "src/item.py:2 this line"])
        self.assertNotIn("agent:auto-merge", self.hub.labels())
        self.assertEqual(len(self.hub.pulls), 1)
        self.hub.review("APPROVED")
        self.assertEqual(self.settle(), "CHECKED")

    def test_agent_findings_are_reworked_within_the_budget(self):
        self.hub.verdicts = [REVIEW_CHANGES]
        self.assertEqual(self.cycle(), "DONE")
        self.assertIn("rework", self.hub.kinds())
        self.assertIn("fails on empty", str(next(t for k, t in self.hub.jobs if k == "rework")["feedback"]))
        self.assertEqual(self.hub.kinds().count("review"), 2)

    def test_budget_ends_in_blocked_and_an_approver_can_renew_it(self):
        self.hub.verdicts = [REVIEW_CHANGES] * 4
        self.assertEqual(self.settle(), "BLOCKED")
        self.assertEqual(self.hub.stage(), "blocked")
        self.assertEqual(len(self.hub.said("start")), 2)
        self.assertIn("시도 한도", self.hub.said("blocked")[-1]["body"])
        self.hub.unlabel(7, "agent:blocked", actor=1, login="visitor")
        self.assertEqual(self.settle(), "BLOCKED")
        self.assertEqual(len(self.hub.said("start")), 2)
        self.hub.unlabel(7, "agent:blocked")
        self.assertEqual(self.settle(), "BLOCKED")
        self.assertEqual(len(self.hub.said("start")), 4)
        self.hub.unlabel(7, "agent:blocked")
        self.assertEqual(self.settle(), "DONE")

    def test_failed_check_blocks_before_push_and_resumes_on_github_alone(self):
        self.hub.failing = {"e2e"}
        self.assertEqual(self.settle(), "BLOCKED")
        self.assertIsNone(self.head())
        self.assertEqual(self.hub.kinds().count("implement"), 1)
        self.assertIn("E2E FAIL".lower(), self.hub.said("blocked")[0]["body"].lower())
        self.assertNotIn(self.hub.token, str(self.hub.comments))
        self.hub.failing = set()
        self.hub.unlabel(7, "agent:blocked")
        self.assertEqual(self.settle(), "DONE")

    def test_body_edit_needs_a_new_plan_and_keeps_the_pr(self):
        self.hub.verdicts = [REVIEW_HUMAN, REVIEW_HUMAN]
        self.settle()
        self.hub.rewrite(7, BODY + "\n- AC-2: Also zero")
        self.assertEqual(self.settle(), "PLANNED")
        self.assertNotIn("agent:auto-approved", self.hub.labels())
        self.hub.label(7, "human:approved")
        self.assertEqual(self.settle(), "NEEDS_REVIEW")
        self.assertEqual(len(self.hub.pulls), 1)
        self.assertEqual(self.hub.kinds().count("rework"), 1)

    def test_settings_can_require_people(self):
        self.policy.update(auto_approve=False, auto_merge=False)
        self.assertEqual(self.settle(), "PLANNED")
        self.assertEqual(self.hub.kinds(), [])
        self.hub.label(7, "human:approved")
        self.assertEqual(self.settle(), "NEEDS_REVIEW")
        self.assertEqual(self.hub.pulls[900]["state"], "open")

    def test_stop_pauses_and_a_new_assignment_resumes(self):
        for name in ("human:stop", "agent:stop", "Human:Stop"):
            self.hub.issues.clear()
            number = 30 + len(self.hub.pulls)
            self.hub.issue(number)
            self.hub.verdicts = [REVIEW_HUMAN]
            self.settle(number)
            self.hub.label(number, name)
            self.assertEqual(self.settle(number), "STOPPED", name)
            self.assertFalse({n for n in self.hub.labels(number) if n.startswith("agent:")} - {"agent:stop"})
            self.hub.unlabel(number, name)
            self.assertEqual(self.settle(number), "PLANNED")
            self.hub.unlabel(number, "human:ready")
            self.hub.label(number, "human:ready")
            self.assertEqual(self.settle(number), "NEEDS_REVIEW")
            self.assertEqual(self.hub.kinds().count("implement"), len(self.hub.pulls))

    def test_unassigned_issue_loses_stage_labels(self):
        self.hub.verdicts = [REVIEW_HUMAN]
        self.settle()
        self.hub.unlabel(7, "human:ready")
        for _ in range(12):
            self.cycle()
        self.assertEqual(self.hub.labels(), set())

    def test_untouched_labels_and_idle_cycles(self):
        self.hub.plans = [PLAN_HUMAN]
        self.hub.label(7, "bug", login="visitor")
        self.settle()
        count = len(self.hub.writes)
        self.assertEqual(self.cycle(), "PLANNED")
        self.assertEqual(len(self.hub.writes), count)
        self.hub.label(7, "human:approved")
        self.cycle()
        self.assertLessEqual({"bug", "human:ready", "human:approved"}, self.hub.labels())
        self.assertFalse([p for m, p in self.hub.paths if m == "DELETE" and "human" in p])
        self.assertFalse([e for e in self.hub.events[7] if e["actor"]["login"] == BOT
                          and e["label"]["name"].startswith("human:")])


class BaseChanges(Fixture):
    def setUp(self):
        super().setUp()
        self.hub.issue(7)
        self.hub.verdicts = [REVIEW_HUMAN] * 5
        self.settle()
        self.head = self.hub.ref("refs/heads/issue-stage/7")

    def test_new_base_restarts_every_review(self):
        self.hub.review("APPROVED")
        self.assertEqual(self.settle(), "CHECKED")
        self.hub.commit("main", {"src/other.py": "new\n"})
        count = len(self.hub.jobs)
        self.assertEqual(self.settle(), "NEEDS_REVIEW")
        head = self.hub.ref("refs/heads/issue-stage/7")
        self.assertNotEqual(head, self.head)
        self.assertEqual(self.hub.git("show", head + ":src/other.py"), "new")
        self.assertEqual(sorted(self.hub.kinds()[count:]), ["docs", "e2e", "review", "ut"])
        self.assertEqual(self.hub.statuses[head][0]["state"], "pending")
        self.assertEqual(len(self.hub.said("plan")), 1)
        self.assertEqual(len(self.hub.said("start")), 1)

    def test_conflict_is_reworked_with_markers(self):
        self.hub.commit("main", {"src/item.py": "one\ntheirs\nthree\n"})
        self.hub.edit = lambda n: {"src/item.py": "one\nboth\nthree\n"}
        self.assertEqual(self.settle(), "NEEDS_REVIEW")
        self.assertEqual([t["conflicts"] for k, t in self.hub.jobs if k == "rework"], [["src/item.py"]])
        self.assertEqual(self.hub.git("show", self.hub.ref("refs/heads/issue-stage/7") + ":src/item.py"), "one\nboth\nthree")

    def test_unresolved_markers_are_never_pushed(self):
        self.hub.commit("main", {"src/item.py": "one\ntheirs\nthree\n"})
        self.hub.edit = lambda n: {"src/item.py": "<<<<<<< HEAD\nx\n>>>>>>> y\n"}
        self.assertEqual(self.settle(), "BLOCKED")
        self.assertEqual(self.hub.ref("refs/heads/issue-stage/7"), self.head)

    def test_foreign_commits(self):
        self.hub.commit("issue-stage/7", {"src/item.py": "someone\n"})
        self.assertEqual(self.settle(), "NEEDS_REVIEW")
        self.assertEqual(self.hub.kinds().count("review"), 2)
        self.hub.commit("issue-stage/7", {"src/other.py": "out of scope\n"})
        self.assertEqual(self.settle(), "BLOCKED")
        self.assertIn("승인되지 않은 파일", self.hub.said("blocked")[-1]["body"])

    def test_closed_pr_waits_for_a_person(self):
        self.hub.close(900)
        self.assertEqual(self.settle(), "BLOCKED")
        self.hub.git("push", "-q", "origin", ":refs/heads/issue-stage/7")
        self.hub.unlabel(7, "agent:blocked")
        self.assertEqual(self.settle(), "NEEDS_REVIEW")
        self.assertEqual(self.hub.pulls[901]["state"], "open")


class Closed(Fixture):
    """Closing the PR is a person saying no."""
    def rejected(self, delete=False):
        self.hub.close(900)
        if delete:
            self.hub.git("push", "-q", "origin", ":refs/heads/issue-stage/7")
        self.assertEqual(self.settle(), "BLOCKED")
        self.assertEqual(list(self.hub.pulls), [900])
        self.assertIn("PR", self.hub.said("blocked")[-1]["body"])

    def test_after_a_rework(self):
        for first in (REVIEW_HUMAN, REVIEW_CHANGES):
            with self.subTest(first["verdict"]):
                self.doCleanups()
                self.setUp()
                self.hub.issue(7)
                self.hub.verdicts = [first, REVIEW_HUMAN]
                self.settle()
                if first is REVIEW_HUMAN:
                    self.hub.review("CHANGES_REQUESTED", "wrong approach")
                    self.settle()
                self.assertIn("rework", self.hub.kinds())
                self.rejected()
                # The rejected branch is still there, so removing the label is not enough.
                self.hub.unlabel(7, "agent:blocked")
                self.assertEqual(self.settle(), "BLOCKED")

    def test_with_the_branch_deleted(self):
        self.hub.issue(7)
        self.hub.verdicts = [REVIEW_HUMAN]
        self.settle()
        self.rejected(delete=True)
        self.hub.unlabel(7, "agent:blocked")
        self.assertEqual(self.settle(), "DONE")
        self.assertEqual(self.hub.pulls[900]["merged_at"], None)

    def test_new_assignment_starts_over(self):
        self.hub.issue(7)
        self.hub.verdicts = [REVIEW_HUMAN]
        self.settle()
        self.hub.unlabel(7, "human:ready")
        self.hub.close(900)
        self.hub.git("push", "-q", "origin", ":refs/heads/issue-stage/7")
        self.hub.label(7, "human:ready")
        self.assertEqual(self.settle(), "DONE")


class Merge(Fixture):
    def setUp(self):
        super().setUp()
        self.hub.issue(7)

    def test_ci_failure_and_refusal_ask_a_person(self):
        for number, change in enumerate((
                lambda: self.hub.checks.append(dict(status="completed", conclusion="failure")),
                lambda: (self.hub.checks.clear(), setattr(self.hub, "mergeable", "refused"), self.hub.tick(1000)),
                ), 40):
            self.hub.issues.clear()
            self.hub.issue(number)
            change()
            self.settle(number)
            self.hub.tick(1000)
            self.assertEqual(self.settle(number), "NEEDS_REVIEW")
            self.assertNotIn("agent:auto-merge", self.hub.labels(number))
        self.assertFalse([p for p in self.hub.pulls.values() if p["merged_at"]])

    def test_pending_ci_and_unknown_state_wait(self):
        self.hub.checks = [dict(status="in_progress", conclusion=None)]
        self.assertEqual(self.settle(limit=3), "SETTLING")
        self.assertEqual(self.hub.stage(), "checked")
        self.hub.checks = [dict(status="completed", conclusion="success")]
        self.hub.mergeable = "unknown"
        self.assertEqual(self.settle(limit=3), "SETTLING")
        self.hub.mergeable = "clean"
        self.assertEqual(self.cycle(), "DONE")

    def test_protection_gets_time_to_register_checks(self):
        self.hub.mergeable = "blocked"
        self.assertEqual(self.settle(limit=3), "SETTLING")
        self.hub.tick(700)
        self.assertEqual(self.settle(), "NEEDS_REVIEW")
        self.assertIn("브랜치 보호", self.hub.comments[900][-1]["body"])

    def test_human_objection_stops_the_merge(self):
        self.hub.checks = [dict(status="in_progress", conclusion=None)]
        self.settle(limit=2)
        self.hub.review("CHANGES_REQUESTED")
        self.hub.checks = []
        self.assertEqual(self.settle(), "NEEDS_REVIEW")
        self.assertIsNone(self.hub.pulls[900]["merged_at"])

    def test_ci_that_skips_drafts_gets_time_to_start(self):
        with patch.object(engine, "CI_SETTLE", SETTLE):
            self.hub.checks = [dict(status="completed", conclusion="skipped")]
            self.assertEqual(self.cycle(), "SETTLING")
            self.assertFalse(self.hub.pulls[900]["draft"])
            self.hub.tick(SETTLE / 2)
            self.assertEqual(self.cycle(), "SETTLING")
            self.hub.checks = [dict(status="in_progress", conclusion=None)]
            self.hub.tick(SETTLE)
            self.assertEqual(self.cycle(), "SETTLING")
            self.assertIsNone(self.hub.pulls[900]["merged_at"])
            self.hub.checks = [dict(status="completed", conclusion="success")]
            self.assertEqual(self.cycle(), "DONE")

    def test_issue_text_cannot_close_other_issues(self):
        self.hub.issues[7]["title"] = "Fix #12 crash"
        self.assertEqual(self.cycle(), "DONE")
        self.assertNotIn("#12", self.hub.pulls[900]["title"] + str(self.hub.merged))
        self.assertIn("commit_title", self.hub.merged)

    def test_unreadable_amount_of_checks_asks_a_person(self):
        self.hub.checks = [dict(status="completed", conclusion="success")]
        self.hub.total = 101
        self.assertEqual(self.settle(), "NEEDS_REVIEW")

    def test_objection_from_anyone_stops_the_merge(self):
        self.hub.checks = [dict(status="in_progress", conclusion=None)]
        self.settle(limit=2)
        review = self.hub.review("CHANGES_REQUESTED", login="teammate")
        self.hub.review("COMMENTED", login="teammate")
        self.hub.checks = []
        self.assertEqual(self.settle(), "NEEDS_REVIEW")
        self.assertIsNone(self.hub.pulls[900]["merged_at"])
        self.assertNotIn("agent:auto-merge", self.hub.labels())
        # Only the configured reviewer can order a rework.
        self.assertNotIn("rework", self.hub.kinds())
        review["state"] = "DISMISSED"
        self.assertEqual(self.cycle(), "DONE")

    def test_base_moving_before_the_merge_is_reviewed_again(self):
        self.hub.checks = [dict(status="in_progress", conclusion=None)]
        self.settle(limit=2)
        self.hub.commit("main", {"src/other.py": "new\n"})
        self.hub.checks = []
        self.assertEqual(self.cycle(), "DONE")
        self.assertEqual(self.hub.kinds().count("review"), 2)

    def test_label_forgery_grants_nothing(self):
        self.hub.plans = [PLAN_HUMAN]
        self.settle()
        for name in ("agent:auto-approved", "agent:auto-merge", "agent:checked", "agent:working", "agent:done"):
            self.hub.label(7, name, actor=1, login="visitor")
            self.assertEqual(self.settle(), "PLANNED")
            self.assertEqual(self.hub.labels(), {"human:ready", "agent:planned"})
        self.assertFalse(self.hub.pulls)


class Order(Fixture):
    def test_blocked_by_waits_for_completion(self):
        self.hub.issue(6, ready=False)
        self.hub.issue(7)
        self.hub.blocked[7] = [6]
        self.assertEqual(self.settle(), "WAITING")
        self.assertEqual(self.hub.stage(), "waiting")
        self.assertEqual(self.hub.jobs, [])
        self.hub.issues[6].update(state="closed", state_reason="completed")
        self.assertEqual(self.cycle(), "DONE")

    def test_chain_runs_in_order(self):
        for number, blockers in ((5, [6]), (6, [7]), (7, [])):
            self.hub.issue(number)
            self.hub.blocked[number] = blockers
        for _ in range(4):
            self.cycle()
        order = [int(p["ref"].split("/")[1]) for p in self.hub.pulls.values()]
        self.assertEqual(order, [7, 6, 5])
        self.assertTrue(all(p["merged_at"] for p in self.hub.pulls.values()))

    def test_impossible_orders_ask_a_person(self):
        self.hub.issue(6, ready=False)
        self.hub.issue(7)
        self.hub.blocked[7] = [6]
        self.hub.issues[6].update(state="closed", state_reason="not_planned")
        self.assertEqual(self.settle(), "BLOCKED")
        self.hub.issues[6].update(state="open", state_reason=None)
        self.hub.blocked[6] = [7]
        self.hub.unlabel(7, "agent:blocked")
        self.assertEqual(self.settle(), "BLOCKED")
        self.hub.blocked[6] = []
        self.hub.unlabel(7, "agent:blocked")
        self.assertEqual(self.settle(), "WAITING")

    def test_unreadable_relation_never_starts(self):
        self.hub.issue(7)
        other = dict(number=1, state="open", repository_url="https://api/repos/private/other")
        self.hub.blocked[7] = [other]
        self.assertEqual(self.cycle(), "HOLD")
        self.assertEqual(self.hub.jobs, [])
        self.assertEqual(self.hub.labels(), {"human:ready"})

    def test_blocker_added_before_the_merge(self):
        self.hub.issue(6, ready=False)
        self.hub.issue(7)
        self.hub.checks = [dict(status="in_progress", conclusion=None)]
        self.settle(limit=2)
        self.hub.checks = []
        self.hub.blocked[7] = [6]
        self.assertEqual(self.settle(), "WAITING")
        self.assertIsNone(self.hub.pulls[900]["merged_at"])

    def test_old_server_has_no_relations(self):
        self.hub.version = "3.18.2"
        self.hub.issue(7)
        self.assertEqual(self.cycle(), "DONE")
        self.assertFalse([p for _, p in self.hub.paths if "dependencies" in p])

    def test_observation_never_writes(self):
        self.cfg["runner"]["publish"] = False
        self.context = self.runner()
        self.hub.issue(7)
        self.assertEqual(self.cycle(), "PENDING")
        self.assertEqual(self.hub.writes + self.hub.jobs, [])
        self.cfg["runner"].update(publish=True, paused=True)
        self.context = self.runner()
        self.cycle()
        self.assertEqual(self.hub.writes + self.hub.jobs, [])
