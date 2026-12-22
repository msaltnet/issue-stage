"""Three statically partitioned, disposable M4 projects on separate CI jobs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import sys
from threading import Barrier

from .concurrent import ISSUES, PROJECTS, VERIFIERS, execute, validate_selection
from .planner import plan
from .quality import FANOUT
from .snapshot import SHA, json_object, load_json, require, string


CHECKS_PER_JOB = VERIFIERS // len(PROJECTS)
# Reproducible synthetic commits, including the intentionally broken catalog.
CANDIDATES = {
    "atlas": "00d6d3826e7c829baa3860571cb6443a5da61e29",
    "beacon": "f7b1959a93fc914cc59f533cd50b0664755e14b9",
    "canopy": "5db69f7df12668ddbac84e6b1ad91abb920a5fc8",
}
BROKEN = "4248cee590b514c10b61be7bd5baf45bec7a115e"


def identity(sha, run_id, attempt):
    string(sha, "PR head", SHA)
    for value in (run_id, attempt):
        string(value, "run identifier", re.compile(r"[1-9][0-9]*"))
    return dict(sha=sha, run_id=run_id, attempt=attempt)


def current_plan():
    initial = plan(load_json("fixtures/m4.json"), load_json("fixtures/allowlist.json"))
    selected = initial["run_plans"]
    validate_selection(selected)
    require({item["issue"] for item in selected} == ISSUES, "full synthetic selection")
    return initial


def expected(project, run, snapshot_digest):
    def trial(broken):
        head = BROKEN if broken else CANDIDATES[project]
        checks = {gate: dict(head=head, status="FAIL" if broken and gate == "ut" else "PASS")
                  for gate in FANOUT}
        return dict(head=head, status="FAIL" if broken else "PASS", checks=checks)

    return dict(issue=f"example/{project}#1", identity=run, snapshot_digest=snapshot_digest,
                failure=trial(project == "beacon"), retry=trial(False))


def worker(project, run):
    require(project in PROJECTS, "fixed project")
    initial = current_plan()
    proposal = next(item for item in initial["run_plans"] if item["issue"] == f"example/{project}#1")

    def refresh():
        return current_plan() == initial

    report = dict(issue=proposal["issue"], identity=run.copy(), snapshot_digest=initial["snapshot_digest"])
    with ThreadPoolExecutor(CHECKS_PER_JOB) as checks:
        for phase, failure in (("failure", "example/beacon#1"), ("retry", None)):
            require(refresh(), "stale assignment")
            result = execute(proposal, checks, failure, refresh, Barrier(1))
            require(result["issue"] == proposal["issue"] and result["status"] in ("PASS", "FAIL"),
                    "writer outcome")
            gates = {gate: dict(head=proof["head"], status=proof["status"])
                     for gate, proof in result["checks"].items()}
            report[phase] = dict(head=result["head"], status=result["status"], checks=gates)
    require(refresh() and report == expected(project, run, initial["snapshot_digest"]), "worker proof")
    return report


def verify(outputs, run):
    digest = current_plan()["snapshot_digest"]
    require(outputs == {name: expected(name, run, digest) for name in PROJECTS}, "runner proofs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", choices=(*PROJECTS, "verify"))
    job = parser.parse_args().job
    try:
        run = identity(os.getenv("HEAD_SHA"), os.getenv("GITHUB_RUN_ID"), os.getenv("GITHUB_RUN_ATTEMPT"))
        if job == "verify":
            verify({name: json.loads(os.getenv(name.upper(), ""), object_pairs_hook=json_object) for name in PROJECTS}, run)
            print("Three synthetic projects confirmed on", run["sha"])
        else:
            print(json.dumps(worker(job, run), separators=(",", ":")))
    except (ValueError, OSError, RecursionError):
        sys.exit("M4 runner proof unavailable or inconsistent")
