"""Read-only reconciliation of the public Issue Stage hosted publication."""

import hashlib
import json
import re
import subprocess
import sys

from .snapshot import require


REPO = "msaltnet/issue-stage"
URL = "https://github.com/" + REPO
# Known publication intent from the hosted pilot. Never derive identity from comments.
ISSUE = 8
PULL = 9
CI_RUN = 50721805403
BRANCH = "pilot/issue-8"
REVISION = "e67f4400240d17f85f9ed641989295050db08d92e6f76d435b1c0e7a370bcb1b"
BASE = "e9b6dd79f7a62530345b200c98e2a41fe174023b"
HEAD = "4389a289e046fd1f8d3fe0088ed805ae900e620f"
RUN = 50721421095
WORKFLOW_HEAD = "a63d41bf60675283c67f03a2610357fd09aa48af"


def github(path):
    data = subprocess.check_output(
        ["gh", "api", "--hostname", "github.com", "-X", "GET", f"repos/{REPO}/{path}"],
        stderr=subprocess.DEVNULL, timeout=15)
    return json.loads(data)


def unique(rows, name):
    require(len(rows) == 1, name)
    return rows[0]


def collect(get):
    issue = get(f"issues/{ISSUE}")
    revision = hashlib.sha256(json.dumps([issue["title"], issue["body"]]).encode()).hexdigest()
    require(revision == REVISION and "pull_request" not in issue, "issue revision")
    require(get(f"git/ref/heads/{BRANCH}")["object"]["sha"] == HEAD, "candidate branch")

    pulls = get(f"pulls?state=all&head=msaltnet:{BRANCH}&per_page=100")
    pr = unique(pulls, "unique pull request")
    run_url = f"{URL}/actions/runs/{RUN}"
    require(pr["number"] == PULL
            and pr["head"]["repo"]["full_name"] == REPO and pr["head"]["ref"] == BRANCH
            and pr["head"]["sha"] == HEAD and pr["base"]["ref"] == "main"
            and pr["base"]["sha"] == BASE and pr["user"]["login"] == "msaltnet"
            and (pr["state"] == "open" or pr["merged_at"])
            and f"({run_url})" in pr["body"], "pull request identity")

    comments = get(f"issues/{ISSUE}/comments?per_page=100")
    require(len(comments) < 100 and len(comments) == issue["comments"], "complete comment list")
    marker = f"<!-- issue-stage-run:{RUN} -->"
    summary = unique([c for c in comments if marker in c["body"]], "unique run summary")
    body = summary["body"]
    require(summary["user"]["login"] == "msaltnet" and body.startswith(marker + "\n")
            and body.count(marker) == 1 and f"({URL}/pull/{pr['number']})" in body
            and f"({run_url})" in body and all(f"`{value}`" in body for value in (REVISION, BASE, HEAD)),
            "summary binding")

    # Candidate generation ran on the workflow branch. PR CI must cover the candidate itself.
    source = get(f"actions/runs/{RUN}")
    require(source["id"] == RUN and source["head_sha"] == WORKFLOW_HEAD
            and source["head_repository"]["full_name"] == REPO and source["head_branch"] == "pilot/hosted-m2-8"
            and source["path"] == ".github/workflows/m2-hosted.yml" and source["event"] == "push"
            and source["status"] == "completed" and source["conclusion"] == "success",
            "hosted pilot run")
    checks = get(f"commits/{HEAD}/check-runs?filter=latest&per_page=100")
    rows = checks["check_runs"]
    require(len(rows) == checks["total_count"] and len(rows) < 100, "complete check list")
    check = unique([c for c in rows if c["name"] == "simulation"], "candidate simulation")
    require(check["app"]["slug"] == "github-actions" and check["head_sha"] == HEAD
            and check["status"] == "completed" and check["conclusion"] == "success",
            "candidate check")
    match = re.fullmatch(re.escape(URL) + r"/actions/runs/([1-9][0-9]*)/job/([1-9][0-9]*)",
                         check["details_url"])
    require(match and int(match[2]) == check["id"], "check job link")
    ci_id = int(match[1])
    require(ci_id == CI_RUN, "expected pilot CI run")
    ci = get(f"actions/runs/{ci_id}")
    # GitHub returns empty associations for this merged pilot. Bind its known
    # run, branch and repository independently, rejecting contrary evidence.
    for evidence in (ci, check):
        links = evidence["pull_requests"]
        require(isinstance(links, list) and [link["number"] for link in links] in ([], [PULL]),
                "candidate pull association")
    require(ci["id"] == ci_id and ci["event"] == "pull_request"
            and ci["head_branch"] == BRANCH and ci["head_repository"]["full_name"] == REPO
            and ci["path"] == ".github/workflows/simulation.yml" and ci["head_sha"] == HEAD
            and ci["status"] == "completed" and ci["conclusion"] == "success", "candidate CI")
    return dict(ci=ci_id, issue=ISSUE, pull=pr["number"], state="merged" if pr["merged_at"] else "open",
                comment=summary["id"], run=RUN, head=HEAD, check=check["id"])


def reconcile(get=github):
    try:
        first = collect(get)
        require(first == collect(get), "stable publication")
        return dict(status="OBSERVED", **first)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, IndexError,
            AttributeError, RecursionError):
        return {"status": "HOLD"}


if __name__ == "__main__":
    report = reconcile()
    print(json.dumps(report))
    sys.exit(0 if report["status"] == "OBSERVED" else 1)
