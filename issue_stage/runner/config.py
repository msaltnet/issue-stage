"""Trusted local policy. No project commands or authorization from GitHub text."""
import json
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from ..snapshot import SHA, integer, json_object, mapping, require, string

READY = "human:ready"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
FILE = re.compile(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*(/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*)*")
HASH = re.compile("[0-9a-f]{64}")


def load(path):
    raw = path.read_text()
    if raw.lstrip().startswith("{"):
        config = json.loads(raw, object_pairs_hook=json_object)
    else:
        import yaml
        config = yaml.safe_load(raw)
    github = config["github"]
    host = urlsplit(github["base_url"])
    require(host.scheme == "https" and host.hostname and not host.username and not host.password
            and host.netloc == host.hostname + (f":{host.port}" if host.port else "")
            and github["base_url"] == "https://" + host.netloc, "GHES origin")
    string(github["token_env"], "PAT variable", re.compile("[A-Z][A-Z0-9_]+"))
    string(github["bot"], "bot", NAME)
    if "schedule" in config:
        schedule = config["schedule"]
        ZoneInfo(schedule["timezone"])
        for key in ("start", "end"):
            string(schedule[key], key, re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]"))
        require(schedule["start"] != schedule["end"], "nonempty window")
    runner = config["runner"]
    require(type(runner["publish"]) is bool and type(runner.get("paused", False)) is bool
            and "auto_merge" not in runner, "mode")
    for key, low, high in (("interval_seconds", 5, 3600), ("max_concurrent_jobs", 1, 8),
                           ("timeout_seconds", 10, 3600)):
        require(integer(runner[key], key, low) <= high, key)
    string(runner["trigger_label"], "label")
    require(config["agent"].get("engine", "opencode") == "opencode", "engine")
    string(config["agent"]["model"], "model", re.compile("[A-Za-z0-9][A-Za-z0-9_./:-]*"))
    require(config["projects"], "projects")
    seen = set()
    for project in config["projects"]:
        repo = project["repo"]
        require(len(repo.split("/")) == 2 and all(NAME.fullmatch(x) for x in repo.split("/"))
                and repo.lower() not in seen, "unique repository")
        seen.add(repo.lower())
        string(project["base"], "base", FILE)
        require(not project["base"].startswith("issue-stage/") and ".." not in project["base"],
                "reserved branch")
        require(project.get("max_concurrent_jobs", 1) == 1, "one writer per project")
        string(project["reviewer"], "reviewer", NAME)
        require(project["reviewer"].lower() != github["bot"].lower(), "independent reviewer")
        if runner["publish"]:
            string(project["image"], "pinned image", re.compile(r"[a-z0-9./:_-]+@sha256:[0-9a-f]{64}"))
            string(project["network"], "network", NAME)
            require(project["network"] not in ("host", "bridge", "default"), "dedicated network")
            require(set(project["checks"]) == {"ut", "e2e", "docs"}, "required checks")
            for argv in project["checks"].values():
                require(type(argv) is list and argv and all(type(a) is str and a for a in argv), "argv")
        if "label_approval" in project:
            policy = mapping(project["label_approval"], "label approval")
            require(runner["trigger_label"] == READY and not project.get("assignee")
                    and project.get("approvals", {}) == {}, "exclusive label mode")
            ids = policy["approver_ids"]
            require(type(ids) is list and ids and all(type(i) is int and i > 0 for i in ids), "approvers")
            files = policy["allowed_files"]
            require(type(files) is list and files and all(FILE.fullmatch(f) for f in files), "allowed files")
            require(integer(policy["max_attempts"], "attempts", 1) <= 10, "attempt budget")
            # Optional: without it the project runs no Mission.
            if "max_children" in policy:
                require(integer(policy["max_children"], "child budget", 1) <= 50, "child budget")
            # Delegation is on unless the operator turns it off.
            for key in ("auto_approve", "auto_merge"):
                require(type(policy.setdefault(key, True)) is bool, key)
            require(policy.setdefault("merge_method", "merge") in ("merge", "squash", "rebase"), "merge method")
            continue
        for key, task in mapping(project["approvals"], "approvals").items():
            string(key, "issue", re.compile("[1-9][0-9]*"))
            string(task["revision"], "revision", HASH)
            string(task["base_sha"], "base", SHA)
            require(type(task["files"]) is list and task["files"] and
                    all(FILE.fullmatch(f) for f in task["files"]), "exact paths")
            require(1 <= integer(task["max_attempts"], "attempts") <= 10, "attempt budget")
            string(task["acceptance"], "acceptance")
    return config
