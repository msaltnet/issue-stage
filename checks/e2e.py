"""Exercise a docs failure, rework and fresh review via the public CLI."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class Rework(unittest.TestCase):
    def test_docs_fix(self):
        root = Path("fixtures/m3")
        snapshot = json.loads((root / "snapshot.json").read_text())
        current = json.loads((root / "readback.json").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            data, live = Path(tmp, "data"), Path(tmp, "live")

            def expect(decision):
                current["jobs"] = snapshot["jobs"]
                data.write_text(json.dumps(snapshot))
                live.write_text(json.dumps(current))
                proc = subprocess.run([sys.executable, "-m", "issue_stage", "quality",
                                       root / "policy.json", data, live], capture_output=True)
                self.assertEqual(proc.returncode, int(decision != "NEEDS_REVIEW"), proc.stdout)
                self.assertEqual(json.loads(proc.stdout)["decision"], decision)

            snapshot["jobs"]["docs"]["status"] = "FAIL"
            expect("FIX")
            current["candidate"].update(head="c" * 40, run="43")
            expect("WAIT")
            current["attempts"] = 2
            snapshot.update(candidate=current["candidate"], attempts=2)
            expect("WAIT")
            old = snapshot["jobs"]
            snapshot["jobs"] = {}
            expect("REVIEW")
            for gate in ("review", "ci", "docs", "ut", "e2e"):
                job = old[gate]
                job.update(candidate=current["candidate"], status="PASS",
                           job="new-" + gate, evidence="artifact/43/" + gate)
                if "review_job" in job:
                    job["review_job"] = "new-review"
                snapshot["jobs"][gate] = job
                expect("REPORT" if gate == "e2e" else "VERIFY")
            current["report"].update(candidate=current["candidate"], jobs=snapshot["jobs"],
                                     issue_summary="issue/1/43", pr_summary="pr/2/43")
            expect("NEEDS_REVIEW")


if __name__ == "__main__":
    unittest.main()
