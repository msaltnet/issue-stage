"""Keep real verification commands alive after their worker is killed."""
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
from select import select
import subprocess
import sys
import tempfile
from time import monotonic
import unittest

from issue_stage import concurrent as pilot
from issue_stage.capacity import slot
from issue_stage.snapshot import InvalidSnapshot


# Route the selected command's large output to the test's unread pipe. Its
# reader survives worker death. Preserve all subprocess descriptor options.
WORKER = """
from pathlib import Path
import subprocess
import sys
from time import monotonic
from issue_stage import concurrent as pilot

root, gate, head = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
original = subprocess.run
def block_output(cmd, **kwargs):
    if ((gate == 'ut' and cmd[0] == 'git') or
        (gate == 'docs' and cmd[-1].endswith(':README.md')) or
        (gate == 'e2e' and cmd[0] == sys.executable)):
        del kwargs['capture_output']
        kwargs['stdout'] = sys.stdout
    return original(cmd, **kwargs)

subprocess.run = block_output
with pilot.slot(root, "capacity", 1, monotonic() + 1):
    pilot.shared_check(root, root / 'repo', monotonic() + 15, head, 'atlas', gate)
"""


class VerifierLock(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        repo = self.root / "repo"
        repo.mkdir()
        deadline = monotonic() + 20
        pilot.seed(repo, "atlas", deadline)
        large = "x" * (2 * 1024 * 1024)
        (repo / pilot.PATCH_PATH).write_text(json.dumps({"items": [large], "count": 1}))
        (repo / "README.md").write_text(large)
        pilot.git(repo, deadline, "commit", "-am", "Large verification output")
        self.head = pilot.git(repo, deadline, "rev-parse", "HEAD").decode().strip()

    def test_slot_descriptor_is_read_only_and_close_on_exec_by_default(self):
        with slot(self.root, "verify", pilot.VERIFIERS, monotonic() + 1) as fd:
            self.assertFalse(os.get_inheritable(fd))
            self.assertEqual(fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE, os.O_RDONLY)

    def test_child_holds_last_slot_until_exit(self):
        with ExitStack() as stack:
            for _ in range(pilot.VERIFIERS - 1):
                stack.enter_context(slot(self.root, "verify", pilot.VERIFIERS, monotonic() + 1))
            for gate in ("ut", "docs", "e2e"):
                with self.subTest(gate=gate):
                    worker = subprocess.Popen([sys.executable, "-c", WORKER, self.root, gate, self.head],
                                              stdout=subprocess.PIPE)
                    try:
                        self.assertTrue(select([worker.stdout], [], [], 10)[0])
                        self.assertTrue(worker.stdout.read(1))
                        worker.kill()
                        worker.wait(timeout=5)
                        # Only the verifier lock should survive, not the ledger lock.
                        with slot(self.root, "capacity", 1, monotonic() + 1):
                            pass
                        with self.assertRaises(InvalidSnapshot):
                            with slot(self.root, "verify", pilot.VERIFIERS, monotonic() + .1):
                                self.fail("seventh verification admitted")
                    finally:
                        worker.kill()
                        worker.communicate(timeout=10)
                    with slot(self.root, "verify", pilot.VERIFIERS, monotonic() + 2):
                        pass
