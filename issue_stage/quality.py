"""Read-only M3 decision over trusted policy and authoritative job snapshots."""

import json
import re

from .snapshot import ISSUE, SHA, integer, mapping, require, sequence, string

FANOUT = ("ut", "e2e", "docs")
GATES = ("review", "ci", *FANOUT)
AC = re.compile(r"AC-[1-9][0-9]*")


def same_record(left, right):
    # Python equality would equate false with 0 in nested job records.
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def stop_reason(policy, state):
    for guard in ("scope", "baseline", "no_regression", "integrity"):
        if state.get(guard) is not True:
            return ("BLOCKED", guard)
    for resource in ("attempts", "seconds", "tokens", "stagnation"):
        used = integer(state.get(resource), resource)
        limit = integer(policy.get(resource), resource, 1)
        if used >= limit:
            return ("STAGNATED" if resource == "stagnation" else "PAUSED", resource)


def audit_matches(report, candidate, jobs):
    return (isinstance(report, dict) and report.get("candidate") == candidate
            and same_record(report.get("jobs"), jobs)
            and report.get("decision") == "VERIFIED"
            and all(isinstance(report.get(key), str) and report[key].strip()
                    for key in ("risks", "issue_summary", "pr_summary")))


def evaluate(policy, snapshot, readback):
    """Recompute from latest records. No webhook writes or stage mutation."""
    mapping(policy, "policy")
    mapping(snapshot, "snapshot")
    candidate = mapping(snapshot.get("candidate"), "candidate")
    for key, pattern in (("issue", ISSUE), ("pr", ISSUE), ("revision", None),
                         ("baseline", SHA), ("head", SHA), ("run", None)):
        string(candidate.get(key), key, pattern)
    require(candidate["issue"].split("#")[0] == candidate["pr"].split("#")[0]
            and candidate["issue"] != candidate["pr"], "linked repository")
    contract = {k: candidate[k] for k in ("issue", "pr", "revision", "baseline")}
    methods = mapping(policy.get("acceptance"), "acceptance")
    require(methods, "required criteria")
    for ac, gate in methods.items():
        string(ac, "criterion", AC)
        require(gate in GATES, "approved check")
    writer = string(policy.get("writer"), "writer")
    reviewer = string(policy.get("reviewer"), "reviewer")
    require(writer != reviewer, "independent reviewer")

    result = dict(candidate=candidate, stage="IMPLEMENTED", evidence={}, acceptance={})

    def finish(decision, reason):
        result.update(decision=decision, reason=reason)
        return result

    if policy.get("approved") != contract or snapshot.get("authorized") is not True:
        return finish("NEEDS_INPUT", "reauthorize")
    stop = stop_reason(policy, snapshot)
    if stop:
        return finish(*stop)

    # A snapshot is a full replacement, never a patch to a previous PASS.
    jobs = mapping(snapshot.get("jobs"), "latest jobs")
    require(set(jobs).issubset(GATES), "known jobs")
    seen = set()
    statuses = {}
    for gate in GATES:
        job = mapping(jobs.get(gate, {}), "job")
        status = string(job.get("status", "MISSING"), "status")
        if job and (job.get("candidate") != candidate or job.get("gate") != gate):
            status = "STALE"
        if status in ("PASS", "FAIL"):
            job_id = string(job.get("job"), "job id")
            link = string(job.get("evidence"), "evidence")
            require(job_id not in seen, "distinct jobs")
            seen.add(job_id)
            result["evidence"][gate] = dict(job=job_id, evidence=link)
        if gate in FANOUT and status in ("PASS", "FAIL") and (not job.get("review_job") or
                job["review_job"] != jobs.get("review", {}).get("job")):
            status = "STALE"
        statuses[gate] = status
    result["checks"] = statuses
    review = jobs.get("review", {})
    if statuses["review"] == "PASS":
        if review.get("actor") != reviewer or integer(review.get("blocking"), "blocking") != 0:
            return finish("BLOCKED", "review")
        result["stage"] = "REVIEWED"
    for ac, gate in methods.items():
        if statuses[gate] == "PASS" and ac in sequence(jobs[gate].get("criteria"), "tested criteria"):
            result["acceptance"][ac] = dict(gate=gate, **result["evidence"][gate])

    current = mapping(readback(), "final readback")
    if current.get("candidate") != candidate or current.get("authorized") is not True:
        result.update(stage="IMPLEMENTED", checks=dict.fromkeys(GATES, "STALE"), acceptance={})
        return finish("WAIT", "stale_candidate")
    stop = stop_reason(policy, current)
    if stop:
        return finish(*stop)
    if not same_record(current.get("jobs"), jobs):
        return finish("WAIT", "refresh_jobs")
    states = set(statuses.values())
    if "STALE" in states:
        return finish("WAIT", "stale_evidence")
    if states - {"PASS", "FAIL", "PENDING", "RUNNING", "MISSING"}:
        return finish("BLOCKED", "verification_unavailable")
    if "FAIL" in states:
        return finish("FIX" if snapshot.get("fix_allowed") is True and current.get("fix_allowed") is True else "BLOCKED", "failed")
    if statuses["review"] != "PASS":
        return finish("REVIEW", "review_required")
    if states != {"PASS"}:
        return finish("VERIFY", "incomplete")
    if result["acceptance"].keys() != methods.keys():
        return finish("NEEDS_INPUT", "missing_ac_evidence")
    result["stage"] = "VERIFIED"
    if not audit_matches(current.get("report"), candidate, jobs):
        return finish("REPORT", "audit_required")
    return finish("NEEDS_REVIEW", "human_decision")
