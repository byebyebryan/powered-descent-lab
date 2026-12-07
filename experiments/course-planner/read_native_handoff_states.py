"""Reproduce the December 7 comparison from retained game flight evidence."""

import argparse
import hashlib
import json
import tarfile
from pathlib import Path

FEATURES = ("offset_m", "targetward_vx_mps", "vy_mps", "foot_clearance_m")
METHOD = (
    "Two retained flat-route panels. Native phase from transfer.phase, exact first embedded "
    "terminal update. Grid at multiples of 60 physics ticks (0.5 s from launch). Observed "
    "marginal ranges from actual eligible frozen student requests exclude joint-distribution "
    "and action-authority claims. No flight or policy re-execution."
)


def read(path):
    with path.open("rb") as stream:
        return json.load(stream)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def features(observation):
    dx = observation["target_dx_m"]
    velocity = observation["velocity_mps"]
    return {
        "offset_m": abs(dx),
        "targetward_vx_mps": ((dx > 0) - (dx < 0)) * velocity["x"],
        "vy_mps": velocity["y"],
        "foot_clearance_m": observation["touchdown_clearance_m"],
    }


def ranges(samples):
    return {
        key: [
            min(state[key] for state in samples),
            max(state[key] for state in samples),
        ]
        for key in FEATURES
    }


def eligible_student_states(wide):
    cases = [
        case
        for case in read(wide / "test/flights.json")["results"]
        if "student" in case["arms"]
    ]
    assert len(cases) == 96
    states = []
    for case in cases:
        folder = wide / "test/flights" / case["id"] / "student"
        before = len(states)
        armed = True
        with (folder / "protocol.jsonl").open() as stream:
            for line in stream:
                call = json.loads(line)
                state = features(call["observation"])
                descending = state["vy_mps"] < 0
                if descending and state["foot_clearance_m"] <= 60:
                    armed = False
                request = call["request"]
                if armed and descending and request is not None and request[1] < 0:
                    assert request[1] == -float(case["vertical_target_mps"])
                    states.append(state)
        assert (
            len(states) - before
            == read(folder / "student-selection.json")["model_requests"]
        )
    assert (
        len(states)
        == read(wide / "readback.json")["recomputed"]["student_model_requests"]
    )
    return states


def measure(case_id, evaluation, observations, bounds, source, source_sha, entry=None):
    execution = evaluation["execution"]
    manifest = execution["episode"]["run"]["manifest"]
    assert (
        evaluation["integrity_passed"]
        and evaluation["replay"]["complete_episode_verified"]
    )
    assert evaluation["verified_target_landing"]
    assert (
        manifest["physical_outcome"] == "landed_on_target"
        and manifest["mission_outcome"] == "success"
    )
    phases = {
        frame["physics_step"]: frame["frame"]["metrics"]["transfer.phase"]
        for frame in execution["controller_updates"]
    }
    terminal_tick = min(tick for tick, phase in phases.items() if phase == "terminal")
    assert all(
        phase == "terminal" for tick, phase in phases.items() if tick >= terminal_tick
    )
    if entry is None:
        entry = observations[terminal_tick]
    assert entry["physics_step"] == terminal_tick
    entry_state = features(entry)

    def inside(state):
        return all(low <= state[key] <= high for key, (low, high) in bounds.items())

    falling = []
    later = []
    for tick, phase in phases.items():
        if tick % 60:
            continue
        state = features(observations[tick])
        if tick >= terminal_tick:
            later.append(state)
        elif state["vy_mps"] < 0 and state["foot_clearance_m"] > 60:
            falling.append((phase, state))
    return {
        "case": case_id,
        "source": str(source),
        "archive_sha256": source_sha,
        "distance_m": abs(observations[0]["target_dx_m"]),
        "entry_time_s": entry["sim_time_s"],
        "entry": entry_state,
        "terminal_tick": terminal_tick,
        "entry_inside_box": inside(entry_state),
        "entry_above_60_descending": entry_state["foot_clearance_m"] > 60
        and entry_state["vy_mps"] < 0,
        "recorded_coast": any(
            phase == "coast" for tick, phase in phases.items() if tick < terminal_tick
        ),
        "preterminal_desc_above_60_grid_count": len(falling),
        "preterminal_desc_above_60_phases": sorted({phase for phase, _ in falling}),
        "preterminal_grid_inside_box": sum(inside(state) for _, state in falling),
        "post_takeover_grid_inside_box": sum(inside(state) for state in later),
    }


def mixed_pad_rows(root, bounds):
    rows = []
    folder = root / "live-terminal-handoff.qFhoIkRj/fresh-final/results"
    for path in sorted(folder.glob("handoff-pad-*/native/capture.json")):
        capture = read(path)
        assert capture["handoff"]["spec"] == {"branch_tick": 0, "arm": "transfer"}
        proof = capture["proof"]
        assert all(
            proof[key] for key in ("integrity", "complete_replay", "reconstruction")
        )
        assert proof["neutral_replays"] == [True] * 3
        source_sha = digest(path)
        assert source_sha == read(path.parent / "receipt.json")["capture_sha256"]
        observations = {sample["tick"]: sample["obs"] for sample in capture["trace"]}
        rows.append(
            measure(
                path.parent.parent.name,
                capture["evaluation"],
                observations,
                bounds,
                path.relative_to(root),
                source_sha,
            )
        )
    assert len(rows) == 16
    return rows


def flat_transfer_rows(root, bounds):
    rows = []
    folder = root / "native-transfer-rl.3ipVD1vb"
    for panel in ("heldout", "confirmation"):
        for _, arm, name in read(folder / f"{panel}.json")["rows"]:
            if arm != "fixed-1.0":
                continue
            path = folder / "evidence" / name
            with tarfile.open(path) as archive:
                evaluation, outcome, proof = (
                    json.load(archive.extractfile(member))
                    for member in ("evaluation.json", "outcome.json", "proof.json")
                )
            assert all(
                proof[key]
                for key in (
                    "controller_reconstruction",
                    "planner_reconstruction",
                    "physical_replay",
                    "integrity_passed",
                    "verified_target_landing",
                )
            )
            assert (
                proof["neutral_replay_passes"] == 3
                and outcome["first_terminal_transfer_command_applied"]
            )
            samples = evaluation["execution"]["episode"]["run"]["samples"]
            observations = {
                sample["physics_step"]: sample["observation"] for sample in samples
            }
            rows.append(
                measure(
                    name.removesuffix(".tar.gz"),
                    evaluation,
                    observations,
                    bounds,
                    path.relative_to(root),
                    digest(path),
                    outcome["handoff"],
                )
            )
    assert len(rows) == 24
    return rows


def summarize(rows):
    distances = [row["distance_m"] for row in rows]
    return {
        "routes": len(rows),
        "recorded_coast": sum(row["recorded_coast"] for row in rows),
        "distance_range_m": [min(distances), max(distances)],
        "preterminal_any_desc_above_60": sum(
            row["preterminal_desc_above_60_grid_count"] > 0 for row in rows
        ),
        "preterminal_desc_phases": sorted(
            {phase for row in rows for phase in row["preterminal_desc_above_60_phases"]}
        ),
        "entry_above_60_descending": sum(
            row["entry_above_60_descending"] for row in rows
        ),
        "entry_above_60": sum(row["entry"]["foot_clearance_m"] > 60 for row in rows),
        "preterminal_any_grid_inside_box": sum(
            row["preterminal_grid_inside_box"] > 0 for row in rows
        ),
        "entry_inside_box": sum(row["entry_inside_box"] for row in rows),
        "post_takeover_any_grid_inside_box": sum(
            row["post_takeover_grid_inside_box"] > 0 for row in rows
        ),
        "entry_ranges": ranges([row["entry"] for row in rows]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "evidence_root", type=Path, help="the retained outputs/course-planner directory"
    )
    parser.add_argument("output", type=Path, help="a new JSON path")
    args = parser.parse_args()
    if not __debug__:
        parser.error(
            "evidence checks require a Python interpreter with assertions enabled"
        )
    if args.output.exists():
        parser.error(f"output already exists: {args.output}")
    states = eligible_student_states(args.evidence_root / "entry-lateral-wide.jyoDxLwi")
    bounds = ranges(states)
    cohorts = {
        "mixed_pad": mixed_pad_rows(args.evidence_root, bounds),
        "flat_transfer": flat_transfer_rows(args.evidence_root, bounds),
    }
    result = {
        "method": METHOD,
        "wide_request_count": len(states),
        "feature_bounds": bounds,
        "panels": {key: summarize(rows) for key, rows in cohorts.items()},
        "routes": cohorts,
    }
    encoded = json.dumps(result, indent=2)
    with args.output.open("x") as stream:
        stream.write(encoded)


if __name__ == "__main__":
    main()
