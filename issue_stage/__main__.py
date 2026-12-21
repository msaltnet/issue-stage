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
    simulation.add_argument("--state-dir", type=Path, required=True)
    pilot = subcommands.add_parser("pilot", help="verify a model proposal on the synthetic sample")
    pilot.add_argument("--launcher", type=Path, required=True, help="absolute path to an approved model launcher")
    for subcommand in (simulation, pilot):
        subcommand.add_argument("scenario", type=Path)
        subcommand.add_argument("--snapshot", type=Path, help="defaults to portfolio.json beside the scenario")
        subcommand.add_argument("--allowlist", type=Path, help="defaults to allowlist.json beside the scenario")
        subcommand.add_argument("--readback", type=Path, help="defaults to rereading the input snapshot")
    quality = subcommands.add_parser("quality", help="evaluate a read-only M3 snapshot")
    for name in ("policy", "snapshot", "readback"):
        quality.add_argument(name, type=Path)
    args = parser.parse_args()
    if args.command == "quality":
        from .quality import evaluate
        try:
            result = evaluate(load_json(args.policy), load_json(args.snapshot),
                              lambda: load_json(args.readback))
        except (InvalidSnapshot, RecursionError) as error:
            print(json.dumps({"decision": "STOP", "reason": str(error)}))
            return 2
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["decision"] == "NEEDS_REVIEW" else 1
    if args.command in ("simulate", "pilot"):
        return run_sample(args)
    allowlist = args.allowlist or args.snapshot.parent / "allowlist.json"
    try:
        result = plan(load_json(args.snapshot), load_json(allowlist))
    except (InvalidSnapshot, RecursionError) as error:
        print(json.dumps({"decision": "STOP", "rationale": str(error), "run_plans": []}, indent=2))
        return 2
    print(json.dumps(result, indent=2))
    return 0


def run_sample(args):
    if args.command == "pilot":
        from .pilot import PROVENANCE, pilot as execute
        execution_argument = args.launcher
    else:
        from .simulation import PROVENANCE, simulate as execute
        execution_argument = args.state_dir

    snapshot = args.snapshot or args.scenario.parent / "portfolio.json"
    allowlist = args.allowlist or args.scenario.parent / "allowlist.json"
    try:
        result = execute(args.scenario, execution_argument, snapshot, allowlist, args.readback or snapshot)
    except (InvalidSnapshot, OSError, RecursionError) as error:
        rationale = str(error) if isinstance(error, InvalidSnapshot) else "sample execution I/O operation failed"
        print(json.dumps({"status": "STOP", "provenance": PROVENANCE, "rationale": rationale}, indent=2))
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
