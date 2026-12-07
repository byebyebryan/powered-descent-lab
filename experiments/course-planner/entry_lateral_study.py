"""Fly and audit the sealed horizontal-request intervention in the 2D game."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
from itertools import product
from pathlib import Path
from time import monotonic

import entry_approach_audit as audit
import entry_approach_policy as policy
import entry_approach_study as study
import entry_crossed_study as crossed
import live_handoff_study as live
from terminal_handoff_audit import read
from terminal_handoff_study import digest, write
from whole_motion_pilot import desired_motion

ASSISTED = {"lateral14": "14", "lateral20": "20"}
ARM_NAMES = (*crossed.FLOWN, *ASSISTED)
THRESHOLD_M = policy.MIN_FOOT_CLEARANCE
CATEGORIES = ("sign", "from_zero", "to_zero", "same_sign")
MOTIONS = {"apex": ("toward", "away"), "descending": ("toward",)}
file_receipt = study.file_receipt
verify_file = audit.verify_file


class LateralPilot(study.ApproachPilot):
    """Apply the sealed scripted x only at the existing eligible powered request."""

    def __init__(self, actor, speed):
        super().__init__(actor, {"action": speed})
        self.script_powered = 0
        self.horizontal = []

    def act(self, obs):
        before = self.eligible
        baseline = super().act(obs)
        if self.eligible == before:
            return baseline
        script = desired_motion(obs)
        if script is None:
            return baseline
        self.script_powered += 1
        if script[0] == baseline[0]:
            return baseline
        self.horizontal.append(
            {
                "tick": obs["physics_step"],
                "original_x": baseline[0],
                "script_x": script[0],
                "applied_y": baseline[1],
            }
        )
        return [script[0], baseline[1]]


def checked_roster(manifest):
    doc = read(manifest)
    rows = doc["cases"]
    assert (
        len(rows)
        == len({r["id"] for r in rows})
        == len({r["sha256"] for r in rows})
        == 48
    )
    groups = defaultdict(list)
    for row in rows:
        assert row["id"] not in ("", ".", "..") and Path(row["id"]).name == row["id"]
        path = (manifest.parent / row["scenario"]).resolve()
        assert path.is_relative_to(manifest.parent) and digest(path) == row["sha256"]
        scenario = read(path)
        assert scenario["id"] == row["id"]
        assert (
            scenario["sim"]["physics_hz"] == 120
            and scenario["sim"]["controller_hz"] == 60
        )
        goal = scenario["mission"]["goal"]
        assert (
            goal["kind"] == "landing_on_pad"
            and scenario["mission"].get("transfer_route") is None
        )
        (pad,) = (
            p
            for p in scenario["world"]["landing_pads"]
            if p["id"] == goal["target_pad_id"]
        )
        original = scenario["initial_state"]
        dx = pad["center_x_m"] - original["position_m"]["x"]
        vx = original["velocity_mps"]["x"]
        vy = original["velocity_mps"]["y"]
        assert dx * vx != 0 and (dx > 0) == (row["side"] == "east")
        assert (dx * vx > 0) == (row["motion"] == "toward")
        assert crossed.bounded(
            abs(dx), crossed.DISTANCES[row["family"]][row["distance"]]
        )
        assert crossed.bounded(abs(vx), crossed.SPEED_BANDS[row["speed_band"]])
        assert 0 < vy < 2 if row["family"] == "apex" else -18 <= vy <= -8
        normalized = deepcopy(scenario)
        for key in ("id", "name", "description", "tags", "metadata"):
            normalized.pop(key, None)
        del normalized["initial_state"]["position_m"]["x"]
        del normalized["initial_state"]["velocity_mps"]["x"]
        groups[row["block"]].append((row, normalized, abs(dx), abs(vx)))
        row.update(
            scenario_path=str(path), shift="lateral_development", split=row["half"]
        )

    assert len(groups) == 16
    counts = Counter()
    for block in groups.values():
        labels = {
            tuple(r[k] for k in ("family", "half", "side", "speed_band"))
            for r, *_ in block
        }
        assert len(labels) == 1
        counts.update(labels)
        family = block[0][0]["family"]
        cells = {(r["distance"], r["motion"]) for r, *_ in block}
        assert cells == set(product(("near", "far"), MOTIONS[family])) and len(
            block
        ) == len(cells)
        assert all(
            (scenario, speed) == (block[0][1], block[0][3])
            for _, scenario, _, speed in block
        )
        for distance in ("near", "far"):
            assert len({dx for r, _, dx, _ in block if r["distance"] == distance}) == 1
    assert counts == dict.fromkeys(
        product(MOTIONS, crossed.HALVES, crossed.SIDES, crossed.SPEED_BANDS), 1
    )

    seal_path = manifest.with_name("input-seal.json")
    seal = read(seal_path)
    assert seal["schema"] == "entry-lateral-input-seal-v1"
    assert seal["manifest"] == {"path": manifest.name, "sha256": digest(manifest)}
    assert doc["generator"]["sha256"] == digest(
        Path(__file__).with_name("entry_lateral_roster.py")
    )
    assert seal["case_count"] == 48
    cases = [{k: r[k] for k in ("id", "scenario", "sha256")} for r in rows]
    assert sorted(seal["case_hashes"], key=lambda r: r["id"]) == sorted(
        cases, key=lambda r: r["id"]
    )
    for label in ("origin_exclusion", "readback"):
        item = seal[label]
        path = (manifest.parent / item["path"]).resolve()
        assert path.is_relative_to(manifest.parent) and digest(path) == item["sha256"]
        if label == "readback":
            verified = read(path)
            assert verified["all_direct_and_reflected_origin_twins"] == 0
            origin_checks = verified["origin_exclusions"]
            assert sorted(v["source_case_count"] for v in origin_checks.values()) == [
                24,
                32,
                64,
                80,
                84,
                500,
            ]
            assert all(v["either_match_cases"] == 0 for v in origin_checks.values())
            norm = verified["matched_scenario_normalizations"]
            assert norm["distinct_physical_backgrounds"] == 16
            assert set(norm["old_source_disjointness"]) == set(origin_checks)
            assert all(
                v["matching_new_backgrounds"] == 0
                for v in norm["old_source_disjointness"].values()
            )
    return rows, file_receipt(seal_path)


def predecessor(root, cohort, counts, binary, qualification):
    result = root / cohort / "flights.json"
    analysis = root / "analysis.json"
    readback = root / "readback.json"
    proofs = read(readback)
    assert verify_file(proofs["flights"]) == result
    assert read(analysis)["inputs"]["flights"] == proofs["flights"]
    assert read(result)["study_seal"] == proofs["study_seal"]
    assert verify_file(proofs["study_seal"]) == result.with_name("study-seal.json")
    for key, expected in counts.items():
        assert proofs[key] == expected
    previous = read(result.with_name("study-seal.json"))
    assert previous["binary"] == binary and previous["qualification"] == qualification
    verify_file(previous["roster"])
    receipts = [
        file_receipt(p)
        for p in (analysis, readback, result, result.with_name("study-seal.json"))
    ]
    return [*receipts, previous["roster"]]


def changed_x_category(before, after):
    if before == 0:
        return "from_zero"
    if after == 0:
        return "to_zero"
    return "sign" if before * after < 0 else "same_sign"


def intervention_summary(selection, original, assisted):
    horizontal = selection["horizontal"]
    count = Counter(
        changed_x_category(event["original_x"], event["script_x"])
        for event in horizontal
    )
    before, after = (crossed.call_records(r) for r in (original, assisted))
    mismatch = next(((a, b) for a, b in zip(before, after) if a != b), None)
    first_request = None
    if mismatch is None:
        assert before == after and not horizontal
    else:
        a, b = mismatch
        assert a["observation"] == b["observation"]
        assert a["request"][0] != b["request"][0] and a["request"][1] == b["request"][1]
        tick = a["observation"]["physics_step"]
        assert horizontal[0] == {
            "tick": tick,
            "original_x": a["request"][0],
            "script_x": b["request"][0],
            "applied_y": b["request"][1],
        }
        first_request = {
            "tick": tick,
            "original": a["request"],
            "assisted": b["request"],
        }
    a, b = (read(verify_file(r["capture"])) for r in (original, assisted))
    command = next(
        (
            (x, y)
            for x, y in zip(a["trace"], b["trace"])
            if x["command"] != y["command"]
        ),
        None,
    )
    changed = original["command_sha256"] != assisted["command_sha256"]
    assert changed == (command is not None)
    tick = None
    if command is not None:
        x, y = command
        assert (
            x["tick"] == y["tick"]
            and x["obs"] == y["obs"]
            and first_request is not None
        )
        tick = x["tick"]
        assert first_request["tick"] <= tick
    return {
        "eligible_requests": selection["eligible_requests"],
        "script_powered_requests": selection["script_powered_requests"],
        "changed_x_requests": len(horizontal),
        **{
            f"changed_x_{category}_requests": count[category] for category in CATEGORIES
        },
        "first_x_change_tick": horizontal[0]["tick"] if horizontal else None,
        "first_differing_request": first_request,
        "first_differing_command_tick": tick,
        "command_tape_changed": changed,
    }


def selection_record(pilot):
    return {
        "initial_observation_sha256": study.object_digest(pilot.initial),
        "features": policy.features(pilot.initial),
        "target": pilot.target,
        "disarmed_tick": pilot.disarmed_tick,
        "eligible_requests": pilot.eligible,
        "script_powered_requests": pilot.script_powered,
        "vertical": pilot.changes,
        "horizontal": pilot.horizontal,
    }


def flight_job(job):
    binary, inputs, results, row = job
    record = study.flight_job((binary, inputs, results, row, crossed.FLOWN))
    for arm, speed in ASSISTED.items():
        output = results / row["id"] / arm
        pilot = LateralPilot(study.ACTOR.session(True), speed)
        document = live.fly(
            binary,
            inputs,
            Path(row["scenario_path"]),
            row["sha256"],
            study.LIVE,
            pilot,
            output,
        )
        captured = study.check_host(document, study.LIVE)
        initial = document["trace"][0]["obs"]
        assert (
            pilot.initial == initial
            and study.object_digest(initial) == record["initial_observation_sha256"]
        )
        selection = selection_record(pilot)
        write(output / "lateral-selection.json", selection)
        record["arms"][arm] = {
            **captured,
            "action": speed,
            "disarmed_tick": selection["disarmed_tick"],
            "capture": file_receipt(output / "capture.json"),
            "protocol": file_receipt(output / "protocol.jsonl"),
            "lateral_selection": file_receipt(output / "lateral-selection.json"),
        }
    crossed.cases_with_boundaries([record], [row])
    record["interventions"] = {
        arm: intervention_summary(
            read(verify_file(record["arms"][arm]["lateral_selection"])),
            record["arms"][speed],
            record["arms"][arm],
        )
        for arm, speed in ASSISTED.items()
    }
    print(f"{row['id']}: both horizontal interventions qualified", flush=True)
    return record


def recompute_selection(session, calls, target):
    initial = calls[0]["observation"]
    result = {
        "initial_observation_sha256": study.object_digest(initial),
        "features": policy.features(initial),
        "target": target,
        "disarmed_tick": None,
        "eligible_requests": 0,
        "script_powered_requests": 0,
        "vertical": [],
        "horizontal": [],
    }
    for i, call in enumerate(calls):
        obs = call["observation"]
        tick = obs["physics_step"]
        assert tick == 60 * i
        raw = session.act(obs)
        falling = obs["velocity_mps"]["y"] < 0
        if (
            result["disarmed_tick"] is None
            and falling
            and obs["touchdown_clearance_m"] <= THRESHOLD_M
        ):
            result["disarmed_tick"] = tick
        expected = raw
        if (
            result["disarmed_tick"] is None
            and falling
            and raw is not None
            and raw[1] < 0
        ):
            result["eligible_requests"] += 1
            vertical = [raw[0], -float(target)]
            if vertical != raw:
                result["vertical"].append(
                    {"tick": tick, "raw": raw, "emitted": vertical}
                )
            expected = vertical
            script = desired_motion(obs)
            if script is not None:
                result["script_powered_requests"] += 1
                expected = [script[0], vertical[1]]
                if expected != vertical:
                    result["horizontal"].append(
                        {
                            "tick": tick,
                            "original_x": raw[0],
                            "script_x": script[0],
                            "applied_y": vertical[1],
                        }
                    )
        assert call["request"] == expected, (tick, expected, call["request"])
    return result


def audit_assisted(record, registration, arm, speed, root):
    run = record["arms"][arm]
    folder = root / record["id"] / arm
    path = verify_file(run["capture"])
    assert path == folder / "capture.json"
    assert Path(run["protocol"]["path"]) == folder / "protocol.jsonl"
    selected = verify_file(run["lateral_selection"])
    assert selected == folder / "lateral-selection.json"
    document = read(path)
    handoff = folder / "handoff.json"
    assert document["handoff"]["spec"] == read(handoff) == study.LIVE
    assert document["scenario_sha256"] == registration["sha256"]
    assert document["proof"] == live.PROOF
    snap = document["evaluation"]["evidence_before"]
    assert snap == document["evaluation"]["evidence_after"]
    assert (snap["executable_sha256"], snap["source_files"]) == audit.NATIVE_IDENTITY
    expected = [
        {"path": registration["scenario_path"], "sha256": registration["sha256"]},
        file_receipt(handoff),
    ]
    assert sorted(snap["input_files"], key=lambda item: item["path"]) == sorted(
        expected, key=lambda item: item["path"]
    )
    checked = study.check_host(document, study.LIVE)
    assert checked == {key: run[key] for key in checked} and run["action"] == speed
    assert read(folder / "receipt.json") == {
        "capture_sha256": run["capture"]["sha256"],
        "native_start_tick": run["native_tick"],
    }
    assert record["boundaries"][arm] == crossed.capture_boundaries(document, run)
    calls = crossed.call_records(run)
    trace = (
        document["trace"]
        if run["native_tick"] is None
        else document["trace"][: run["native_tick"] // 2]
    )
    assert calls == [
        {"observation": r["obs"], "request": r["request"]} for r in trace[::30]
    ]
    reconstructed = recompute_selection(audit.ACTOR.session(True), calls, speed)
    assert reconstructed == read(selected)
    assert (
        reconstructed["initial_observation_sha256"]
        == record["initial_observation_sha256"]
    )
    assert reconstructed["features"] == record["initial_features"]
    assert run["disarmed_tick"] == reconstructed["disarmed_tick"]
    stats = intervention_summary(reconstructed, record["arms"][speed], run)
    assert stats == record["interventions"][arm]
    return {
        "actor_requests": len(calls),
        "assisted_flights": 1,
        "lateral_changed_requests": stats["changed_x_requests"],
        "lateral_changed_command_tapes": int(stats["command_tape_changed"]),
    }


def audit_case(job):
    record, row, root = job
    assert set(record["arms"]) == set(ARM_NAMES) and set(record["boundaries"]) == set(
        ARM_NAMES
    )
    assert set(record["interventions"]) == set(ASSISTED)
    base = {
        **record,
        **{
            field: {k: record[field][k] for k in crossed.FLOWN}
            for field in ("arms", "boundaries")
        },
    }
    totals = Counter(crossed.independent_case((base, row, crossed.FLOWN, root)))
    for arm, speed in ASSISTED.items():
        totals.update(audit_assisted(record, row, arm, speed, root))
    return dict(totals)


def fly(args):
    inputs, qualification = crossed.study_inputs(args.prior, args.course, args.binary)
    binary = file_receipt(args.binary)
    old_files = predecessor(
        args.crossed,
        "screen",
        {"cases": 64, "captures": 256, "identity_captures": 8},
        binary,
        qualification,
    )
    away_files = predecessor(
        args.away,
        "confirmation",
        {"cases": 32, "comparison_captures": 128, "scheduled_captures": 32},
        binary,
        qualification,
    )
    rows, roster_seal = checked_roster(args.manifest)
    previous = {
        r["id"]
        for files in (old_files, away_files)
        for r in read(Path(files[-1]["path"]))["cases"]
    }
    assert previous.isdisjoint(r["id"] for r in rows)
    script = Path(__file__).with_name("whole_motion_pilot.py").resolve()
    frozen_teacher = (
        args.course / "whole-motion-ppo.PKEhnc5z/frozen/teacher.py"
    ).resolve()
    assert digest(script) == inputs["sources"][str(frozen_teacher)]
    names = (
        "entry_lateral_study.py",
        "entry_lateral_roster.py",
        "entry_lateral_analysis.py",
        "entry_crossed_study.py",
        "entry_crossed_analysis.py",
        "entry_approach_audit.py",
        "late_braking_study.py",
    )
    sources = [file_receipt(Path(__file__).with_name(n).resolve()) for n in names]
    args.output.mkdir()
    seal_path = args.output / "study-seal.json"
    write(
        seal_path,
        {
            "inputs": inputs,
            "binary": binary,
            "qualification": qualification,
            "sources": sources,
            "roster": file_receipt(args.manifest),
            "roster_seal": roster_seal,
            "cases": rows,
            "precedents": old_files + away_files,
            "arms": ARM_NAMES,
            "assisted": ASSISTED,
            "script": file_receipt(script),
            "frozen_script_path": str(frozen_teacher),
            "scope_m": THRESHOLD_M,
        },
    )
    start = monotonic()
    jobs = [(args.binary, inputs, args.output / "flights", row) for row in rows]
    with ProcessPoolExecutor(
        max_workers=args.workers, initializer=study.worker_init, initargs=(inputs,)
    ) as pool:
        records = list(pool.map(flight_job, jobs))
    write(
        args.output / "flights.json",
        {
            "study_seal": file_receipt(seal_path),
            "cases": 48,
            "captures": 288,
            "results": records,
            "elapsed_s": monotonic() - start,
        },
    )


def readback(args):
    flights = read(args.flights)
    path = verify_file(flights["study_seal"])
    assert path == args.flights.with_name("study-seal.json")
    seal = read(path)
    crossed.verify_inputs(seal["inputs"])
    for k in ("binary", "qualification", "roster_seal", "script"):
        verify_file(seal[k])
    for receipt in seal["sources"] + seal["precedents"]:
        verify_file(receipt)
    assert (
        seal["script"]["sha256"]
        == seal["inputs"]["sources"][seal["frozen_script_path"]]
    )
    assert (
        seal["assisted"] == ASSISTED
        and seal["arms"] == list(ARM_NAMES)
        and seal["scope_m"] == THRESHOLD_M
    )
    rows, roster_seal = checked_roster(verify_file(seal["roster"]))
    assert rows == seal["cases"] and roster_seal == seal["roster_seal"]
    records = {r["id"]: r for r in flights["results"]}
    assert len(records) == len(flights["results"]) == flights["cases"] == 48
    assert sum(len(r["arms"]) for r in records.values()) == flights["captures"] == 288
    assert records.keys() == {r["id"] for r in rows}
    jobs = [(records[r["id"]], r, args.flights.parent / "flights") for r in rows]
    tally = Counter()
    with ProcessPoolExecutor(
        max_workers=args.workers,
        initializer=audit.actor_init,
        initargs=(seal["inputs"],),
    ) as pool:
        for result in pool.map(audit_case, jobs):
            tally.update(result)
    assert tally["assisted_flights"] == 96
    write(
        args.output,
        {
            "flights": file_receipt(args.flights),
            "study_seal": flights["study_seal"],
            "cases": 48,
            "captures": 288,
            "backgrounds": 16,
            "recomputed": tally,
        },
    )


def main():
    if not __debug__:
        raise RuntimeError("Run with proof assertions enabled")
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="mode", required=True)
    for mode, fields in (
        ("fly", ("course", "prior", "crossed", "away", "binary", "manifest", "output")),
        ("readback", ("flights", "output")),
    ):
        parser = commands.add_parser(mode)
        for field in fields:
            parser.add_argument(field, type=lambda x: Path(x).resolve())
        parser.add_argument("--workers", default=8, type=int)
    args = cli.parse_args()
    assert args.workers > 0
    (fly if args.mode == "fly" else readback)(args)


if __name__ == "__main__":
    main()
