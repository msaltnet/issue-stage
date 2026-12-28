"""Poll one GHES origin from a single Linux host. Observation is the default."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import signal
from threading import Event
from time import time
from zoneinfo import ZoneInfo

from .api import Backoff, Client, pages, revision
from .config import load
from .engine import Task
from .labels import LabelGuard, evaluate
from .workspace import idle
from ..recovery import digest, save_state
from ..snapshot import load_json, require


def in_window(config, now):
    if "schedule" not in config:
        return True
    schedule = config["schedule"]
    current = now.astimezone(ZoneInfo(schedule["timezone"])).strftime("%H:%M")
    start, end = schedule["start"], schedule["end"]
    return start <= current < end if start < end else current >= start or current < end


def project_tick(config, project, api, state, enabled):
    repo = project["repo"]
    runner = config["runner"]
    results = []
    discovery = "OK"
    label_mode = "label_approval" in project
    numbers = dict.fromkeys(project.get("approvals", {}))
    try:
        cursor = state / ("cursor-" + digest([config["github"]["base_url"], repo]) + ".json")
        previous = load_json(cursor) if cursor.exists() else {}
        start = int(time())
        path = repo + "/issues?state=open&sort=updated&direction=desc"
        if label_mode:
            # A PR review need not change the Issue timestamp.
            path += "&labels=agent%3Aready"
        elif previous.get("ticks", 0) % 20 and previous["start"] <= start:
            since = datetime.fromtimestamp(previous["start"] - 120, timezone.utc)
            path += "&since=" + since.strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            issues = pages(api, path)
        except Backoff:
            raise
        except Exception:
            # Static approvals can still be read directly if discovery fails.
            issues = []
            discovery = "HOLD"
        for issue in issues:
            if ("pull_request" not in issue and issue["state"] == "open"
                    and runner["trigger_label"] in {label["name"] for label in issue["labels"]}):
                if label_mode:
                    numbers[str(issue["number"])] = None
                else:
                    results.append(dict(issue=issue["number"], revision=revision(issue), status="OBSERVED"))
        base = api(repo + "/git/ref/heads/" + project["base"])["object"]["sha"]
        fd = os.open(state, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if discovery == "OK":
                save_state(cursor, fd, dict(start=start, ticks=previous.get("ticks", 0) + 1))
        finally:
            os.close(fd)
        # Never depend on issue.updated_at to find PR-only changes or recover an in-flight write.
        for number in numbers:
            if not enabled():
                break
            try:
                selected, guard = project, None
                if label_mode:
                    issue = api(repo + "/issues/" + number)
                    status, policy, grant = evaluate(config, project, number, api, issue, base,
                                                     publish_state=state if runner["publish"] else None)
                    if not grant:
                        results.append(dict(issue=int(number), status=status))
                        continue
                    selected = dict(project, approvals={number: policy})
                    guard = LabelGuard(config, project, number, api, policy, grant, enabled)
                task = Task(config, selected, number, api, state, enabled, guard=guard)
                if runner["publish"]:
                    status = task.reconcile()
                else:
                    task.observe()
                    status = "DRY_RUN"
                result = dict(issue=int(number), status=status, attempt=task.record["attempt"],
                              head=task.record.get("head"), pr=task.record.get("pr"))
                if guard:
                    result["approval_event"] = grant[0]
                results.append(result)
            except Backoff:
                raise
            except Exception as error:
                results.append(dict(issue=int(number), status="HOLD", error=type(error).__name__))
        return dict(repo=repo, base=base, results=results, status=discovery)
    except Exception as error:
        return dict(repo=repo, status="HOLD", error=type(error).__name__, results=results)


def poll(config, api, state, enabled):
    if config["runner"]["publish"]:
        try:
            require(api("/user")["login"] == config["github"]["bot"], "bot identity")
        except Exception:
            return [dict(status="HOLD", error="identity_unconfirmed", results=[])]
    with ThreadPoolExecutor(config["runner"]["max_concurrent_jobs"]) as pool:
        jobs = [pool.submit(project_tick, config, project, api, state, enabled)
                for project in config["projects"]]
        return [job.result() for job in jobs]


def run(args):
    state = args.state_dir.resolve()
    state.mkdir(parents=True, mode=0o700, exist_ok=True)
    stop = state / "STOP"
    status = state / "status.json"
    if args.action == "status":
        print(json.dumps(dict(stopped=stop.exists(), last=load_json(status) if status.exists() else None)))
        return 0
    if args.action == "stop":
        stop.touch(mode=0o600)
        return 0
    fd = os.open(state, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "resume":
            stop.unlink(missing_ok=True)
            return 0
        config = load(args.config)
        api = Client(config["github"])
        done = Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: done.set())

        def running():
            return not done.is_set() and not stop.exists() and load(args.config) == config

        def enabled():
            return running() and in_window(config, datetime.now(timezone.utc))

        api.enabled = enabled
        delay = config["runner"]["interval_seconds"]
        while running():
            if not enabled():
                rows = [dict(status="OUTSIDE_WINDOW", results=[])]
            elif config["runner"]["publish"] and not idle():
                rows = [dict(status="HOLD", error="worker_still_present", results=[])]
            else:
                rows = poll(config, api, state, enabled)
            report = dict(timestamp=int(time()), publish=config["runner"]["publish"], projects=rows)
            save_state(status, fd, report)
            print(json.dumps(report), flush=True)
            failed = any(row.get("status") == "HOLD" or any(
                item["status"] in ("HOLD", "FAILED", "BUDGET") for item in row["results"]) for row in rows)
            if args.action == "once":
                return int(failed)
            wait = max(delay, int(api.until - time()) + 1)
            unavailable = all(row.get("status") == "HOLD" and not row["results"] for row in rows)
            delay = min(3600, delay * 2) if unavailable else config["runner"]["interval_seconds"]
            for _ in range(wait):
                if done.wait(1) or stop.exists():
                    break
        return 0
    finally:
        os.close(fd)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "once", "stop", "resume", "status"))
    parser.add_argument("--config", type=Path, default=Path("runner.json"))
    parser.add_argument("--state-dir", type=Path, default=Path(".runner-state"))
    try:
        code = run(parser.parse_args())
    except Exception as error:
        print(json.dumps(dict(status="STOP", error=type(error).__name__)))
        code = 2
    raise SystemExit(code)
