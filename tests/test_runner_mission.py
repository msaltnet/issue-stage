"""A Mission: one approved Issue that hands out child Issues and ends at a person's merge."""
import subprocess

from fake_github import BOT, Crash
from fake_mission import CHILD, MissionFixture, propose
from issue_stage.runner import claims, engine, labels, mission
from issue_stage.runner.records import parse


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


class Delegation(Case):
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
        queries = [path for method, path in self.hub.paths if method == "GET" and "agent%3Adelegated" in path]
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
        self.assertFalse([path for _, path in self.hub.paths if "agent%3Adelegated" in path])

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


class Completion(Case):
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
