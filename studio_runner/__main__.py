"""Command-line entry point for the local Studio runner pilot."""

import argparse
import json
import math
import time
from pathlib import Path

from .github import PublicGitHubIssues
from .git_engine import GitEngine
from .runtime import Runner, read_issues
from .workflow import Workflow
from .workflow_agents import GitStages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--issues", help="Local synthetic issue JSON file")
    sources.add_argument("--github-repo", help="Public GitHub repository in owner/repo form")
    parser.add_argument("--github-issue", type=int, action="append", help="Selected public issue number, repeatable")
    parser.add_argument("--ledger", required=True, help="Local SQLite ledger path")
    parser.add_argument("--agent-config", type=Path, help="Local approved Git and Agent profile JSON")
    parser.add_argument("--artifacts", type=Path, help="Local directory for Git candidate bundles")
    parser.add_argument("--workflow", action="store_true", help="Run independently scheduled issue-to-QA stages")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("issues", help="Read selected issues and their requirement revisions")
    actions.add_parser("status", help="Show tasks and verification evidence")
    approve = actions.add_parser("approve", help="Approve one open issue revision")
    approve.add_argument("issue_id")
    approve.add_argument("--revision", required=True)
    approve.add_argument("--budget", type=int, required=True)
    start = actions.add_parser("start", help="Select an issue revision and queue initial drafting")
    start.add_argument("issue_id")
    start.add_argument("--revision", required=True)
    start.add_argument("--budget", type=int, required=True)
    start.add_argument("--min-cycles", type=int, default=1, help="Passing verification rounds required on the final SHA")
    start.add_argument("--max-cycles", type=int, help="Total verification rounds allowed, including failed rounds")
    actions.add_parser("inbox", help="List workflow tasks awaiting action")
    inspect = actions.add_parser("inspect", help="Show all decisions and stage evidence for a workflow task")
    inspect.add_argument("task_id", type=int)
    review = actions.add_parser("review", help="Show verification evidence for an exact candidate SHA")
    review.add_argument("task_id", type=int)
    review.add_argument("--sha", required=True)
    review.add_argument("--criterion", help="Show the evidence for one criterion ID")
    review.add_argument("--diff", action="store_true", help="Include the local candidate diff")
    for verb in ("pause", "resume", "cancel", "respond"):
        control = actions.add_parser(verb, help=f"{verb.capitalize()} a specific workflow task version")
        control.add_argument("task_id", type=int)
        control.add_argument("--version", type=int, required=True)
        if verb == "respond":
            control.add_argument("decision", choices=("approve", "answer", "revise", "refine", "complete"))
            control.add_argument("--message", default="")
            control.add_argument("--sha", help="Exact candidate for complete or review rework")
            control.add_argument("--criterion", help="Approved criterion ID for review rework")
    poll = actions.add_parser("poll", help="Dispatch one candidate per available worker per poll")
    poll.add_argument("--workers", type=int, default=2)
    poll.add_argument("--interval", type=float, default=5)
    repeat = poll.add_mutually_exclusive_group()
    repeat.add_argument("--polls", type=int, default=1)
    repeat.add_argument("--watch", action="store_true", help="Poll until interrupted")
    args = parser.parse_args()
    try:
        if (args.github_repo is not None) != bool(args.github_issue):
            raise ValueError("Use --github-repo and --github-issue together")
        if (args.agent_config is None) != (args.artifacts is None):
            raise ValueError("Use --agent-config and --artifacts together")
        if args.workflow and args.agent_config is None:
            raise ValueError("Workflow mode requires an agent configuration and artifacts directory")
        if args.action not in ("issues", "approve", "status", "poll") and not args.workflow:
            raise ValueError("Use --workflow for the requested command")
        github = PublicGitHubIssues(args.github_repo, args.github_issue) if args.github_repo is not None else None
        if args.action == "issues":
            issues = github.read() if github else read_issues(args.issues)
            result = [
                {"id": issue.id, "title": issue.title, "target": issue.target,
                 "open": issue.open, "revision": issue.revision}
                for issue in issues.values()
            ]
        elif args.workflow:
            config = json.loads(args.agent_config.read_text(encoding="utf-8"))
            stages = GitStages(config, args.artifacts)
            workflow = Workflow(args.ledger, github or args.issues, stages,
                                reviews=stages.reviews, identity=stages.identity)
            result = run_workflow(workflow, args)
        else:
            engine = None
            if args.agent_config is not None:
                config = json.loads(args.agent_config.read_text(encoding="utf-8"))
                engine = GitEngine(config, args.artifacts)
            runner = Runner(args.ledger, github if github else args.issues, engine=engine)
            if args.action == "approve":
                runner.approve(args.issue_id, args.revision, args.budget)
                result = {"issue_id": args.issue_id, "revision": args.revision}
            elif args.action == "status":
                result = runner.status()
            else:
                result = poll_repeatedly(runner, args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")
    except KeyboardInterrupt:
        parser.exit(130)


def run_workflow(workflow, args):
    if args.action == "start":
        task_id = workflow.start(args.issue_id, args.revision, args.budget,
                                 min_cycles=args.min_cycles, max_cycles=args.max_cycles)
        return {"task_id": task_id}
    if args.action == "inbox":
        return workflow.inbox()
    if args.action == "status":
        return workflow.status()
    if args.action == "inspect":
        return workflow.inspect(args.task_id)
    if args.action == "review":
        return workflow.review(args.task_id, args.sha, criterion=args.criterion, include_diff=args.diff)
    if args.action == "poll":
        return poll_repeatedly(workflow, args)
    if args.action == "approve":
        raise ValueError("In workflow mode, inspect the task and respond approve to its version")
    if args.action == "respond":
        workflow.respond(args.task_id, args.version, args.decision, args.message,
                         sha=args.sha, criterion=args.criterion)
    else:
        workflow.control(args.task_id, args.version, args.action)
    return workflow.inspect(args.task_id)


def poll_repeatedly(runner, args):
    if args.polls < 1 or not math.isfinite(args.interval) or args.interval <= 0:
        raise ValueError("Polling requires a positive count and finite positive interval")
    if args.watch:
        while True:
            print(json.dumps({"dispatched": runner.poll(args.workers)}), flush=True)
            time.sleep(args.interval)
    dispatched = runner.poll(args.workers)
    for _ in range(args.polls - 1):
        time.sleep(args.interval)
        dispatched += runner.poll(args.workers)
    return {"dispatched": dispatched}


if __name__ == "__main__":
    main()
