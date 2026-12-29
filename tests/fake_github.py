"""A stateful GitHub stand-in: REST and GraphQL in memory, branches and claims in a real bare repository."""
import base64
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import RLock
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, unquote

from issue_stage.runner import config, engine, workspace
from issue_stage.runner.__main__ import Context, poll
from issue_stage.runner.journal import Journal

CONFIG = Path("deploy/ghes/runner.example.json")
BODY = "## Goal\nFix item\n## Scope\n- src/item.py\n## Acceptance Criteria\n- AC-1: Empty list works"
REPO = "example/atlas"
BOT = "issue-stage-bot"
DIRECTOR = 42
GIT = dict(PATH=os.defpath, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", LC_ALL="C",
           GIT_AUTHOR_NAME="Seed", GIT_AUTHOR_EMAIL="seed@example.invalid",
           GIT_COMMITTER_NAME="Seed", GIT_COMMITTER_EMAIL="seed@example.invalid")


class Crash(BaseException):
    """The runner process dies here. Nothing may run after it, not even cleanup."""


class Hub:
    token = "synthetic-token"
    until = 0

    def __init__(self, root):
        self.lock = RLock()
        self.clock = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
        self.url = f"file://{root}"
        self.bare = root / (REPO + ".git")
        self.bare.mkdir(parents=True)
        self.work = root / "seed"
        subprocess.run(["git", "init", "-q", "--bare", "--initial-branch=main", self.bare], env=GIT, check=True)
        subprocess.run(["git", "clone", "-q", self.bare, self.work], env=GIT, check=True, stderr=subprocess.DEVNULL)
        self.commit("main", {"src/item.py": "one\ntwo\nthree\n", "src/other.py": "x\n", "README.md": "atlas\n"})
        self.issues, self.events, self.comments, self.blocked = {}, {}, {}, {}
        self.pulls, self.reviews, self.statuses, self.inline = {}, {}, {}, {}
        self.edited, self.checks, self.version = {}, [], "3.19.0"
        self.mergeable = "clean"
        self.total = 0
        self.paths, self.writes = [], []
        self.serial = 100
        self.jobs = []
        self.failing = set()
        self.plans, self.verdicts = [], []
        self.edit = lambda n: {"src/item.py": f"one\nchange {n}\nthree\n"}
        self.on_job = lambda kind: None
        self.crash = None
        self.dead = False

    # --- git ---
    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.work, env=GIT, check=True, capture_output=True,
                              text=True).stdout.strip()

    def ref(self, name):
        run = subprocess.run(["git", "--git-dir", self.bare, "rev-parse", "-q", "--verify", name], env=GIT,
                             capture_output=True, text=True)
        return run.stdout.strip() or None

    def commit(self, branch, files, message="human change"):
        with self.lock:
            self.git("fetch", "-q", "origin")
            exists = self.ref("refs/heads/" + branch)
            self.git("checkout", "-q", "--detach", *([f"origin/{branch}"] if exists else []))\
                if exists else self.git("checkout", "-q", "--orphan", "seed-" + branch)
            for name, text in files.items():
                path = self.work / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
                self.git("add", name)
            self.git("commit", "-qm", message)
            self.git("push", "-q", "origin", "HEAD:refs/heads/" + branch)
            return self.git("rev-parse", "HEAD")

    # --- people ---
    def tick(self, seconds=1):
        self.clock += seconds

    def stamp(self):
        self.clock += 1
        return datetime.fromtimestamp(self.clock, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def next(self):
        self.serial += 1
        return self.serial

    def issue(self, number, body=BODY, ready=True, **options):
        self.issues[number] = dict(number=number, state="open", state_reason=None, title=f"Change {number}", body=body,
                                   labels=[], repository_url=f"https://api/repos/{REPO}")
        self.events[number], self.comments[number], self.blocked[number] = [], [], []
        if ready:
            self.label(number, "human:ready", **options)

    def label(self, number, name, actor=DIRECTOR, login="director", kind="User"):
        self.issues[number]["labels"].append(dict(name=name))
        self.record(number, "labeled", name, actor, login, kind)

    def unlabel(self, number, name, actor=DIRECTOR, login="director", kind="User"):
        self.issues[number]["labels"].remove(dict(name=name))
        self.record(number, "unlabeled", name, actor, login, kind)

    def record(self, number, event, name, actor, login, kind="User"):
        self.events[number].append(dict(id=self.next(), event=event, label=dict(name=name), created_at=self.stamp(),
                                        actor=dict(id=actor, login=login, type=kind)))

    def rewrite(self, number, body):
        self.issues[number]["body"] = body
        self.edited[number] = self.stamp()

    def review(self, state, body="please fix", login="independent-reviewer", number=None, sha=None):
        number = number or max(self.pulls)
        row = dict(id=self.next(), state=state, body=body, user=dict(login=login),
                   commit_id=sha or self.head(self.pulls[number]))
        self.reviews.setdefault(number, []).append(row)
        return row

    def close(self, number):
        self.pulls[number].update(state="closed", closed_at=self.stamp())

    def labels(self, number=7):
        return {row["name"] for row in self.issues[number]["labels"]}

    def stage(self, number=7):
        extra = {"agent:auto-approved", "agent:auto-merge"}
        rows = [n for n in self.labels(number) if n.startswith("agent:") and n not in extra]
        assert len(rows) <= 1, rows
        return rows[0].removeprefix("agent:") if rows else None

    def said(self, kind, number=7):
        return [c for c in self.comments.get(number, []) if f'"type":"{kind}"' in c["body"]]

    # --- API ---
    def head(self, pull):
        return self.ref("refs/heads/" + pull["ref"]) or pull["sha"]

    def show(self, pull):
        if pull["state"] == "open":
            pull["sha"] = self.head(pull)
        return dict(number=pull["number"], node_id=f"PR_{pull['number']}", state=pull["state"], draft=pull["draft"],
                    body=pull["body"], title=pull["title"], merged_at=pull["merged_at"], closed_at=pull.get("closed_at"), user=dict(login=pull["user"]),
                    mergeable_state="draft" if pull["draft"] else self.mergeable,
                    head=dict(ref=pull["ref"], sha=pull["sha"], repo=dict(full_name=REPO)),
                    base=dict(ref=pull["base"], sha=self.ref("refs/heads/main")))

    def now(self):
        return self.clock

    def before(self, what):
        if self.dead:
            raise Crash()
        self.writes.append(what)
        if self.crash == (len(self.writes), "before"):
            self.dead = True
            raise Crash()

    def after(self):
        if self.crash == (len(self.writes), "after"):
            self.dead = True
            raise Crash()

    def graphql(self, query, variables):
        with self.lock:
            if query.startswith("mutation"):
                self.before("ready")
                number = int(variables["id"].split("_")[1])
                self.pulls[number]["draft"] = False
                self.events.setdefault(number, []).append(dict(id=self.next(), event="ready_for_review",
                                                               created_at=self.stamp()))
                self.after()
                return {}
            return dict(repository=dict(issue=dict(lastEditedAt=self.edited.get(variables["number"]))))

    def __call__(self, path, payload=None, method=None):
        with self.lock:
            method = method or ("GET" if payload is None else "POST")
            self.paths.append((method, path))
            if method != "GET":
                self.before(f"{method} {path}")
            result = self.route(method, path, payload)
            if method != "GET":
                self.after()
            return deepcopy(result)

    def fail(self, code):
        raise HTTPError("", code, "", {}, None)

    def route(self, method, path, payload):
        if path == "/user":
            return dict(login=BOT)
        if path == "/meta":
            return dict(installed_version=self.version)
        path, _, query = path.partition("?")
        query = {k: v[0] for k, v in parse_qs(query).items()}
        if not path.startswith(REPO + "/"):
            self.fail(404)
        parts = path.removeprefix(REPO + "/").split("/")
        if parts[0] == "issues":
            return self.issue_route(method, parts[1:], query, payload)
        if parts[0] == "pulls":
            return self.pull_route(method, parts[1:], query, payload)
        if parts[:3] == ["git", "ref", "heads"]:
            return dict(object=dict(sha=self.ref("refs/heads/" + "/".join(parts[3:]))))
        if parts[:3] == ["git", "matching-refs", "heads"]:
            name = "refs/heads/" + "/".join(parts[3:])
            return [dict(ref=name, object=dict(sha=self.ref(name)))] if self.ref(name) else []
        if parts[0] == "compare":
            base, head = parts[1].split("...")
            self.git("fetch", "-q", "origin")
            rows = self.git("rev-list", "--reverse", f"{base}..{head}").split()
            return dict(behind_by=int(self.git("rev-list", "--count", f"{head}..{base}")),
                        commits=[dict(sha=s, commit=dict(message=self.git("log", "-1", "--format=%B", s))) for s in rows],
                        files=[dict(filename=f) for f in self.git("diff", "--name-only", f"{base}...{head}").split()])
        if parts[0] == "statuses":
            row = dict(payload, creator=dict(login=BOT), created_at=self.stamp())
            self.statuses.setdefault(parts[1], []).insert(0, row)
            return row
        if parts[0] == "commits" and parts[2] == "statuses":
            return self.statuses.get(parts[1], [])
        if parts[0] == "commits" and parts[2] == "status":
            latest = {}
            for row in reversed(self.statuses.get(parts[1], [])):
                latest[row["context"]] = row
            return dict(statuses=list(latest.values()))
        if parts[0] == "commits" and parts[2] == "check-runs":
            return dict(check_runs=self.checks, total_count=self.total or len(self.checks))
        raise AssertionError((method, path))

    def issue_route(self, method, parts, query, payload):
        if not parts:
            wanted = unquote(query["labels"]).lower()
            return [i for i in self.issues.values() if i["state"] == "open"
                    and wanted in {x["name"].lower() for x in i["labels"]}]
        number = int(parts[0])
        if parts[1:] == ["comments"]:
            rows = self.comments.setdefault(number, [])
            if method == "POST":
                stamp = self.stamp()
                rows.append(dict(id=self.next(), body=payload["body"], user=dict(login=BOT), created_at=stamp,
                                 updated_at=stamp))
            return rows
        if parts[1:] == ["events"]:
            return self.events.get(number, [])
        issue = self.issues[number]
        if len(parts) == 1:
            if method == "PATCH":
                issue.update(payload)
            return issue
        if parts[1] == "labels":
            for name in payload["labels"] if method == "POST" else [unquote(parts[2])]:
                present = name in {x["name"] for x in issue["labels"]}
                if method == "DELETE":
                    if not present:
                        self.fail(404)
                    self.unlabel(number, name, 1, BOT, "Bot")
                elif not present:
                    self.label(number, name, 1, BOT, "Bot")
            return issue["labels"]
        if parts[1:] == ["dependencies", "blocked_by"]:
            return [self.issues[n] if type(n) is int else n for n in self.blocked[number]]
        raise AssertionError(parts)

    def pull_route(self, method, parts, query, payload):
        if not parts:
            if method == "GET":
                ref = unquote(query["head"]).split(":")[1]
                return [self.show(p) for p in self.pulls.values() if p["ref"] == ref]
            if any(p["ref"] == payload["head"] and p["state"] == "open" for p in self.pulls.values()):
                self.fail(422)
            number = 900 + len(self.pulls)
            self.pulls[number] = dict(number=number, ref=payload["head"], base=payload["base"], state="open",
                                      draft=payload["draft"], body=payload["body"], merged_at=None, user=BOT,
                                      title=payload["title"], sha=self.ref("refs/heads/" + payload["head"]))
            return self.show(self.pulls[number])
        pull = self.pulls[int(parts[0])]
        if len(parts) == 1:
            return self.show(pull)
        if parts[1] == "merge":
            if payload["sha"] != self.head(pull):
                self.fail(409)
            if pull["draft"] or self.mergeable == "refused":
                self.fail(405)
            self.merged = payload
            self.merge(pull)
            return dict(merged=True)
        if parts[1] == "reviews" and len(parts) == 2:
            return self.reviews.get(pull["number"], [])
        if parts[1] == "reviews":
            return self.inline.get(int(parts[2]), [])
        raise AssertionError(parts)

    def merge(self, pull):
        self.git("fetch", "-q", "origin")
        self.git("checkout", "-q", "--detach", "origin/" + pull["base"])
        self.git("merge", "-q", "--no-ff", "-m", "merge", self.head(pull))
        self.git("push", "-q", "origin", "HEAD:refs/heads/" + pull["base"])
        stamp = self.stamp()
        pull.update(state="closed", merged_at=stamp, closed_at=stamp, sha=self.head(pull))

    # --- agent and check containers ---
    def job(self, project, files, command, allowed, timeout, enabled, session):
        kind = "check"
        if allowed is not None:
            kind = next(k for k in ("plan", "implement", "rework", "review") if command[-1] == workspace.prompt(k))
        else:
            kind = next(k for k, v in project["checks"].items() if v == command)
        task = None
        if allowed is not None:
            task = json.loads(base64.b64decode(files[".issue-stage/task.json"]))
        with self.lock:
            self.jobs.append((kind, task))
            count = len(self.jobs)
        self.on_job(kind)
        if not enabled():
            raise workspace.InvalidSnapshot("paused")
        if allowed is None:
            if kind in self.failing:
                raise workspace.JobFailed(1, "failed " + self.token)
            return "ok", {}, None
        if not allowed:
            rows = self.plans if kind == "plan" else self.verdicts
            default = dict(needs_human=False, reason="safe", summary="edit") if kind == "plan" else \
                dict(verdict="pass", needs_human=False, reason="fine", findings=[])
            answer = rows.pop(0) if rows else default
            return "log", {}, None if answer is None else base64.b64encode(json.dumps(answer).encode()).decode()
        return "log", {k: base64.b64encode(v.encode()).decode() for k, v in self.edit(count).items()}, None

    def kinds(self):
        return [kind for kind, _ in self.jobs]


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.hub = Hub(self.root)
        self.cfg = config.load(CONFIG)
        self.cfg["github"]["base_url"] = self.hub.url
        self.cfg["runner"]["publish"] = True
        self.project = self.cfg["projects"][0]
        self.policy = self.project["label_approval"] = dict(
            approver_ids=[DIRECTOR], allowed_files=["src/item.py", "src/new.py"], max_attempts=2,
            auto_approve=True, auto_merge=True, merge_method="merge")
        real = workspace.Git.git

        def git(tool, *args, **options):
            if args[0] != "push":
                return real(tool, *args, **options)
            self.hub.before("push " + args[-1].rpartition(":")[2])
            result = real(tool, *args, **options)
            self.hub.after()
            return result
        # Time stands still inside a cycle. Tests about the wait for CI restore the real value.
        for target, name, value in ((engine, "CI_SETTLE", 0), (workspace, "PROTOCOLS", "file"), (workspace, "isolated", self.hub.job),
                                    (workspace.Workspace, "preflight", lambda tool: None), (workspace.Git, "git", git)):
            mock = patch.object(target, name, value)
            mock.start()
            self.addCleanup(mock.stop)
        self.count = 0
        self.context = self.runner()

    def runner(self, logs=None, enabled=lambda: True):
        """A new process: nothing carries over from the previous one."""
        self.count += 1
        root = self.root / f"process-{self.count}"
        root.mkdir()
        session = f"session{self.count}"
        return Context(self.cfg, self.hub, session, Journal(logs, "runner", session, self.hub.token), enabled, root)

    def cycle(self, number=7, context=None):
        row = poll(context or self.context)[0]
        self.assertEqual(row["status"], "OK", row)
        return next((r["status"] for r in row["results"] if r["issue"] == number), None)

    def settle(self, number=7, limit=12):
        for _ in range(limit):
            before = len(self.hub.writes)
            status = self.cycle(number)
            if len(self.hub.writes) == before or status == "DONE":
                break
            self.hub.tick(30)
        return status
