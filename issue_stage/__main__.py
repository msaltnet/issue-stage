"""Read a local fixture and print the advisory portfolio plan as JSON."""

import argparse
import json
from pathlib import Path
import sys

from .planner import plan
from .snapshot import InvalidSnapshot, load_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    command = subcommands.add_parser("plan", help="plan from a synthetic snapshot")
    command.add_argument("snapshot", type=Path)
    command.add_argument("--allowlist", type=Path, help="defaults to allowlist.json beside the snapshot")
    args = parser.parse_args()
    allowlist = args.allowlist or args.snapshot.parent / "allowlist.json"
    try:
        result = plan(load_json(args.snapshot), load_json(allowlist))
    except (InvalidSnapshot, RecursionError) as error:
        print(json.dumps({"decision": "STOP", "rationale": str(error), "run_plans": []}, indent=2))
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
