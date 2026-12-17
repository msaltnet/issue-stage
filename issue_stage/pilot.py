"""Check a model proposal for the synthetic M2 catalog on a local Git candidate."""

import base64
from contextlib import suppress
import json
import os
import signal
import subprocess
import tempfile
from time import monotonic

from .simulation import (
    MAX_RUN_SECONDS, PATCH_PATH, bundle_digest, check_from, encode, observe,
    read_back, read_scenario, remaining_time, run_candidate,
)
from .snapshot import InvalidSnapshot, json_object, load_json, require


PROVENANCE = "local-model-pilot"
MAX_RESPONSE_BYTES = 4096


def request_catalog(launcher, catalog, deadline):
    prompt = (
        'Append the string "sample" to items and update count to match. '
        'Preserve existing items and their order. Return only the complete JSON object.\n'
    ).encode("ascii") + encode(catalog) + b"\n"
    with tempfile.TemporaryDirectory(prefix="issue-stage-model-") as directory, tempfile.TemporaryFile() as output:
        environment = {"PATH": os.defpath, "HOME": directory, "TMPDIR": directory}
        timeout = remaining_time(deadline)
        with subprocess.Popen(
            [str(launcher)], cwd=directory, env=environment, stdin=subprocess.PIPE,
            stdout=output, stderr=subprocess.DEVNULL, start_new_session=True,
        ) as process:
            try:
                process.communicate(input=prompt, timeout=timeout)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()
                raise InvalidSnapshot("model launcher exceeded the run time limit") from None
        require(process.returncode == 0, "model launcher exited successfully")
        output.seek(0)
        response = output.read(MAX_RESPONSE_BYTES + 1)
    require(len(response) <= MAX_RESPONSE_BYTES, "model response size")
    try:
        proposal = json.loads(response, object_pairs_hook=json_object)
    except (ValueError, RecursionError):
        raise InvalidSnapshot("model response must be a JSON object") from None
    require(
        isinstance(proposal, dict) and set(proposal) == {"count", "items"}
        and type(proposal["count"]) is int and isinstance(proposal["items"], list)
        and all(isinstance(item, str) for item in proposal["items"]),
        "model response catalog schema",
    )
    require(proposal != catalog, "model proposal changes the catalog")
    return proposal


def pilot(scenario_path, launcher, snapshot_path, allowlist_path, readback_path):
    deadline = monotonic() + MAX_RUN_SECONDS
    require(launcher.is_absolute() and launcher.is_file() and os.access(launcher, os.X_OK),
            "absolute executable model launcher")
    scenario = read_scenario(scenario_path)
    policy = load_json(allowlist_path)
    initial, initial_issue = observe(load_json(snapshot_path), policy, scenario)
    deadline = min(deadline, monotonic() + initial["max_minutes"] * 60)
    baseline, candidate, passed, bundle = run_candidate(
        lambda catalog: request_catalog(launcher, catalog, deadline), deadline,
    )
    latest = read_back(allowlist_path, readback_path, policy, scenario, initial, initial_issue, deadline)
    summary = {
        "provenance": PROVENANCE,
        "status": "PASS" if passed else "FAIL",
        "run_id": scenario["run_id"],
        "issue": scenario["issue"],
        "approved_revision": initial["approved_revision"],
        "snapshot_digest": initial["snapshot_digest"],
        "readback_snapshot_digest": latest["snapshot_digest"],
        "expected_head": initial["expected_head"],
        "readback_head": latest["expected_head"],
        "local_baseline_sha": baseline,
        "candidate_sha": candidate,
        "changed_paths": [PATCH_PATH],
        "candidate_bundle_base64": base64.b64encode(bundle).decode("ascii") if passed else None,
        "candidate_bundle_digest": bundle_digest(candidate, bundle) if passed else None,
    }
    return {**summary, "check": check_from(summary)}
