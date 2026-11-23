"""Freeze and execute the bounded airborne selection pass on the repaired native runtime."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import platform
import shutil
import tempfile

import torch

from executor import Executor, digest, read, write
from handoff_value_study import FAMILIES, LEARNED, PHASES, SHIFTED
from landing_objective import GATE_MARGINS
from seq_env import HORIZON, LIMIT
from study import bindings, freeze_inputs


# Anchor axes: height, horizontal speed magnitude, downward speed and the ratio
# of pad distance to ballistic travel. A ratio above one gives an undershoot.
DEV = {
    "near-crossing": ((430, 600), (96, 128), (18, 39), (.94, 1.07)),
    "lateral-overshoot": ((375, 525), (144, 179), (27, 49), (.62, .86)),
    "short-undershoot": ((355, 500), (112, 149), (34, 53), (1.09, 1.32)),
    "high-energy-crossing": ((465, 635), (177, 202), (32, 50), (.82, 1.04)),
}
HELD = {
    "slow-crossings": ((365, 545), (70, 86), (24, 46), (.82, 1.22)),
    "high-fast-overshoot": ((665, 745), (155, 192), (30, 52), (.64, .94)),
    "steep-undershoot": ((395, 605), (125, 164), (61, 71), (1.07, 1.34)),
}
SPLITS = {
    "development": (11736111, 6, tuple(DEV)),
    "heldout": (11736241, 24, tuple(HELD)),
}
EXPOSURES = ("early", "late")
IMMEDIATE = ("direct", "time", "lateral", "combined")
DEV_ARMS = (*IMMEDIATE, *(f"{arm}-after-2" for arm in IMMEDIATE))
RUNTIME_SHA = "9daf0bf658938c24b3c859cccca475d348a9280a7af0d349e3c4cdcd071014c5"
WEIGHTS_SHA = "2d587933c786bdb7dd1c289ff7bc3b1cec03d7584372d774c3db9c8ffd6e6354"


def write_once(path, value):
    """Install a complete, create-only JSON receipt; resume only identical content."""
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, indent=2, sort_keys=True, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                if digest(path) != digest(temporary):
                    raise ValueError(f"conflicting receipt at {path}") from None
        finally:
            temporary.unlink(missing_ok=True)


def check_hashes(expected):
    for path, expected_sha in expected.items():
        if digest(path) != expected_sha:
            raise ValueError(f"frozen input changed: {path}")


def physical_key(cell):
    anchor = cell["nominal_anchor"]
    return (anchor["position_m"]["y"], abs(anchor["position_m"]["x"]),
            abs(anchor["velocity_mps"]["x"]), anchor["velocity_mps"]["y"])


def declare(args):
    out = args.output.resolve()
    runtime, weights, template = (p.resolve(strict=True) for p in (args.runtime, args.weights, args.template))
    prior = weights.with_name("protocol.json")
    identity = runtime.parent.parent / "runtime-source-identity.json"
    # The artifact paths are retained separately from the mutable worktree.
    check_hashes({runtime: RUNTIME_SHA, weights: WEIGHTS_SHA, prior: read(weights)["protocol_sha256"]})
    if (Executor(runtime).identity["source_files"] != read(identity)["source_files"]
            or read(identity)["native_sha256"] != RUNTIME_SHA):
        raise ValueError("native runtime differs from the repair source ledger")
    old = read(prior)
    check_hashes({template: old["sources"][str(template)]})
    for name, region in HELD.items():
        for other in (*DEV.values(), *FAMILIES.values(), *SHIFTED.values()):
            if all(max(a, c) < min(b, d) for (a, b), (c, d) in zip(region, other, strict=True)):
                raise ValueError(f"held-out recipe overlaps an exposed recipe: {name}")
    source = Path(__file__).resolve().parent
    for module in ("airborne_pass_metrics.py", "airborne_pass_flights.py", "airborne_pass_audit.py"):
        (source / module).resolve(strict=True)
    out.mkdir(parents=False, exist_ok=False)
    frozen = out / "source"
    frozen.mkdir()
    for path in sorted(source.glob("*.py")):
        if not path.name.startswith("test_"):
            shutil.copyfile(path, frozen / path.name)
    design = source.parents[1] / "docs" / "airborne_selection_protocol.md"
    shutil.copyfile(design, out / design.name)
    files = [runtime, weights, template, prior, identity, out / design.name, *sorted(frozen.glob("*.py"))]
    cohorts = freeze_inputs(out, template, splits=SPLITS, regimes=DEV | HELD, coast_lead_ticks=(240, 360, 480))
    old_keys = {physical_key(cell) for cells in old["cohorts"].values() for cell in cells}
    new_keys = [physical_key(cell) for cells in cohorts.values() for cell in cells]
    if len(set(new_keys)) != len(new_keys) or old_keys.intersection(new_keys):
        raise ValueError("physical arc or reflection reused across cohorts or prior PPO allocation")
    write(out / "protocol.json", dict(schema="airborne-selection-v1", files=bindings(files),
          template=str(template), runtime=str(runtime), weights=str(weights), cohorts=cohorts,
          sampling=SPLITS, regimes=DEV | HELD, phases={phase: PHASES[phase] for phase in EXPOSURES},
          development_arms=DEV_ARMS, policy_arms=LEARNED, primary="sequential-419",
          historical_fixed="time", native_limits=dict(physics_ticks=HORIZON, work_per_flight=LIMIT),
          physical_margins=GATE_MARGINS, absolute_family_landing_floor=.90,
          decisions_document=design.name, decision_code=str(frozen / "airborne_pass_metrics.py"),
          budget=dict(development_arcs=24, development_starts=48, development_seals=384,
                      heldout_arcs=72, heldout_starts=144, maximum_heldout_seals=1296,
                      neutral_replays_per_seal=3),
          python=platform.python_version(), torch=torch.__version__))
    print(f"Declared {out}/protocol.json  {digest(out/'protocol.json')}", flush=True)


def execute(out, workers, frozen_protocol_sha):
    from airborne_pass_audit import audit_stage
    from airborne_pass_flights import collect
    from airborne_pass_metrics import development, evaluation

    protocol_path = out / "protocol.json"
    check_hashes({protocol_path: frozen_protocol_sha})
    protocol = read(protocol_path)
    if Path(__file__).resolve() != out / "source" / "airborne_pass.py":
        raise ValueError("execute the frozen study source recorded in protocol.json")
    check_hashes(protocol["files"])
    weights, runtime = Path(protocol["weights"]), Path(protocol["runtime"])
    evidence = [protocol_path, weights]
    results = {}
    for stage in ("development", "heldout"):
        if stage == "development":
            arms = list(protocol["development_arms"])
        else:
            decision = results["development"]
            if not decision["metrics"]["release"]:
                break
            fixed = decision["metrics"]["fixed"]
            arms = list(dict.fromkeys(["direct", "time", fixed, *protocol["policy_arms"]]))
            evidence.append(out / "development-result.json")
        cells = protocol["cohorts"][stage]
        phases = list(EXPOSURES)
        check_hashes({Path(c["path"]): c["sha256"] for c in cells})
        rows_dir, captures = out / f"{stage}-rows", out / f"{stage}-captures"
        for directory in (rows_dir, captures):
            directory.mkdir(exist_ok=True)
        print(f"{stage}: {len(cells)} arcs, {len(phases)} exposures, {arms}", flush=True)
        captured = collect(rows_dir, captures, cells, phases, arms, runtime, weights, evidence, workers)
        audit = audit_stage(captured, cells, phases, arms, captures,
                            required_bindings=bindings([*evidence, runtime]))
        metrics = development(captured) if stage == "development" else evaluation(captured, fixed)
        table = out / f"{stage}-outcomes.json"
        write_once(table, dict(rows=captured, protocol_sha256=frozen_protocol_sha))
        results[stage] = dict(protocol_sha256=frozen_protocol_sha, table_sha256=digest(table),
                              arms=arms, audit=audit, metrics=metrics)
        check_hashes(protocol["files"])
        check_hashes({protocol_path: frozen_protocol_sha})
        write_once(out / f"{stage}-result.json", results[stage])
        print(f"Sealed {stage} audit: {audit}", flush=True)
    verdict = dict(protocol_sha256=frozen_protocol_sha, complete=True,
                   heldout_opened="heldout" in results,
                   results=bindings(out / f"{stage}-result.json" for stage in results))
    write_once(out / "closeout.json", verdict)
    print(json.dumps(verdict), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    freeze = commands.add_parser("declare")
    for key in ("output", "runtime", "weights", "template"):
        freeze.add_argument("--" + key, type=Path, required=True)
    run = commands.add_parser("run")
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--protocol-sha256", required=True)
    run.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    if args.command == "declare":
        declare(args)
    else:
        if args.workers < 1:
            parser.error("positive --workers required")
        out = args.output.resolve(strict=True)
        with (out / "execution.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            execute(out, args.workers, args.protocol_sha256)


if __name__ == "__main__":
    main()
