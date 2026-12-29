"""Runners that die, stall or compete must never lose, repeat or overlap work."""
from concurrent.futures import ThreadPoolExecutor
import json
import socket
from unittest.mock import patch

from fake_github import BODY, Crash, Fixture
from issue_stage.runner import claims, engine, workspace
from issue_stage.runner.__main__ import poll

SHARDS = 4


class Sweep(Fixture):
    """Kill the process right before and right after every single remote write of a full run."""
    shard = 0

    def test_every_write(self):
        self.hub.issue(7)
        self.assertEqual(self.cycle(), "DONE")
        total = len(self.hub.writes)
        self.assertGreater(total, 30)
        for index in range(self.shard + 1, total + 1, SHARDS):
            for moment in ("before", "after"):
                with self.subTest(write=index, moment=moment):
                    self.doCleanups()
                    self.setUp()
                    self.hub.issue(7)
                    self.hub.crash = index, moment
                    with self.assertRaises(Crash):
                        self.cycle()
                    self.hub.crash, self.hub.dead = None, False
                    self.context = self.runner()
                    self.hub.tick(claims.LEASE + 1)
                    # A lost response to the very last writes leaves nothing to do.
                    if self.hub.issues[7]["state"] == "open":
                        self.assertEqual(self.settle(), "DONE")
                    self.assertEqual(self.hub.issues[7]["state"], "closed")
                    self.assertEqual(self.hub.stage(), "done")
                    self.assertEqual(len(self.hub.pulls), 1)
                    self.assertLessEqual(len(self.hub.said("start")), 2)
                    self.assertEqual(self.hub.git("rev-list", "--merges", "--count", "origin/main"), "1")
                    self.assertIn("human:ready", self.hub.labels())


class Sweep1(Sweep):
    shard = 1


class Sweep2(Sweep):
    shard = 2


class Sweep3(Sweep):
    shard = 3


class Recovery(Fixture):
    def setUp(self):
        super().setUp()
        self.hub.issue(7)

    def die(self, kind):
        def stop(current):
            if current == kind:
                self.hub.dead = True
                raise Crash()
        self.hub.on_job = stop
        with self.assertRaises(Crash):
            self.cycle()
        self.hub.on_job = lambda kind: None
        self.hub.dead = False
        self.context = self.runner()

    def test_claim_of_a_dead_runner_expires(self):
        self.die("implement")
        self.assertEqual(self.hub.stage(), "working")
        self.assertEqual(self.cycle(), "BUSY")
        self.hub.tick(claims.LEASE + 1)
        self.assertEqual(self.cycle(), "DONE")
        self.assertEqual(len(self.hub.said("start")), 2)

    def test_interrupted_attempts_are_counted(self):
        for _ in range(2):
            self.die("implement")
            self.hub.tick(claims.LEASE + 1)
        self.assertEqual(self.settle(), "BLOCKED")
        self.assertEqual(len(self.hub.said("start")), 2)

    def test_step_that_keeps_killing_runners_is_blocked(self):
        self.hub.verdicts = [None] * 9
        for _ in range(3):
            self.die("review")
            self.hub.tick(claims.LEASE + 1)
        self.assertEqual(self.settle(), "BLOCKED")
        self.assertIn("반복해서 중단", self.hub.said("blocked")[-1]["body"])
        self.hub.unlabel(7, "agent:blocked")
        self.assertEqual(self.settle(), "NEEDS_REVIEW")

    def test_two_crashes_are_tolerated(self):
        for _ in range(2):
            self.die("plan")
            self.hub.tick(claims.LEASE + 1)
        self.assertEqual(self.settle(), "DONE")

    def test_infrastructure_error_is_not_a_verdict(self):
        def broken(tool):
            raise OSError("no docker")
        with patch("issue_stage.runner.workspace.Workspace.preflight", broken):
            self.assertEqual(self.cycle(), "HOLD")
        self.assertFalse(self.hub.said("start") or self.hub.said("plan"))
        self.assertEqual(self.cycle(), "DONE")

    def test_base_moving_before_the_checkout_costs_no_attempt(self):
        real, moved = workspace.Workspace.fetch, []

        def fetch(tool, branch, *args):
            if self.hub.kinds() == ["plan"] and not moved:
                moved.append(self.hub.commit("main", {"src/other.py": "merged by another runner\n"}))
            return real(tool, branch, *args)
        with patch.object(workspace.Workspace, "fetch", fetch):
            self.assertEqual(self.cycle(), "SETTLING")
        self.assertTrue(moved)
        self.assertEqual(self.hub.said("start"), [])
        self.assertEqual(self.cycle(), "DONE")
        self.assertEqual(len(self.hub.said("start")), 1)

    def test_stop_and_edits_during_a_job_prevent_the_push(self):
        actions = (lambda: self.hub.label(number, "human:stop"),
                   lambda: self.hub.unlabel(number, "human:ready"),
                   lambda: self.hub.rewrite(number, BODY + " again"))
        for number, action in enumerate(actions, 50):
            self.hub.issues.clear()
            self.hub.issue(number)
            fired = []

            def during(kind):
                if kind == "implement" and not fired:
                    fired.append(1)
                    action()
            self.hub.on_job = during
            self.cycle(number)
            self.assertEqual(fired, [1])
            self.assertIsNone(self.hub.ref(f"refs/heads/issue-stage/{number}"))

    def test_lost_claim_stops_the_old_runner(self):
        old, new = self.context, self.runner()
        taken = []

        def stall(kind):
            if kind == "implement" and not taken:
                self.hub.tick(claims.LEASE + 1)
                store = new.claims(self.project)
                taken.append(store.acquire("7"))
        self.hub.on_job = stall
        self.assertEqual(self.cycle(context=old), "HOLD")
        self.assertTrue(taken[0].alive())
        self.assertIsNone(self.hub.ref("refs/heads/issue-stage/7"))
        self.assertIn("7", new.claims(self.project).read())
        taken[0].release()
        self.assertEqual(self.cycle(context=new), "DONE")

    def test_long_job_keeps_its_claim(self):
        self.context = context = self.runner()
        real = self.hub.job

        def slow(project, files, command, allowed, timeout, enabled, session):
            for _ in range(20):
                self.hub.tick(100)
                context.lease.retry = 0
                self.assertTrue(enabled())
            return real(project, files, command, allowed, timeout, enabled, session)
        acquire = claims.Claims.acquire

        def remember(store, key):
            lease = acquire(store, key)
            if key == "7":
                context.lease = lease
            return lease
        with patch.object(claims.Claims, "acquire", remember), \
                patch("issue_stage.runner.workspace.isolated", slow):
            self.assertEqual(self.cycle(), "DONE")

    def test_disk_is_not_consulted(self):
        """AC-1: a brand new process with an empty disk for every single step."""
        self.hub.verdicts = [dict(verdict="changes", needs_human=False, reason="bug", findings=["x"])]
        with patch.object(engine, "STEPS", 1):
            for count in range(1, 30):
                self.context = self.runner()
                if self.cycle() == "DONE":
                    break
        self.assertGreater(count, 8)
        self.assertEqual(len(self.hub.said("start")), 2)
        self.assertEqual(self.hub.issues[7]["state"], "closed")


class Together(Fixture):
    def run_together(self, count, cycles):
        contexts = [self.runner() for _ in range(count)]
        with ThreadPoolExecutor(count) as pool:
            for _ in range(cycles):
                for rows in pool.map(poll, contexts):
                    for row in rows:
                        self.assertEqual(row["status"], "OK")
                        self.assertNotIn("HOLD", [r["status"] for r in row["results"]], row)
                self.hub.tick(5)

    def test_same_issue_has_one_writer(self):
        self.hub.issue(7)
        self.run_together(5, 3)
        self.assertEqual(self.hub.issues[7]["state"], "closed")
        self.assertEqual(self.hub.kinds().count("implement"), 1)
        self.assertEqual(len(self.hub.said("start")), 1)
        self.assertEqual(len(self.hub.pulls), 1)

    def test_many_issues_are_shared_and_merged_one_by_one(self):
        self.policy["allowed_files"] = [f"src/f{i}.py" for i in range(4)]
        real = self.hub.job

        def job(project, files, command, allowed, *rest):
            with self.hub.lock:
                if allowed:
                    self.hub.edit = lambda n: {allowed[0]: f"{n}\n"}
                return real(project, files, command, allowed, *rest)
        for i in range(4):
            self.hub.issue(10 + i, BODY.replace("src/item.py", f"src/f{i}.py"))
        with patch("issue_stage.runner.workspace.isolated", job):
            self.run_together(3, 10)
        self.assertEqual({i["state"] for i in self.hub.issues.values()}, {"closed"})
        self.hub.git("fetch", "-q", "origin")
        self.assertEqual(self.hub.git("ls-tree", "--name-only", "origin/main:src").split(),
                         ["f0.py", "f1.py", "f2.py", "f3.py", "item.py", "other.py"])
        # Every merge went in on a head that already contained the base before it.
        for merge in self.hub.git("rev-list", "--first-parent", "--merges", "origin/main").split():
            self.hub.git("merge-base", "--is-ancestor", merge + "^1", merge + "^2")

    def test_first_to_write_goes_first(self):
        early, late = (self.runner().claims(self.project) for _ in range(2))
        planning = early.acquire("7")
        self.hub.tick(5)
        writing = late.acquire("8")
        writing.mark("implement", "x", ["src/item.py"])
        self.assertEqual(writing.rivals(["src/item.py"]), [])
        self.hub.tick(5)
        planning.mark("implement", "x", ["src/item.py"])
        self.assertEqual(planning.rivals(["src/item.py"]), ["8"])
        self.assertEqual(writing.rivals(["src/item.py"]), [])

    def test_overlapping_files_wait(self):
        self.hub.issue(7)
        other = self.runner().claims(self.project)
        lease = other.acquire("8")
        lease.mark("implement", "x", ["src/item.py"])
        self.hub.tick()
        self.assertEqual(self.cycle(), "OVERLAP")
        self.assertNotIn("implement", self.hub.kinds())
        lease.release()
        self.assertEqual(self.cycle(), "DONE")


class ClaimRules(Fixture):
    def setUp(self):
        super().setUp()
        self.one = self.runner().claims(self.project)
        self.two = self.runner().claims(self.project)

    def test_exclusive_until_released_or_expired(self):
        lease = self.one.acquire("7")
        self.assertIsNone(self.two.acquire("7"))
        self.assertTrue(self.two.acquire("8"))
        lease.release()
        lease = self.two.acquire("7")
        self.hub.tick(claims.LEASE + 1)
        self.assertFalse(lease.alive())
        self.assertTrue(self.one.acquire("7"))
        self.assertFalse(lease.update())
        self.assertTrue(lease.lost)
        lease.release()
        self.assertIsNone(self.two.acquire("7"))

    def test_race_has_one_winner(self):
        stores = [self.runner().claims(self.project) for _ in range(8)]
        with ThreadPoolExecutor(8) as pool:
            leases = list(pool.map(lambda store: store.acquire("7"), stores))
        self.assertEqual(sum(lease is not None for lease in leases), 1)

    def test_unreadable_claim_can_be_replaced(self):
        for message in ("not json", "[]", '{"expires":"soon"}'):
            sha = self.hub.git("commit-tree", self.hub.git("rev-parse", "HEAD^{tree}"), "-m", message)
            self.hub.git("push", "-qf", "origin", sha + ":refs/issue-stage/claims/9")
            lease = self.one.acquire("9")
            self.assertTrue(lease)
            lease.release()

    def test_claims_hold_no_private_detail(self):
        self.one.acquire("7").mark("implement", "abc", ["src/item.py"])
        text = json.dumps(self.two.read())
        self.assertNotIn(self.hub.token, text)
        self.assertNotIn(socket.gethostname(), text)
