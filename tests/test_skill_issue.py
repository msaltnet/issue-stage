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

    def test_commands_are_safe(self):
        # A bash block holds one command per line, apart from comments.
        text = "".join(path.read_text() for path in sorted(ROOT.glob("*.md")))
        lines = [line for block in text.split("```bash\n")[1:] for line in block.split("```")[0].splitlines()]
        create = [line for line in lines if "gh issue create" in line]
        self.assertEqual(len(create), 1)
        self.assertNotRegex(create[0], r"--label|\s-l\b")
        self.assertIn(f'--add-label "{labels.MISSION},{READY}"', text)
        self.assertNotRegex(text, rf'--add-label "?{labels.MISSION}"?\s')
        api = [line for line in lines if "gh api" in line]
        self.assertTrue(api)
        for line in api:
            self.assertIn("--hostname", line)
        for line in lines:
            if "title=" in line or "--title" in line:
                self.assertIn('"$(cat ', line)


class Guide(unittest.TestCase):
    def test_skill_is_linked_from_the_guides(self):
        for path in ("README.md", "docs/getting-started.md", "docs/label-approval.md"):
            self.assertIn("skills/issue-stage-issue/SKILL.md", Path(path).read_text(), path)
        guide = Path("docs/getting-started.md").read_text()
        for word in (".claude/skills", ".agents/skills"):
            self.assertIn(word, guide, word)
