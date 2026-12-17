"""Select bounded, nonconflicting proposals from a validated fixture."""

from collections import Counter
import hashlib
import json

from .snapshot import CHECKS, read_snapshot


PROPOSALS = {"IMPLEMENT", "FIX", "VERIFY", "REVIEW", "REPORT"}


def within(path, root):
    return path == root or path.startswith(root + "/")


def overlaps(left, right):
    return any(within(a, b) or within(b, a) for a in left for b in right)


def branch_conflict(left, right):
    return overlaps([left], [right])


def check_results(issue):
    pr = issue["pr"]
    current = issue["current"]
    names = CHECKS.union(current["required_checks"], (criterion["check"] for criterion in current["acceptance"]))
    return {name: pr["checks"].get(name, {"status": "MISSING", "head": None, "revision": None})
            for name in sorted(names)}


def contract_approval_problem(issue):
    if issue["approval"] is None:
        return "missing_approval"
    if issue["approval"]["contract"] != issue["current"]:
        return "approval_contract_changed"
    return None


def approval_problem(issue, project):
    problem = contract_approval_problem(issue)
    if problem:
        return problem
    current = issue["current"]
    if project["docs_version"] != current["docs_version"]:
        return "docs_version_changed"
    if set(project["required_checks"]) != set(current["required_checks"]):
        return "project_required_checks_changed"
    scope = current["scope"]
    if scope["base"] not in project["bases"]:
        return "base_branch_missing"
    if any(branch_conflict(scope["branch"], base) for base in project["bases"]):
        return "work_branch_conflicts_with_project_base"
    return None


def pr_problem(issue):
    pr = issue["pr"]
    if pr is None:
        return "pull_request_missing"
    scope = issue["current"]["scope"]
    if pr["issue"] != issue["id"] or pr["branch"] != scope["branch"]:
        return "pull_request_link_or_branch_mismatch"
    if pr["base"] != scope["base"]:
        return "pull_request_base_changed"
    if any(not any(within(path, root) for root in scope["paths"]) for path in pr["changed_paths"]):
        return "pull_request_out_of_scope"
    return None


def report_matches(issue):
    pr = issue["pr"]
    return pr["reported_head"] == pr["head"] and pr["reported_revision"] == issue["current"]["revision"]


def completed(issue):
    if issue["stage"] != "DONE" or issue["open"] or issue["blocked"]:
        return False
    if contract_approval_problem(issue):
        return False
    if pr_problem(issue):
        return False
    pr = issue["pr"]
    merge = pr["merge"]
    revision = issue["current"]["revision"]
    return (not pr["open"] and not pr["draft"] and merge is not None
            and report_matches(issue)
            and merge["merged_head"] == merge["approved_head"] == pr["head"]
            and all(check["status"] == "PASS" and check["head"] == pr["head"] and check["revision"] == revision
                    for check in check_results(issue).values()))


def next_decision(issue, project, issues):
    stage = issue["stage"]
    if stage == "CANCELLED":
        return "STOP", "issue_cancelled"
    if stage == "DONE":
        if completed(issue):
            return "STOP", "issue_already_completed"
        return "NEEDS_INPUT", "completion_evidence_missing"
    if not issue["open"]:
        return "STOP", "issue_closed"
    if issue["blocked"]:
        return "WAIT", "issue_blocked"
    if stage == "IDEA":
        return "WAIT", "issue_not_ready"
    problem = approval_problem(issue, project)
    if problem:
        return "NEEDS_INPUT", problem
    for dependency in issue["current"]["dependencies"]:
        if dependency not in issues:
            return "NEEDS_INPUT", "dependency_not_in_admitted_snapshot"
        if not completed(issues[dependency]):
            return "WAIT", "dependency_incomplete"

    pr = issue["pr"]
    if pr is None and stage == "READY":
        return "IMPLEMENT", "approved_issue_without_pull_request"
    problem = pr_problem(issue)
    if problem:
        if problem == "pull_request_out_of_scope":
            return "STOP", problem
        return "NEEDS_INPUT", problem
    if pr["base_sha"] != project["bases"][pr["base"]]:
        return "WAIT", "pull_request_base_sha_stale"
    if not pr["open"] or not pr["draft"] or pr["merge"] is not None:
        return "NEEDS_INPUT", "open_draft_pull_request_required"
    checks = check_results(issue)
    if any(check["status"] == "STALE" or check["head"] not in {pr["head"], None}
           for check in checks.values()):
        return "WAIT", "check_evidence_stale"
    revision = issue["current"]["revision"]
    if any(check["revision"] not in {revision, None} for check in checks.values()):
        return "WAIT", "check_evidence_issue_revision_stale"
    statuses = {name: check["status"] for name, check in checks.items()}
    if not {"BLOCKED", "SKIPPED"}.isdisjoint(statuses.values()):
        return "NEEDS_INPUT", "required_check_unavailable"
    if "RUNNING" in statuses.values():
        return "WAIT", "required_check_running"
    if "FAIL" in statuses.values():
        return "FIX", "required_check_failed_on_current_head"
    if statuses["ci"] != "PASS":
        return "VERIFY", "required_ci_pending_on_current_head"
    if statuses["review"] != "PASS":
        return "REVIEW", "independent_review_pending_on_current_head"
    if any(status != "PASS" for status in statuses.values()):
        return "VERIFY", "required_verification_pending_on_current_head"
    if not report_matches(issue):
        return "REPORT", "report_missing_on_current_head"
    return "NEEDS_REVIEW", "required_checks_and_report_match_current_head"


def open_pr_branch_conflict(issue, project, branch):
    for other in project["issues"]:
        pr = other["pr"]
        if other["id"] != issue["id"] and pr and pr["open"] and branch_conflict(branch, pr["branch"]):
            return True
    return False


def admission(issue, repo, project, capacity, occupied, repo_counts, model_counts):
    model = issue["model"]
    scope = issue["current"]["scope"]
    if model not in capacity["models"]:
        return "NEEDS_INPUT", "model_capacity_unknown"
    if any(run["issue"] == issue["id"] for run in occupied):
        return "WAIT", "issue_already_active"
    for run in occupied:
        if run["issue"].split("#")[0] != repo:
            continue
        if branch_conflict(run["branch"], scope["branch"]):
            return "WAIT", "branch_conflict"
        if overlaps(run["paths"], scope["paths"]):
            return "WAIT", "path_conflict"
    if open_pr_branch_conflict(issue, project, scope["branch"]):
        return "WAIT", "open_pull_request_branch_conflict"
    if len(occupied) >= capacity["global"]:
        return "WAIT", "global_capacity_exhausted"
    if repo_counts[repo] >= project["capacity"]:
        return "WAIT", "project_capacity_exhausted"
    if model_counts[model] >= capacity["models"][model]:
        return "WAIT", "model_capacity_exhausted"
    return None


def rank(issue, decision):
    near_completion = decision in {"REVIEW", "VERIFY", "REPORT"}
    return (-issue["priority"], -issue["impact"], -near_completion, -issue["wait_age"], issue["id"])


def make_proposal(issue, project, digest, decision, rationale):
    contract = issue["current"]
    scope = contract["scope"]
    pr = issue["pr"]
    return {
        "issue": issue["id"], "decision": decision, "rationale": rationale,
        "snapshot_digest": digest, "approved_revision": contract["revision"],
        "docs_version": contract["docs_version"], "pr": pr["number"] if pr else None,
        "expected_head": pr["head"] if pr else None, "branch": scope["branch"],
        "base": scope["base"], "expected_base_sha": project["bases"][scope["base"]],
        "allowed_paths": scope["paths"], "model": issue["model"],
        "attempt": issue["attempts_used"] + 1,
        "max_minutes": contract["budget"]["max_minutes"] - issue["minutes_used"],
    }


def plan(snapshot, policy):
    projects, issues, active = read_snapshot(snapshot, policy)
    admitted = {**snapshot, "projects": projects}
    encoded = json.dumps({"snapshot": admitted, "policy": policy}, sort_keys=True,
                         separators=(",", ":"), ensure_ascii=True).encode("ascii")
    digest = hashlib.sha256(encoded).hexdigest()
    results = {"snapshot_digest": digest, "decisions": [], "run_plans": []}
    decisions = {}
    for identifier, issue in issues.items():
        repo = identifier.split("#")[0]
        if snapshot["emergency_stop"]:
            decision, rationale = "STOP", "emergency_stop"
        else:
            decision, rationale = next_decision(issue, projects[repo], issues)
        if decision in PROPOSALS:
            budget = issue["current"]["budget"]
            if issue["attempts_used"] >= budget["max_attempts"] or issue["minutes_used"] >= budget["max_minutes"]:
                decision, rationale = "STOP", "budget_exhausted"
        decisions[identifier] = decision, rationale

    occupied = list(active)
    repo_counts = Counter(run["issue"].split("#")[0] for run in active)
    model_counts = Counter(run["model"] for run in active)
    for issue in sorted(issues.values(), key=lambda record: rank(record, decisions[record["id"]][0])):
        identifier = issue["id"]
        repo = identifier.split("#")[0]
        decision, rationale = decisions[identifier]
        if decision in PROPOSALS:
            rejected = admission(issue, repo, projects[repo], snapshot["capacity"], occupied,
                                 repo_counts, model_counts)
            if rejected:
                decision, rationale = rejected
            else:
                proposal = make_proposal(issue, projects[repo], digest, decision, rationale)
                results["run_plans"].append(proposal)
                occupied.append({"issue": identifier, "branch": proposal["branch"],
                                 "paths": proposal["allowed_paths"]})
                repo_counts[repo] += 1
                model_counts[issue["model"]] += 1
        results["decisions"].append({"issue": identifier, "decision": decision, "rationale": rationale})
    return results
