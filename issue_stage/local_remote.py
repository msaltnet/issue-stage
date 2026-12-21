"""Rehearse lost push acknowledgements against dedicated local bare repositories."""

import tempfile
from pathlib import Path
from time import monotonic

from .simulation import git
from .snapshot import InvalidSnapshot, require


def remote_path(directory, issue):
    # Only called for the fixed M4 projects admitted by run_batch.
    return directory / (issue.split("/")[1].split("#")[0] + ".git")


def expected_refs(proposal, binding, head):
    return {
        "refs/heads/main": proposal["expected_base_sha"],
        "refs/heads/issue/1": head,
        "refs/issue-stage/" + binding: head,
    }


def push(workspace, deadline, remote, refs):
    git(workspace, deadline, "-c", "protocol.allow=never", "-c", "protocol.file.allow=always",
        "push", "--atomic", *(f"--force-with-lease={ref}:" for ref in refs),
        remote.resolve().as_uri(), *(f"{sha}:{ref}" for ref, sha in refs.items()))


def publish(directory, batch, proposal, workspace, deadline, result, refresh):
    remote = remote_path(directory, proposal["issue"])
    remote.mkdir(mode=0o700)
    git(remote, deadline, "init", "--bare", "--template=", "--object-format=sha1",
        "--initial-branch=main", ".")
    refs = expected_refs(proposal, batch.binding, result["head"])
    pending = dict(result, status="PUBLISHING")
    batch.record(pending)
    if not refresh():
        return dict(result, status="STALE")
    try:
        push(workspace, deadline, remote, refs)
    except (InvalidSnapshot, OSError):
        # A transport failure does not tell us whether the transaction committed.
        pass
    return pending


def readback(directory, binding, proposal, result):
    remote = remote_path(directory, proposal["issue"])
    expected = expected_refs(proposal, binding, result["head"])
    try:
        require(remote.is_dir() and not remote.is_symlink(), "local bare repository")
        # Never inherit a caller repository's URL rewriting or remote definitions.
        with tempfile.TemporaryDirectory(prefix="m4-readback-") as scratch:
            deadline = monotonic() + 10
            git(Path(scratch), deadline, "init", "--bare", "--template=", ".")
            output = git(Path(scratch), deadline, "-c", "protocol.allow=never",
                         "-c", "protocol.file.allow=always", "ls-remote", "--refs",
                         remote.resolve().as_uri())
        observed = sorted(output.splitlines())
        wanted = sorted(f"{sha}\t{ref}".encode() for ref, sha in expected.items())
        if observed == wanted:
            return dict(result, status="PASS", publication="CONFIRMED")
        outcome = "CONFLICT" if observed else "UNKNOWN"
    except (OSError, InvalidSnapshot):
        outcome = "UNKNOWN"
    return dict(result, status="HOLD", publication=outcome)
