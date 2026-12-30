"""The issue authoring skill must write what the runner reads."""
from pathlib import Path
import re
import unittest

from issue_stage.runner import labels
from issue_stage.runner.config import FILE, READY

ROOT = Path("skills/issue-stage-issue")


class Skill(unittest.TestCase):
    def test_frontmatter(self):
        text = (ROOT / "SKILL.md").read_text()
        head = text.split("---\n")[1]
        self.assertIn("name: issue-stage-issue\n", head)
        self.assertRegex(head, r"description: .{40,}")

    def test_examples_are_valid_issues(self):
        text = (ROOT / "examples.md").read_text()
        bodies = [block.split("```")[0] for block in text.split("```markdown\n")[1:]]
        self.assertEqual(len(bodies), 2)
        for body in bodies:
            files = [line[2:] for line in body.split("## Scope\n")[1].split("## ")[0].splitlines() if line]
            self.assertTrue(files and all(FILE.fullmatch(path) for path in files), files)
            task = labels.contract(dict(title="t", body=body), dict(allowed_files=files))
            self.assertEqual(task["files"], files)
        issue, mission = bodies
        self.assertEqual(len(re.findall(r"^- AC-\d+: ", issue, re.M)), 2)
        self.assertGreaterEqual(len(re.findall(r"^- AC-\d+: ", mission, re.M)), 3)
        self.assertIn("## Non-goals", mission)
        self.assertNotRegex(mission, r"(?i)child|하위")

    def test_skill_states_its_rules(self):
        text = (ROOT / "SKILL.md").read_text()
        for word in (READY, labels.MISSION, "allowed_files", "gh issue create", "examples.md", "승인자", "데이터",
                     "## Goal", "## Scope", "## Acceptance Criteria"):
            self.assertIn(word, text, word)
        # Registering and approving are two separate questions.
        self.assertLess(text.index("gh issue create"), text.index("gh issue edit"))
        self.assertRegex(text, r"비밀|토큰")
