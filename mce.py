"""Command-line entry point for this Minecraft Engineering slice."""

import argparse
import json
import uuid
from pathlib import Path

import alignment
import arbiter_case
import companions
import create_station
import evidence
import filter_synthesis
import furnace_feed
import iron_farm
import item_lift
import pear_efficiency
import pear_farm
import production_iteration
import production_line
import receiver_patch
import transport_context


ROOT = Path(__file__).resolve().parent
CASES = {case: domain for domain in (arbiter_case, create_station, item_lift, pear_farm, pear_efficiency, transport_context,
                                    alignment, furnace_feed, iron_farm, production_line, filter_synthesis)
         for case in domain.CASES}
ORDER_INPUTS = {domain.CASE: domain.order_input for domain in (production_line, filter_synthesis)}


def prepare(case, order=None):
    if order is not None:
        if case not in ORDER_INPUTS:
            raise ValueError(f"An order applies to {', '.join(ORDER_INPUTS)}")
        return CASES[case].prepare(case, order)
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
    solve.add_argument("--order", type=Path, help="Requirements JSON for smooth-stone-line or sorter-overflow")
    live = tasks.add_parser("replay", help="Run the available validation for a design")
    live.add_argument("case", choices=CASES)
    live.add_argument("--out", type=Path)
    live.add_argument("--gradle", help="Optional local Gradle 8.11.1 executable")
    live.add_argument("--forge-server", type=Path, help="Installed Forge 47.4.0 directory for an isolated Create press replay")
    live.add_argument("--offline", action="store_true")
    live.add_argument("--order", type=Path, help="Requirements JSON for smooth-stone-line or sorter-overflow")
    compare = tasks.add_parser("compare", help="Recompute validation from a saved run")
    compare.add_argument("directory", type=Path)
    iterate = tasks.add_parser("iterate", help="Explore and compare smooth stone production architectures")
    iterate.add_argument("case", choices=(production_line.CASE,))
    target = iterate.add_mutually_exclusive_group()
    target.add_argument("--out", type=Path, help="New directory for the iteration checkpoint and evidence")
    target.add_argument("--resume", type=Path, help="Continue the recorded order in an existing iteration directory")
    iterate.add_argument("--order", type=Path, help="Production requirements JSON for a new iteration")
    iterate.add_argument("--rounds", type=int, default=1, help="Number of additional rounds; 0 prepares the baseline only")
    iterate.add_argument("--gradle", help="Optional local Gradle 8.11.1 executable")
    iterate.add_argument("--offline", action="store_true")
    mods = tasks.add_parser("companions", help="Build, audit or measure with the Java 1.20.1 companion setup")
    mod_tasks = mods.add_subparsers(dest="mod_task", required=True)
    kit = mod_tasks.add_parser("bundle", help="Package a verified design for Litematica, camera inspection and Carpet")
    kit.add_argument("source", type=Path, help="Saved MCE production, iteration or iron farm evidence directory")
    kit.add_argument("--origin", type=int, nargs=3, required=True, metavar=("X", "Y", "Z"))
    kit.add_argument("--ticks", type=int, default=4200, help="Carpet monitoring window in game ticks")
    kit.add_argument("--camera", choices=companions.PACKS, default="tweakeroo")
    kit.add_argument("--out", type=Path)
    audit = mod_tasks.add_parser("audit", help="Check exact mod versions and bytes in the supplied instance")
    audit.add_argument("mods", type=Path)
    audit.add_argument("--side", choices=("client", "server"), default="client")
    audit.add_argument("--camera", choices=companions.PACKS, default="tweakeroo")
    measure = mod_tasks.add_parser("measure", help="Read a completed Carpet monitor snapshot from saved world data")
    measure.add_argument("inspection", type=Path)
    measure.add_argument("storage", type=Path, help=f"Saved world data/{companions.MONITOR_STORAGE}")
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
    if args.task == "companions":
        if args.mod_task == "audit":
            report = companions.audit(args.mods, args.side, args.camera)
            print(json.dumps(report, indent=2))
            return int(report["status"] != "PASS")
        if args.mod_task == "measure":
            try:
                report = companions.measure(evidence.load_json(args.inspection), args.storage)
            except (OSError, ValueError) as error:
                measure.error(str(error))
            print(json.dumps(report, indent=2))
            return 0
        if not 1 <= args.ticks <= 72_000:
            kit.error("--ticks must be between 1 and 72000 for a companion monitoring window")
        directory = new_output(args.out, "companions")
        try:
            inspection = companions.bundle(directory, args.source, args.origin, args.ticks, args.camera)
        except (OSError, ValueError) as error:
            kit.error(str(error))
        print(f"EXPORTED {inspection['blocks']} verified blocks, companion pack and Carpet monitor. {directory}")
        return 0
    order = None
    if getattr(args, "order", None) is not None:
        if args.case not in ORDER_INPUTS:
            parser.error(f"--order applies to {', '.join(ORDER_INPUTS)}")
        try:
            raw_order = evidence.load_json(args.order)
            if raw_order is None:
                raise ValueError("--order must contain a JSON object")
            order = ORDER_INPUTS[args.case](raw_order)
        except (OSError, ValueError) as error:
            parser.error(str(error))

    if args.task == "replay":
        directory, result = replay(args.case, args.out, args.gradle, args.offline, args.forge_server, order=order)
        print(CASES[args.case].describe(result, directory))
        return int(result["status"] != "PASS" or (args.forge_server is not None and result["game_test"]["status"] != "PASS"))
    if args.task == "iterate":
        if args.rounds < 0:
            iterate.error("--rounds must be nonnegative")
        if args.resume is not None and order is not None:
            iterate.error("The recorded order is fixed when resuming")
        directory = args.resume.resolve() if args.resume else new_output(args.out, "production-iteration")
        try:
            report = production_iteration.advance(directory, order=order, rounds=args.rounds, gradle=args.gradle,
                                                  offline=args.offline, resume=args.resume is not None)
        except (OSError, ValueError) as error:
            iterate.error(str(error))
        print(f"{production_iteration.describe(report)}. {directory}")
        return int(report["status"] in {"NEEDS_EVIDENCE", "BASELINE_FAILED"})
    if args.task == "compare":
        if (args.directory / production_iteration.CHECKPOINT).is_file():
            report = production_iteration.review(args.directory)
            print(production_iteration.describe(report))
            return int(report["status"] in {"NEEDS_EVIDENCE", "BASELINE_FAILED"})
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
