"""Parse a synthetic snapshot against its independently supplied repository policy."""

from datetime import datetime
import json
import re
from pathlib import Path


class InvalidSnapshot(ValueError):
    pass


REPO = re.compile(r"[a-z0-9][a-z0-9_.-]*/[a-z0-9][a-z0-9_.-]*")
ISSUE = re.compile(rf"{REPO.pattern}#[1-9][0-9]*")
SHA = re.compile(r"[0-9a-f]{40}")
REF = re.compile(r"[A-Za-z0-9_-]+(?:[./][A-Za-z0-9_-]+)*")
PATH = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*")
STAGES = {"IDEA", "READY", "IMPLEMENTED", "REVIEWED", "VERIFIED", "DONE", "CANCELLED"}
CHECKS = {"ci", "review", "ut", "e2e", "docs"}
STATUSES = {"PASS", "FAIL", "PENDING", "RUNNING", "BLOCKED", "SKIPPED", "STALE", "MISSING"}


def require(condition, field):
    if not condition:
        raise InvalidSnapshot(f"invalid or missing {field}")


def mapping(value, field):
    require(type(value) is dict, field)
    return value


def sequence(value, field):
    require(type(value) is list, field)
    return value


def string(value, field, pattern=None):
    require(type(value) is str and bool(value.strip()), field)
    if pattern:
        require(pattern.fullmatch(value), field)
    return value


def integer(value, field, minimum=0):
    require(type(value) is int and value >= minimum, field)
    return value


def boolean(value, field):
    require(type(value) is bool, field)
    return value


def present(value, field):
    require(field in value, field)
    return value[field]


def repository(value, field):
    string(value, field, REPO)
    require(all(part not in {".", ".."} for part in value.split("/")), field)
    return value


def branch(value, field):
    string(value, field, REF)
    require(not any(part.endswith(".lock") for part in value.split("/")), field)
    return value


def paths(value, field):
    sequence(value, field)
    require(bool(value), field)
    for entry in value:
        string(entry, field, PATH)
        require(all(part not in {".", "..", ".git"} for part in entry.lower().split("/")), field)
    require(len(set(value)) == len(value), field)
    return value


def timestamp(value, field):
    string(value, field, re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z"))
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise InvalidSnapshot(f"invalid or missing {field}") from None


def json_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "unique JSON object keys")
        result[key] = value
    return result


def load_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=json_object,
                          parse_constant=lambda _: require(False, "finite JSON numbers"))
    except (OSError, UnicodeError, ValueError, RecursionError) as error:
        if isinstance(error, InvalidSnapshot):
            raise
        raise InvalidSnapshot("could not read a valid JSON input") from None


def required_checks(value):
    sequence(value, "project required checks")
    for check in value:
        string(check, "required check name")
    require(len(set(value)) == len(value), "unique required check names")


def contract(value, identifier):
    value = mapping(value, "issue contract")
    for field in ("revision", "objective", "docs_version"):
        string(value.get(field), field)
    dependencies = sequence(value.get("dependencies"), "dependencies")
    for dependency in dependencies:
        string(dependency, "dependency issue", ISSUE)
        repository(dependency.split("#")[0], "dependency repository")
        require(dependency != identifier, "dependency cannot refer to the same issue")
    require(len(set(dependencies)) == len(dependencies), "unique dependency issues")
    required_checks(value.get("required_checks"))
    scope = mapping(value.get("scope"), "scope")
    branch(scope.get("branch"), "scope.branch")
    branch(scope.get("base"), "scope.base")
    require(scope["branch"] != scope["base"], "distinct work and base branches")
    paths(scope.get("paths"), "scope.paths")
    budget = mapping(value.get("budget"), "budget")
    for field in ("max_attempts", "max_minutes"):
        integer(budget.get(field), field, 1)
    criteria = sequence(value.get("acceptance"), "acceptance")
    require(bool(criteria), "acceptance")
    criteria_ids = set()
    for criterion in criteria:
        criterion = mapping(criterion, "acceptance criterion")
        identifier = string(criterion.get("id"), "AC id", re.compile(r"AC-[1-9][0-9]*"))
        require(identifier not in criteria_ids, "unique AC id")
        criteria_ids.add(identifier)
        string(criterion.get("text"), "AC text")
        string(criterion.get("check"), "AC check")


def pull_request(value):
    value = mapping(value, "pull request")
    integer(value.get("number"), "PR number", 1)
    string(value.get("issue"), "PR issue", ISSUE)
    boolean(value.get("draft"), "PR draft flag")
    boolean(value.get("open"), "PR open flag")
    branch(value.get("branch"), "PR branch")
    branch(value.get("base"), "PR base")
    for field in ("head", "base_sha"):
        string(value.get(field), field, SHA)
    paths(value.get("changed_paths"), "PR changed paths")
    reported_head = present(value, "reported_head")
    reported_revision = present(value, "reported_revision")
    if reported_head is None:
        require(reported_revision is None, "missing report has no revision")
    else:
        string(reported_head, "reported HEAD", SHA)
        string(reported_revision, "reported issue revision")
    merge = present(value, "merge")
    if merge is not None:
        merge = mapping(merge, "PR merge record")
        string(merge.get("approved_by"), "merge approver")
        for field in ("merged_head", "approved_head"):
            string(merge.get(field), field, SHA)
    for name, check in mapping(value.get("checks"), "PR checks").items():
        string(name, "check name")
        check = mapping(check, "check")
        status = string(check.get("status"), "check status")
        require(status in STATUSES, "check status")
        head = present(check, "head")
        revision = present(check, "revision")
        if status == "MISSING":
            require(head is None and revision is None, "missing check has no HEAD or issue revision")
        else:
            string(head, "check HEAD", SHA)
            string(revision, "check issue revision")


def issue_record(value, repo):
    value = mapping(value, "issue")
    identifier = string(value.get("id"), "issue id", ISSUE)
    require(identifier.split("#")[0] == repo, "issue repository identity")
    stage = string(value.get("stage"), "issue stage")
    require(stage in STAGES, "issue stage")
    boolean(value.get("open"), "issue open flag")
    boolean(value.get("blocked"), "blocked")
    for field in ("priority", "impact", "wait_age", "attempts_used", "minutes_used"):
        integer(value.get(field), field)
    string(value.get("model"), "model")
    require("dependencies" not in value, "dependencies belong in the versioned contract")
    contract(value.get("current"), identifier)
    approval = present(value, "approval")
    if approval is not None:
        approval = mapping(approval, "approval")
        string(approval.get("director"), "approval director")
        contract(approval.get("contract"), identifier)
    pr = present(value, "pr")
    if pr is not None:
        pull_request(pr)
    return identifier


def read_snapshot(snapshot, policy):
    snapshot = mapping(snapshot, "snapshot")
    policy = mapping(policy, "allowlist policy")
    allowed = {repository(repo, "allowed repository")
               for repo in sequence(policy.get("repos"), "allowed repositories")}
    require(bool(allowed), "allowed repositories")
    captured_at = timestamp(snapshot.get("captured_at"), "captured_at")
    evaluation_time = timestamp(snapshot.get("evaluation_time"), "evaluation_time")
    max_age = integer(policy.get("max_snapshot_age_seconds"), "max_snapshot_age_seconds", 1)
    age = (evaluation_time - captured_at).total_seconds()
    require(0 <= age <= max_age, "snapshot freshness window")
    boolean(snapshot.get("emergency_stop"), "emergency_stop")
    capacity = mapping(snapshot.get("capacity"), "capacity")
    integer(capacity.get("global"), "capacity.global")
    for name, limit in mapping(capacity.get("models"), "capacity.models").items():
        string(name, "model name")
        integer(limit, "model capacity")

    projects = {}
    issues = {}
    for repo, project in mapping(snapshot.get("projects"), "projects").items():
        if repo not in allowed:
            continue
        project = mapping(project, "project")
        integer(project.get("capacity"), "project capacity")
        string(project.get("docs_version"), "current project docs version")
        required_checks(project.get("required_checks"))
        for name, sha in mapping(project.get("bases"), "project bases").items():
            branch(name, "base branch")
            string(sha, "base SHA", SHA)
        projects[repo] = project
        pr_numbers = set()
        for issue in sequence(project.get("issues"), "project issues"):
            identifier = issue_record(issue, repo)
            require(identifier not in issues, "unique issue id")
            if issue["pr"] is not None:
                number = issue["pr"]["number"]
                require(number not in pr_numbers, "unique project PR number")
                pr_numbers.add(number)
            issues[identifier] = issue

    active = sequence(snapshot.get("active_runs"), "active runs")
    active_issues = set()
    for run in active:
        run = mapping(run, "active run")
        identifier = string(run.get("issue"), "active issue", ISSUE)
        repo = identifier.split("#")[0]
        require(repo in projects, "active run repository present in admitted snapshot")
        model = string(run.get("model"), "active model")
        require(model in capacity["models"], "active model in capacity policy")
        branch(run.get("branch"), "active branch")
        paths(run.get("paths"), "active paths")
        require(identifier not in active_issues, "unique active issue")
        active_issues.add(identifier)
    return projects, issues, active
