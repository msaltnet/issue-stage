"""Linux subreaper integration in dedicated, disposable CLI processes."""
import json
from pathlib import Path
from select import select
import subprocess
import sys
import tempfile
import unittest

from issue_stage.recovery import digest
from issue_stage.snapshot import load_json


ISSUE = "example/atlas#1"
ORPHAN = """
import os
from pathlib import Path
import sys
import time

deadline = time.monotonic() + 10
while (os.getppid() != int(sys.argv[1]) and time.monotonic() < deadline
       and not Path(sys.argv[2]).exists()):
    time.sleep(.01)
if os.getppid() == int(sys.argv[1]):
    print("adopted", flush=True)
while not Path(sys.argv[2]).exists() and time.monotonic() < deadline:
    time.sleep(.01)
"""
CRASH = """
import json
import os
from pathlib import Path
import subprocess
import sys
from issue_stage import concurrent as pilot

root = Path(sys.argv[1])
def crash(*args):
    subprocess.Popen([sys.executable, "-c", sys.argv[2], str(os.getppid()), root / "finish"],
                     start_new_session=True)
    os._exit(73)
if sys.argv[2:]:
    pilot.execute = crash
if "timeout" in sys.argv[3:]:
    pilot.supervision.DRAIN_SECONDS = 0
report = pilot.dispatch(root / "input", Path("fixtures/allowlist.json"), root / "state",
                        run_id="trial", claims_dir=root / "claims", supervised=True)
print(json.dumps(report))
"""


class Supervision(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.claims = self.root / "claims"
        self.claims.mkdir()
        data = load_json("fixtures/m4.json")
        data["capacity"]["global"] = 1
        (self.root / "input").write_text(json.dumps(data))
        self.command = [sys.executable, "-m", "issue_stage.concurrent", "--state-dir",
                        self.root / "cli", "--claims-dir", self.claims, "--run-id", "trial",
                        "--supervised"]

    def reservations(self):
        return load_json(self.claims / "capacity.json")["reservations"]

    def start_crash(self):
        child = subprocess.Popen([sys.executable, "-c", CRASH, self.root, ORPHAN],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(child.communicate, timeout=15)
        self.addCleanup((self.root / "finish").touch)
        self.assertTrue(select([child.stdout], [], [], 10)[0])
        self.assertEqual(child.stdout.readline().strip(), "adopted")
        self.assertIsNone(child.poll())
        self.assertIn(ISSUE, self.reservations())
        return child

    def test_detached_descendant_delays_recovery(self):
        child = self.start_crash()
        claim = self.claims / digest(ISSUE)
        token = claim.read_bytes()
        (self.root / "finish").touch()
        report = json.loads(child.communicate(timeout=15)[0])
        self.assertEqual(report["recovered_reservations"], [ISSUE])
        self.assertEqual(report["runs"][0]["status"], "UNKNOWN")
        self.assertEqual(report["status"], "HOLD")
        self.assertEqual(self.reservations(), {})
        self.assertEqual(claim.read_bytes(), token)

    def test_supervisor_loss_keeps_reservation(self):
        child = self.start_crash()
        child.kill()
        (self.root / "finish").touch()
        child.communicate(timeout=15)
        self.assertIn(ISSUE, self.reservations())

        result = subprocess.run([sys.executable, "-c", CRASH, self.root],
                                capture_output=True, timeout=15, check=True)
        self.assertEqual(json.loads(result.stdout)["recovered_reservations"], [])
        self.assertIn(ISSUE, self.reservations())

    def test_drain_timeout_keeps_reservation(self):
        child = subprocess.Popen([sys.executable, "-c", CRASH, self.root, ORPHAN, "timeout"],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertNotEqual(child.wait(timeout=5), 0)
            self.assertIn(ISSUE, self.reservations())
        finally:
            (self.root / "finish").touch()
            _, errors = child.communicate(timeout=15)
        self.assertIn("descendant drain timeout", errors)

    def test_replaced_claim_stops_recovery(self):
        child = self.start_crash()
        (self.claims / digest(ISSUE)).write_bytes(b"another owner")
        (self.root / "finish").touch()
        child.communicate(timeout=15)
        self.assertNotEqual(child.returncode, 0)
        self.assertIn(ISSUE, self.reservations())

    def test_normal_cli_and_no_replay(self):
        for expected in (0, 1):
            result = subprocess.run(self.command, capture_output=True, timeout=45)
            self.assertEqual(result.returncode, expected, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["status"], "PASS" if expected == 0 else "HOLD")
            self.assertEqual(self.reservations(), {})

    def test_local_remote_refused_before_reserving(self):
        result = subprocess.run(self.command + ["--local-remote"], capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout), {"status": "STOP"})
        self.assertEqual(list(self.claims.iterdir()), [])
