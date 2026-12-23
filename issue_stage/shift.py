"""Run one synthetic Issue Mode shift or inspect its durable morning queue."""
import argparse
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from . import night
from .batch_state import BatchState
from .claims import namespace
from .concurrent import validate_selection
from .planner import plan
from .quality import FANOUT, evaluate
from .recovery import digest
from .snapshot import SHA, integer, load_json, require, string


def decision(reviews, project, item, head, binding, contract):
    if reviews is None or not (reviews / project).exists():
        return dict(decision="REVIEW", reason="independent_evidence_missing")
    directory = reviews / project
    try:
        policy = load_json(directory / "policy.json")
        snapshot = load_json(directory / "snapshot.json")
        candidate = snapshot["candidate"]
        require(candidate["issue"] == item["issue"] and candidate["run"] == binding
                and candidate["revision"] == item["approved_revision"]
                and candidate["baseline"] == item["expected_base_sha"]
                and candidate["head"] == head, "candidate binding")
        require(all(policy["acceptance"].get(ac["id"]) == ac["check"] for ac in contract["acceptance"]),
                "required acceptance")
        policy["attempts"] = min(integer(policy["attempts"], "attempts", 1),
                                 contract["budget"]["max_attempts"] - item["attempt"] + 1)
        policy["seconds"] = min(integer(policy["seconds"], "seconds", 1), item["max_minutes"] * 60)
        result = evaluate(policy, snapshot, lambda: load_json(directory / "readback.json"))
        return {key: result[key] for key in ("decision", "reason", "candidate", "acceptance", "evidence")}
    except (KeyError, TypeError, AttributeError, ValueError, OSError, RecursionError):
        return dict(decision="BLOCKED", reason="invalid_review_evidence")


def brief(state, policy_path, reviews=None):
    """Never create a batch or start a writer during readback."""
    policy = load_json(policy_path)
    night.window(policy)
    source = load_json("fixtures/m4.json")
    initial = plan(source, load_json("fixtures/allowlist.json"))
    validate_selection(initial["run_plans"])
    claims = state / "claims"
    fd = os.open(state, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        require((state / "batch-required").is_file() and (state / "batch.json").is_file(), "batch")
        batch = BatchState(state, fd, digest(policy), initial, None, False, namespace(claims))
        rows = []
        for item in initial["run_plans"]:
            issue = item["issue"]
            repo = issue.split("#")[0]
            project = repo.split("/")[1]
            entry = batch.entries.get(issue, {})
            status = entry.get("status", "WAIT")
            checks = entry.get("checks", {})
            head = entry.get("head")
            row = dict(issue=issue, status=status, head=head,
                       checks={g: checks.get(g, {}).get("status", "MISSING") for g in FANOUT},
                       decision="WAIT" if status == "WAIT" else "BLOCKED")
            if status == "PASS":
                string(head, "candidate head", SHA)
                claim = claims / digest(issue)
                require(entry["issue"] == issue and not claim.is_symlink() and claim.is_file()
                        and sha256(claim.read_bytes()).hexdigest() == entry["claim_digest"],
                        "claim evidence")
                require(set(checks) == set(FANOUT) and all(
                    c["head"] == head and c["status"] == "PASS" for c in checks.values()), "gate binding")
                contract = next(i["current"] for i in source["projects"][repo]["issues"] if i["id"] == issue)
                row["evidence_run"] = digest([batch.binding, entry["claim_digest"]])
                row.update(decision(reviews, project, item, head, row["evidence_run"], contract))
            rows.append(row)
        return dict(scope="synthetic", run=batch.binding, projects=rows,
                    approval_queue=[row["candidate"] for row in rows if row["decision"] == "NEEDS_REVIEW"])
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("demo", "tick", "schedule", "brief"))
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--policy", type=Path, default=Path("fixtures/night.json"))
    parser.add_argument("--metrics", type=Path)
    parser.add_argument("--reviews", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "brief":
            report = brief(args.state_dir, args.policy, args.reviews)
            code = 0
        else:
            if args.action == "demo":
                require(args.metrics is None and args.policy == Path("fixtures/night.json"), "fixed demo")
                start, _ = night.window(load_json(args.policy))
                report = night.tick(args.state_dir, args.policy, Path("fixtures/load.json"), lambda: start)
            else:
                require(args.metrics is not None, "metrics path")
                if args.action == "schedule":
                    report = night.scheduled(args.state_dir, args.policy, args.metrics, sleep=time.sleep)
                else:
                    report = night.tick(args.state_dir, args.policy, args.metrics)
            code = 0 if report["status"] == "PASS" else 1
            if report["status"] in ("HOLD", "PASS", "STALE"):
                report["morning"] = brief(args.state_dir, args.policy)
            report.update(scope="synthetic", action=args.action)
    except (KeyError, TypeError, AttributeError, ValueError, OSError, RecursionError):
        report = dict(status="STOP", reason="invalid_or_unavailable_shift_state")
        code = 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
