"""Qualify the physical reference and capture the registered flat development flight."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from itertools import combinations
import math
from pathlib import Path
from statistics import mean

from executor import digest, native_module, read, write
from landing_objective import cost_kg
from physical_reference_flight import geometry, PROOF_SCHEMA, seal
from transfer_qualification import _read_transfer_archive

HEIGHTS = (30., 175., 320.)
ANCHOR = "1bdfdc16dace337629ed2ce423bae23e4108af9435de07b6eb764b7815b733fa"


def inspect(evaluation):
    episode = evaluation["execution"]["episode"]
    run = episode["run"]
    manifest = run["manifest"]
    phases = []
    heights = set()
    powered = {}
    for update in evaluation["execution"]["controller_updates"]:
        frame = update["frame"]
        tick = update["physics_step"]
        phase = frame["metrics"].get("transfer.phase", frame["phase"])
        if not phases or phase != phases[-1][1]:
            phases.append((tick, phase))
        if phase == "boost":
            heights.add(frame["metrics"]["transfer.boost_apex_target_m"])
            if frame["command"]["throttle_frac"] > 0:
                powered[tick] = frame["command"]
        if phase == "coast" and frame["command"]["throttle_frac"] != 0:
            raise ValueError("powered command during native coasting")
    landing = manifest["summary"].get("landing")
    metrics = dict(
        physical=manifest["physical_outcome"], mission=manifest["mission_outcome"],
        time_s=manifest["sim_time_s"], fuel_kg=manifest["summary"]["fuel_used_kg"],
        abs_center_m=abs(landing["touchdown_center_offset_m"]) if landing else None,
        terminal_tick=next((tick for tick, phase in phases if phase == "terminal"), None),
        phases=phases,
    )
    return metrics, heights, powered


def archive_capture(native, root, name, scenario_file, decider_factory, extra):
    path = root / (name + ".tar.gz")
    inputs = (scenario_file, Path(__file__), *extra)
    result = seal(native, read(scenario_file), decider_factory, path, input_files=inputs)
    captured = _read_transfer_archive(path, schema=PROOF_SCHEMA)
    out, proof = captured["outcome.json"], captured["proof.json"]
    ev = captured["evaluation.json"]
    metrics, _, powered = inspect(ev)
    transitions = captured["transitions.json"]
    phases = {update["physics_step"]: update["frame"]["metrics"].get("transfer.phase")
              for update in ev["execution"]["controller_updates"]}
    for transition in transitions:
        tick = transition["status"]["tick"]
        if tick and phases.get(tick) != "boost":
            raise ValueError(f"height accepted at tick {tick} outside native boost")
    ev_target = ev["verified_target_landing"]
    if ev_target != (metrics["physical"] == "landed_on_target" and metrics["mission"] == "success"):
        raise ValueError("mission and physical result disagree with landing proof")
    if metrics["terminal_tick"] != (out["handoff"] or {}).get("physics_step"):
        raise ValueError("native transfer handoff disagrees with recorded outer phase")
    requests = [r["action"] for r in transitions]
    _, elevation = geometry(read(scenario_file))
    samples = ev["execution"]["episode"]["run"]["samples"]
    metrics.update(
        verified_landing=ev_target, neutral_replays=proof["neutral_replay_passes"],
        integrity=ev["integrity_passed"], reconstructed=proof["planner_reconstruction"],
        command_sha256=out["commands_sha256"], archive=str(path),
        archive_sha256=result["proof"]["archive_sha256"], decisions=len(requests),
        launch_height_m=requests[0], min_height_m=min(requests), max_height_m=max(requests),
        sampled_peak_above_higher_pad_m=max(s["observation"]["height_above_target_m"]
                                           for s in samples) - max(0, -elevation),
        handoff=out["handoff"], cost_kg=cost_kg(out),
    )
    return metrics, ev, powered


def qualification_case(job):
    args, name, scenario_file = job
    native = native_module(args.native)
    root = args.output
    candidates = {}
    if name.isdigit():
        retained = args.flat_study / "evidence" / f"qual-fixed-1.0-{name}.tar.gz"
        old = _read_transfer_archive(retained)["evaluation.json"]
    else:
        retained = args.signed_study / "runs" / name / "ordinary" / "evaluation.json"
        old = read(retained)
    if read(scenario_file) != old["scenario"] or not old["integrity_passed"]:
        raise ValueError(f"ordinary input or integrity mismatch at {name}")
    metrics, ordinary_heights, _ = inspect(old)
    if len(ordinary_heights) != 1:
        raise ValueError(f"ordinary boost reference was not constant at {name}")
    _, elevation = geometry(old["scenario"])
    h = ordinary_heights.pop() - max(0., -elevation)
    rec, new, _ = archive_capture(native, root, f"parity-{name}", scenario_file,
                                  lambda: lambda state: h, ())
    if (old["execution"]["episode"]["run"]["actions"] != new["execution"]["episode"]["run"]["actions"]
            or any(metrics[k] != rec[k] for k in metrics)):
        raise ValueError(f"ordinary physical target failed command or outcome parity at {name}")
    record = dict(rec, ordinary_archive=str(retained), ordinary_sha256=digest(retained),
                  ordinary_height_above_higher_pad_m=h)
    all_powered = {}
    for h in HEIGHTS:
        key = f"{name}-{int(h)}"
        row, _, powered = archive_capture(native, root, f"sweep-{key}", scenario_file,
                                          lambda: lambda state: h, ())
        candidates[key] = row
        all_powered[h] = powered
    differing = {}
    for a, b in combinations(HEIGHTS, 2):
        first = next((t for t in sorted(all_powered[a].keys() & all_powered[b].keys())
                      if all_powered[a][t] != all_powered[b][t]), None)
        differing[f"{a:g}-{b:g}"] = first
    print(f"ordinary parity passed for {name}, first powered differences {differing}", flush=True)
    return name, record, candidates, differing


def qualify(args):
    root = args.output
    root.mkdir(parents=True, exist_ok=True)
    records, candidates, differing = {}, {}, {}
    cases = [(str(d), args.flat_study / "scenarios" / f"{d}.json") for d in (400, 800, 1200)]
    cases += [(name, args.signed_study / "inputs" / f"{name}.json")
              for name in ("uphill_15deg", "downhill_15deg")]
    if digest(cases[1][1]) != ANCHOR:
        raise ValueError("registered 800 m scenario changed")
    with ProcessPoolExecutor(max_workers=len(cases)) as pool:
        for name, record, heights, powered in pool.map(qualification_case,
                                                       [(args, *case) for case in cases]):
            records[name] = record
            candidates.update(heights)
            differing[name] = powered
    if not any(t is not None for group in differing.values() for t in group.values()):
        raise ValueError("no physical reference changed a powered command")
    if records["uphill_15deg"]["terminal_tick"] != 1980:
        raise ValueError("registered coincident 2 Hz terminal entry changed")
    def rank(h):
        rows = [candidates[f"{d}-{int(h)}"] for d in (400, 800, 1200)]
        costs = [row["cost_kg"] for row in rows if row["verified_landing"]]
        return -len(costs), mean(costs) if costs else math.inf, h
    fixed = min(HEIGHTS, key=rank)
    result = dict(qualified=True, native_sha256=digest(args.native), parity=records,
                  sweep=candidates, first_different_powered_tick=differing, constant_height_m=fixed)
    write(root / "qualification.json", result)


def compare(args, native):
    from physical_reference_fit import __file__ as fit_source, evaluation_decider
    qualification = read(args.output / "qualification.json")
    if not qualification["qualified"] or qualification["native_sha256"] != digest(args.native):
        raise ValueError("different executor from qualification")
    scenario = args.flat_study / "scenarios" / "800.json"
    if digest(scenario) != ANCHOR:
        raise ValueError("800 m anchor scenario changed")
    checkpoint = read(args.checkpoint)
    bindings = checkpoint["bindings"]
    if (checkpoint["seed"] != 419 or checkpoint["flights_completed_in_fit"] != 384
            or checkpoint["cumulative_flights"] != 384 or "parent_checkpoint" in bindings
            or bindings["native"]["sha256"] != digest(args.native)
            or bindings["qualification"]["sha256"] != digest(args.output / "qualification.json")
            or bindings["manifest"]["sha256"] != digest(args.manifest)):
        raise ValueError("checkpoint does not belong to the registered A-419 fit")
    routes = read(args.manifest)
    if len(routes) != 384 or any(r["elevation_m"] != 0 for r in routes):
        raise ValueError("A-419 requires the complete flat training manifest")
    h = qualification["constant_height_m"]
    source = Path(fit_source).parent
    extra = (args.checkpoint, args.manifest, args.output / "qualification.json", source / "physical_reference_fit.py",
             source / "physical_reference_policy.py")
    learned, live_evaluation, _ = archive_capture(native, args.output, "A-419-800", scenario,
                                    lambda: evaluation_decider(args.checkpoint), extra)
    def hold_launch_height():
        policy = evaluation_decider(args.checkpoint)
        first = None

        def choose(state):
            nonlocal first
            if first is None:
                first = policy(state)
            return first

        return choose

    held, held_evaluation, _ = archive_capture(
        native, args.output, "A-419-800-held-launch", scenario, hold_launch_height, extra)
    live_actions = live_evaluation["execution"]["episode"]["run"]["actions"]
    held_actions = held_evaluation["execution"]["episode"]["run"]["actions"]
    first_difference = next(
        (live["physics_step"] for live, fixed in zip(live_actions, held_actions)
         if live["command"] != fixed["command"]), None)
    write(args.output / "comparison.json", dict(
        scenario_sha256=ANCHOR, checkpoint_sha256=digest(args.checkpoint),
        ordinary=qualification["parity"]["800"],
        constant=qualification["sweep"][f"800-{int(h)}"], learned=learned,
        launch_hold_diagnostic=held, first_live_vs_held_command_difference_tick=first_difference,
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["qualify", "compare"])
    parser.add_argument("--native", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--flat-study", required=True, type=Path)
    parser.add_argument("--signed-study", type=Path)
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    if args.stage == "qualify" and args.signed_study is None:
        parser.error("qualification requires --signed-study")
    if args.stage == "compare" and (args.checkpoint is None or args.manifest is None):
        parser.error("development comparison requires --checkpoint and --manifest")
    if args.stage == "qualify":
        qualify(args)
    else:
        compare(args, native_module(args.native))


if __name__ == "__main__":
    main()
