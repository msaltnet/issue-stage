"""Bounded M4 rehearsal on disposable local repositories. No external writes."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from functools import partial
import fcntl
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
from threading import Barrier, BrokenBarrierError
from time import monotonic, monotonic_ns

from . import supervision
from .capacity import SharedCapacity, slot
from .claims import namespace
from .local_remote import publish, readback
from .batch_state import BatchState
from .planner import plan
from .quality import FANOUT
from .simulation import PATCH_PATH, encode, git, git_show
from .snapshot import InvalidSnapshot, load_json, require

PROJECTS = ("atlas", "beacon", "canopy")
ISSUES = {f"example/{name}#1" for name in PROJECTS}
WRITERS = 3
VERIFIERS = 6


def seed(workspace, name, deadline):
    run = partial(git, workspace, deadline)
    run("init", "--template=", "--object-format=sha1", "--initial-branch=main")
    target = workspace / PATCH_PATH
    target.parent.mkdir()
    target.write_bytes(encode({"items": [name], "count": 1}) + b"\n")
    (workspace / "README.md").write_text(f"Catalog: {name}, sample\n")
    run("add", "--", PATCH_PATH, "README.md")
    run("commit", "-m", "Seed synthetic project")
    return run("rev-parse", "HEAD").decode().strip()


def check(workspace, deadline, head, name, gate, *, pass_fds=(), admit=None):
    show = partial(git_show, workspace, deadline, pass_fds=pass_fds)
    started = monotonic_ns()
    try:
        raw = show(f"{head}:{PATCH_PATH}")
        require(admit is None or admit(), "verification paused")
        if gate == "ut":
            passed = json.loads(raw) == {"items": [name, "sample"], "count": 2}
        elif gate == "e2e":
            # Exercise a separate consumer against the checked-out catalog.
            proc = subprocess.run(
                [sys.executable, "-I", "-c",
                 "import json; print(*json.load(open('catalog/items.json'))['items'])"],
                cwd=workspace, env={}, pass_fds=pass_fds, timeout=5, capture_output=True, check=True)
            passed = proc.stdout == f"{name} sample\n".encode()
        else:
            expected = "Catalog: " + ", ".join(json.loads(raw)["items"]) + "\n"
            passed = show(f"{head}:README.md").decode() == expected
        status = "PASS" if passed else "FAIL"
    except (ValueError, OSError, subprocess.SubprocessError):
        status = "BLOCKED"
    return dict(head=head, status=status, start_ns=started, end_ns=monotonic_ns())


def shared_check(directory, workspace, deadline, head, name, gate, *, admit=None):
    started = monotonic_ns()
    try:
        with slot(directory, "verify", VERIFIERS, deadline) as fd:
            require(fd > 2, "verifier descriptor overlaps standard streams")
            require(admit is None or admit(), "verification paused")
            return check(workspace, deadline, head, name, gate, pass_fds=(fd,), admit=admit)
    except (InvalidSnapshot, OSError):
        # Return evidence so the writer drains every peer before releasing capacity.
        return dict(head=head, status="BLOCKED", start_ns=started, end_ns=monotonic_ns())


def execute(proposal, pool, fail_issue, refresh, ready, publisher=None, verifier=None):
    issue = proposal["issue"]
    name = issue.split("/")[1].split("#")[0]
    result = dict(issue=issue, status="BLOCKED", checks={})
    deadline = monotonic() + 30
    try:
        with tempfile.TemporaryDirectory(prefix=f"m4-{name}-") as directory:
            workspace = Path(directory)
            run = partial(git, workspace, deadline)
            base = seed(workspace, name, deadline)
            require(base == proposal["expected_base_sha"], "seed baseline")
            # Align prepared writers for the overlap experiment. A failed peer
            # must not prevent independent projects from committing.
            try:
                ready.wait(timeout=2)
            except BrokenBarrierError:
                pass
            if not refresh():
                return dict(result, status="STALE")
            result["writer_start_ns"] = monotonic_ns()
            run("switch", "-c", "issue/1")
            catalog = {"items": [name, "sample"], "count": 1 if issue == fail_issue else 2}
            (workspace / PATCH_PATH).write_bytes(encode(catalog) + b"\n")
            run("add", "--", PATCH_PATH)
            if not refresh():
                return dict(result, status="STALE")
            run("commit", "-m", "Extend synthetic catalog")
            head = run("rev-parse", "HEAD").decode().strip()
            result.update(head=head, writer_end_ns=monotonic_ns())
            require(run("diff", "--name-only", "-z", base, head) == PATCH_PATH.encode() + b"\0",
                    "catalog-only patch")
            if not refresh():
                return dict(result, status="STALE")
            jobs = {gate: pool.submit(verifier or check, workspace, deadline, head, name, gate)
                    for gate in FANOUT}
            checks = {gate: job.result() for gate, job in jobs.items()}
            result["checks"] = checks
            if run("rev-parse", "HEAD").decode().strip() != head or not refresh():
                return dict(result, status="STALE")
            states = {record["status"] for record in checks.values()}
            if states == {"PASS"} and all(record["head"] == head for record in checks.values()):
                if publisher:
                    return publisher(proposal, workspace, deadline, result, refresh)
                result["status"] = "PASS"
            elif "FAIL" in states:
                result["status"] = "FAIL"
    except (OSError, InvalidSnapshot):
        result["status"] = "BLOCKED"
    return result


def dispatch(snapshot, allowlist, state_dir, fail_issue=None, run_id=None, local_remote=False, claims_dir=None,
             *, supervised=False, admit=None):
    require(admit is None or (claims_dir is not None and not supervised and not local_remote),
            "local admission mode")
    if supervised:
        require(claims_dir is not None and run_id is not None and not local_remote, "supervised mode")
        supervision.prepare()
    claim_namespace = namespace(claims_dir)
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(state_dir, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"status": "BUSY", "runs": []}
        return run_batch(snapshot, allowlist, fail_issue, state_dir, fd, run_id, local_remote, claim_namespace, supervised, admit)
    finally:
        os.close(fd)


def validate_selection(selected):
    require(len(selected) <= WRITERS, "writer limit")
    for item in selected:
        require(item["issue"] in ISSUES and item["decision"] == "IMPLEMENT"
                and item["model"] == "example-local" and item["branch"] == "issue/1"
                and item["base"] == "main" and item["allowed_paths"] == ["catalog"],
                "fixed synthetic project")


def run_batch(snapshot, allowlist, fail_issue, state_dir, fd, run_id, local_remote, claim_namespace, supervised, admit):
    def observe():
        return plan(load_json(snapshot), load_json(allowlist))

    source, policy = load_json(snapshot), load_json(allowlist)
    initial = plan(source, policy)
    selected = initial["run_plans"]
    validate_selection(selected)
    digest = initial["snapshot_digest"]

    def refresh():
        return (admit is None or admit()) and observe()["snapshot_digest"] == digest

    claims_dir = Path(claim_namespace) if claim_namespace else None
    capacity = SharedCapacity(claims_dir, source, policy) if claims_dir else None
    # Serialize initial policy selection before binding any competing local batch.
    with capacity.ledger() if capacity else nullcontext() as reservations:
        batch = BatchState(state_dir, fd, run_id, initial, fail_issue, local_remote, claim_namespace)
        if capacity:
            recovered = capacity.recover_reservations(reservations, batch)
    verifier = partial(shared_check, claims_dir, admit=admit) if claims_dir else None
    publisher = partial(publish, state_dir, batch) if local_remote else None
    reused = sorted(batch.entries)
    pending = [item for item in selected if item["issue"] not in batch.entries]
    admitted = []
    waiting = {}
    for item in pending:
        if admit is not None and not admit():
            waiting[item["issue"]] = dict(issue=item["issue"], status="WAIT",
                                           rationale="admission_paused", checks={})
            continue
        guard, reason = capacity.reserve(item, batch.binding, refresh, batch) if capacity else (refresh, None)
        if reason == "CLAIMED_ELSEWHERE":
            batch.record(dict(issue=item["issue"], status=reason, checks={}))
        elif reason:
            waiting[item["issue"]] = dict(issue=item["issue"], status="WAIT", rationale=reason, checks={})
        else:
            admitted.append((item, guard))
    interrupted = False
    work = partial(run_writers, admitted, capacity, batch, fail_issue, publisher, verifier, supervised, admit)
    if supervised and admitted:
        exit_code = supervision.supervise(work)
        require(exit_code != 2 and refresh(), "supervised execution")
        interrupted = exit_code != 0
        # The worker updated the durable checkpoints in its own address space.
        with capacity.ledger() as reservations:
            batch = BatchState(state_dir, fd, run_id, initial, fail_issue, local_remote, claim_namespace)
            if interrupted:
                recovered.extend(capacity.recover_reservations(reservations, batch, drained=True))
        if not interrupted:
            for item, guard in admitted:
                require(guard(), "supervised owner")
                capacity.release(item["issue"], batch.binding)
    else:
        work()
    runs = [waiting.get(item["issue"]) or batch.entries[item["issue"]] for item in selected]
    if local_remote:
        runs = [readback(state_dir, batch.binding, item, run)
                if run["status"] == "PUBLISHING" else run
                for item, run in zip(selected, runs)]
    overlap = 0
    # Never compare monotonic clocks from different dispatcher processes.
    if not interrupted and not reused and len(runs) == WRITERS and all("writer_end_ns" in run for run in runs):
        overlap = max(0, min(run["writer_end_ns"] for run in runs)
                      - max(run["writer_start_ns"] for run in runs))
    status = "PASS" if overlap > 0 and all(run["status"] == "PASS" for run in runs) else "HOLD"
    if not refresh() or (claims_dir and any(not guard() for _, guard in admitted)):
        status = "STALE"
    for decision in initial["decisions"]:
        deferred = waiting.get(decision["issue"])
        if deferred:
            decision.update(decision="WAIT", rationale=deferred["rationale"])
    report = dict(status=status, snapshot_digest=digest, decisions=initial["decisions"],
                  runs=runs, three_writer_overlap_ns=overlap)
    if capacity:
        report["recovered_reservations"] = recovered
    if batch.durable:
        report.update(run_id=run_id, reused_issues=reused)
    return report


def run_writers(admitted, capacity, batch, fail_issue, publisher, verifier, supervised, admit):
    with ThreadPoolExecutor(VERIFIERS) as checks, ThreadPoolExecutor(WRITERS) as writers:
        ready = Barrier(len(admitted) or 1)
        jobs = []
        for item, guard in admitted:
            if admit is not None and not admit():
                batch.record(dict(issue=item["issue"], status="BLOCKED", checks={}))
                if capacity and not supervised:
                    capacity.release(item["issue"], batch.binding)
                continue
            # If the process dies after this claim, the outcome stays UNKNOWN.
            if capacity:
                capacity.start_writer(item["issue"], batch)
            else:
                batch.record(dict(issue=item["issue"], status="UNKNOWN", checks={}))
            if admit is not None and not admit():
                batch.record(dict(issue=item["issue"], status="BLOCKED", checks={}))
                capacity.release(item["issue"], batch.binding)
                continue
            jobs.append(writers.submit(execute, item, checks, fail_issue, guard, ready, publisher, verifier))
        for job in as_completed(jobs):
            result = job.result()
            if result["status"] != "PUBLISHING":
                if capacity and result["status"] in ("PASS", "FAIL"):
                    result["claim_digest"] = capacity.claim_digests[result["issue"]]
                batch.record(result)
            if capacity and not supervised:
                capacity.release(result["issue"], batch.binding)


def resource_sample():
    own = resource.getrusage(resource.RUSAGE_SELF)
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    return own, children


def cpu_us(before, after):
    seconds = (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)
    return round(seconds * 1_000_000)


def measured_dispatch(*args, **kwargs):
    """One dispatch per fresh Linux CLI process. RSS peaks are lifetime values."""
    own, children = resource_sample()
    start = monotonic_ns()
    report = dispatch(*args, **kwargs)
    elapsed = monotonic_ns() - start
    end_own, end_children = resource_sample()
    report["resources"] = dict(
        elapsed_ns=elapsed,
        dispatcher_cpu_us=cpu_us(own, end_own),
        children_cpu_us=cpu_us(children, end_children),
        dispatcher_peak_rss_kib=end_own.ru_maxrss,
        largest_child_peak_rss_kib=end_children.ru_maxrss,
    )
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--run-id", help="persist one batch in the state directory")
    parser.add_argument("--local-remote", action="store_true", help="publish to local bare Git repositories")
    parser.add_argument("--claims-dir", type=Path, help="existing shared directory for one-shot Issue claims")
    parser.add_argument("--supervised", action="store_true", help="drain local descendants before recovery")
    parser.add_argument("--fail-issue", choices=sorted(ISSUES))
    args = parser.parse_args()
    try:
        report = measured_dispatch(Path("fixtures/m4.json"), Path("fixtures/allowlist.json"),
                          args.state_dir, args.fail_issue, args.run_id, args.local_remote, args.claims_dir,
                          supervised=args.supervised)
    except (InvalidSnapshot, OSError, RecursionError):
        print(json.dumps({"status": "STOP"}))
        sys.exit(2)
    print(json.dumps(report, indent=2))
    sys.exit(0 if report["status"] == "PASS" and report["three_writer_overlap_ns"] > 0 else 1)
