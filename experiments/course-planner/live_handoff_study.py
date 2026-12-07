"""Qualify and fly the sealed live-handoff experiment with frozen actors."""

import argparse
import json
import subprocess
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from threading import Timer

from terminal_handoff_audit import episode, read
from terminal_handoff_study import digest, write

SEEDS = (419, 773, 947)
CLOCKS = {"pad": 2940, "rising": 3060, "apex": 3300, "descending": 840, "contact": 60}
LIVE = {"branch_tick": None, "arm": "terminal", "live": True}
LEARNED = {"branch_tick": None, "arm": "learner"}
PROOF = {
    "integrity": True,
    "complete_replay": True,
    "reconstruction": True,
    "neutral_replays": [True] * 3,
}
THRESHOLDS = {"mean_fuel_fraction": 0.05, "mean_time_s": 1, "mean_abs_center_error_m": 0.25}
DEVELOPMENT = "terminal-handoff.Q5ODFbPc"


def boundary_tick(document):
    boundary = document.get("handoff", {}).get("boundary")
    return boundary["observation"]["physics_step"] if boundary is not None else None


def in_window(observation):
    return (
        observation["velocity_mps"]["y"] < 0
        and 12 <= observation["touchdown_clearance_m"] <= 60
        and abs(observation["target_dx_m"]) <= 60
        and observation["height_above_target_m"] > 8
    )


def first_window(trace):
    return next(
        (row["tick"] for row in trace[30::30] if in_window(row["obs"])), None
    )


def fly(binary, inputs, scenario, scenario_hash, spec, actor, output, retained=None):
    output.mkdir(parents=True)
    assert digest(scenario) == scenario_hash
    capture = output / "capture.json"
    args = [binary, scenario, capture]
    if spec is not None:
        descriptor = output / "handoff.json"
        write(descriptor, spec)
        args.append(descriptor)
    calls = []
    with (
        (output / "stderr.log").open("x") as log,
        subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=log,
            text=True,
            bufsize=1,
        ) as process,
    ):
        watchdog = Timer(180, process.kill)
        watchdog.daemon = True
        watchdog.start()
        try:
            ended = False
            for line in process.stdout:
                event = json.loads(line)
                assert not ended
                if event["type"] == "end":
                    ended = True
                    continue
                obs = event["observation"]
                assert event["type"] == "observe" and obs["physics_step"] == 60 * len(calls)
                assert actor is not None, output
                request = actor.act(obs)
                if retained is not None:
                    assert obs == retained[30 * len(calls)]["obs"]
                    assert request == retained[30 * len(calls)]["request"]
                calls.append({"observation": obs, "request": request})
                process.stdin.write(json.dumps(request, allow_nan=False) + "\n")
                process.stdin.flush()
            process.stdin.close()
            assert process.wait(timeout=15) == 0 and ended, output
        finally:
            watchdog.cancel()
            if process.poll() is None:
                process.kill()
                process.wait()
    document = read(capture)
    assert document["scenario_sha256"] == scenario_hash
    assert document.get("handoff", {}).get("spec") == spec and document["proof"] == PROOF
    snapshot = document["evaluation"]["evidence_before"]
    assert snapshot == document["evaluation"]["evidence_after"]
    assert snapshot["executable_sha256"] == inputs["binary_sha256"]
    if "native_sources" in inputs:
        assert snapshot["source_files"] == inputs["native_sources"]
    tick = boundary_tick(document)
    rows = document["trace"] if tick is None else document["trace"][: tick // 2]
    assert len(calls) == len(rows[::30])
    for call, row in zip(calls, rows[::30], strict=True):
        assert call == {"observation": row["obs"], "request": row["request"]}
    with (output / "protocol.jsonl").open("x") as log:
        for call in calls:
            log.write(json.dumps(call, allow_nan=False) + "\n")
    write(output / "receipt.json", {"capture_sha256": digest(capture), "native_start_tick": tick})
    return document


def matched_prefix(learned, continuation):
    tick = boundary_tick(continuation)
    if tick is None:
        assert learned["trace"] == continuation["trace"]
        assert episode(learned) == episode(continuation)
        return
    n = tick // 2
    boundary = continuation["handoff"]["boundary"]
    assert learned["trace"][:n] == continuation["trace"][:n]
    assert learned["trace"][n]["obs"] == boundary["observation"]
    actions = episode(learned)["run"]["actions"][:n]
    assert actions == episode(continuation)["run"]["actions"][:n]
    if n:
        assert boundary["state"]["held_command"] == actions[-1]["command"]


def route_input(scenario, output):
    data = read(scenario)
    mission = data["mission"]
    assert mission.get("transfer_route") is None
    pads = data["world"]["landing_pads"]
    x = data["initial_state"]["position_m"]["x"]
    source, = (pad for pad in pads if pad["center_x_m"] == x)
    target, = (pad for pad in pads if pad["id"] == mission["goal"]["target_pad_id"])
    assert source["id"] != target["id"]
    mission["transfer_route"] = {
        "source_pad_id": source["id"],
        "target_pad_id": target["id"],
        "route_radius_m": abs(source["center_x_m"] - target["center_x_m"]),
        "route_angle_deg": 0.0,
        "waypoints": [],
    }
    write(output, data)
    return digest(output)


def load_actors(inputs, seeds):
    import torch

    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    sys.path.insert(0, inputs["imitation"])
    from option import load

    actors = {}
    for seed in seeds:
        model = inputs["models"][str(seed)]
        assert digest(model["path"]) == model["sha256"]
        actors[seed] = load(model["path"])
    return actors


def qualify_group(job):
    binary, output, inputs, rows = job
    actor, = load_actors(inputs, {row["seed"] for row in rows}).values()
    development = Path(inputs["development"])
    results = []
    for row in rows:
        case = output / row["stem"]
        case.mkdir()
        assert digest(row["parent"]) == row["parent_sha256"]
        frozen = read(Path(row["parent"]))
        tick = first_window(frozen["trace"])
        assert tick == row["tick"], row["stem"]
        document = fly(
            binary,
            inputs,
            row["scenario"],
            row["scenario_sha256"],
            LIVE,
            actor.session(True),
            case / "live",
            frozen["trace"],
        )
        assert boundary_tick(document) == tick
        matched_prefix(frozen, document)
        if tick is not None:
            fixed = read(development / "full/cases" / row["stem"] / "terminal/capture.json")
            assert fixed["proof"] == PROOF
            assert document["handoff"]["boundary"] == fixed["handoff"]["boundary"]
            assert document["trace"] == fixed["trace"] and episode(document) == episode(fixed)
        clock = CLOCKS[row["family"]]
        at_clock = frozen["trace"][clock // 2]
        assert at_clock["tick"] == clock
        results.append(
            {
                "stem": row["stem"],
                "actual_tick": tick,
                "clock_in_window": in_window(at_clock["obs"]),
                "live_capture_sha256": digest(case / "live/capture.json"),
            }
        )
    print(f"qualified seed {rows[0]['seed']} on {len(rows)} retained cases", flush=True)
    return results


def stock_parity(binary, stock, inputs, rows, output):
    native_sources = None
    for family in CLOCKS:
        row = next(row for row in rows if row["family"] == family)
        case = output / family
        case.mkdir()
        scenario, scenario_hash = Path(row["scenario"]), row["scenario_sha256"]
        arm = "terminal"
        if family == "pad":
            arm = "transfer"
            native_input = case / "scenario.json"
            scenario_hash = route_input(scenario, native_input)
            scenario = native_input
        spec = {"branch_tick": 0, "arm": arm}
        capture = fly(binary, inputs, scenario, scenario_hash, spec, None, case / "host")
        sources = capture["evaluation"]["evidence_before"]["source_files"]
        if native_sources is None:
            native_sources = sources
        else:
            assert sources == native_sources
        bundle = case / "stock"
        subprocess.run(
            [stock, "run", scenario, "--controller", f"{arm}_pdg", "--output-dir", bundle],
            check=True,
            capture_output=True,
            timeout=180,
        )
        run = episode(capture)["run"]
        manifest = read(bundle / "manifest.json")
        assert manifest["controller_id"] == f"{arm}_pdg_v1"
        for key in ("summary", "physical_outcome", "mission_outcome", "end_reason"):
            assert run["manifest"][key] == manifest[key], (family, key)
        assert run["actions"] == read(bundle / "actions.json")
        stock_updates = read(bundle / "controller_updates.json")
        host_updates = capture["evaluation"]["execution"]["controller_updates"]
        assert [{k: v for k, v in u.items() if k != "compute_time_us"} for u in host_updates] == [
            {k: v for k, v in u.items() if k != "compute_time_us"} for u in stock_updates
        ]
        print(f"{family}: exact stock-native commands, frames and outcome", flush=True)
    return native_sources


def legacy_parity(binary, inputs, row, output):
    actor, = load_actors(inputs, [row["seed"]]).values()
    assert digest(row["parent"]) == row["parent_sha256"]
    frozen = read(Path(row["parent"]))
    tracker = fly(
        binary, inputs, row["scenario"], row["scenario_sha256"], None,
        actor.session(True), output, frozen["trace"],
    )
    assert "handoff" not in tracker
    matched_prefix(frozen, tracker)


def fresh_group(job):
    binary, output, inputs, rows = job
    actors = load_actors(inputs, SEEDS)
    for row in rows:
        case = output / row["id"]
        case.mkdir()
        scenario = Path(row["scenario_path"])
        scenario_hash = row["sha256"]
        clock = {"branch_tick": CLOCKS[row["family"]], "arm": "terminal"}
        for seed, actor in actors.items():
            base = case / str(seed)
            base.mkdir()
            arms = {}
            for arm, spec in (("learned", LEARNED), ("live", LIVE), ("clock", clock)):
                document = fly(
                    binary, inputs, scenario, scenario_hash,
                    spec, actor.session(True), base / arm,
                )
                if arm != "learned":
                    matched_prefix(arms["learned"], document)
                arms[arm] = document
            learned_trace = arms["learned"]["trace"]
            assert boundary_tick(arms["live"]) == first_window(learned_trace)
            scheduled = clock["branch_tick"]
            assert boundary_tick(arms["clock"]) == (
                scheduled if scheduled // 2 < len(learned_trace) else None
            )
        native_scenario, native_hash = scenario, scenario_hash
        arm = "terminal"
        if row["family"] == "pad":
            arm = "transfer"
            native_scenario = case / "native-scenario.json"
            native_hash = route_input(scenario, native_scenario)
        fly(
            binary, inputs, native_scenario, native_hash,
            {"branch_tick": 0, "arm": arm}, None, case / "native",
        )
        print(f"{row['id']}: ten proof-qualified captures", flush=True)


def inputs_for(course, binary):
    imitation = course / "whole-motion-imitation.S1r32khy"
    reflection = course / "whole-motion-reflection.PVdcYk3k"
    frozen = course / "whole-motion-ppo.PKEhnc5z/frozen"
    development = course / DEVELOPMENT
    checkpoint_seal = reflection / "learned-seal.json"
    checkpoint_hashes = read(checkpoint_seal)["models"]
    models = {
        seed: {
            "path": str(reflection / "fit" / f"original-{seed}.pt"),
            "sha256": checkpoint_hashes[f"original-{seed}"],
        }
        for seed in SEEDS
    }
    binary_hash = digest(binary)
    sources = [
        Path(__file__).resolve(),
        Path(__file__).with_name("terminal_handoff_audit.py").resolve(),
        Path(__file__).with_name("terminal_handoff_study.py").resolve(),
        imitation / "option.py",
        imitation / "game.py",
        frozen / "teacher.py",
        frozen / "src/mixed_motion_policy.py",
        checkpoint_seal,
    ]
    return {
        "binary_sha256": binary_hash,
        "imitation": str(imitation),
        "development": str(development),
        "models": {str(seed): model for seed, model in models.items()},
        "sources": {str(path): digest(path) for path in sources},
    }


def main():
    if not __debug__:
        raise RuntimeError("Run with proof assertions enabled")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("qualify", "fresh"))
    for name in ("course", "binary", "output"):
        cli.add_argument(name, type=lambda raw: Path(raw).resolve())
    for name in ("stock", "qualification", "manifest"):
        cli.add_argument(f"--{name}", type=lambda raw: Path(raw).resolve())
    cli.add_argument("--workers", default=8, type=int)
    args = cli.parse_args()
    inputs = inputs_for(args.course, args.binary)
    if args.mode == "qualify":
        assert args.stock is not None
        seal_path = Path(inputs["development"]) / "full/input-seal.json"
        groups = read(seal_path)["cases"]
        assert sorted(map(len, groups)) == [20] * 3
        assert all(row["model_sha256"] == inputs["models"][str(row["seed"])]["sha256"]
                   for group in groups for row in group)
        args.output.mkdir()
        write(args.output / "input-seal.json", {
            **inputs, "historic_seal_sha256": digest(seal_path), "stock_sha256": digest(args.stock),
            "clock_ticks": CLOCKS,
        })
        retained = args.output / "retained"
        retained.mkdir()
        with ProcessPoolExecutor(max_workers=3) as pool:
            tasks = [(args.binary, retained, inputs, group) for group in groups]
            pending = [pool.submit(qualify_group, task) for task in tasks]
            parity = args.output / "stock-parity"
            parity.mkdir()
            native_sources = stock_parity(args.binary, args.stock, inputs, groups[0], parity)
            receipts = [item for future in pending for item in future.result()]
        legacy_parity(args.binary, inputs, groups[0][0], args.output / "legacy-parity")
        assert len(receipts) == 60 and sum(r["actual_tick"] is not None for r in receipts) == 59
        assert sum(r["clock_in_window"] for r in receipts) == 53
        write(args.output / "qualification.json", {
            "input_seal_sha256": digest(args.output / "input-seal.json"),
            "binary_sha256": inputs["binary_sha256"], "retained": receipts,
            "stock_parity": list(CLOCKS), "legacy_parity": groups[0][0]["stem"],
            "native_sources": native_sources,
        })
        return

    assert args.qualification is not None and args.manifest is not None and args.workers > 0
    qualification = read(args.qualification)
    assert qualification["binary_sha256"] == inputs["binary_sha256"]
    assert len(qualification["retained"]) == 60 and qualification["stock_parity"] == list(CLOCKS)
    assert qualification["legacy_parity"]
    assert qualification["input_seal_sha256"] == digest(args.qualification.with_name("input-seal.json"))
    assert inputs["sources"] == read(args.qualification.with_name("input-seal.json"))["sources"]
    inputs["native_sources"] = qualification["native_sources"]
    assert all(digest(row["path"]) == row["sha256"] for row in inputs["native_sources"])
    roster = read(args.manifest)
    rows = [
        {**row, "scenario_path": str((args.manifest.parent / row["scenario"]).resolve())}
        for row in roster["cases"]
    ]
    assert Counter((r["family"], r["shift"]) for r in rows) == {
        (family, shift): 8 for family in CLOCKS for shift in ("nominal", "shifted")
    }
    assert len({r["id"] for r in rows}) == len({r["sha256"] for r in rows}) == 80
    assert all(digest(r["scenario_path"]) == r["sha256"] for r in rows)

    args.output.mkdir()
    write(args.output / "input-seal.json", {
        **inputs,
        "qualification": {"file": str(args.qualification), "sha256": digest(args.qualification)},
        "manifest": {"file": str(args.manifest), "sha256": digest(args.manifest)},
        "clock_ticks": CLOCKS, "physics_hz": 120, "control_hz": 60, "request_ticks": 60,
        "cost_reference_thresholds": THRESHOLDS,
        "comparator": {
            "stock_native": "once per physical parent",
            "guarded_clock": "derived only from the reserved fixed-clock and learned flights",
            "success": "verified physical, mission, integrity and replay landing",
        },
        "cases": rows,
    })
    results = args.output / "results"
    results.mkdir()
    assignments = [
        (args.binary, results, inputs, rows[offset::args.workers])
        for offset in range(min(args.workers, len(rows)))
    ]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        list(pool.map(fresh_group, assignments))
    assert all(digest(path) == expected for path, expected in inputs["sources"].items())
    assert all(digest(row["path"]) == row["sha256"] for row in inputs["native_sources"])
    assert digest(args.binary) == inputs["binary_sha256"]
    assert all(digest(r["scenario_path"]) == r["sha256"] for r in rows)
    assert len(list(results.glob("*/*/*/capture.json"))) == 720
    assert len(list(results.glob("*/native/capture.json"))) == 80
    write(args.output / "flight-complete.json", {
        "input_seal_sha256": digest(args.output / "input-seal.json"), "captures": 800,
    })


if __name__ == "__main__":
    main()
