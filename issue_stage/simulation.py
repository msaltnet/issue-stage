"""Run one deterministic implementation against synthetic Issue and CI data."""

from contextlib import contextmanager
import base64
import fcntl
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from time import monotonic

from .recovery import checkpoint, digest, encode, resume, save_state
from .planner import plan, within
from .snapshot import ISSUE, SHA, InvalidSnapshot, load_json, mapping, present, require, string


PROVENANCE = "offline-simulation"
SAMPLE_ISSUE = "example/canopy#1"
PATCH_PATH = "catalog/items.json"
CHECK_NAME = "synthetic-catalog-count"
MAX_RUN_SECONDS = 60


def read_scenario(path):
    scenario = mapping(load_json(path), "scenario")
    require(set(scenario) == {"run_id", "issue", "approved_revision", "expected_head", "agent_result"},
            "scenario fields")
    string(scenario["run_id"], "run ID", re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}"))
    string(scenario["issue"], "issue", ISSUE)
    require(scenario["issue"] == SAMPLE_ISSUE, "simulation sample issue")
    string(scenario["approved_revision"], "approved revision")
    if scenario["expected_head"] is not None:
        string(scenario["expected_head"], "expected HEAD", SHA)
    require(scenario["agent_result"] in ("pass", "fail"), "fake Agent result")
    return scenario


def observe(snapshot, policy, scenario):
    result = plan(snapshot, policy)
    selected = next((proposal for proposal in result["run_plans"]
                     if proposal["issue"] == scenario["issue"]), None)
    if selected is None or selected["decision"] != "IMPLEMENT":
        decision = next((entry for entry in result["decisions"]
                         if entry["issue"] == scenario["issue"]), None)
        reason = decision["rationale"] if decision else "issue_not_admitted"
        raise InvalidSnapshot(f"selected issue is not eligible for IMPLEMENT ({reason})")
    require(selected["approved_revision"] == scenario["approved_revision"], "approved revision binding")
    require(selected["expected_head"] == scenario["expected_head"], "expected PR HEAD binding")
    require(any(within(PATCH_PATH, path) for path in selected["allowed_paths"]), "fake patch scope")
    repo = scenario["issue"].split("#")[0]
    issue = next(issue for issue in snapshot["projects"][repo]["issues"]
                 if issue["id"] == scenario["issue"])
    return selected, issue


def remaining_time(deadline):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise InvalidSnapshot("simulation run time budget elapsed")
    return remaining


def git_show(workspace, deadline, object_name, *, pass_fds=()):
    return git(workspace, deadline, "show", object_name, pass_fds=pass_fds)


def git(workspace, deadline, *args, pass_fds=()):
    # Fresh configuration, an empty init template and a fixed identity make
    # commits reproducible and prevent caller repository settings from running hooks.
    env = {
        "PATH": os.defpath,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "Issue Stage Simulator",
        "GIT_AUTHOR_EMAIL": "simulator@example.invalid",
        "GIT_COMMITTER_NAME": "Issue Stage Simulator",
        "GIT_COMMITTER_EMAIL": "simulator@example.invalid",
        "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
        "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
    }
    try:
        return subprocess.run(
            ["git", "-c", f"core.hooksPath={os.devnull}", *args],
            cwd=workspace, env=env, check=True, capture_output=True,
            timeout=min(10, remaining_time(deadline)), pass_fds=pass_fds,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        raise InvalidSnapshot("isolated Git operation failed") from None


def bundle_digest(candidate, bundle):
    return hashlib.sha256(bytes.fromhex(candidate) + bundle).hexdigest()


def run_candidate(propose, deadline):
    with tempfile.TemporaryDirectory(prefix="issue-stage-candidate-") as temporary:
        workspace = Path(temporary) / "repo"
        workspace.mkdir()
        run_git = partial(git, workspace, deadline)
        run_git("init", "--template=", "--object-format=sha1", "--initial-branch=main")
        target = workspace / PATCH_PATH
        target.parent.mkdir()
        target.write_bytes(b'{"count": 1, "items": ["default"]}\n')
        run_git("add", "--", PATCH_PATH)
        run_git("commit", "-m", "Seed synthetic catalog")
        baseline = run_git("rev-parse", "HEAD").decode("ascii").strip()

        target.write_bytes(encode(propose(json.loads(target.read_bytes()))) + b"\n")
        run_git("add", "--", PATCH_PATH)
        run_git("commit", "-m", "Add a synthetic catalog item")
        candidate = run_git("rev-parse", "HEAD").decode("ascii").strip()
        changed = run_git("diff-tree", "--no-commit-id", "--name-only", "-r", "-z", "HEAD")
        require(changed == PATCH_PATH.encode("ascii") + b"\0", "committed fake patch scope")
        catalog = json.loads(run_git("show", f"HEAD:{PATCH_PATH}"))
        passes = catalog == {"count": 2, "items": ["default", "sample"]}

        bundle = None
        if passes:
            run_git("bundle", "create", "../candidate.bundle", "HEAD")
            refs = run_git("bundle", "list-heads", "../candidate.bundle")
            require(refs == f"{candidate} HEAD\n".encode("ascii"), "candidate bundle HEAD")
            bundle = (workspace.parent / "candidate.bundle").read_bytes()
        return baseline, candidate, passes, bundle


def draft_from(summary):
    return {
        "issue": summary["issue"],
        "approved_revision": summary["approved_revision"],
        "run_id": summary["run_id"],
        "head": summary["candidate_sha"],
        "branch": summary["branch"],
        "base": summary["base"],
        "draft": True,
        "provenance": PROVENANCE,
    }


def check_from(summary):
    return {
        "name": CHECK_NAME,
        "status": summary["status"],
        "head": summary["candidate_sha"],
        "revision": summary["approved_revision"],
        "run_id": summary["run_id"],
    }


def load_state(path):
    if not path.exists() and not path.is_symlink():
        return {"version": 1, "draft_pulls": {}, "run_summaries": {}}
    require(path.is_file() and not path.is_symlink(), "regular simulation state file")
    return validate_state(load_json(path))


def validate_state(state):
    state = mapping(state, "simulation state")
    require(type(state.get("version")) is int and state["version"] == 1, "simulation state version")
    drafts = mapping(state.get("draft_pulls"), "stored drafts")
    summaries = mapping(state.get("run_summaries"), "stored summaries")
    expected_drafts = {}
    for run_id, summary in summaries.items():
        summary = mapping(summary, "stored summary")
        require(summary.get("provenance") == PROVENANCE, "stored summary provenance")
        require(summary.get("run_id") == run_id, "stored summary Run ID")
        string(summary.get("input_digest"), "stored summary input digest", re.compile(r"[0-9a-f]{64}"))
        issue = string(summary.get("issue"), "stored summary issue", ISSUE)
        for field in ("approved_revision", "branch", "base"):
            string(summary.get(field), f"stored summary {field}")
        candidate = string(summary.get("candidate_sha"), "stored candidate SHA", SHA)
        require(summary.get("status") in ("PASS", "FAIL"), "stored summary status")
        require(summary.get("check") == check_from(summary), "stored check evidence binding")
        bundle = present(summary, "candidate_bundle_base64")
        digest = present(summary, "candidate_bundle_digest")
        if summary["status"] == "PASS":
            string(bundle, "stored candidate bundle")
            try:
                contents = base64.b64decode(bundle, validate=True)
            except ValueError:
                raise InvalidSnapshot("stored candidate bundle contains invalid base64") from None
            require(digest == bundle_digest(candidate, contents), "stored candidate bundle digest")
            require(issue not in expected_drafts, "one stored draft per issue")
            expected_drafts[issue] = draft_from(summary)
        else:
            require(bundle is None and digest is None, "failed run without a candidate bundle")
    require(drafts == expected_drafts, "stored draft HEAD and Run ID consistency")
    return state


@contextmanager
def claim_state(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise InvalidSnapshot("simulation state is already in use") from None
        yield descriptor
    finally:
        os.close(descriptor)


def read_back(allowlist_path, readback_path, policy, scenario, initial, initial_issue, deadline):
    current_policy = load_json(allowlist_path)
    require(current_policy == policy, "publication readback policy")
    latest, latest_issue = observe(load_json(readback_path), current_policy, scenario)
    initial_facts = {key: value for key, value in initial.items() if key != "snapshot_digest"}
    latest_facts = {key: value for key, value in latest.items() if key != "snapshot_digest"}
    require(latest_facts == initial_facts and latest_issue == initial_issue, "publication readback binding")
    remaining_time(deadline)
    return latest


def simulate(scenario_path, state_dir, snapshot_path, allowlist_path, readback_path):
    deadline = monotonic() + MAX_RUN_SECONDS
    scenario = read_scenario(scenario_path)
    policy = load_json(allowlist_path)
    run_id = scenario["run_id"]
    issue = scenario["issue"]
    state_path = state_dir / "state.json"
    with claim_state(state_dir) as descriptor:
        state = load_state(state_path)
        initial, initial_issue = observe(load_json(snapshot_path), policy, scenario)
        input_digest = digest({"scenario": scenario, "plan": initial})
        journal = state_dir / "recovery.json"
        binding = digest({"input": input_digest, "policy": policy})
        prepared = resume(journal, state, binding)
        before = digest(state)
        summaries = state["run_summaries"]
        drafts = state["draft_pulls"]
        summary = summaries.get(run_id)
        if summary:
            require(summary["input_digest"] == input_digest, "Run ID reused with different input")
        elif prepared:
            summary = mapping(prepared.get("summary"), "prepared summary")
            require(summary.get("input_digest") == input_digest, "prepared input")
        else:
            require(issue not in drafts, "local draft already exists for the selected issue")
            read_back(allowlist_path, readback_path, policy, scenario, initial, initial_issue, deadline)
            checkpoint(journal, descriptor,
                       {"phase": "WRITING", "binding": binding, "before": before})
            count = 2 if scenario["agent_result"] == "pass" else 1
            baseline, candidate, passes, bundle = run_candidate(
                lambda _: {"count": count, "items": ["default", "sample"]}, deadline,
            )

        latest = read_back(allowlist_path, readback_path, policy, scenario, initial, initial_issue, deadline)

        if summary is None:
            status = "PASS" if passes else "FAIL"
            summary = {
                "run_id": run_id,
                "issue": issue,
                "provenance": PROVENANCE,
                "decision": "IMPLEMENT",
                "status": status,
                "rationale": initial["rationale"],
                "approved_revision": initial["approved_revision"],
                "snapshot_digest": initial["snapshot_digest"],
                "readback_snapshot_digest": latest["snapshot_digest"],
                "branch": initial["branch"],
                "base": initial["base"],
                "synthetic_snapshot_base_sha": initial["expected_base_sha"],
                "expected_head": initial["expected_head"],
                "readback_head": latest["expected_head"],
                "local_baseline_sha": baseline,
                "candidate_sha": candidate,
                "changed_paths": [PATCH_PATH],
                "input_digest": input_digest,
                "candidate_bundle_base64": base64.b64encode(bundle).decode("ascii") if passes else None,
                "candidate_bundle_digest": bundle_digest(candidate, bundle) if passes else None,
            }
            summary["check"] = check_from(summary)
        publishing = run_id not in summaries
        if publishing:
            summaries[run_id] = summary
            if summary["status"] == "PASS":
                drafts[issue] = draft_from(summary)
            state["journal_version"] = 1
            validate_state(state)
            after = digest(state)
            if prepared:
                require(after == prepared.get("after"), "prepared state binding")
            else:
                checkpoint(journal, descriptor, {
                    "phase": "PREPARED", "binding": binding, "before": before,
                    "after": after, "summary": summary,
                })
            save_state(state_path, descriptor, state)
            require(digest(load_state(state_path)) == after, "published state readback")
        if prepared or publishing:
            checkpoint(journal, descriptor, {"phase": "COMMITTED", "after": digest(state)})
        # A failed run never returns a draft from a later, successful run.
        draft = drafts[issue] if summary["status"] == "PASS" else None
        result = {key: value for key, value in summary.items() if key != "candidate_bundle_base64"}
        return {**result, "draft_pull": draft}
