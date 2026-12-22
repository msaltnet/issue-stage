"""Competing dispatchers select different issues from the same capacity policy."""

from contextlib import ExitStack
from copy import deepcopy
import json
from pathlib import Path
from select import select
import subprocess
import sys
import tempfile
from time import monotonic
import unittest
from unittest.mock import patch

from issue_stage import concurrent as pilot
from issue_stage.capacity import SharedCapacity, slot
from issue_stage.recovery import digest
from issue_stage.snapshot import InvalidSnapshot, load_json


POLICY = Path("fixtures/allowlist.json")
HOLDER = """
from pathlib import Path
import sys
from issue_stage import concurrent as pilot

execute = pilot.execute
def pause(*args):
    print(args[0]['issue'], flush=True)
    input()
    return execute(*args)
pilot.execute = pause
pilot.dispatch(*map(Path, sys.argv[1:4]), run_id="first", claims_dir=Path(sys.argv[4]))
"""


class Capacity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.claims = self.root / "claims"
        self.claims.mkdir()
        self.data = load_json("fixtures/m4.json")
        self.snapshot = self.root / "second.json"

    def dispatch(self):
        self.snapshot.write_text(json.dumps(self.data))
        return pilot.dispatch(self.snapshot, POLICY, self.root / "second",
                              run_id="second", claims_dir=self.claims)

    def hold(self):
        first = self.root / "first.json"
        first.write_text(json.dumps(self.data))
        child = subprocess.Popen([sys.executable, "-c", HOLDER, first, POLICY,
                                  self.root / "first", self.claims],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.communicate, timeout=10)
        self.addCleanup(child.kill)
        self.assertTrue(select([child.stdout], [], [], 10)[0], "writer did not start")
        self.assertEqual(child.stdout.readline().strip(), "example/atlas#1")
        self.data["projects"]["example/beacon"]["issues"][0]["priority"] = 100
        return child

    def assert_wait(self, reason):
        with patch.object(pilot, "execute", side_effect=AssertionError("over capacity")):
            report = self.dispatch()
        self.assertEqual(report["status"], "HOLD")
        self.assertEqual(report["runs"], [dict(issue="example/beacon#1", status="WAIT",
                                               rationale=reason, checks={})])
        self.assertIn(dict(issue="example/beacon#1", decision="WAIT", rationale=reason), report["decisions"])
        self.assertFalse((self.claims / digest("example/beacon#1")).exists())

    def test_global_limit_includes_existing_active_and_retry_can_run(self):
        self.data["capacity"]["global"] = 2
        self.data["active_runs"] = [dict(issue="example/canopy#1", model="example-local",
                                        branch="issue/1", paths=["catalog"])]
        child = self.hold()
        self.assert_wait("global_capacity_exhausted")
        child.communicate("\n", timeout=15)
        self.assertEqual(child.returncode, 0)
        self.assertEqual(self.dispatch()["runs"][0]["status"], "PASS")
        self.assertEqual(load_json(self.claims / "capacity.json")["reservations"], {})

    def test_interrupted_model_reservation_stays_charged(self):
        self.data["capacity"]["models"]["example-local"] = 1
        child = self.hold()
        self.assert_wait("model_capacity_exhausted")
        child.kill()
        child.wait(timeout=10)
        self.assert_wait("model_capacity_exhausted")

    def test_distinct_issues_share_project_quota(self):
        project = self.data["projects"]["example/atlas"]
        other = deepcopy(project["issues"][0])
        other["id"] = "example/atlas#2"
        for contract in (other["current"], other["approval"]["contract"]):
            contract["scope"].update(branch="issue/2", paths=["other"])
        project["issues"].append(other)
        capacity = SharedCapacity(self.claims, self.data, load_json(POLICY))
        item = dict(issue="example/atlas#1", model="example-local", branch="issue/1",
                    allowed_paths=["catalog"])
        guard, reason = capacity.reserve(item, "one", lambda: True)
        self.assertTrue(guard())
        self.assertIsNone(reason)
        second = dict(item, issue=other["id"], branch="issue/2", allowed_paths=["other"])
        self.assertEqual(capacity.reserve(second, "two", lambda: True), (None, "project_capacity_exhausted"))
        with self.assertRaises(InvalidSnapshot):
            capacity.release(item["issue"], "two")

    def test_policy_change_or_ledger_damage_blocks_new_dispatch(self):
        self.data["capacity"]["global"] = 1
        self.hold()
        self.data["capacity"]["global"] = 2
        with self.assertRaisesRegex(InvalidSnapshot, "capacity policy"):
            self.dispatch()
        self.assertFalse((self.root / "second" / "batch.json").exists())
        self.data["capacity"]["global"] = 1
        path = self.claims / "capacity.json"
        data = load_json(path)
        data["reservations"].clear()
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(InvalidSnapshot, "capacity checksum"):
            self.dispatch()
        path.unlink()
        with self.assertRaisesRegex(InvalidSnapshot, "capacity policy"):
            self.dispatch()

    def test_verifier_saturation_honors_deadline(self):
        with ExitStack() as stack:
            for _ in range(pilot.VERIFIERS):
                stack.enter_context(slot(self.claims, "verify", pilot.VERIFIERS, monotonic() + 1))
            with patch.object(pilot, "check", side_effect=AssertionError("no free slot")):
                result = pilot.shared_check(self.claims, self.root, monotonic() + 0.04, "a" * 40, "atlas", "ut")
            self.assertEqual(result["status"], "BLOCKED")
            self.assertEqual(result["head"], "a" * 40)
        with slot(self.claims, "verify", pilot.VERIFIERS, monotonic() + 1):
            pass
