"""A Mission: one approved Issue that hands out child Issues and ends at a person's merge."""
import subprocess
from unittest.mock import patch

from fake_github import BODY, BOT, Crash
from fake_mission import CHILD, COMPLETE, MissionFixture, propose
from issue_stage.runner import __main__ as runner, claims, engine, labels, mission, workspace
from issue_stage.runner.journal import progress
from issue_stage.runner.records import parse, render

PLAN_HUMAN = dict(needs_human=True, reason="unclear", summary="edit")
AUTO = dict(needs_human=False, reason="safe", summary="edit")
PASS = dict(verdict="pass", needs_human=False, reason="fine", findings=[])
CHANGES = dict(verdict="changes", needs_human=False, reason="bug", findings=["src/item.py: fails on empty"])


class Case(MissionFixture):
    def records(self, kind, number=12):
        return [row for row in parse(self.hub.comments[number], BOT) if row["type"] == kind]

    def created(self, action):
        """Run action once, right after the next child Issue exists."""
        real, done = self.hub.after, []

        def after():
            real()
            if self.hub.writes[-1].endswith("/issues") and not done:
                done.append(True)
                action()
        self.hub.after = after


class Alone(Case):
    """The Mission's side only: its children wait until the test decides how they end."""
    def setUp(self):
        super().setUp()
        real = runner.discover
        mock = patch.object(runner, "discover", lambda ctx, project: {
            number: issue for number, issue in real(ctx, project).items()
            if "agent:delegated" not in labels.names(issue)})
        mock.start()
        self.addCleanup(mock.stop)


class Delegation(Alone):
    def test_mission_registers_a_child_and_waits(self):
        self.mission()
        self.hub.delegations = [propose()]
        self.assertEqual(self.cycle(12), "DELEGATED")
        self.assertEqual(self.hub.kinds(), ["mission-plan", "delegate"])
        self.assertEqual(self.children(), [13])
        child = self.hub.issues[13]
        self.assertEqual(self.hub.labels(13), {"agent:delegated"})
        self.assertEqual(labels.contract(child, self.policy)["files"], ["src/item.py"])
        [record] = self.records("child")
        self.assertEqual((record["key"], record["revision"]),
                         (mission.link(child)[1], labels.contract(child, self.policy)["revision"]))
        self.assertEqual(self.hub.stage(12), "working")
        self.assertIn("agent:auto-approved", self.hub.labels(12))
        self.assertEqual(self.hub.ref("refs/heads/issue-stage/12"), self.hub.ref("refs/heads/main"))
        task = self.hub.jobs[1][1]
        self.assertEqual((task["children"], task["feedback"], task["room"]), ([], [], 3))
        # A stopped child stays open, so the Mission has nothing to do but wait.
        self.hub.label(13, "human:stop")
        writes = len(self.hub.writes)
        self.assertEqual(self.cycle(12), "DELEGATED")
        self.assertEqual(len(self.hub.writes), writes)

    def test_next_child_is_chosen_after_the_last_one_closed(self):
        self.mission()
        self.hub.delegations = [propose(), propose()]
        self.cycle(12)
        self.land(13)
        self.assertEqual(self.cycle(12), "DELEGATED")
        self.assertEqual(self.children(), [13, 14])
        task = self.hub.jobs[-1][1]
        self.assertEqual(task["children"], [dict(number=13, title="Part", state="done")])
        self.assertEqual(task["room"], 2)

    def test_regular_issues_keep_their_prompts(self):
        self.hub.issue(7)
        self.assertEqual(self.settle(7), "DONE")
        mine = [(kind, task) for kind, task in self.hub.jobs if task]
        self.assertEqual([kind for kind, _ in mine], ["plan", "implement", "review"])
        self.assertTrue(all("mission" not in task for _, task in mine))

    def test_only_an_approver_can_make_a_mission(self):
        self.hub.issue(12)
        self.hub.label(12, "human:mission", actor=7, login="someone")
        self.assertEqual(self.settle(12), "BLOCKED")
        self.assertIn("human:mission", self.hub.said("blocked", 12)[0]["body"])
        self.assertEqual((self.children(), self.hub.jobs), ([], []))

    def test_project_must_allow_missions(self):
        del self.policy["max_children"]
        self.mission()
        self.assertEqual(self.settle(12), "BLOCKED")
        self.assertIn("max_children", self.hub.said("blocked", 12)[0]["body"])
        self.assertEqual((self.children(), self.hub.jobs), ([], []))

    def test_plan_can_wait_for_a_person(self):
        self.mission()
        self.hub.plans = [dict(needs_human=True, reason="changes the public API", summary="two parts")]
        self.assertEqual(self.settle(12), "PLANNED")
        self.assertEqual(self.children(), [])
        self.hub.delegations = [propose()]
        self.hub.label(12, "human:approved")
        self.assertEqual(self.cycle(12), "DELEGATED")
        self.assertNotIn("agent:auto-approved", self.hub.labels(12))

    def test_proposals_outside_the_grant_register_nothing(self):
        answers = (propose(dict(CHILD, files=["src/other.py"])), propose(dict(CHILD, files=["src/new.py"])),
                   propose(CHILD, CHILD, CHILD, CHILD), propose(CHILD, dict(CHILD, files=[])), None, {},
                   dict(complete=False, reason="x", children=[]), dict(complete=True, reason="x", children=[CHILD]))
        for number, answer in enumerate(answers, 20):
            self.hub.issues.clear()
            self.mission(number)
            self.hub.delegations = [answer]
            self.assertEqual(self.settle(number), "BLOCKED", answer)
            self.assertEqual(self.children(number), [], answer)
            self.assertEqual(self.records("child", number), [], answer)

    def test_complete_with_nothing_built_is_blocked(self):
        self.mission()
        self.assertEqual(self.settle(12), "BLOCKED")
        self.assertEqual(self.hub.pulls, {})

    def test_child_budget_ends_in_blocked_and_an_approver_renews_it(self):
        self.policy["max_children"] = 1
        self.mission()
        self.hub.delegations = [propose(), propose(), propose()]
        self.cycle(12)
        self.hub.issues[13].update(state="closed", state_reason="not_planned")
        self.assertEqual(self.settle(12), "BLOCKED")
        self.assertIn("한도", self.hub.said("blocked", 12)[-1]["body"])
        self.assertEqual(self.hub.jobs[-1][1]["children"], [dict(number=13, title="Part", state="abandoned")])
        self.assertEqual(self.children(), [13])
        self.hub.unlabel(12, "agent:blocked")
        self.assertEqual(self.cycle(12), "DELEGATED")
        self.assertEqual(self.children(), [13, 14])

    def test_branch_nobody_registered_is_foreign(self):
        self.hub.commit("issue-stage/12", {"src/item.py": "theirs\n"})
        self.mission()
        self.assertEqual(self.settle(12), "BLOCKED")
        self.assertEqual(self.children(), [])

    def test_nothing_is_registered_once_the_mission_is_withdrawn(self):
        """The answer comes back after a person changed their mind. The agent job itself saw nothing."""
        def replaced(number):
            self.hub.unlabel(number, "human:mission")
            self.hub.label(number, "human:mission", actor=7, login="someone")
        actions = (lambda n: self.hub.label(n, "human:stop"), lambda n: self.hub.unlabel(n, "human:ready"),
                   lambda n: self.hub.unlabel(n, "human:mission"), replaced,
                   lambda n: self.hub.rewrite(n, self.hub.issues[n]["body"] + " now"))
        for number, action in enumerate(actions, 20):
            self.hub.issues.clear()
            self.mission(number)

            def answer(task):
                action(number)
                return propose()
            self.hub.answer = answer
            self.assertEqual(self.cycle(number), "SETTLING")
            self.assertEqual((self.children(number), self.records("child", number)), ([], []))
            self.assertIsNone(self.hub.ref(f"refs/heads/issue-stage/{number}"))

    def test_every_child_needs_the_approval_that_still_stands(self):
        actions = (lambda n: self.hub.label(n, "human:stop"), lambda n: self.hub.unlabel(n, "human:ready"),
                   lambda n: self.hub.unlabel(n, "human:mission"), lambda n: self.hub.unlabel(n, "human:approved"),
                   lambda n: self.hub.rewrite(n, self.hub.issues[n]["body"].replace("item.py", "new.py")))
        for number, action in enumerate(actions, 20):
            self.hub.issues.clear()
            self.mission(number)
            self.hub.plans = [dict(needs_human=True, reason="unsure", summary="parts")]
            self.assertEqual(self.settle(number), "PLANNED")
            self.hub.label(number, "human:approved")
            self.hub.delegations = [propose(CHILD, CHILD, CHILD)]
            self.created(lambda: action(number))
            self.assertEqual(self.cycle(number), "SETTLING")
            self.assertEqual(self.children(number), [number + 1])
            self.assertEqual(len(self.records("child", number)), 1)

    def test_refused_creation_blocks_and_other_errors_do_not(self):
        real = self.hub.issue_route
        for number, code in enumerate((403, 404, 410, 422, 500), 20):
            self.hub.issues.clear()
            self.mission(number)
            self.hub.delegations = [propose()]

            def refuse(method, parts, query, payload):
                if method == "POST" and not parts:
                    self.hub.fail(code)
                return real(method, parts, query, payload)
            self.hub.issue_route = refuse
            self.assertEqual(self.cycle(number), "HOLD" if code == 500 else "BLOCKED")
            self.assertEqual([row["reason"] for row in self.records("blocked", number)],
                             [] if code == 500 else ["create"])
            self.assertEqual(self.children(number), [])

    def test_lowered_limit_does_not_refuse_a_finished_mission(self):
        self.mission()
        self.hub.delegations = [propose(CHILD, CHILD)]
        self.cycle(12)
        self.land(13)
        self.land(14, text="more\n")
        self.policy["max_children"] = 1
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        self.assertEqual([task["room"] for kind, task in self.hub.jobs if kind == "delegate"], [3, 0])

    def test_child_missing_from_the_list_is_awaited_before_it_is_ignored(self):
        self.mission()
        self.hub.delegations = [propose(), propose()]
        real = self.hub.issue_route

        def lagging(method, parts, query, payload):
            rows = real(method, parts, query, payload)
            return [row for row in rows if row["number"] != 13] if query.get("state") == "all" else rows
        self.hub.issue_route = lagging
        self.assertEqual(self.cycle(12), "SETTLING")
        self.hub.tick(engine.CHILD_SETTLE - 10)
        self.cycle(12)
        self.assertEqual((self.children(), self.hub.kinds()), ([13], ["mission-plan", "delegate"]))
        self.hub.tick(10)
        self.assertEqual(self.cycle(12), "DELEGATED")
        self.assertEqual(self.children(), [13, 14])

    def refuse_children(self, change):
        """Creating an Issue goes wrong in a way GitHub does not call a refusal."""
        real = self.hub.issue_route

        def route(method, parts, query, payload):
            return real(method, parts, query, change(payload) if method == "POST" and not parts else payload)
        self.hub.issue_route = route
        self.hub.answer = lambda task: propose()
        self.mission()

    def attempts(self, cycles=6):
        for _ in range(cycles):
            status = self.cycle(12)
            self.hub.tick(engine.CHILD_SETTLE + 1)
        return status, self.hub.kinds().count("delegate"), len(self.records("child"))

    def test_children_that_never_show_up_end_in_blocked(self):
        for name, change in (("unlabelled", lambda payload: dict(payload, labels=[])),
                             ("failing", lambda payload: self.hub.fail(500))):
            with self.subTest(name):
                self.doCleanups()
                self.setUp()
                self.refuse_children(change)
                self.assertEqual(self.attempts(), ("BLOCKED", 3, 3))
                self.assertEqual([row["reason"] for row in self.records("blocked")], ["create"])
                self.assertEqual(len(self.children()), 3 if name == "unlabelled" else 0)
                # Anyone may lift the block, but only an approver allows new attempts.
                self.hub.unlabel(12, "agent:blocked", actor=7, login="someone")
                self.assertEqual(self.attempts(2), ("BLOCKED", 3, 3))
                self.hub.unlabel(12, "agent:blocked")
                self.assertEqual(self.attempts(), ("BLOCKED", 6, 6))

    def test_children_are_found_whatever_second_the_list_starts_at(self):
        self.mission()
        self.hub.delegations = [propose(), propose()]
        self.cycle(12)
        # Written a moment before the child was recorded.
        self.hub.issues[13]["updated_at"] = self.records("plan")[0]["created"]
        self.hub.tick(engine.CHILD_SETTLE)
        self.assertEqual(self.cycle(12), "DELEGATED")
        self.assertEqual(self.children(), [13])

    def test_plan_of_a_regular_issue_does_not_cover_a_mission(self):
        self.hub.issue(12)
        self.hub.plans = [dict(needs_human=True, reason="unsure", summary="one change")]
        self.assertEqual(self.settle(12), "PLANNED")
        self.hub.label(12, "human:approved")
        self.hub.label(12, "human:mission")
        self.hub.plans = [dict(needs_human=True, reason="unsure", summary="two parts")]
        self.assertEqual(self.settle(12), "PLANNED")
        self.assertEqual(self.hub.kinds(), ["plan", "mission-plan"])
        self.assertIn("하위 Issue 최대 3개", self.hub.said("plan", 12)[-1]["body"])

    def test_only_issues_the_bot_created_and_recorded_are_children(self):
        self.mission()
        self.hub.delegations = [propose()]
        self.cycle(12)
        record = self.records("child")[0]
        forged = mission.render("12", record["key"], CHILD)[1]
        # A copy with a lower number would replace the real child if its author were not checked.
        self.hub.issue(11, forged, ready=False)
        self.hub.label(11, "agent:delegated")
        self.hub.issue(15, mission.render("12", "f" * 16, CHILD)[1], ready=False)
        self.hub.issues[15]["user"] = dict(login=BOT)
        self.hub.label(15, "agent:delegated")
        self.land(13)
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        self.assertEqual([row["number"] for row in self.hub.jobs[2][1]["children"]], [13])

    def test_finished_missions_drop_out_of_the_lookup(self):
        self.mission(12)
        self.hub.delegations = [propose()]
        self.cycle(12)
        self.land(13)
        self.hub.issues[12]["state"] = "closed"
        self.hub.tick(3600)
        self.mission(20)
        self.hub.paths.clear()
        self.hub.delegations = [propose(CHILD, CHILD), propose()]
        self.assertEqual(self.cycle(20), "DELEGATED")
        queries = [path for method, path in self.hub.paths if method == "GET" and "issues?state=all" in path]
        self.assertTrue(queries and all("&since=" in path for path in queries))
        self.assertEqual([row["number"] for row in self.hub("example/atlas/" + queries[-1].partition("/atlas/")[2])],
                         [21, 22])
        self.land(21, 20)
        self.land(22, 20, "more\n")
        self.assertEqual(self.cycle(20), "DELEGATED")
        self.assertEqual([row["number"] for row in self.hub.jobs[-1][1]["children"]], [21, 22])

    def test_a_mission_without_children_does_not_look_for_them(self):
        self.mission()
        self.assertEqual(self.settle(12), "BLOCKED")
        self.assertFalse([path for _, path in self.hub.paths if "issues?state=all" in path])

    def test_changing_the_mission_label_ends_a_running_job(self):
        self.mission()
        self.hub.delegations = [propose()]
        self.hub.on_job = lambda kind: kind == "delegate" and self.hub.unlabel(12, "human:mission")
        self.assertEqual(self.cycle(12), "HOLD")
        # The job was cut short before it could answer.
        self.assertEqual(len(self.hub.delegations), 1)
        self.assertEqual((self.children(), self.records("child")), ([], []))
        self.hub.issue(7)
        self.hub.on_job = lambda kind: kind == "implement" and self.hub.label(7, "human:mission")
        self.hub.issues[12]["state"] = "closed"
        self.assertEqual(self.cycle(7), "HOLD")
        self.assertEqual(self.hub.kinds()[-1], "implement")
        self.assertIsNone(self.hub.ref("refs/heads/issue-stage/7"))

    def test_branch_that_appears_before_ours_registers_no_child_twice(self):
        self.mission()
        self.hub.delegations = [propose(), propose()]
        real, raced = self.hub.before, []

        def before(what):
            if what.endswith("/git/refs") and not raced:
                raced.append(what)
                subprocess.run(["git", "--git-dir", self.hub.bare, "update-ref", "refs/heads/issue-stage/12",
                                self.hub.ref("refs/heads/main")], check=True)
            real(what)
        self.hub.before = before
        self.assertEqual(self.cycle(12), "SETTLING")
        self.assertTrue(raced)
        self.assertEqual((self.children(), self.records("child")), ([], []))
        self.assertEqual(self.cycle(12), "DELEGATED")
        self.assertEqual((self.children(), len(self.records("child"))), ([13], 1))

    def test_crash_between_record_and_issue_leaves_no_duplicate(self):
        for moment in ("before", "after"):
            with self.subTest(moment):
                self.doCleanups()
                self.setUp()
                self.mission()
                self.hub.answer = lambda task: propose()
                real = self.hub.before

                def before(what):
                    if what.endswith("/issues") and not self.hub.dead and self.hub.crash is None:
                        self.hub.crash = len(self.hub.writes) + 1, moment
                    real(what)
                self.hub.before = before
                with self.assertRaises(Crash):
                    self.cycle(12)
                self.hub.crash, self.hub.dead = (0, ""), False
                self.context = self.runner()
                self.hub.tick(claims.LEASE + 1)
                self.assertEqual(self.settle(12), "DELEGATED")
                self.assertEqual(self.children(), [13])
                self.assertEqual(len(self.records("child")), 2 if moment == "before" else 1)


class Completion(Alone):
    def setUp(self):
        super().setUp()
        self.mission()
        self.hub.delegations = [propose()]
        self.cycle(12)
        self.land(13)

    def test_finished_mission_waits_for_a_person_to_merge(self):
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        pull = self.hub.pulls[900]
        self.assertEqual((pull["ref"], pull["base"], pull["draft"]), ("issue-stage/12", "main", True))
        self.assertNotIn("agent:auto-merge", self.hub.labels(12))
        self.assertEqual(self.hub.kinds()[2], "delegate")
        self.assertEqual(sorted(self.hub.kinds()[3:6]), ["docs", "e2e", "ut"])
        self.assertEqual(self.hub.kinds()[6:], ["review"])
        self.hub.review("APPROVED", number=900)
        self.assertEqual(self.settle(12), "CHECKED")
        self.assertIsNone(pull["merged_at"])
        self.hub.pulls[900]["draft"] = False
        self.hub.merge(self.hub.pulls[900])
        self.assertEqual(self.cycle(12), "DONE")
        self.assertEqual(self.hub.issues[12]["state"], "closed")
        self.assertIsNone(self.hub.ref("refs/heads/issue-stage/12"))
        # Reopened: earlier children are history and the work starts on a new branch.
        self.hub.issues[12]["state"] = "open"
        self.hub.unlabel(12, "human:ready")
        self.hub.label(12, "human:ready")
        self.hub.delegations = [propose()]
        self.assertEqual(self.cycle(12), "DELEGATED")
        self.assertEqual(self.children(), [13, 14])
        self.assertEqual(self.hub.jobs[-1][1]["room"], 3)
        self.assertEqual(self.hub.ref("refs/heads/issue-stage/12"), self.hub.ref("refs/heads/main"))

    def test_a_person_may_push_to_the_mission_branch(self):
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        self.hub.commit("issue-stage/12", {"src/item.py": "by hand\n"})
        jobs = len(self.hub.jobs)
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        self.assertEqual(self.hub.kinds()[jobs], "delegate")
        self.assertIn("review", self.hub.kinds()[jobs:])

    def test_changes_outside_the_mission_scope_are_blocked(self):
        self.hub.commit("issue-stage/12", {"src/other.py": "y\n"})
        self.assertEqual(self.settle(12), "BLOCKED")
        self.assertIn("승인되지 않은 파일", self.hub.said("blocked", 12)[0]["body"])

    def test_requested_changes_become_a_child_once(self):
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        review = self.hub.review("CHANGES_REQUESTED", "handle zero", number=900)
        self.hub.delegations = [propose()]
        self.assertEqual(self.settle(12), "DELEGATED")
        self.assertEqual(self.hub.jobs[-1][1]["feedback"], ["handle zero"])
        self.assertEqual(self.records("child")[-1]["review"], review["id"])
        self.land(14, text="fixed\n")
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        self.assertEqual(self.children(), [13, 14])

    def feedback(self):
        return [task["feedback"] for kind, task in self.hub.jobs if kind == "delegate"]

    def test_abandoned_child_leaves_the_review_unanswered(self):
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        self.hub.review("CHANGES_REQUESTED", "handle zero", number=900)
        self.hub.delegations = [propose()]
        self.assertEqual(self.settle(12), "DELEGATED")
        self.hub.issues[14].update(state="closed", state_reason="not_planned")
        self.hub.delegations = [propose()]
        asked = len(self.feedback())
        self.assertEqual(self.settle(12), "DELEGATED")
        self.assertEqual(self.feedback()[asked:], [["handle zero"]])
        self.assertEqual(self.children(), [13, 14, 15])
        self.land(15, text="fixed\n")
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        self.assertEqual(self.feedback()[asked:], [["handle zero"], []])
        jobs = len(self.hub.jobs)
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        self.assertEqual(len(self.hub.jobs), jobs)

    def test_half_registered_batch_leaves_the_review_unanswered(self):
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        self.hub.review("CHANGES_REQUESTED", "handle zero and one", number=900)
        self.policy["max_children"] = 5
        self.hub.delegations = [propose(CHILD, CHILD)]

        def die():
            self.hub.dead = True
            raise Crash()
        self.created(die)
        with self.assertRaises(Crash):
            self.settle(12)
        self.hub.dead = False
        self.context = self.runner()
        self.hub.tick(claims.LEASE + 1)
        self.assertEqual(self.settle(12), "DELEGATED")
        self.assertEqual(self.children(), [13, 14])
        self.land(14, text="half\n")
        self.hub.delegations = [propose()]
        asked = len(self.feedback())
        self.assertEqual(self.settle(12), "DELEGATED")
        self.assertEqual(self.feedback()[asked:], [["handle zero and one"]])
        self.land(15, text="whole\n")
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        self.assertEqual(self.feedback()[asked:], [["handle zero and one"], []])
        self.assertEqual(self.children(), [13, 14, 15])

    def test_agent_findings_are_not_answered_by_calling_it_complete(self):
        self.hub.verdicts = [dict(verdict="changes", needs_human=False, reason="bug", findings=["src/item.py: empty"])]
        self.assertEqual(self.settle(12), "BLOCKED")
        self.assertIn("src/item.py: empty", self.hub.jobs[-1][1]["feedback"][0])
        self.assertEqual(self.records("blocked")[-1]["reason"], "delegation")
        self.assertEqual(self.children(), [13])

    def test_base_changes_are_merged_and_judged_again(self):
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        self.hub.commit("main", {"README.md": "new\n"})
        jobs = len(self.hub.jobs)
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        self.assertEqual(self.hub.kinds()[jobs], "delegate")
        self.assertEqual(self.hub.git("rev-list", "--merges", "--count", self.hub.ref("refs/heads/issue-stage/12")), "1")

    def test_conflict_with_the_base_waits_for_a_person(self):
        self.hub.commit("main", {"src/item.py": "elsewhere\n"})
        head = self.hub.ref("refs/heads/issue-stage/12")
        self.assertEqual(self.settle(12), "BLOCKED")
        self.assertEqual(self.records("blocked")[-1]["reason"], "mission_conflict")
        self.assertEqual(self.hub.ref("refs/heads/issue-stage/12"), head)

    def test_deleting_the_branch_of_a_closed_pull_starts_over(self):
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        self.hub.close(900)
        self.assertEqual(self.settle(12), "BLOCKED")
        self.assertEqual(self.records("blocked")[-1]["reason"], "pr_closed")
        subprocess.run(["git", "--git-dir", self.hub.bare, "update-ref", "-d", "refs/heads/issue-stage/12"], check=True)
        self.hub.unlabel(12, "agent:blocked")
        self.hub.delegations = [propose()]
        self.assertEqual(self.settle(12), "DELEGATED")
        self.land(14)
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        self.assertEqual(sorted(self.hub.pulls), [900, 901])


class Children(Case):
    def setUp(self):
        super().setUp()
        self.mission()
        self.hub.delegations = [propose(), propose()]
        self.cycle(12)

    def test_child_runs_in_issue_mode_on_the_mission_branch(self):
        self.assertEqual(self.cycle(13), "DONE")
        pull = self.hub.pulls[900]
        self.assertEqual((pull["ref"], pull["base"]), ("issue-stage/13", "issue-stage/12"))
        self.assertIsNotNone(pull["merged_at"])
        self.assertEqual(self.hub.issues[13]["state"], "closed")
        self.assertEqual(self.hub.labels(13), {"agent:delegated", "agent:done",
                                                "agent:auto-approved", "agent:auto-merge"})
        self.assertIn("change", self.hub.git("show", "origin/issue-stage/12:src/item.py"))
        self.assertNotIn("change", self.hub.git("show", "origin/main:src/item.py"))
        self.assertIsNone(self.hub.ref("refs/heads/issue-stage/13"))
        mine = [(kind, task) for kind, task in self.hub.jobs if kind.startswith("child")]
        self.assertEqual([kind for kind, _ in mine], ["child-plan", "child-review"])
        for _, task in mine:
            self.assertEqual(task["mission"], dict(title="Change 12", description=BODY))
        self.assertEqual(self.cycle(12), "DELEGATED")
        self.assertEqual(self.children(), [13, 14])

    def test_child_cannot_become_a_mission(self):
        self.hub.label(13, "human:mission")
        self.assertEqual(self.cycle(13), "DONE")
        self.assertEqual(self.hub.kinds().count("delegate"), 1)

    def test_child_asks_a_person_like_any_issue(self):
        self.hub.plans = [PLAN_HUMAN]
        self.assertEqual(self.settle(13), "PLANNED")
        self.hub.label(13, "human:approved", actor=7, login="someone")
        self.assertEqual(self.settle(13), "PLANNED")
        self.hub.unlabel(13, "human:approved", actor=7, login="someone")
        self.hub.label(13, "human:approved")
        self.assertEqual(self.settle(13), "DONE")

    def test_forged_children_never_run(self):
        real = self.hub.issues[13]
        self.hub.issue(50, real["body"], ready=False)
        self.hub.label(50, "agent:delegated")
        self.hub.issue(51, real["body"].replace(mission.link(real)[1], "f" * 16), ready=False)
        self.hub.issues[51]["user"] = dict(login=BOT)
        self.hub.label(51, "agent:delegated", actor=1, login=BOT, kind="Bot")
        self.hub.issue(52, real["body"].replace(":12:", ":99:"), ready=False)
        self.hub.issues[52]["user"] = dict(login=BOT)
        self.hub.label(52, "agent:delegated", actor=1, login=BOT, kind="Bot")
        self.assertEqual(self.cycle(13), "DONE")
        self.assertEqual(len(self.hub.pulls), 1)
        for number in (50, 51, 52):
            self.assertIsNone(self.hub.stage(number))
            self.assertEqual(self.hub.comments[number], [])

    def test_edited_child_stops(self):
        self.hub.rewrite(13, self.hub.issues[13]["body"].replace("Do the part", "Do much more"))
        self.assertEqual(self.settle(13), "BLOCKED")
        self.assertEqual((self.hub.pulls, self.hub.kinds()[2:]), ({}, []))
        self.assertEqual(self.cycle(12), "DELEGATED")

    def test_child_restored_in_the_web_editor_resumes(self):
        """The editor saves every line end as CRLF."""
        body = self.hub.issues[13]["body"]
        self.hub.rewrite(13, body.replace("Do the part", "Do much more").replace("\n", "\r\n"))
        self.assertEqual(self.settle(13), "BLOCKED")
        self.assertEqual([row["reason"] for row in self.records("blocked", 13)], ["child_changed"])
        self.hub.rewrite(13, body.replace("\n", "\r\n"))
        self.hub.unlabel(13, "agent:blocked")
        self.assertEqual(self.settle(13), "DONE")

    def test_pull_request_behind_its_branch_is_not_called_registration(self):
        """Only waiting for a child to appear is SETTLING. This is held, as for any Issue."""
        self.hub.verdicts = [dict(verdict="pass", needs_human=True, reason="unsure", findings=[])]
        self.assertEqual(self.settle(13), "NEEDS_REVIEW")
        real = self.hub.show

        def lagging(pull):
            row = real(pull)
            return dict(row, head=dict(row["head"], sha="0" * 40))
        self.hub.show = lagging
        self.assertEqual(self.cycle(13), "HOLD")

    def test_stopping_the_mission_stops_its_children(self):
        self.hub.label(12, "human:stop")
        jobs = len(self.hub.jobs)
        self.assertEqual(self.cycle(13), "SUSPENDED")
        self.assertEqual(len(self.hub.jobs), jobs)
        self.hub.unlabel(12, "human:stop")
        self.hub.unlabel(12, "human:ready")
        self.hub.label(12, "human:ready")
        self.assertEqual(self.settle(13), "DONE")
        self.assertEqual(self.children(), [13])

    def test_mission_stop_during_a_child_job_prevents_the_push(self):
        fired = []

        def during(kind):
            if kind == "implement" and not fired:
                fired.append(1)
                self.hub.label(12, "human:stop")
        self.hub.on_job = during
        self.cycle(13)
        self.assertEqual(fired, [1])
        self.assertIsNone(self.hub.ref("refs/heads/issue-stage/13"))

    def test_stopped_child_needs_an_approver(self):
        self.hub.label(13, "human:stop", actor=7, login="someone")
        self.assertEqual(self.cycle(13), "STOPPED")
        self.hub.unlabel(13, "human:stop", actor=7, login="someone")
        self.assertEqual(self.settle(13), "PLANNED")
        self.assertEqual(self.hub.pulls, {})
        self.hub.label(13, "human:approved")
        self.assertEqual(self.settle(13), "DONE")

    def test_withdrawn_mission_suspends_and_a_smaller_scope_blocks(self):
        self.hub.unlabel(12, "human:mission")
        self.assertEqual(self.cycle(13), "SUSPENDED")
        # Without its label the Mission is a regular Issue on a branch it did not write, which blocks it.
        self.assertEqual(self.hub.stage(12), "blocked")
        self.hub.label(12, "human:mission")
        self.hub.unlabel(12, "agent:blocked")
        self.hub.rewrite(12, BODY.replace("src/item.py", "src/new.py"))
        self.assertEqual(self.cycle(13), "SUSPENDED")
        self.hub.label(12, "human:approved")
        self.assertEqual(self.settle(13), "BLOCKED")
        self.assertEqual(self.hub.pulls, {})

    def test_blocked_child_holds_the_mission(self):
        self.hub.failing = {"ut"}
        self.assertEqual(self.settle(13), "BLOCKED")
        self.assertEqual(self.cycle(12), "DELEGATED")
        self.hub.failing = set()
        self.hub.unlabel(13, "agent:blocked")
        self.assertEqual(self.settle(13), "DONE")

    def restart(self):
        self.hub.unlabel(12, "human:ready")
        self.hub.label(12, "human:ready")

    def test_human_labels_on_a_child_change_nothing(self):
        self.hub.label(13, "human:ready")
        self.hub.label(13, "human:mission")
        self.assertEqual(self.cycle(13), "DONE")
        self.assertEqual(self.hub.pulls[900]["base"], "issue-stage/12")
        self.assertEqual(self.hub.kinds().count("delegate"), 1)
        self.assertNotIn("mission-plan", self.hub.kinds()[2:])

    def test_human_ready_does_not_replace_the_record(self):
        body = self.hub.issues[13]["body"].replace(mission.link(self.hub.issues[13])[1], "f" * 16)
        self.hub.issue(50, body)
        self.hub.label(50, "agent:delegated")
        self.hub.label(50, "human:approved")
        jobs = len(self.hub.jobs)
        self.hub.label(13, "human:stop")
        self.assertEqual(self.cycle(50), "RELEASED")
        self.assertEqual((len(self.hub.jobs), self.hub.comments[50]), (jobs, []))

    def only(self, number):
        real = runner.discover
        return lambda ctx, project: {n: issue for n, issue in real(ctx, project).items() if n == str(number)}

    def test_bot_issue_that_is_no_valid_child_never_runs(self):
        """Anyone with write access can edit the text and the labels. Nobody can edit the author."""
        edits = dict(kept=lambda body: body, removed=lambda body: body.partition("\n")[2], space=lambda body: " " + body,
                     malformed=lambda body: body.replace("child:12:", "child:12:x"), emptied=lambda body: "")
        cases = [(edit, labeled, False) for edit in edits for labeled in (True, False)
                 if (edit, labeled) != ("kept", True)]
        steered = {False: [("kept", False, True), ("removed", True, True)], True: [("removed", False, True)]}
        for started in (False, True):
            self.doCleanups()
            self.setUp()
            self.hub.commit("issue-stage/12", {"README.md": "from the Mission\n"})
            if started:
                # The dangerous moment is after the push and before the PR.
                with patch.object(engine.Task, "do_open_pr", side_effect=RuntimeError):
                    self.assertEqual(self.cycle(13), "HOLD")
            body = self.hub.issues[13]["body"]
            refs = [self.hub.ref(f"refs/heads/{name}") for name in ("main", "issue-stage/13")]
            self.assertEqual(bool(refs[1]), started)
            jobs = len(self.hub.jobs)
            # The Mission would go on without this child. Only the child matters here.
            with patch.object(runner, "discover", self.only(13)):
                # One child takes every damage in turn. Each one has to block it anew.
                for count, (edit, labeled, steering) in enumerate(cases + steered[started], 1):
                    with self.subTest(edit=edit, labeled=labeled, started=started, steering=steering):
                        self.hub.rewrite(13, edits[edit](body))
                        if not labeled:
                            self.hub.unlabel(13, "agent:delegated")
                        self.hub.tick(5)
                        people = ["human:ready"] + ["human:mission"] * steering
                        for name in people:
                            self.hub.label(13, name)
                        self.assertEqual(self.settle(13), "BLOCKED")
                        self.assertEqual([row["reason"] for row in self.records("blocked", 13)],
                                         ["child_changed"] * count)
                        self.assertEqual((len(self.hub.jobs), self.hub.pulls), (jobs, {}))
                        self.assertEqual([self.hub.ref(f"refs/heads/{name}") for name in ("main", "issue-stage/13")],
                                         refs)
                        self.hub.rewrite(13, body)
                        if not labeled:
                            self.hub.label(13, "agent:delegated")
                        for name in people:
                            self.hub.unlabel(13, name)
                        self.hub.unlabel(13, "agent:blocked")
                self.assertEqual(self.settle(13), "DONE")
            self.assertEqual([p["base"] for p in self.hub.pulls.values()], ["issue-stage/12"])
            self.assertEqual(self.hub.ref("refs/heads/main"), refs[0])

    def test_pull_request_that_changes_before_the_merge_is_not_merged(self):
        real = engine.Task.ci
        changes = dict(base=lambda pull: pull.update(base="release" if pull["ref"] == "issue-stage/7" else "main"),
                       head=lambda pull: self.hub.commit(pull["ref"], {"src/item.py": "late\n"}))
        for number, change in ((13, "base"), (7, "base"), (13, "head")):
            with self.subTest(number=number, change=change):
                self.doCleanups()
                self.setUp()
                self.hub.issue(7)
                self.hub.commit("release", {"README.md": "release\n"})
                main = self.hub.ref("refs/heads/main")

                def ci(task, f):
                    if task.number == str(number):
                        changes[change](self.hub.pulls[f.pr["number"]])
                    return real(task, f)
                with patch.object(engine.Task, "ci", ci), \
                        patch.object(runner, "discover", self.only(number)):
                    self.assertEqual(self.cycle(number), "SETTLING")
                self.assertFalse([what for what in self.hub.writes if what.startswith("PUT ")])
                self.assertEqual(self.hub.ref("refs/heads/main"), main)

    def test_marker_in_an_issue_a_person_wrote_means_nothing(self):
        self.hub.issue(50, self.hub.issues[13]["body"])
        self.assertEqual(self.settle(50), "DONE")
        self.assertEqual([p["base"] for p in self.hub.pulls.values() if p["ref"] == "issue-stage/50"], ["main"])

    def test_marker_that_names_a_pull_request_names_no_mission(self):
        self.assertEqual(self.cycle(13), "DONE")
        self.hub.issue(50, self.hub.issues[13]["body"].replace(":12:", ":900:"))
        self.hub.label(50, "agent:delegated")
        self.assertEqual(self.cycle(50), "RELEASED")
        self.assertEqual(self.hub.comments[50], [])

    def test_unreadable_mission_is_an_error_and_a_missing_one_is_not(self):
        real = self.hub.route
        for code, status in ((500, "HOLD"), (403, "HOLD"), (404, "RELEASED"), (410, "RELEASED")):
            def route(method, path, payload):
                if path == "example/atlas/issues/12":
                    self.hub.fail(code)
                return real(method, path, payload)
            self.hub.route = route
            self.assertEqual(self.cycle(13), status)
        self.assertEqual((self.hub.comments[13], self.hub.pulls), ([], {}))

    def test_touched_record_is_no_authority(self):
        [comment] = self.hub.said("child", 12)
        comment["updated_at"] = self.hub.stamp()
        self.assertEqual(self.cycle(13), "RELEASED")
        self.assertEqual((self.hub.pulls, self.hub.comments[13]), ({}, []))

    def test_every_part_of_the_mission_grant_is_needed(self):
        def replaced():
            self.hub.unlabel(12, "human:mission")
            self.hub.label(12, "human:mission", actor=7, login="someone")

        def reassigned():
            self.hub.unlabel(12, "human:ready")
            self.hub.label(12, "human:ready", actor=7, login="someone")
        actions = (lambda: self.hub.unlabel(12, "human:ready"), replaced, reassigned,
                   lambda: self.hub.issues[12].update(state="closed"), lambda: self.policy.pop("max_children"),
                   lambda: self.hub.rewrite(12, BODY + " now"), lambda: self.hub.rewrite(12, "no form"),
                   lambda: self.policy.update(auto_approve=False))
        for index, action in enumerate(actions):
            with self.subTest(index):
                self.doCleanups()
                self.setUp()
                action()
                self.assertEqual(self.cycle(13), "SUSPENDED")
                self.assertEqual((self.hub.pulls, self.hub.comments[13], self.hub.labels(13)),
                                 ({}, [], {"agent:delegated"}))

    def test_a_change_to_the_mission_ends_a_running_child_job(self):
        actions = (lambda: self.hub.label(12, "human:stop"), lambda: self.hub.unlabel(12, "human:ready"),
                   lambda: self.hub.unlabel(12, "human:mission"), lambda: self.hub.unlabel(12, "human:approved"),
                   lambda: self.hub.issues[12].update(state="closed"), lambda: self.hub.rewrite(12, BODY + " now"),
                   lambda: self.hub.unlabel(13, "agent:delegated"))
        for kind in ("child-plan", "implement", "child-review"):
            for index, action in enumerate(actions):
                with self.subTest(kind=kind, action=index):
                    self.doCleanups()
                    MissionFixture.setUp(self)
                    self.hub.plans = [PLAN_HUMAN]
                    self.mission()
                    self.hub.delegations = [propose()]
                    self.settle(12)
                    self.hub.label(12, "human:approved")
                    self.assertEqual(self.cycle(12), "DELEGATED")
                    self.hub.on_job = lambda job: job == kind and action()
                    self.assertEqual(self.cycle(13), "HOLD")
                    self.assertEqual(self.hub.kinds()[-1], kind)
                    left = dict(plan=self.records("plan", 13), review=self.hub.said("review", 900))
                    self.assertEqual(left["review"], [])
                    self.assertEqual(bool(left["plan"]), kind != "child-plan")

    def test_nothing_is_written_when_the_mission_stops_after_the_job(self):
        """The guard may have looked just before the stop. The step looks again before it writes."""
        for kind in ("child-plan", "child-review"):
            with self.subTest(kind):
                self.doCleanups()
                self.setUp()
                real = workspace.Workspace.ask

                def ask(tool, name, data):
                    answer = real(tool, name, data)
                    if name == kind:
                        self.hub.label(12, "human:stop")
                    return answer
                with patch.object(workspace.Workspace, "ask", ask):
                    self.assertEqual(self.cycle(13), "SETTLING")
                self.assertEqual(bool(self.records("plan", 13)), kind != "child-plan")
                self.assertEqual(self.hub.said("review", 900), [])

    def test_child_that_loses_its_link_after_the_job_writes_nothing(self):
        """human:ready would make it a regular Issue, which this work was not approved as."""
        self.hub.label(13, "human:ready")
        real = workspace.Workspace.ask

        def ask(tool, name, data):
            answer = real(tool, name, data)
            if name == "child-plan":
                self.hub.unlabel(13, "agent:delegated")
            return answer
        with patch.object(workspace.Workspace, "ask", ask):
            self.assertEqual(self.cycle(13), "SETTLING")
        self.assertEqual((self.records("plan", 13), self.hub.pulls), ([], {}))

    def test_mission_stop_before_the_merge_prevents_it(self):
        real = self.hub.before

        def before(what):
            real(what)
            if what == "ready":
                self.hub.label(12, "human:stop")
        self.hub.before = before
        self.assertEqual(self.cycle(13), "SUSPENDED")
        self.assertIsNone(self.hub.pulls[900]["merged_at"])
        self.assertEqual(self.hub.issues[13]["state"], "open")

    def test_unsettled_registration_neither_runs_nor_releases_a_child(self):
        self.hub.plans = [PLAN_HUMAN]
        self.assertEqual(self.settle(13), "PLANNED")
        record = dict(self.records("child")[0], key="e" * 16)
        for key in ("id", "created", "text"):
            del record[key]
        self.hub("example/atlas/issues/12/comments", dict(body=render(record, "next")))
        self.hub.label(13, "human:approved")
        jobs, writes = len(self.hub.jobs), len(self.hub.writes)
        self.assertEqual(self.cycle(13), "SETTLING")
        self.assertEqual((len(self.hub.jobs), len(self.hub.writes)), (jobs, writes))
        self.hub.tick(engine.CHILD_SETTLE)
        self.assertEqual(self.cycle(13), "DONE")

    def test_new_mission_text_is_judged_again(self):
        self.hub.verdicts = [dict(verdict="pass", needs_human=True, reason="unsure", findings=[])]
        self.assertEqual(self.settle(13), "NEEDS_REVIEW")
        self.hub.rewrite(12, BODY.replace("Fix item", "Fix item without new dependencies"))
        self.restart()
        self.hub.tick()
        self.assertEqual(self.settle(13), "DONE")
        mine = [(kind, task["mission"]["description"]) for kind, task in self.hub.jobs if kind.startswith("child")]
        self.assertEqual([kind for kind, _ in mine], ["child-plan", "child-review"] * 2)
        self.assertEqual({text for _, text in mine[2:]}, {self.hub.issues[12]["body"]})

    def test_suspended_child_survives_the_loss_of_the_mission_branch(self):
        self.hub.plans = [PLAN_HUMAN]
        self.assertEqual(self.settle(13), "PLANNED")
        self.hub.issues[12]["state"] = "closed"
        real = self.hub.route

        def route(method, path, payload):
            if path == "example/atlas/git/ref/heads/issue-stage/12":
                self.hub.fail(404)
            return real(method, path, payload)
        self.hub.route = route
        self.assertEqual(self.cycle(13), "SUSPENDED")
        self.assertEqual(self.hub.labels(13), {"agent:delegated"})

    def test_children_share_a_branch_and_a_person_merges_the_whole(self):
        self.hub.issue(20, BODY.replace("- src/item.py", "- src/item.py\n- src/new.py"))
        self.hub.label(20, "human:mission")
        self.hub.issues[12]["state"] = "closed"
        self.hub.delegations = [propose(CHILD, dict(CHILD, files=["src/new.py"]))]
        self.hub.edit = lambda n: {"src/item.py" if self.hub.jobs[-1][1]["files"] == ["src/item.py"] else "src/new.py":
                                   f"change {n}\n"}
        self.assertEqual(self.cycle(20), "DELEGATED")
        self.assertEqual(self.children(20), [21, 22])
        self.assertEqual(self.settle(22), "DONE")
        self.assertEqual(self.settle(20), "NEEDS_REVIEW")
        self.assertEqual([self.hub.issues[n]["state"] for n in (13, 21, 22)], ["open", "closed", "closed"])
        self.hub.git("fetch", "-q", "origin")
        changed = self.hub.git("diff", "--name-only", "origin/main...origin/issue-stage/20").split()
        self.assertEqual(changed, ["src/item.py", "src/new.py"])
        self.assertEqual({p["base"] for p in self.hub.pulls.values()}, {"issue-stage/20", "main"})
        self.assertEqual([p["ref"] for p in self.hub.pulls.values() if not p["merged_at"]], ["issue-stage/20"])

    def test_progress_names_the_mission(self):
        self.context = self.runner(self.root / "logs")
        self.hub.issue(7)
        self.cycle(13)
        [row] = progress(self.root / "logs")
        self.assertEqual(row["issues"]["example/atlas#13"]["parent"], 12)
        self.assertNotIn("parent", row["issues"]["example/atlas#7"])


class Repair(Case):
    def setUp(self):
        super().setUp()
        self.mission()
        self.hub.delegations = [propose(), COMPLETE, propose(), COMPLETE]

    def asked(self):
        return [task["feedback"] for kind, task in self.hub.jobs if kind == "delegate"]

    def abandon(self, number):
        self.hub.issues[number].update(state="closed", state_reason="not_planned")
        self.hub.touch(number)

    def test_review_findings_become_a_child(self):
        self.hub.verdicts = [PASS, CHANGES]
        self.assertEqual(self.settle(12, limit=40), "NEEDS_REVIEW")
        self.assertEqual(self.children(), [13, 14])
        self.assertEqual(self.asked(), [[], [], [self.hub.said("review", 901)[0]["body"].partition("\n")[2]], []])
        self.assertEqual(self.hub.said("blocked", 12), [])

    def test_reviewer_change_request_becomes_a_child_once(self):
        self.assertEqual(self.settle(12, limit=40), "NEEDS_REVIEW")
        self.hub.review("CHANGES_REQUESTED", body="handle None", number=901)
        self.assertEqual(self.settle(12, limit=40), "NEEDS_REVIEW")
        self.assertEqual(self.children(), [13, 14])
        self.assertEqual(self.asked()[2:], [["handle None"], []])
        self.assertNotIn("rework", self.hub.kinds())

    def test_failed_integration_checks_become_a_child(self):
        self.cycle(12)
        self.assertEqual(self.cycle(13), "DONE")
        self.hub.failing = {"ut"}
        self.assertEqual(self.cycle(12), "DELEGATED")
        self.hub.failing = set()
        self.assertEqual(self.children(), [13, 14])
        self.assertEqual(self.asked()[2], ["통합 검사 실패: ut"])
        self.assertEqual(self.hub.said("blocked", 12), [])
        self.assertEqual(self.settle(12, limit=40), "NEEDS_REVIEW")

    def test_complete_is_no_answer_to_feedback(self):
        self.hub.delegations = [propose(), COMPLETE, COMPLETE]
        self.hub.verdicts = [PASS, CHANGES]
        self.assertEqual(self.settle(12, limit=40), "BLOCKED")
        self.assertEqual(self.children(), [13])

    def test_moving_base_is_merged_and_a_conflict_waits_for_a_person(self):
        self.hub.delegations = [propose()]
        self.cycle(12)
        self.cycle(13)
        self.hub.commit("main", {"README.md": "moved\n"})
        self.assertEqual(self.settle(12, limit=40), "NEEDS_REVIEW")
        self.hub.git("fetch", "-q", "origin")
        self.hub.git("merge-base", "--is-ancestor", "origin/main", "origin/issue-stage/12")
        self.hub.commit("main", {"src/item.py": "theirs\n"})
        self.assertEqual(self.settle(12), "BLOCKED")
        self.assertIn("충돌", self.hub.said("blocked", 12)[0]["body"])
        self.assertNotIn("rework", self.hub.kinds())
        self.hub.git("fetch", "-q", "origin")
        self.hub.git("checkout", "-q", "--detach", "origin/issue-stage/12")
        self.hub.git("merge", "-q", "-X", "ours", "-m", "resolve by hand", "origin/main")
        self.hub.git("push", "-q", "origin", "HEAD:refs/heads/issue-stage/12")
        self.hub.unlabel(12, "agent:blocked")
        self.assertEqual(self.settle(12, limit=40), "NEEDS_REVIEW")

    def test_failed_recheck_and_a_new_request_reach_the_agent_together(self):
        self.assertEqual(self.settle(12, limit=40), "NEEDS_REVIEW")
        self.hub.review("APPROVED", number=901)
        self.hub.failing = {"ut", "docs"}
        self.assertEqual(self.cycle(12), "DELEGATED")
        self.hub.failing = set()
        head = self.hub.ref("refs/heads/issue-stage/12")
        [record] = self.records("checks")
        self.assertEqual((record["head"], record["failed"]), (head, ["ut", "docs"]))
        self.assertEqual(self.hub.statuses[head][0]["state"], "failure")
        # Giving up on the repair leaves the head as broken as it was.
        self.hub.review("CHANGES_REQUESTED", body="handle None", number=901)
        self.abandon(14)
        self.hub.delegations = [propose()]
        self.assertEqual(self.cycle(12), "DELEGATED")
        self.assertEqual(self.asked()[2:], [["통합 검사 실패: ut, docs"], ["handle None", "통합 검사 실패: ut, docs"]])
        self.assertEqual(self.settle(12, limit=40), "NEEDS_REVIEW")
        self.assertEqual((self.asked()[4:], self.children()), ([[]], [13, 14, 15]))

    def test_repairs_are_bounded_and_a_push_leaves_the_failure_behind(self):
        self.policy["max_children"] = 2
        self.hub.delegations = [propose(), COMPLETE, propose(), propose()]
        self.cycle(12)
        self.assertEqual(self.cycle(13), "DONE")
        self.hub.failing = {"ut"}
        self.assertEqual(self.cycle(12), "DELEGATED")
        self.abandon(14)
        self.assertEqual(self.settle(12), "BLOCKED")
        self.assertEqual([row["reason"] for row in self.records("blocked")], ["children"])
        self.assertEqual((self.asked()[2:], self.children()), ([["통합 검사 실패: ut"]] * 2, [13, 14]))
        self.hub.failing = set()
        self.hub.commit("issue-stage/12", {"src/item.py": "by hand\n"})
        self.hub.unlabel(12, "agent:blocked")
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        self.assertEqual(self.asked()[4:], [[]])

    def test_lifting_the_block_checks_the_same_head_again(self):
        self.hub.delegations = [propose()]
        self.assertEqual(self.settle(12, limit=40), "NEEDS_REVIEW")
        head = self.hub.ref("refs/heads/issue-stage/12")
        self.hub.review("APPROVED", number=901)
        self.hub.failing = {"ut"}
        self.assertEqual(self.settle(12), "BLOCKED")
        # Without the approval only the failure itself can ask for another check.
        self.hub.review("DISMISSED", number=901)
        self.hub.unlabel(12, "agent:blocked")
        self.assertEqual(self.settle(12), "BLOCKED")
        self.assertEqual([row["head"] for row in self.records("checks")], [head, head])
        self.assertEqual(self.asked()[2:], [["통합 검사 실패: ut"]] * 2)
        self.hub.failing = set()
        self.hub.unlabel(12, "agent:blocked")
        jobs = len(self.hub.jobs)
        self.assertEqual(self.settle(12), "NEEDS_REVIEW")
        self.assertEqual(sorted(self.hub.kinds()[jobs:]), ["docs", "e2e", "ut"])
        self.assertEqual((self.hub.ref("refs/heads/issue-stage/12"), self.children()), (head, [13]))
