"""A Mission survives dying and competing runners without ever registering a child twice."""
from concurrent.futures import ThreadPoolExecutor

from fake_github import Crash
from fake_mission import COMPLETE, MissionFixture, propose
from issue_stage.runner import claims
from issue_stage.runner.__main__ import poll

SHARDS = 4


def stateless(wanted):
    """An agent that answers from what it is shown, so asking it again changes nothing."""
    return lambda task: COMPLETE if sum(row["state"] == "done" for row in task["children"]) >= wanted else propose()


class MissionSweep(MissionFixture):
    """Kill the process right before and right after every write a Mission makes of its own."""
    shard = 0

    def start(self):
        self.mission()
        self.hub.answer = stateless(1)

    def drive(self):
        """A person finishes each child by hand before the runner looks, so only the Mission's writes are swept."""
        for _ in range(12):
            for number in self.children():
                if self.hub.issues[number]["state"] == "open":
                    self.land(number, text=f"built {number}\n")
            status = self.cycle(12)
            if status == "NEEDS_REVIEW":
                return status
            self.hub.tick(30)
        return status

    def test_every_write(self):
        self.start()
        self.assertEqual(self.drive(), "NEEDS_REVIEW")
        total = len(self.hub.writes)
        self.assertGreater(total, 15)
        for index in range(self.shard + 1, total + 1, SHARDS):
            for moment in ("before", "after"):
                with self.subTest(write=index, moment=moment):
                    self.doCleanups()
                    self.setUp()
                    self.start()
                    main = self.hub.ref("refs/heads/main")
                    self.hub.crash = index, moment
                    with self.assertRaises(Crash):
                        self.drive()
                    self.hub.crash, self.hub.dead = None, False
                    self.context = self.runner()
                    self.hub.tick(claims.LEASE + 1)
                    self.assertEqual(self.drive(), "NEEDS_REVIEW")
                    self.assertEqual(len(self.children()), 1)
                    self.assertEqual([pull["base"] for pull in self.hub.pulls.values()], ["main"])
                    self.assertEqual(self.hub.ref("refs/heads/main"), main)
                    self.assertEqual(self.hub.said("blocked", 12), [])


class MissionSweep1(MissionSweep):
    shard = 1


class MissionSweep2(MissionSweep):
    shard = 2


class MissionSweep3(MissionSweep):
    shard = 3


class MissionRecovery(MissionFixture):
    def setUp(self):
        super().setUp()
        self.mission()
        self.hub.answer = stateless(1)

    def die(self, kind):
        def stop(current):
            if current == kind:
                self.hub.dead = True
                raise Crash()
        self.hub.on_job = stop
        with self.assertRaises(Crash):
            self.cycle(12)
        self.hub.on_job = lambda kind: None
        self.hub.dead = False
        self.context = self.runner()

    def test_runner_dying_while_asking_registers_one_child(self):
        self.die("delegate")
        self.assertEqual(self.cycle(12), "BUSY")
        self.hub.tick(claims.LEASE + 1)
        self.assertEqual(self.settle(12, limit=40), "NEEDS_REVIEW")
        self.assertEqual(len(self.children()), 1)

    def test_step_that_keeps_killing_runners_is_blocked(self):
        for _ in range(3):
            self.die("delegate")
            self.hub.tick(claims.LEASE + 1)
        self.assertEqual(self.settle(12), "BLOCKED")
        self.assertEqual(self.children(), [])

    def test_runner_dying_inside_a_child_costs_one_attempt(self):
        self.cycle(12)
        self.die("implement")
        self.hub.tick(claims.LEASE + 1)
        self.assertEqual(self.settle(12, limit=40), "NEEDS_REVIEW")
        self.assertEqual(len(self.children()), 1)
        self.assertEqual(len(self.hub.said("start", 13)), 2)

    def fail_and_die(self):
        """The head is marked as failed, but the record that names the failed checks never appears."""
        real = self.hub.after

        def after():
            real()
            if "/statuses/" in self.hub.writes[-1]:
                self.hub.dead = True
                raise Crash()
        self.hub.failing = {"ut"}
        self.hub.after = after
        with self.assertRaises(Crash):
            self.cycle(12)
        self.hub.after = real
        self.hub.dead = False
        self.context = self.runner()

    def test_runner_dying_before_recording_failed_checks_checks_again(self):
        """Once before anything passed on this head, once after it had passed and waited for its reviewer."""
        for passed in (False, True):
            with self.subTest(passed=passed):
                self.doCleanups()
                self.setUp()
                self.hub.answer = lambda task: propose() if task["feedback"] or not task["children"] else COMPLETE
                self.cycle(12)
                self.land(13)
                if passed:
                    self.assertEqual(self.settle(12), "NEEDS_REVIEW")
                    self.hub.review("APPROVED", number=900)
                self.fail_and_die()
                if passed:
                    # Without the approval only the failure itself can ask for another check.
                    self.hub.review("DISMISSED", number=900)
                head = self.hub.ref("refs/heads/issue-stage/12")
                self.assertEqual(self.hub.statuses[head][0]["state"], "failure")
                self.assertEqual((self.hub.said("checks", 12), self.children()), ([], [13]))
                self.hub.tick(claims.LEASE + 1)
                jobs = len(self.hub.jobs)
                self.assertEqual(self.cycle(12), "DELEGATED")
                self.assertEqual(sorted(self.hub.kinds()[jobs:]), ["delegate", "docs", "e2e", "ut"])
                self.assertEqual(self.hub.jobs[-1][1]["feedback"], ["통합 검사 실패: ut"])
                self.assertEqual((len(self.hub.said("checks", 12)), self.children()), (1, [13, 14]))
                self.assertEqual(self.hub.ref("refs/heads/issue-stage/12"), head)
                self.hub.failing = set()
                self.land(14, text="repaired\n")
                self.assertEqual(self.settle(12), "NEEDS_REVIEW")
                self.assertNotEqual(self.hub.ref("refs/heads/issue-stage/12"), head)
                self.assertEqual(self.children(), [13, 14])


class MissionTogether(MissionFixture):
    def test_rival_looking_between_a_record_and_its_issue_waits(self):
        self.mission()
        self.hub.answer = stateless(1)
        real = self.hub.before

        def before(what):
            if what.endswith("/issues") and self.hub.crash is None:
                self.hub.crash = len(self.hub.writes) + 1, "before"
            real(what)
        self.hub.before = before
        with self.assertRaises(Crash):
            self.cycle(12)
        # The first runner is only slow: its claim stands and the Issue may still appear.
        self.hub.before, self.hub.dead = real, False
        writes = len(self.hub.writes)
        self.assertEqual(self.cycle(12, context=self.runner()), "SETTLING")
        self.assertEqual((len(self.hub.writes), self.children()), (writes, []))

    def test_three_runners_share_one_mission(self):
        self.mission()
        self.hub.answer = stateless(2)
        contexts = [self.runner() for _ in range(3)]
        with ThreadPoolExecutor(3) as pool:
            for _ in range(12):
                for rows in pool.map(poll, contexts):
                    for row in rows:
                        self.assertEqual(row["status"], "OK")
                        self.assertNotIn("HOLD", [r["status"] for r in row["results"]], row)
                self.hub.tick(5)
        self.assertEqual(self.hub.stage(12), "needs-review")
        self.assertEqual(len(self.children()), 2)
        self.assertEqual({self.hub.issues[n]["state"] for n in self.children()}, {"closed"})
        self.assertEqual(len([p for p in self.hub.pulls.values() if p["base"] == "main"]), 1)
        self.assertEqual(self.hub.git("rev-list", "--first-parent", "--merges", "--count", "origin/issue-stage/12"),
                         "2")
