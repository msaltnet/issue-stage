"""Opt-in GHES label authorization. Only trusted configuration sets execution limits."""
from datetime import datetime
import os
import re
from threading import Lock
from time import monotonic

from .api import pages, revision
from .config import FILE
from ..recovery import digest, save_state
from ..snapshot import SHA, integer, load_json, require, string

READY = "agent:ready"
APPROVED = "agent:approved"
STOP = "agent:stop"
PREFIX = "<!-- issue-stage-plan:"


def names(issue):
    return {label["name"] for label in issue["labels"]}


def contract(issue, base, policy):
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
    require(sections.get("Goal"), "goal")
    files = []
    for line in sections["Scope"]:
        path = line.removeprefix("- ")
        require(line.startswith("- ") and FILE.fullmatch(path) and path in policy["allowed_files"]
                and path not in files, "scope")
        files.append(path)
    criteria = sections["Acceptance Criteria"]
    require(files and criteria and all(re.fullmatch(rf"- AC-{i}: \S.*", line)
                                       for i, line in enumerate(criteria, 1)), "criteria")
    return dict(files=files, acceptance="\n".join(criteria), revision=revision(issue),
                base_sha=string(base, "base", SHA), max_attempts=policy["max_attempts"])


def timestamp(row):
    return datetime.strptime(row["created_at"], "%Y-%m-%dT%H:%M:%SZ")


def events(api, path, labels):
    latest = {}
    for row in pages(api, path + "/events"):
        if row["event"] not in ("labeled", "unlabeled"):
            continue
        name = row["label"]["name"]
        if name not in (READY, APPROVED, STOP):
            continue
        if name in latest:
            require(timestamp(row) > timestamp(latest[name]), "ambiguous event order")
        latest[name] = row
    for name in (READY, APPROVED, STOP):
        require((latest.get(name, {}).get("event") == "labeled") == (name in labels),
                "inconsistent label history")
    return latest


def plan(config, project, number, task, history):
    key = digest([config["github"], config["agent"], project, number, task,
                  history[READY]["id"], history.get(STOP, {}).get("id")])
    paths = ", ".join(f"`{path}`" for path in task["files"])
    return (f"{PREFIX}{key} -->\n"
            f"**Issue #{number} 실행 계획**\n\n"
            f"- 변경 허용 파일 {paths}\n"
            f"- 기준 `{project['base']}` · `{task['base_sha']}`\n"
            f"- Issue revision `{task['revision']}`\n"
            f"- 최대 {task['max_attempts']}회 · UT/E2E/Docs 검사 후 Draft PR\n\n"
            "현재 본문과 완료 조건을 검토한 승인자가 `agent:approved`를 추가하세요. "
            "중단하려면 `agent:stop`을 추가하세요.")


def post_plan(api, path, body, state, origin):
    # An uncertain POST must be reconciled by reading comments, never retried blindly.
    ledger = state / ("plan-" + digest([origin, path]) + ".json")
    marker = digest(body)
    if ledger.exists():
        require(load_json(ledger)["marker"] != marker, "unconfirmed plan")
    fd = os.open(state, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        save_state(ledger, fd, dict(marker=marker))
    finally:
        os.close(fd)
    api(path, dict(body=body))


def evaluate(config, project, number, api, issue, base, *, publish_state=None):
    labels = names(issue)
    if STOP in labels:
        return "STOPPED", None, None
    require(issue["state"] == "open" and "pull_request" not in issue
            and str(issue["number"]) == number and READY in labels, "assignment")
    policy = project["label_approval"]
    task = contract(issue, base, policy)
    path = project["repo"] + "/issues/" + number
    history = events(api, path, labels)
    body = plan(config, project, number, task, history)
    comments = path + "/comments"
    plans = [c for c in pages(api, comments) if c["user"]["login"] == config["github"]["bot"]
             and c["body"].startswith(PREFIX)]
    current = plans[-1] if plans and plans[-1]["body"] == body else None
    if current:
        require(current["created_at"] == current["updated_at"], "edited plan")
    if APPROVED not in labels:
        if not current and publish_state is not None:
            post_plan(api, comments, body, publish_state, config["github"]["base_url"])
            return "PLANNED", None, None
        return "PENDING", None, None
    event = history[APPROVED]
    actor = event["actor"]
    actor_id = integer(actor["id"], "actor", 1)
    require(actor["type"] == "User" and actor["login"].lower() != config["github"]["bot"].lower()
            and actor_id in policy["approver_ids"], "unauthorized actor")
    require(current and timestamp(current) < timestamp(event), "approve after plan")
    return "APPROVED", task, (integer(event["id"], "approval event", 1), actor_id)


class LabelGuard:
    """Recheck the grant at write boundaries and periodically inside Docker jobs."""
    def __init__(self, config, project, number, api, policy, grant, enabled):
        self.args = config, project, number, api
        self.policy, self.grant, self.enabled = policy, grant, enabled
        self.lock = Lock()
        self.next_check = 0
        self.valid = True

    def verify(self, issue, base):
        _, policy, grant = evaluate(*self.args, issue, base)
        require(policy == self.policy and grant == self.grant, "approval changed")

    def __call__(self):
        if not self.enabled():
            return False
        with self.lock:
            if self.valid and monotonic() >= self.next_check:
                config, project, number, api = self.args
                self.valid = False
                issue = api(project["repo"] + "/issues/" + number)
                base = api(project["repo"] + "/git/ref/heads/" + project["base"])["object"]["sha"]
                self.verify(issue, base)
                self.next_check = monotonic() + min(15, config["runner"]["interval_seconds"])
                self.valid = True
            return self.valid and self.enabled()
