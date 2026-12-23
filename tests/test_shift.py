"""Only independent, current M3 evidence can enter the synthetic approval queue."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from issue_stage import shift
from issue_stage.recovery import digest
from issue_stage.snapshot import InvalidSnapshot, load_json


class Shift(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.command = [sys.executable, "-m", "issue_stage.shift", "demo", "--state-dir", self.state]
        self.report = json.loads(subprocess.check_output(self.command, timeout=45))
        self.policy = Path("fixtures/night.json")
        self.reviews = self.state / "reviews"
        self.directory = self.reviews / "atlas"
        self.directory.mkdir(parents=True)

    def supply(self):
        row = next(r for r in self.report["morning"]["projects"] if r["issue"] == "example/atlas#1")
        old = load_json("fixtures/m3/snapshot.json")["candidate"]
        current = dict(old, issue=row["issue"], pr="example/atlas#2", revision="atlas-1-r1",
                       baseline=load_json("fixtures/m4.json")["projects"]["example/atlas"]["bases"]["main"],
                       head=row["head"], run=row["evidence_run"])

        def bind(value):
            if isinstance(value, dict):
                return {key: current[key] if key in old and old[key] == item else bind(item)
                        for key, item in value.items()}
            return value

        for name in ("policy.json", "snapshot.json", "readback.json"):
            (self.directory / name).write_text(json.dumps(bind(load_json(Path("fixtures/m3") / name))))
        return current

    def queue(self):
        return shift.brief(self.state, self.policy, self.reviews)["approval_queue"]

    def test_pass_is_not_approval_and_replay_does_not_write(self):
        self.assertFalse(self.report["morning"]["approval_queue"])
        self.assertEqual({r["decision"] for r in self.report["morning"]["projects"]}, {"REVIEW"})
        before = (self.state / "batch.json").read_bytes()
        retry = subprocess.run(self.command, capture_output=True, timeout=45)
        self.assertEqual(retry.returncode, 1)
        self.assertEqual(len(json.loads(retry.stdout)["reused_issues"]), 3)
        self.assertEqual((self.state / "batch.json").read_bytes(), before)

    def test_current_evidence_and_head_change(self):
        candidate = self.supply()
        self.assertEqual(self.queue(), [candidate])
        path = self.directory / "readback.json"
        current = load_json(path)
        current["candidate"]["head"] = "0" * 40
        path.write_text(json.dumps(current))
        self.assertEqual(self.queue(), [])

    def test_foreign_attempt_or_missing_ac_never_enters_queue(self):
        self.supply()
        path = self.directory / "policy.json"
        policy = load_json(path)
        del policy["acceptance"]["AC-1"]
        path.write_text(json.dumps(policy))
        self.assertFalse(self.queue())
        self.supply()
        for name in ("snapshot.json", "readback.json"):
            path = self.directory / name
            run = load_json(path)["candidate"]["run"]
            path.write_text(path.read_text().replace(run, "different"))
        self.assertFalse(self.queue())

    def test_claim_replacement_blocks_brief(self):
        (self.state / "claims" / digest("example/atlas#1")).write_text("changed")
        with self.assertRaises(InvalidSnapshot):
            self.queue()

    def test_review_policy_cannot_expand_issue_budget(self):
        self.supply()
        for name in ("snapshot.json", "readback.json"):
            path = self.directory / name
            record = load_json(path)
            record["attempts"] = 3
            path.write_text(json.dumps(record))
        self.assertFalse(self.queue())
