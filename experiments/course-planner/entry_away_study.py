"""Confirm the frozen 14-near/20-far schedule on independent descending-away starts."""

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
from terminal_handoff_audit import episode, read
from terminal_handoff_study import digest, write

# The 40 m split is an implementation boundary between two disjoint admitted bins.
# Neither the gap nor offsets outside the bins are admitted to the screen.
RULE = {"feature": "abs_offset_m", "threshold": 40.0, "below": "14", "above": "20"}
TARGETS = {"near": "14", "far": "20"}
ASSIGNMENTS = {**crossed.FLOWN, "scheduled": RULE}
file_receipt = study.file_receipt
verify_file = audit.verify_file


def checked_roster(manifest):
    document = read(manifest)
    rows = document["cases"]
    assert len(rows) == len({r["id"] for r in rows}) == len({r["sha256"] for r in rows}) == 32
    groups = defaultdict(list)
    for row in rows:
        assert row["id"] not in ("", ".", "..") and Path(row["id"]).name == row["id"]
        assert row["family"] == "descending" and row["motion"] == "away"
        scenario = (manifest.parent / row["scenario"]).resolve()
        assert scenario.is_relative_to(manifest.parent) and digest(scenario) == row["sha256"]
        src = read(scenario)
        assert src["id"] == row["id"]
        assert src["sim"]["physics_hz"] == 120 and src["sim"]["controller_hz"] == 60
        goal = src["mission"]["goal"]
        assert goal["kind"] == "landing_on_pad" and src["mission"].get("transfer_route") is None
        pad, = (p for p in src["world"]["landing_pads"] if p["id"] == goal["target_pad_id"])
        state = src["initial_state"]
        dx = pad["center_x_m"] - state["position_m"]["x"]
        vx = state["velocity_mps"]["x"]
        assert dx * vx < 0 and (dx > 0) == (row["side"] == "east")
        assert -18 <= state["velocity_mps"]["y"] <= -8
        assert crossed.bounded(abs(dx), crossed.DISTANCES["descending"][row["distance"]])
        assert crossed.bounded(abs(vx), crossed.SPEED_BANDS[row["speed_band"]])
        normalized = deepcopy(src)
        for key in ("id", "name", "description", "tags", "metadata"):
            normalized.pop(key, None)
        del normalized["initial_state"]["position_m"]["x"]
        groups[row["block"]].append((row, normalized))
        row.update(scenario_path=str(scenario), shift="away_confirmation", split=row["half"])
    assert len(groups) == 16
    counts = Counter()
    for block, siblings in groups.items():
        assert len(siblings) == 2 and {r["distance"] for r, _ in siblings} == set(TARGETS)
        (first, a), (second, b) = siblings
        assert a == b, block
        labels = ("half", "side", "speed_band")
        assert all(first[k] == second[k] for k in labels)
        counts[tuple(first[k] for k in labels)] += 1
    assert counts == dict.fromkeys(product(crossed.HALVES, crossed.SIDES, crossed.SPEED_BANDS), 2)

    seal_path = manifest.with_name("input-seal.json")
    seal = read(seal_path)
    assert seal["schema"] == "entry-away-input-seal-v1"
    assert seal["manifest"] == {"path": manifest.name, "sha256": digest(manifest)}
    assert document["generator"]["sha256"] == digest(Path(__file__).with_name("entry_away_roster.py"))
    assert seal["case_count"] == 32
    expected = [{k: r[k] for k in ("id", "scenario", "sha256")} for r in rows]
    assert sorted(expected, key=lambda r: r["id"]) == sorted(seal["case_hashes"], key=lambda r: r["id"])
    for label in ("origin_exclusion", "readback"):
        item = seal[label]
        path = (manifest.parent / item["path"]).resolve()
        assert path.is_relative_to(manifest.parent) and digest(path) == item["sha256"]
        if label == "readback":
            assert read(path)["all_direct_and_reflected_origin_twins"] == 0
    return rows, file_receipt(seal_path)


def expected_choice(record):
    features = record["initial_features"]
    distance = record["distance"]
    assert features["targetward_speed_mps"] < 0 and 8 <= features["downward_speed_mps"] <= 18
    assert crossed.bounded(features["abs_offset_m"], crossed.DISTANCES["descending"][distance])
    choice = policy.choose(RULE, features)
    assert choice == TARGETS[distance]
    return choice


def scheduled_parity(record):
    scheduled = record["scheduled"]
    match = record["arms"][expected_choice(record)]
    for key in ("action", "command_sha256", "verified_target_landing", "physical", "mission", "end_reason",
                "fuel_used_kg", "time_s", "absolute_center_error_m", "native_tick", "centering_tick",
                "suppression_tick", "entry_prefix_sha256", "disarmed_tick", "eligible_requests", "changed_requests"):
        assert scheduled[key] == match[key], (record["id"], key)
    assert scheduled["protocol"]["sha256"] == match["protocol"]["sha256"]
    a, b = (read(verify_file(r["capture"])) for r in (scheduled, match))
    for key in ("trace", "handoff", "late_braking", "settled_centering", "proof"):
        assert a.get(key) == b.get(key), (record["id"], key)
    assert episode(a) == episode(b)
    for first, second in zip(a["evaluation"]["execution"]["controller_updates"],
                             b["evaluation"]["execution"]["controller_updates"], strict=True):
        assert {k: v for k, v in first.items() if k != "compute_time_us"} == {
            k: v for k, v in second.items() if k != "compute_time_us"
        }
    return a


def fly(args):
    inputs, qualification = crossed.study_inputs(args.prior, args.course, args.binary)
    prior_roster = args.crossed / "roster-retry/manifest.json"
    prior_analysis = args.crossed / "analysis.json"
    prior_capture = args.crossed / "screen/flights.json"
    prior_seal_path = prior_capture.with_name("study-seal.json")
    prior_audit = args.crossed / "readback.json"
    analysis_receipt = read(prior_analysis)["inputs"]["flights"]
    readback = read(prior_audit)
    assert readback["flights"] == analysis_receipt and verify_file(analysis_receipt) == prior_capture
    capture = read(prior_capture)
    assert capture["study_seal"] == readback["study_seal"]
    assert verify_file(readback["study_seal"]) == prior_seal_path
    assert (readback["cases"], readback["captures"], readback["identity_captures"],
            readback["registered_backgrounds"]) == (64, 256, 8, 16)
    prior_seal = read(prior_seal_path)
    assert prior_seal["inputs"] == inputs and prior_seal["qualification"] == qualification
    assert prior_seal["binary"] == file_receipt(args.binary)
    assert verify_file(prior_seal["roster"]) == prior_roster
    rows, roster_seal = checked_roster(args.manifest)
    previous = {r["id"] for r in read(prior_roster)["cases"]}
    assert previous.isdisjoint(row["id"] for row in rows)
    sources = [Path(__file__).with_name(name).resolve() for name in (
        "entry_away_study.py", "entry_away_roster.py", "entry_away_analysis.py",
        "entry_crossed_study.py", "entry_crossed_analysis.py",
        "entry_approach_audit.py", "late_braking_study.py",
    )]
    args.output.mkdir()
    seal_path = args.output / "study-seal.json"
    write(seal_path, {
        "inputs": inputs, "binary": file_receipt(args.binary), "qualification": qualification,
        "source_code": [file_receipt(p) for p in sources],
        "roster": file_receipt(args.manifest), "roster_seal": roster_seal,
        "predecessor": [file_receipt(p) for p in (prior_roster, prior_analysis, prior_audit, prior_capture, prior_seal_path)],
        "cases": rows, "assignments": ASSIGNMENTS, "targets": TARGETS,
    })
    start = monotonic()
    flown = study.fly_panel(args.binary, inputs, args.output, rows, ASSIGNMENTS, args.workers)
    records = crossed.cases_with_boundaries(flown, rows)
    for record in records:
        record["scheduled"] = record["arms"].pop("scheduled")
        record["scheduled_boundaries"] = record["boundaries"].pop("scheduled")
        scheduled_parity(record)
    write(args.output / "flights.json", {
        "study_seal": file_receipt(seal_path), "results": records, "cases": 32,
        "comparison_captures": 128, "scheduled_captures": 32, "elapsed_s": monotonic() - start,
    })


def independent_case(job):
    record, registration, flight_root = job
    base = {k: v for k, v in record.items() if k not in ("scheduled", "scheduled_boundaries")}
    counts = Counter(crossed.independent_case((base, registration, crossed.FLOWN, flight_root)))
    planned = {**base, "arms": {"scheduled": record["scheduled"]}}
    counts.update(audit.audit_parent((planned, registration, {"scheduled": RULE})))
    capture = scheduled_parity(record)
    run = record["scheduled"]
    path = flight_root / record["id"] / "scheduled"
    assert Path(run["capture"]["path"]) == path / "capture.json"
    assert Path(run["protocol"]["path"]) == path / "protocol.jsonl"
    assert Path(run["selection"]["path"]) == path / "selection.json"
    handoff = path / "handoff.json"
    assert capture["handoff"]["spec"] == read(handoff) == study.LIVE
    scenario = {"path": registration["scenario_path"], "sha256": registration["sha256"]}
    inputs = capture["evaluation"]["evidence_before"]["input_files"]
    assert sorted(inputs, key=lambda r: r["path"]) == sorted([scenario, file_receipt(handoff)], key=lambda r: r["path"])
    assert record["scheduled_boundaries"] == crossed.capture_boundaries(capture, run)
    counts["scheduled_same_full_tape"] += 1
    return dict(counts)


def readback(args):
    flights = read(args.flights)
    seal_path = verify_file(flights["study_seal"])
    assert seal_path == args.flights.with_name("study-seal.json")
    seal = read(seal_path)
    crossed.verify_inputs(seal["inputs"])
    for key in ("binary", "qualification", "roster_seal"):
        verify_file(seal[key])
    for item in seal["predecessor"] + seal["source_code"]:
        verify_file(item)
    rows, roster = checked_roster(verify_file(seal["roster"]))
    assert roster == seal["roster_seal"] and rows == seal["cases"]
    assert ASSIGNMENTS == seal["assignments"] and TARGETS == seal["targets"]
    records = {r["id"]: r for r in flights["results"]}
    assert len(records) == len(flights["results"]) == flights["cases"] == 32
    assert set(records) == {r["id"] for r in rows}
    assert sum(len(record["arms"]) for record in records.values()) == flights["comparison_captures"] == 128
    assert sum("scheduled" in record for record in records.values()) == flights["scheduled_captures"] == 32
    jobs = [(records[row["id"]], row, args.flights.parent / "flights") for row in rows]
    counts = Counter()
    with ProcessPoolExecutor(max_workers=args.workers, initializer=audit.actor_init, initargs=(seal["inputs"],)) as pool:
        for result in pool.map(independent_case, jobs):
            counts.update(result)
    assert counts["scheduled_same_full_tape"] == 32
    write(args.output, {
        "flights": file_receipt(args.flights), "study_seal": flights["study_seal"],
        "cases": 32, "comparison_captures": 128, "scheduled_captures": 32,
        "registered_backgrounds": len({r["block"] for r in rows}), "recomputed": counts,
    })


def main():
    if not __debug__:
        raise RuntimeError("Run with proof assertions enabled")
    cli = argparse.ArgumentParser(description=__doc__)
    subparsers = cli.add_subparsers(dest="mode", required=True)
    flying = subparsers.add_parser("fly")
    reading = subparsers.add_parser("readback")
    for parser, fields in ((flying, ("course", "prior", "crossed", "binary", "manifest", "output")),
                           (reading, ("flights", "output"))):
        for name in fields:
            parser.add_argument(name, type=lambda raw: Path(raw).resolve())
        parser.add_argument("--workers", default=8, type=int)
    args = cli.parse_args()
    assert args.workers > 0
    if args.mode == "fly":
        fly(args)
    else:
        readback(args)


if __name__ == "__main__":
    main()
