"""Restarting dead or silent runners, and the files people read."""
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from fake_github import Fixture
from issue_stage.runner import journal, watch

SUPERVISOR = """
import sys
from issue_stage.runner.watch import supervise
script, log = sys.argv[1:]
def command(session, fd, reason):
    return [sys.executable, "-c", script, str(fd), session, reason, log]
def cleanup(session):
    open(log, "a").write("cleanup " + session + "\\n")
sys.exit(supervise(command, cleanup, silence=.6, first=.05, longest=.1, grace=1))
"""
CHILD = """
import os, signal, sys, time
fd, session, reason, log = int(sys.argv[1]), *sys.argv[2:]
open(log, "a").write(f"run {session} {reason}\\n")
count = open(log).read().count("run ")
def live():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    while True:
        os.write(fd, b".")
        time.sleep(.05)
"""


class Supervision(unittest.TestCase):
    def launch(self, body, until):
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / "log"
            proc = subprocess.Popen([sys.executable, "-c", SUPERVISOR, CHILD + body, str(log)],
                                    stdout=subprocess.PIPE, text=True)
            try:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline and proc.poll() is None:
                    if log.exists() and until(log.read_text()):
                        break
                    time.sleep(.05)
                time.sleep(.2)
                running = proc.poll() is None
                proc.send_signal(signal.SIGTERM)
                out = proc.communicate(timeout=10)[0]
                return log.read_text().splitlines(), out, running, proc.returncode
            finally:
                proc.kill()

    def runs(self, rows):
        return [row.split(" ", 2)[2] for row in rows if row.startswith("run ")]

    def test_dead_runner_is_restarted_until_the_operator_stops_it(self):
        rows, out, running, code = self.launch("if count < 4: os._exit(9)\nlive()", lambda t: t.count("run ") >= 4)
        self.assertEqual(self.runs(rows), ["start", "exit 9", "exit 9", "exit 9"])
        self.assertTrue(running)
        self.assertEqual(code, 0)
        self.assertEqual(sum(row.startswith("cleanup") for row in rows), 4)
        self.assertEqual(out.count("RESTART"), 3)

    def test_silent_runner_is_killed_even_if_it_ignores_signals(self):
        rows, _, _, _ = self.launch("if count == 1:\n    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n    os.write(fd, b'.')\n"
                                    "    time.sleep(60)\nlive()", lambda t: t.count("run ") >= 2)
        self.assertEqual(self.runs(rows), ["start", "unresponsive"])

    def test_config_change_restarts_and_clean_exit_does_not(self):
        rows, _, running, code = self.launch("sys.exit(75 if count == 1 else 0)", lambda t: False)
        self.assertEqual(self.runs(rows), ["start", "config changed"])
        self.assertEqual((running, code), (False, 0))

    def test_pulse_needs_progress(self):
        pulse = watch.Pulse()
        self.assertTrue(pulse.healthy())
        with pulse.limit(60):
            self.assertTrue(pulse.healthy())
            with pulse.limit(-1):
                self.assertFalse(pulse.healthy())
        self.assertTrue(pulse.healthy())
        pulse.moved -= watch.SILENCE + 1
        self.assertFalse(pulse.healthy())
        read, pulse.fd = os.pipe()
        os.set_blocking(read, False)
        pulse.beat()
        with self.assertRaises(BlockingIOError):
            os.read(read, 1)
        pulse.idle()
        self.assertEqual(os.read(read, 1), b".")
        os.close(read)
        os.close(pulse.fd)


class Files(Fixture):
    def setUp(self):
        super().setUp()
        self.logs = self.root / "logs"
        self.context = self.runner(self.logs)
        self.addCleanup(self.context.journal.close)

    def test_progress_history_and_job_output(self):
        self.hub.issue(7)
        self.hub.plans = [dict(needs_human=True, reason="unclear", summary="s")]
        self.settle()
        row = journal.progress(self.logs)[0]
        issue = row["issues"]["example/atlas#7"]
        self.assertEqual((issue["stage"], issue["next"], issue["title"]), ("agent:planned", "승인자", "Change 7"))
        self.assertTrue(row["updated_at"] and row["session"] == self.context.session)
        self.hub.failing = {"ut"}
        self.hub.label(7, "human:approved")
        self.settle()
        issue = journal.progress(self.logs)[0]["issues"]["example/atlas#7"]
        self.assertEqual(issue["stage"], "agent:blocked")
        history = [json.loads(line) for line in (self.logs / "runner/runner.log").read_text().splitlines()]
        self.assertIn("implement", [line.get("action") for line in history])
        runs = "".join(path.read_text() for path in (self.logs / "runner/runs").iterdir())
        self.assertIn("check ut failed", runs)
        self.assertIn("failed ***", runs)
        for path in self.logs.rglob("*"):
            self.assertFalse(stat.S_IMODE(path.stat().st_mode) & 0o077, path)
            if path.is_file():
                self.assertNotIn(self.hub.token, path.read_text())

    def test_losing_files_changes_nothing(self):
        self.hub.issue(7)
        with patch.object(journal.Journal, "append", side_effect=OSError("full")), \
                patch.object(journal.Journal, "replace", side_effect=OSError("full")), patch("sys.stderr"):
            self.assertEqual(self.cycle(), "DONE")

    def test_unusable_directory_changes_nothing(self):
        blocked = self.root / "file"
        blocked.write_text("")
        with patch("sys.stderr"):
            self.context = self.runner(blocked)
        self.hub.issue(7)
        self.assertEqual(self.cycle(), "DONE")

    def test_same_name_gets_its_own_files(self):
        second = self.runner(self.logs)
        self.addCleanup(second.journal.close)
        self.assertEqual((self.context.journal.name, second.journal.name), ("runner", "runner-2"))

    def test_rotation_and_retention(self):
        with patch.object(journal, "LOG_BYTES", 300):
            for _ in range(20):
                self.context.journal.event("x", text="y" * 50)
        self.assertLessEqual((self.logs / "runner/runner.log").stat().st_size, 400)
        self.assertTrue((self.logs / "runner/runner.log.1").exists())
        self.context.journal.output("a/b", 1, "r", "t", "text")
        old = next((self.logs / "runner/runs").iterdir())
        os.utime(old, (0, 0))
        self.context.journal.clean()
        self.assertFalse(old.exists())
