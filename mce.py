"""Command-line entry point for this Minecraft Engineering slice."""

import argparse
import json
import uuid
from pathlib import Path

import alignment
import arbiter_case
import create_station
import evidence
import furnace_feed
import iron_farm
import item_lift
import pear_efficiency
import pear_farm
import production_line
import receiver_patch
import transport_context


ROOT = Path(__file__).resolve().parent
CASES = {case: domain for domain in (arbiter_case, create_station, item_lift, pear_farm, pear_efficiency, transport_context,
                                    alignment, furnace_feed, iron_farm, production_line)
         for case in domain.CASES}


def prepare(case, order=None):
    if order is not None:
        if case != production_line.CASE:
            raise ValueError("An order applies to smooth-stone-line")
        return production_line.prepare(case, order)
    return CASES[case].prepare(case)


def new_output(path, tag):
    requested = path or (Path.cwd() / "runs" / f"{tag}-{uuid.uuid4().hex[:10]}")
    directory = Path(requested).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    if any(directory.iterdir()):
        raise ValueError(f"Replay output directory must be empty: {directory}")
    return directory


def replay(case, out=None, gradle=None, offline=False, forge_server=None, *, order=None):
    domain = CASES[case]
    directory = new_output(out, case)
    fixture, solved = prepare(case, order)
    evidence.write_json(directory / "fixture.json", fixture)
    evidence.write_json(directory / "layout-result.json", solved)
    if forge_server is not None:
        if domain is not create_station:
            raise ValueError("--forge-server applies to the Create press cases")
        return directory, create_station.validate(directory, gradle=gradle, offline=offline, forge_server=forge_server)
    return directory, domain.validate(directory, gradle=gradle, offline=offline)


def prove():
    return arbiter_case.prove()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    tasks = parser.add_subparsers(dest="task", required=True)
    solve = tasks.add_parser("solve", help="Evaluate a design in its declared scope")
    solve.add_argument("case", nargs="?", default="holdout", choices=CASES)
    solve.add_argument("--out", type=Path)
    solve.add_argument("--order", type=Path, help="Production requirements JSON for smooth-stone-line")
    live = tasks.add_parser("replay", help="Run the available validation for a design")
    live.add_argument("case", choices=CASES)
    live.add_argument("--out", type=Path)
    live.add_argument("--gradle", help="Optional local Gradle 8.11.1 executable")
    live.add_argument("--forge-server", type=Path, help="Installed Forge 47.4.0 directory for an isolated Create press replay")
    live.add_argument("--offline", action="store_true")
    live.add_argument("--order", type=Path, help="Production requirements JSON for smooth-stone-line")
    compare = tasks.add_parser("compare", help="Recompute validation from a saved run")
    compare.add_argument("directory", type=Path)
    export_patch = tasks.add_parser("export-patch", help="Export a confirmed receiver repair as a Java 1.20.1 data pack")
    export_patch.add_argument("directory", type=Path, help="Completed furnace-feed validation directory")
    export_patch.add_argument("--out", type=Path)
    export_patch.add_argument("--verify", action="store_true", help="Apply the exported data pack in an isolated GameTest world")
    export_patch.add_argument("--gradle", help="Optional local Gradle 8.11.1 executable")
    export_patch.add_argument("--offline", action="store_true")
    proof = tasks.add_parser("prove", help="Compute and independently check both UNSAT witnesses")
    proof.add_argument("--out", type=Path)
    verify = tasks.add_parser("verify-unsat", help="Recompute and verify a saved UNSAT certificate")
    verify.add_argument("certificate", type=Path)
    args = parser.parse_args()
    order = None
    if getattr(args, "order", None) is not None:
        if args.case != production_line.CASE:
            parser.error("--order applies to smooth-stone-line")
        try:
            raw_order = evidence.load_json(args.order)
            if raw_order is None:
                raise ValueError("--order must contain a JSON object")
            order = production_line.order_input(raw_order)
        except (OSError, ValueError) as error:
            parser.error(str(error))

    if args.task == "replay":
        directory, result = replay(args.case, args.out, args.gradle, args.offline, args.forge_server, order=order)
        print(CASES[args.case].describe(result, directory))
        return int(result["status"] != "PASS" or (args.forge_server is not None and result["game_test"]["status"] != "PASS"))
    if args.task == "compare":
        fixture = evidence.load_json(args.directory / "fixture.json")
        if fixture.get("phase") == receiver_patch.PHASE:
            result = receiver_patch.assess(args.directory)
            print(f"{result['status']} receiver patch, fuel {result['native_fuel']}")
            return int(result["status"] != "PASS")
        domain = CASES[fixture["name"]]
        result = domain.assess(args.directory)
        print(domain.describe(result))
        return int(result["status"] != "PASS")
    if args.task == "export-patch":
        directory = new_output(args.out, "receiver-patch")
        try:
            receiver_patch.export(args.directory.resolve(), directory)
        except ValueError as error:
            export_patch.error(str(error))
        if args.verify:
            result = receiver_patch.verify(directory, gradle=args.gradle, offline=args.offline)
            print(f"{result['status']} receiver patch, fuel {result['native_fuel']}. {directory}")
            return int(result["status"] != "PASS")
        print(f"EXPORTED {directory / receiver_patch.PACK}")
        return 0
    if args.task == "verify-unsat":
        valid = evidence.load_json(args.certificate) == json.loads(json.dumps(prove()))
        print("PASS both UNSAT certificates recomputed" if valid else "FAIL certificate differs")
        return int(not valid)

    result = prepare(args.case, order)[1] if args.task == "solve" else prove()
    if args.out:
        evidence.write_json(args.out, result)
    else:
        print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
