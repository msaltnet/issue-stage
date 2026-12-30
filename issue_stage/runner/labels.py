"""Label vocabulary and authority. Only trusted configuration sets execution limits."""
import re

from .api import revision
from .config import FILE, READY
from ..snapshot import require

APPROVED = "human:approved"
STOP = "human:stop"
# People used to stop work with this label, so it must never be ignored.
LEGACY_STOP = "agent:stop"
STOPS = (STOP, LEGACY_STOP)
# A person asks for child Issues with MISSION; DELEGATED marks an Issue the runner created.
MISSION = "human:mission"
DELEGATED = "agent:delegated"

WAITING, PLANNED, WORKING, VERIFYING, NEEDS_REVIEW, CHECKED, DONE, BLOCKED = STAGES = tuple(
    "agent:" + name for name in ("waiting", "planned", "working", "verifying", "needs-review", "checked",
                                 "done", "blocked"))
AUTO_APPROVED = "agent:auto-approved"
AUTO_MERGE = "agent:auto-merge"
MANAGED = frozenset((*STAGES, AUTO_APPROVED, AUTO_MERGE))


def names(issue):
    # GitHub treats label names as case-insensitive but keeps the case they were created with.
    return {label["name"].lower() for label in issue["labels"]}


def contract(issue, policy):
    """The task the Issue asks for, limited by operator policy."""
    sections = {}
    section = None
    for line in (issue["body"] or "").splitlines():
        line = line.strip()
        if line.startswith("## "):
            section = line[3:].strip()
            require(section not in sections, "duplicate heading")
            sections[section] = []
        elif section and line:
            sections[section].append(line)
    require(sections.get("Goal"), "Goal section")
    files = []
    for line in sections.get("Scope", []):
        path = line.removeprefix("- ")
        require(line.startswith("- ") and FILE.fullmatch(path) and path in policy["allowed_files"]
                and path not in files, "Scope section")
        files.append(path)
    criteria = sections.get("Acceptance Criteria", [])
    require(files, "Scope section")
    require(criteria and all(re.fullmatch(rf"- AC-{i}: \S.*", line)
                             for i, line in enumerate(criteria, 1)), "Acceptance Criteria section")
    return dict(files=files, acceptance="\n".join(criteria), revision=revision(issue))


class History:
    """Latest human decisions from the Issue event stream, oldest first."""
    def __init__(self, rows, labels):
        self.latest = {}
        self.stop = 0
        self.renamed = 0
        self.unblocks = []
        for row in rows:
            if row["event"] == "renamed":
                self.renamed = row["id"]
            if row["event"] not in ("labeled", "unlabeled"):
                continue
            name = row["label"]["name"].lower()
            self.latest[name] = row
            if name in STOPS:
                self.stop = row["id"]
            if name == BLOCKED and row["event"] == "unlabeled":
                self.unblocks.append(row)
        # Deleting a label from the repository may leave no event, so only labels in use need one.
        for name in {READY, APPROVED} & labels:
            require(self.latest.get(name, {}).get("event") == "labeled", "consistent label history")

    def approver(self, row, policy, bot):
        actor = row.get("actor") or {}
        return (actor.get("type") == "User" and actor["login"].lower() != bot.lower()
                and actor["id"] in policy["approver_ids"])


def satisfied(issue):
    return issue["state"] == "closed" and issue.get("state_reason") in (None, "completed")
