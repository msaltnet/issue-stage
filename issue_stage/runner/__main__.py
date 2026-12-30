"""Poll one GHES origin. Observation is the default and any number of runners may share the work."""
import argparse
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import sys
import tempfile
from threading import Event
from time import time
from urllib.parse import quote
from zoneinfo import ZoneInfo

from .api import Backoff, Client, pages, revision
from .claims import Claims
from .config import NAME, READY, load
from .engine import Decision, Facts, Task, Unsettled
from .journal import Journal, progress
from .labels import BLOCKED, CHECKED, DELEGATED, NEEDS_REVIEW, PLANNED, VERIFYING, WAITING, WORKING, names
from .watch import PULSE, RELOAD, supervise
from .workspace import remove_session
from ..snapshot import require

SWEEP = 10


class Context:
    """What one runner process shares between its projects."""
    def __init__(self, config, api, session, journal, enabled, root):
        self.config, self.api, self.session = config, api, session
        self.journal, self.enabled, self.root = journal, enabled, Path(root)
        self.publish = config["runner"]["publish"] and not config["runner"].get("paused", False)
        self.dependencies = None
        self.cycle = 0
        self.stores = {}

    def claims(self, project):
        repo = project["repo"]
        if repo not in self.stores:
            self.stores[repo] = Claims(self.config, project, self.root / f"claims-{len(self.stores)}-{secrets.token_hex(4)}",
                                       self.api.token, self.session, self.journal.name, self.api.now)
        return self.stores[repo]

    def age(self, stamp):
        then = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return self.api.now() - then.timestamp()

    def connect(self):
        """Confirm who we are and whether this server knows blocked-by relations (GHES 3.19)."""
        if self.config["runner"]["publish"]:
            require(self.api("/user")["login"].lower() == self.config["github"]["bot"].lower(), "bot identity")
        if self.dependencies is None:
            version = self.api("/meta").get("installed_version")
            known = re.match(r"(\d+)\.(\d+)", version or "")
            self.dependencies = not known or tuple(map(int, known.groups())) >= (3, 19)
            if not self.dependencies:
                self.journal.event("dependencies_unsupported", detail="blocked by needs GHES 3.19 or later")
            self.journal.progress(dependencies=self.dependencies)


def in_window(config, now):
    if "schedule" not in config:
        return True
    schedule = config["schedule"]
    current = now.astimezone(ZoneInfo(schedule["timezone"])).strftime("%H:%M")
    start, end = schedule["start"], schedule["end"]
    return start <= current < end if start < end else current >= start or current < end


def discover(ctx, project):
    """Assigned Issues and delegated ones, plus ones that lost human:ready and still carry our labels."""
    found = {}
    labels = [READY, DELEGATED]
    if ctx.cycle % SWEEP == 1:
        labels += [WAITING, PLANNED, WORKING, VERIFYING, NEEDS_REVIEW, CHECKED, BLOCKED]
    for label in labels:
        for issue in pages(ctx.api, f"{project['repo']}/issues?state=open&sort=created&direction=asc"
                                    f"&labels={quote(label, safe='')}"):
            if "pull_request" not in issue:
                found[str(issue["number"])] = issue
    return found


def observed(ctx, project):
    trigger = ctx.config["runner"]["trigger_label"]
    issues = pages(ctx.api, f"{project['repo']}/issues?state=open&sort=updated&direction=desc"
                            f"&labels={quote(trigger, safe='')}")
    return [dict(issue=issue["number"], revision=revision(issue), status="OBSERVED")
            for issue in issues if "pull_request" not in issue and trigger.lower() in names(issue)]


def project_tick(ctx, project):
    repo = project["repo"]
    results = {}

    def hold(number, error):
        # Not something a person decided. The next cycle looks again.
        results[number] = dict(issue=int(number), status="HOLD", error=type(error).__name__)
        ctx.journal.event("error", repo=repo, issue=int(number), error=type(error).__name__, detail=str(error)[:500])
        ctx.journal.issue(repo, number, status="HOLD", error=type(error).__name__)

    def settle(number, decision, **extra):
        results[number] = dict(issue=int(number), status=decision.status, **extra)

    try:
        if "label_approval" not in project:
            return dict(repo=repo, status="OK", results=observed(ctx, project))
        found = discover(ctx, project)
        ctx.journal.keep(repo, set(found))
        queue = []
        for number in found:
            if not ctx.enabled():
                break
            try:
                task = Task(ctx, project, number)
                facts = Facts(task)
                decision = task.decide(facts)
                if decision.action or task.difference(facts, decision):
                    # Finish what is under way before starting more, oldest assignment first.
                    started = facts.assigned and not facts.stopped and bool(facts.head)
                    # Children count from a comment, whose id says nothing about the age of an event.
                    order = (facts.ready["created_at"], facts.ready["id"]) if facts.assigned else ("", 0)
                    queue.append((not started, order, number, task))
                    settle(number, decision, **({} if ctx.publish else dict(next_action=decision.action)))
                else:
                    task.report(facts, decision)
                    settle(number, decision)
            except Backoff:
                raise
            except Exception as error:
                if isinstance(error, Unsettled) and (task.parent or facts.mission):
                    # The Mission is still registering children, which is no fault of anyone.
                    settle(number, Decision(None, status="SETTLING"))
                else:
                    hold(number, error)
        if ctx.publish:
            for _, _, number, task in sorted(queue, key=lambda row: row[:3]):
                if not ctx.enabled():
                    break
                try:
                    settle(number, task.advance(ctx.claims(project)))
                except Backoff:
                    raise
                except Exception as error:
                    hold(number, error)
        return dict(repo=repo, status="OK", results=list(results.values()))
    except Exception as error:
        ctx.journal.event("error", repo=repo, error=type(error).__name__, detail=str(error)[:500])
        return dict(repo=repo, status="HOLD", error=type(error).__name__, results=list(results.values()))


def poll(ctx):
    ctx.cycle += 1
    try:
        ctx.connect()
    except Exception as error:
        ctx.journal.event("error", error=type(error).__name__, detail=str(error)[:500])
        return [dict(status="HOLD", error="identity_unconfirmed", results=[])]
    with ThreadPoolExecutor(ctx.config["runner"]["max_concurrent_jobs"]) as pool:
        jobs = [pool.submit(project_tick, ctx, project) for project in ctx.config["projects"]]
        while wait(jobs, timeout=1).not_done:
            PULSE.beat()
            ctx.journal.progress()
        return [job.result() for job in jobs]


def work(args):
    """One runner process. Exits with RELOAD when the operator edits the configuration."""
    config = load(args.config)
    api = Client(config["github"])
    done = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: done.set())
    PULSE.fd = args.pulse_fd

    def unchanged():
        try:
            return load(args.config) == config
        except Exception:
            return False

    def running():
        return not done.is_set() and unchanged()

    def enabled():
        return running() and in_window(config, datetime.now(timezone.utc))

    journal = Journal(args.log_dir, args.name, args.session, api.token)
    try:
        with tempfile.TemporaryDirectory(prefix="issue-stage-") as root:
            ctx = Context(config, api, args.session, journal, enabled, root)
            api.enabled = lambda: enabled() and ctx.publish
            journal.event("start", session=args.session, reason=args.reason, publish=ctx.publish)
            delay = config["runner"]["interval_seconds"]
            while running():
                PULSE.idle()
                journal.clean()
                rows = poll(ctx) if enabled() else [dict(status="OUTSIDE_WINDOW", results=[])]
                report = dict(timestamp=int(time()), publish=ctx.publish, projects=rows)
                journal.progress(publish=ctx.publish, projects=[{k: v for k, v in row.items() if k != "results"}
                                                                for row in rows])
                print(json.dumps(report), flush=True)
                if args.action == "once":
                    return int(any(row["status"] == "HOLD" or any(
                        item["status"] in ("HOLD", "BLOCKED") for item in row["results"]) for row in rows))
                unavailable = all(row["status"] == "HOLD" and not row["results"] for row in rows)
                delay = min(300, delay * 2) if unavailable else config["runner"]["interval_seconds"]
                for _ in range(max(delay, int(api.until - time()) + 1)):
                    PULSE.idle()
                    if done.wait(1) or not unchanged():
                        break
            journal.event("stop", reason="signal" if done.is_set() else "config changed")
            return 0 if done.is_set() else RELOAD
    finally:
        journal.close()
        if args.action == "once":
            remove_session(args.session)


def start(args):
    load(args.config)
    with tempfile.TemporaryDirectory(prefix="issue-stage-") as root:
        return watch(args, Path(root))


def watch(args, root):
    def command(session, fd, reason):
        # A killed runner leaves its checkouts behind, so they live where we can delete them.
        (root / session).mkdir()
        os.environ["TMPDIR"] = str(root / session)
        return [sys.executable, "-B", "-m", "issue_stage.runner", "work", "--config", str(args.config),
                "--log-dir", str(args.log_dir), "--name", args.name, "--session", session,
                "--pulse-fd", str(fd), "--reason", reason]

    def cleanup(session):
        remove_session(session)
        shutil.rmtree(root / session, ignore_errors=True)

    return supervise(command, cleanup)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "once", "status", "work"),
                        help="start: run and restart on failure; once: one cycle; status: local progress files; "
                             "work: used by start")
    parser.add_argument("--config", type=Path, default=Path("runner.json"))
    parser.add_argument("--log-dir", type=Path, default=Path(".runner-logs"))
    parser.add_argument("--name", default=os.getenv("ISSUE_STAGE_NAME", "runner"),
                        help="alias shown in GitHub comments and used as the log folder")
    parser.add_argument("--session", default=secrets.token_hex(8), help=argparse.SUPPRESS)
    parser.add_argument("--pulse-fd", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--reason", default="start", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        require(NAME.fullmatch(args.name), "runner name")
        if args.action == "status":
            print(json.dumps(progress(args.log_dir), ensure_ascii=False, indent=2))
            code = 0
        else:
            code = start(args) if args.action == "start" else work(args)
    except Exception as error:
        print(json.dumps(dict(status="STOP", error=type(error).__name__)))
        code = 2
    raise SystemExit(code)
