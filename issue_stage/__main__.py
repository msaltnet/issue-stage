"""Plan from synthetic snapshots or rehearse one implementation offline."""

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
    simulation = subcommands.add_parser("simulate", help="rehearse one synthetic implementation")
    simulation.add_argument("scenario", type=Path)
    simulation.add_argument("--state-dir", type=Path, required=True)
    simulation.add_argument("--snapshot", type=Path, help="defaults to portfolio.json beside the scenario")
    simulation.add_argument("--allowlist", type=Path, help="defaults to allowlist.json beside the scenario")
    simulation.add_argument("--readback", type=Path, help="defaults to rereading the snapshot before publication")
    args = parser.parse_args()
    if args.command == "simulate":
        return run_simulation(args)
    allowlist = args.allowlist or args.snapshot.parent / "allowlist.json"
    try:
        result = plan(load_json(args.snapshot), load_json(allowlist))
    except (InvalidSnapshot, RecursionError) as error:
        print(json.dumps({"decision": "STOP", "rationale": str(error), "run_plans": []}, indent=2))
        return 2
    print(json.dumps(result, indent=2))
    return 0


def run_simulation(args):
    from .simulation import PROVENANCE, simulate

    snapshot = args.snapshot or args.scenario.parent / "portfolio.json"
    allowlist = args.allowlist or args.scenario.parent / "allowlist.json"
    try:
        result = simulate(args.scenario, args.state_dir, snapshot, allowlist, args.readback or snapshot)
    except (InvalidSnapshot, OSError, RecursionError) as error:
        rationale = str(error) if isinstance(error, InvalidSnapshot) else "simulation I/O operation failed"
        print(json.dumps({"status": "STOP", "provenance": PROVENANCE, "rationale": rationale}, indent=2))
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
