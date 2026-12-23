"""Read-only Issue Stage PR inventory. CI alone never grants approval."""
import json
import subprocess

from .github_readback import github, REPO, URL
from .snapshot import integer, require, SHA, string


WORKFLOWS = ("quality", "simulation", "concurrent", "runner-fanout")


def inventory(get):
    pulls = get("pulls?state=open&base=main&per_page=100")
    require(type(pulls) is list and len(pulls) < 100, "complete PR inventory")
    rows = []
    for pr in pulls:
        number = integer(pr["number"], "PR number", 1)
        head = string(pr["head"]["sha"], "PR HEAD", SHA)
        require(pr["state"] == "open" and pr["base"]["ref"] == "main"
                and pr["base"]["repo"]["full_name"] == REPO, "open local PR")
        row = dict(pr=f"{URL}/pull/{number}", head=head, draft=pr["draft"],
                   base=string(pr["base"]["sha"], "PR base", SHA), decision="HOLD", checks={})
        rows.append(row)
        if (pr["head"]["repo"] or {}).get("full_name") != REPO:
            continue
        page = get(f"actions/runs?event=pull_request&head_sha={head}&per_page=100")
        runs = page["workflow_runs"]
        require(type(runs) is list and len(runs) == page["total_count"] < 100, "complete CI inventory")
        for workflow in WORKFLOWS:
            matches = [run for run in runs if run["path"] == f".github/workflows/{workflow}.yml"]
            if len(matches) != 1:
                row["checks"][workflow] = dict(status="AMBIGUOUS" if matches else "MISSING")
                continue
            run = matches[0]
            if (run["event"] != "pull_request" or run["head_sha"] != head
                    or run["head_branch"] != pr["head"]["ref"]
                    or run["head_repository"]["full_name"] != REPO
                    or [item["number"] for item in run["pull_requests"]] != [number]
                    or run["pull_requests"][0]["base"]["sha"] != row["base"]
                    or run["pull_requests"][0]["head"]["sha"] != head):
                row["checks"][workflow] = dict(status="STALE")
                continue
            run_id = integer(run["id"], "run", 1)
            attempt = integer(run["run_attempt"], "attempt", 1)
            status = "PENDING" if run["status"] != "completed" else (
                "PASS" if run["conclusion"] == "success" else "BLOCKED")
            row["checks"][workflow] = dict(status=status, url=f"{URL}/actions/runs/{run_id}/attempts/{attempt}")
        if all(c["status"] == "PASS" for c in row["checks"].values()):
            row["decision"] = "REVIEW"
    return sorted(rows, key=lambda row: row["pr"])


def readback(get=github):
    first = inventory(get)
    require(first == inventory(get), "changed inventory")
    return dict(repository=REPO, pulls=first, approval_evaluated=False)


if __name__ == "__main__":
    try:
        print(json.dumps(readback(), indent=2))
    except (KeyError, ValueError, TypeError, AttributeError, OSError, RecursionError, subprocess.SubprocessError):
        print(json.dumps(dict(decision="HOLD", reason="unavailable_or_changed")))
        raise SystemExit(1)
