"""A single host owns a durable ledger. Reconcile before every remote change."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from threading import BoundedSemaphore
import subprocess
import tempfile
from urllib.parse import quote

from .api import pages, revision
from .workspace import Workspace
from .labels import STOP, names
from ..concurrent import VERIFIERS
from ..quality import FANOUT
from ..recovery import digest, save_state
from ..snapshot import load_json, require


SLOTS = BoundedSemaphore(VERIFIERS)


class Task:
    def __init__(self, config, project, number, api, state, enabled, *, guard=None):
        self.label_guard = guard
        self.config, self.project, self.number = config, project, number
        self.api, self.enabled = api, enabled
        self.policy = project["approvals"][number]
        self.repo = project["repo"]
        self.branch = "issue-stage/" + number
        self.bot = config["github"]["bot"]
        self.path = state / (digest([config["github"]["base_url"], self.repo, number]) + ".json")
        self.binding = digest([dict(project, approvals={number: self.policy}), config["github"], config["agent"]])
        self.record = dict(phase="NEW", attempt=0)
        if self.path.exists():
            data = load_json(self.path)
            self.record = data["record"]
            require(data["checksum"] == digest([self.binding, self.record]), "policy or state changed")

    def save(self, phase, **fields):
        self.record.update(phase=phase, **fields)
        fd = os.open(self.path.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            save_state(self.path, fd, dict(record=self.record, checksum=digest([self.binding, self.record])))
        finally:
            os.close(fd)

    def endpoint(self, suffix):
        return self.repo + "/" + suffix

    def observe(self):
        require(self.enabled(), "paused")
        issue = self.api(self.endpoint("issues/" + self.number))
        require(STOP not in names(issue), "stop label")
        require("pull_request" not in issue and issue["state"] == "open"
                and str(issue["number"]) == self.number and revision(issue) == self.policy["revision"]
                and self.config["runner"]["trigger_label"] in {x["name"] for x in issue["labels"]},
                "issue changed")
        if self.project.get("assignee"):
            require(self.project["assignee"] in {a["login"] for a in issue["assignees"]}, "assignee")
        base = self.project["base"]
        require(self.api(self.endpoint("git/ref/heads/" + base))["object"]["sha"] == self.policy["base_sha"],
                "base changed")
        if self.label_guard:
            self.label_guard.verify(issue, self.policy["base_sha"])
        refs = self.api(self.endpoint("git/matching-refs/heads/" + self.branch))
        matches = [r["object"]["sha"] for r in refs if r["ref"] == "refs/heads/" + self.branch]
        require(len(matches) <= 1, "branch ambiguity")
        head = matches[0] if matches else None
        selector = quote(self.repo.split("/")[0] + ":" + self.branch, safe="")
        pulls = pages(self.api, self.endpoint("pulls?state=all&head=" + selector))
        require(len(pulls) <= 1, "PR ambiguity")
        pr, review = None, None
        if pulls:
            p = pulls[0]
            require(p["state"] == "open" and p["user"]["login"] == self.bot
                    and p["head"]["repo"]["full_name"] == self.repo and p["head"]["ref"] == self.branch
                    and p["head"]["sha"] == head and p["base"]["ref"] == base
                    and p["base"]["sha"] == self.policy["base_sha"]
                    and self.marker() in p["body"], "PR changed")
            pr = p["number"]
            reviews = pages(self.api, self.endpoint(f"pulls/{pr}/reviews"))
            for row in reviews:
                if (row["user"]["login"] == self.project["reviewer"] and row["commit_id"] == head
                        and row["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")):
                    review = (row["id"], row["state"], row["body"])
        require(self.enabled(), "paused")
        return issue, head, pr, review

    def marker(self):
        return f"<!-- issue-stage:{self.binding} -->"

    def guard(self, expected):
        current = self.observe()
        require(current[1:] == expected[1:], "remote changed")

    def tests(self, workspace):
        def run(gate):
            require(self.enabled(), "paused")
            try:
                with SLOTS:
                    require(self.enabled(), "paused")
                    workspace.check(gate)
                return "PASS"
            except subprocess.CalledProcessError:
                return "FAIL"
        with ThreadPoolExecutor(3) as pool:
            return dict(zip(FANOUT, pool.map(run, FANOUT)))

    def implement(self, snapshot):
        issue, head, pr, review = snapshot
        attempt = self.record["attempt"] + 1
        if attempt > self.policy["max_attempts"]:
            return "BUDGET"
        self.guard(snapshot)
        self.save("WORKING", attempt=attempt)
        with tempfile.TemporaryDirectory() as temp:
            workspace = Workspace(self.config, self.project, Path(temp) / "repo", self.api.token,
                                  self.label_guard or self.enabled)
            workspace.checkout(self.branch if head else self.project["base"], head or self.policy["base_sha"])
            self.guard(snapshot)
            prompt = json.dumps(dict(title=issue["title"], description=issue["body"], review=review,
                                     files=self.policy["files"], acceptance=self.policy["acceptance"]))
            candidate = workspace.implement(self.policy, prompt)
            self.guard(snapshot)
            checks = self.tests(workspace)
            if set(checks.values()) != {"PASS"}:
                self.save("FAILED", checks=checks, candidate=candidate, original=head)
                return self.failure(snapshot)
            self.guard(snapshot)
            self.save("PUSH", head=candidate, pr=pr, checks=checks)
            workspace.push(self.branch, head)
        return "PUSH"

    def failure(self, snapshot):
        r = self.record
        require(snapshot[1] == r["original"], "failure head changed")
        path = self.endpoint("issues/" + self.number + "/comments")
        evidence = " · ".join(f"{k} {r['checks'][k]}" for k in FANOUT)
        body = f"Local checks failed before push · `{r['candidate']}` · {evidence}\n\n{self.marker()}"
        matches = [c for c in pages(self.api, path) if c["user"]["login"] == self.bot and c["body"] == body]
        require(len(matches) <= 1, "failure report ambiguity")
        if not matches:
            require(r["phase"] == "FAILED", "uncertain failure report")
            self.guard(snapshot)
            self.save("FAILURE_COMMENT")
            self.api(path, dict(body=body))
        return "FAILED"

    def reconcile(self):
        snapshot = self.observe()
        _, head, pr, review = snapshot
        record = self.record
        phase = record["phase"]
        if phase == "NEW":
            require(not head and not pr, "foreign branch")
            return self.implement(snapshot)
        if phase == "CHECKING":
            return "HOLD"
        if phase == "WORKING":
            return "HOLD"
        if phase in ("FAILED", "FAILURE_COMMENT"):
            return self.failure(snapshot)
        require(head and head == record["head"], "unconfirmed push")
        if phase == "PUSH" and not pr and not record["pr"]:
            self.guard(snapshot)
            self.save("PR")
            self.api(self.endpoint("pulls"), dict(title=f"Issue #{self.number}", head=self.branch,
                     base=self.project["base"], draft=True, body=f"Refs #{self.number}\n\n{self.marker()}"))
            return "PR"
        require(pr and record["pr"] in (None, pr), "unconfirmed PR")
        if phase in ("PR", "PUSH"):
            self.save("REPORT", pr=pr, result="pending", review=None)
        if record["review"] is not None and (not review or review[:2] != (record["review"], "APPROVED")):
            self.save("REPORT", result="pending", review=None, revoked=record["review"])
        if record["phase"] in ("REPORT", "STATUS", "COMMENT"):
            return self.publish(snapshot)
        if review and review[1] == "CHANGES_REQUESTED":
            return self.implement(snapshot)
        if not review or review[1] != "APPROVED":
            return "REVIEW"
        if record["review"] == review[0]:
            self.publish(snapshot)
            return "CHECKED" if record["result"] == "success" else "FAILED"
        self.save("CHECKING")
        with tempfile.TemporaryDirectory() as temp:
            workspace = Workspace(self.config, self.project, Path(temp) / "repo", self.api.token,
                                  self.label_guard or self.enabled)
            workspace.checkout(self.branch, head)
            self.guard(snapshot)
            checks = self.tests(workspace)
        self.guard(snapshot)
        result = "success" if set(checks.values()) == {"PASS"} else "failure"
        self.save("REPORT", review=review[0], result=result, checks=checks)
        return self.publish(snapshot)

    def publish(self, snapshot):
        _, head, pr, review = snapshot
        r = self.record
        if r["review"] is not None:
            require(review and review[:2] == (r["review"], "APPROVED"), "review changed")
        context = "issue-stage/local"
        description = f"Issue Stage #{self.number} review {r['review'] or 'required'}"
        if r.get("revoked") and r["review"] is None:
            description += f" after {r['revoked']}"
        statuses = pages(self.api, self.endpoint(f"commits/{head}/statuses"))
        latest = next((s for s in statuses if s["context"] == context), None)
        confirmed = latest and latest["creator"]["login"] == self.bot and latest["state"] == r["result"] \
            and latest["description"] == description
        if not confirmed:
            require(r["phase"] == "REPORT", "uncertain status")
            self.guard(snapshot)
            self.save("STATUS")
            self.api(self.endpoint("statuses/" + head), dict(state=r["result"], context=context,
                                                           description=description))
            return "STATUS"
        path = self.endpoint("issues/" + self.number + "/comments")
        evidence = " · ".join(f"{k} {r['checks'][k]}" for k in FANOUT)
        body = f"PR #{pr} · `{head}` · {description} · {evidence}\n\n{self.marker()}"
        comments = pages(self.api, path)
        matches = [c for c in comments if c["user"]["login"] == self.bot and c["body"] == body]
        require(len(matches) <= 1, "duplicate comment")
        if not matches:
            require(r["phase"] not in ("COMMENT", "PUBLISHED"), "uncertain comment")
            self.guard(snapshot)
            self.save("COMMENT")
            self.api(path, dict(body=body))
            return "COMMENT"
        if r["phase"] != "PUBLISHED":
            self.save("PUBLISHED")
        return "PUBLISHED"
