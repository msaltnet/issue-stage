"""Run the published example and validate its AC table and local links."""
import json
from pathlib import Path
import re
import subprocess
import unittest


class Docs(unittest.TestCase):
    def test_example(self):
        guide = Path("docs/m3.md")
        text = guide.read_text()
        self.assertIn("(docs/m3.md)", Path("README.md").read_text())
        for link in re.findall(r"\]\(([^)]+)\)", text):
            self.assertTrue((guide.parent / link).is_file(), link)
        command = "python3 -m issue_stage quality fixtures/m3/policy.json fixtures/m3/snapshot.json fixtures/m3/readback.json"
        self.assertIn(command, text)
        result = json.loads(subprocess.check_output(command.split()))
        self.assertEqual(result["decision"], "NEEDS_REVIEW")
        for ac, record in result["acceptance"].items():
            self.assertIn(f"| {ac} | {record['gate']} |", text)


if __name__ == "__main__":
    unittest.main()
