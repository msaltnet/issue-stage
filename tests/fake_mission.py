"""The GitHub stand-in plus what a Mission needs: creating Issues and branches, and the agent that delegates."""
import base64
import json
import subprocess
from unittest.mock import patch

import fake_github
from fake_github import BODY, BOT, DIRECTOR, GIT, REPO, Fixture, Hub
from issue_stage.runner import labels, mission, workspace

CHILD = dict(title="Part", goal="Do the part", files=["src/item.py"], acceptance=["Empty list works"])
COMPLETE = dict(complete=True, reason="all criteria met", children=[])
KINDS = ("delegate", "mission-plan", "child-plan", "child-review")


def propose(*children):
    return dict(complete=False, reason="next", children=list(children) or [CHILD])


class MissionHub(Hub):
    def __init__(self, root):
        super().__init__(root)
        self.delegations = []
        # Replaces the list when set: answer(task). Crash tests need an agent that remembers nothing.
        self.answer = None

    def issue(self, number, body=BODY, ready=True, **options):
        super().issue(number, body, ready, **options)
        self.issues[number]["user"] = dict(login="director", id=DIRECTOR, type="User")
        self.touch(number)

    def touch(self, number):
        self.issues[number]["updated_at"] = self.stamp()

    def record(self, number, *args):
        super().record(number, *args)
        self.touch(number)

    def stage(self, number=7):
        """agent:delegated says who created an Issue, not how far it is."""
        rows = [name.removeprefix("agent:") for name in self.labels(number) if name in labels.STAGES]
        assert len(rows) <= 1, rows
        return rows[0] if rows else None

    def rewrite(self, number, body):
        super().rewrite(number, body)
        self.touch(number)

    def issue_route(self, method, parts, query, payload):
        if not parts and method == "POST":
            number = max(self.issues, default=0) + 1
            self.issue(number, payload["body"], ready=False)
            self.issues[number].update(title=payload["title"], user=dict(login=BOT, id=1, type="Bot"))
            for name in payload["labels"]:
                self.label(number, name, 1, BOT, "Bot")
            return self.issues[number]
        if not parts and query.get("state", "open") == "all":
            wanted = query["labels"].lower()
            return [i for i in self.issues.values() if wanted in {x["name"].lower() for x in i["labels"]}
                    and i["updated_at"] >= query.get("since", "")]
        if parts and int(parts[0]) not in self.issues and int(parts[0]) not in self.pulls:
            self.fail(404)
        if len(parts) == 1 and int(parts[0]) in self.pulls:
            # GitHub serves a pull request as an Issue too.
            return dict(number=int(parts[0]), title="", body="", state="open", labels=[], pull_request={})
        result = super().issue_route(method, parts, query, payload)
        if method in ("POST", "PATCH") and int(parts[0]) in self.issues:
            self.touch(int(parts[0]))
        return result

    def route(self, method, path, payload):
        if (method, path) == ("POST", REPO + "/git/refs"):
            if self.ref(payload["ref"]):
                self.fail(422)
            subprocess.run(["git", "--git-dir", self.bare, "update-ref", payload["ref"], payload["sha"], ""], env=GIT,
                           check=True)
            return dict(ref=payload["ref"], object=dict(sha=payload["sha"]))
        return super().route(method, path, payload)

    def job(self, project, files, command, allowed, timeout, enabled, session):
        kind = None if allowed is None else next((k for k in KINDS if (workspace.PROMPTS / (k + ".md")).exists()
                                                  and command[-1] == workspace.prompt(k)), None)
        if not kind:
            return super().job(project, files, command, allowed, timeout, enabled, session)
        assert allowed == [], kind
        task = json.loads(base64.b64decode(files[".issue-stage/task.json"]))
        with self.lock:
            self.jobs.append((kind, task))
        self.on_job(kind)
        if not enabled():
            raise workspace.InvalidSnapshot("paused")
        if kind == "delegate":
            answer = self.answer(task) if self.answer else self.delegations.pop(0) if self.delegations else COMPLETE
        elif kind == "child-review":
            answer = self.verdicts.pop(0) if self.verdicts else dict(verdict="pass", needs_human=False, reason="fine",
                                                                    findings=[])
        else:
            answer = self.plans.pop(0) if self.plans else dict(needs_human=False, reason="safe", summary="edit")
        return "log", {}, None if answer is None else base64.b64encode(json.dumps(answer).encode()).decode()


class MissionFixture(Fixture):
    def setUp(self):
        with patch.object(fake_github, "Hub", MissionHub):
            super().setUp()
        self.policy["max_children"] = 3

    def mission(self, number=12, **options):
        self.hub.issue(number)
        self.hub.label(number, "human:mission", **options)

    def children(self, number=12):
        return sorted(n for n, issue in self.hub.issues.items() if (mission.link(issue) or [None])[0] == str(number))

    def land(self, child, mission=12, text="built\n"):
        """What a finished child leaves behind."""
        self.hub.commit(f"issue-stage/{mission}", {"src/item.py": text})
        self.hub.issues[child].update(state="closed", state_reason="completed")
        self.hub.touch(child)
