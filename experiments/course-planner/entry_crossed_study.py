"""Fly and independently read back the sealed crossed terminal-approach screen."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import copy
from itertools import product
import json
from math import isclose
from pathlib import Path
from time import monotonic

import entry_approach_audit as audit
import entry_approach_policy as policy
import entry_approach_study as study
from terminal_handoff_audit import episode, read
from terminal_handoff_study import digest, write

FAMILIES = ("apex", "descending")
HALVES = ("A", "B")
SIDES = ("east", "west")
SPEED_BANDS = {"low": (4, 6), "high": (8, 10)}
DISTANCES = {"apex": {"near": (110, 125), "far": (145, 158)},
             "descending": {"near": (15, 30), "far": (50, 65)}}
MOTIONS = ("toward", "away")
LABELS = ("family", "block", "half", "distance", "motion", "side", "speed_band")
FLOWN = {"14": {"action": "14"}, "20": {"action": "20"}, "common_stock": None, "ordinary": None}
FAMILY_ACTIONS = {"apex": "14", "descending": "20"}
FROZEN_RULE = {"feature": "abs_offset_m", "threshold": 140.52100000000002, "below": "20", "above": "14"}

file_receipt = study.file_receipt
verify_file = audit.verify_file


def bounded(value, bounds):
    low, high = bounds
    return low - 1e-9 <= value <= high + 1e-9


def checked_rows(manifest):
    registrations = read(manifest)["cases"]
    assert len(registrations) == len({r["id"] for r in registrations}) == len({r["sha256"] for r in registrations}) == 64
    groups = defaultdict(list)
    for r in registrations:
        assert r["id"] == Path(r["id"]).name
        scenario = (manifest.parent / r["scenario"]).resolve()
        assert scenario.is_relative_to(manifest.parent) and digest(scenario) == r["sha256"]
        doc = read(scenario)
        assert doc["id"] == r["id"]
        assert doc["sim"]["physics_hz"] == 120 and doc["sim"]["controller_hz"] == 60
        goal = doc["mission"]["goal"]
        assert goal["kind"] == "landing_on_pad" and doc["mission"].get("transfer_route") is None
        pad, = (p for p in doc["world"]["landing_pads"] if p["id"] == goal["target_pad_id"])
        state = doc["initial_state"]
        signed_dx = pad["center_x_m"] - state["position_m"]["x"]
        signed_vx = state["velocity_mps"]["x"]
        assert bounded(abs(signed_dx), DISTANCES[r["family"]][r["distance"]])
        assert bounded(abs(signed_vx), SPEED_BANDS[r["speed_band"]])
        assert signed_dx != 0 and (signed_dx > 0) == (r["side"] == "east")
        assert (signed_dx * signed_vx > 0) == (r["motion"] == "toward")
        if r["family"] == "apex":
            assert 0 < state["velocity_mps"]["y"] < 2
        else:
            assert state["velocity_mps"]["y"] < -8
        normalized = copy.deepcopy(doc)
        for key in ("id", "name", "description", "tags", "metadata"):
            normalized.pop(key, None)
        del normalized["initial_state"]["position_m"]["x"]
        del normalized["initial_state"]["velocity_mps"]["x"]
        groups[r["block"]].append((r, normalized, abs(signed_dx), abs(signed_vx)))
        r.update(scenario_path=str(scenario), shift="crossed", split=r["half"])

    assert len(groups) == 16
    coverage = Counter()
    for block in groups.values():
        assert len(block) == 4
        labels = {tuple(row[key] for key in ("family", "half", "side", "speed_band")) for row, *_ in block}
        assert len(labels) == 1
        coverage.update(labels)
        assert {(row["distance"], row["motion"]) for row, *_ in block} == set(product(("near", "far"), MOTIONS))
        _, same_scenario, _, same_speed = block[0]
        assert all(doc == same_scenario and speed == same_speed for _, doc, _, speed in block)
        for distance in ("near", "far"):
            first, second = (dx for r, _, dx, _ in block if r["distance"] == distance)
            assert first == second
    assert coverage == dict.fromkeys(product(FAMILIES, HALVES, SIDES, SPEED_BANDS), 1)
    return registrations


def checked_roster_seal(manifest, rows):
    seal_path = manifest.with_name("input-seal.json")
    seal = read(seal_path)
    assert seal["schema"] == "entry-crossed-input-seal-v1"
    assert seal["manifest"] == {"path": manifest.name, "sha256": digest(manifest)}
    generator = Path(__file__).with_name("entry_crossed_roster.py")
    assert read(manifest)["generator"]["sha256"] == digest(generator)
    assert seal["case_count"] == len(rows)
    expected = [{key: row[key] for key in ("id", "scenario", "sha256")} for row in rows]
    assert sorted(seal["case_hashes"], key=lambda r: r["id"]) == sorted(expected, key=lambda r: r["id"])
    for label in ("origin_exclusion", "readback"):
        item = seal[label]
        path = (manifest.parent / item["path"]).resolve()
        assert path.is_relative_to(manifest.parent) and digest(path) == item["sha256"]
        if label == "readback":
            assert read(path)["all_direct_and_reflected_origin_twins"] == 0
    return file_receipt(seal_path)


def study_inputs(prior, course, binary):
    qualification = prior / "reproduction/qualification/qualification.json"
    frozen_receipt = read(qualification)
    assert len(frozen_receipt["parity"]) == 6
    for check in frozen_receipt["parity"]:
        verify_file(check["source"])
        verify_file(check["capture"])
    inputs = study.inputs_for(course, binary)
    inputs["native_sources"] = frozen_receipt["inputs"]["native_sources"]
    assert inputs == frozen_receipt["inputs"]
    verify_inputs(inputs)
    return inputs, file_receipt(qualification)


def verify_inputs(inputs):
    for source in inputs["native_sources"]:
        verify_file(source)
    for path, sha256 in inputs["sources"].items():
        verify_file({"path": path, "sha256": sha256})
    verify_file(inputs["models"]["419"])


def diagnostic(row):
    if row is None:
        return None
    obs = row["obs"]
    velocity = obs["velocity_mps"]
    offset = obs["target_dx_m"]
    targetward = velocity["x"] if offset > 0 else -velocity["x"] if offset < 0 else 0.0
    return {
        "tick": row["tick"], "time_s": obs["sim_time_s"],
        "foot_clearance_m": obs["touchdown_clearance_m"], "target_dx_m": offset,
        "vx_mps": velocity["x"], "vy_mps": velocity["y"], "targetward_speed_mps": targetward,
        "fuel_kg": obs["fuel_kg"], "owner": row["owner"],
    }


def capture_boundaries(document, logged):
    trace = document["trace"]
    native_tick = logged["native_tick"]
    native = trace[native_tick // 2] if native_tick is not None else None
    crossing = next((row for row in trace if row["obs"]["velocity_mps"]["y"] < 0
                     and row["obs"]["touchdown_clearance_m"] <= 60.0), None)
    warm = next((row for row in trace[::30] if native_tick is not None and native_tick < row["tick"]
                 and row["obs"]["velocity_mps"]["y"] < 0
                 and 0.0 < row["obs"]["touchdown_clearance_m"] <= 24.0), None)
    if logged["centering_tick"] is not None:
        assert warm is not None and logged["centering_tick"] == warm["tick"]
    disarm = logged.get("disarmed_tick")
    captured_actor = "action" in logged
    if not captured_actor:
        status = "stock_from_start"
    elif disarm is not None:
        status = "disarmed_before_native" if native_tick is not None else "disarmed_no_takeover"
    elif native_tick is not None and crossing is not None and crossing["tick"] <= native_tick:
        status = "native_before_disarm"
    elif crossing is not None and native_tick is None:
        status = "crossed_60m_before_stop_between_request_samples"
    else:
        status = "no_descending_crossing_before_takeover_or_stop"
    return {
        "first_descending_at_or_below_60m": diagnostic(crossing),
        "native_takeover": diagnostic(native),
        "first_warm_descending_at_or_below_24m_grid": diagnostic(warm),
        "settled_centering_tick": logged["centering_tick"],
        "late_suppression_tick": logged["suppression_tick"],
        "disarm_tick": disarm, "scope_exit": status,
        "seconds_disarmed_before_native": (native_tick - disarm) / 120 if disarm is not None and native_tick is not None else None,
        "seconds_60m_crossing_before_native": (native_tick - crossing["tick"]) / 120
        if captured_actor and crossing is not None and native_tick is not None else None,
    }


def cases_with_boundaries(records, rows):
    keyed = {row["id"]: row for row in rows}
    for record in records:
        record.update({key: keyed[record["id"]][key] for key in LABELS})
        record["boundaries"] = {
            arm: capture_boundaries(read(Path(run["capture"]["path"])), run)
            for arm, run in record["arms"].items()
        }
        scenario = read(Path(keyed[record["id"]]["scenario_path"]))
        state = scenario["initial_state"]
        pad_id = scenario["mission"]["goal"]["target_pad_id"]
        pad, = (p for p in scenario["world"]["landing_pads"] if p["id"] == pad_id)
        delta = pad["center_x_m"] - state["position_m"]["x"]
        targetward = state["velocity_mps"]["x"] * (1 if delta > 0 else -1)
        features = record["initial_features"]
        assert isclose(features["abs_offset_m"], abs(delta), rel_tol=0, abs_tol=1e-9)
        assert features["targetward_speed_mps"] == targetward
    return records


def identity_assignments(row, frozen):
    return {"frozen_check": frozen, "family_check": {"action": FAMILY_ACTIONS[row["family"]]}}


def representative_rows(rows):
    rules = (
        ("A", "east", "low", "near", "toward"),
        ("B", "west", "high", "far", "away"),
    )
    return [
        next(row for row in rows if row["family"] == family and
             tuple(row[key] for key in ("half", "side", "speed_band", "distance", "motion")) == rule)
        for family in FAMILIES
        for rule in rules
    ]


def check_derived_identity(original, replayed, row, frozen):
    assert replayed["initial_features"] == original["initial_features"]
    assert replayed["initial_observation_sha256"] == original["initial_observation_sha256"]
    for key, selector in identity_assignments(row, frozen).items():
        a = replayed["arms"][key]
        action = policy.choose(selector, original["initial_features"])
        b = original["arms"][action]
        assert a["action"] == action
        assert a["protocol"]["sha256"] == b["protocol"]["sha256"]
        for field in ("command_sha256", "verified_target_landing", "physical", "mission", "end_reason",
                      "fuel_used_kg", "time_s", "absolute_center_error_m", "native_tick", "centering_tick",
                      "suppression_tick", "entry_prefix_sha256", "disarmed_tick"):
            assert a[field] == b[field], (row["id"], key, field)
        first = read(Path(a["capture"]["path"]))
        second = read(Path(b["capture"]["path"]))
        for field in ("trace", "late_braking", "settled_centering", "proof"):
            assert first.get(field) == second.get(field), (row["id"], key, field)
        assert episode(first) == episode(second)
        assert first["handoff"]["boundary"] == second["handoff"]["boundary"]
        for a_frame, b_frame in zip(first["evaluation"]["execution"]["controller_updates"],
                                    second["evaluation"]["execution"]["controller_updates"], strict=True):
            assert {k: v for k, v in a_frame.items() if k != "compute_time_us"} == {
                k: v for k, v in b_frame.items() if k != "compute_time_us"
            }


def fly(args):
    course, prior, binary = args.course, args.prior, args.binary
    inputs, qualification = study_inputs(prior, course, binary)
    rows = checked_rows(args.manifest)
    roster_seal = checked_roster_seal(args.manifest, rows)
    prior_decision = prior / "reproduction/development/decision.json"
    final_audit = read(prior / "reproduction/readback.json")
    assert verify_file(final_audit["decision"]) == prior_decision
    frozen = read(prior_decision)["selector"]
    assert frozen == FROZEN_RULE
    previous_ids = {row["id"] for row in read(prior / "roster/manifest.json")["cases"]}
    assert previous_ids.isdisjoint(row["id"] for row in rows)
    sources = [Path(__file__).with_name(name).resolve() for name in (
        "entry_crossed_study.py", "entry_crossed_analysis.py", "entry_crossed_roster.py",
        "entry_approach_audit.py", "late_braking_study.py",
    )]
    spots = representative_rows(rows)
    args.output.mkdir()
    seal_path = args.output / "study-seal.json"
    write(seal_path, {
        "inputs": inputs, "binary": file_receipt(binary), "qualification": qualification,
        "source_code": [file_receipt(source) for source in sources],
        "roster": file_receipt(args.manifest), "roster_seal": roster_seal,
        "cases": rows, "assignments": FLOWN, "frozen": frozen, "family_actions": FAMILY_ACTIONS,
        "prior_decision": file_receipt(prior_decision), "representative_ids": [r["id"] for r in spots],
    })

    start = monotonic()
    flown = study.fly_panel(binary, inputs, args.output, rows, FLOWN, args.workers)
    records = cases_with_boundaries(flown, rows)
    by_id = {row["id"]: row for row in records}
    checks = []
    for row in spots:
        check, = study.fly_panel(
            binary, inputs, args.output / "identity-checks", [row], identity_assignments(row, frozen), 1,
        )
        check_derived_identity(by_id[row["id"]], check, row, frozen)
        checks.append(check)
    write(args.output / "flights.json", {
        "study_seal": file_receipt(seal_path), "results": records, "identity_checks": checks,
        "cases": 64, "captures": 256, "identity_captures": 8, "elapsed_s": monotonic() - start,
    })


def call_records(run):
    return [json.loads(line) for line in verify_file(run["protocol"]).read_text().splitlines()]


def independent_case(job):
    record, registration, assignments, capture_root = job
    main_comparison = assignments == FLOWN
    if main_comparison:
        assert all(record[key] == registration[key] for key in LABELS)
        assert set(record["boundaries"]) == set(FLOWN)
    else:
        assert set(assignments) == {"frozen_check", "family_check"}
    counts = Counter(audit.audit_parent((record, registration, assignments)))
    for arm, run in record["arms"].items():
        destination = capture_root / record["id"] / arm
        assert Path(run["protocol"]["path"]) == destination / "protocol.jsonl"
        if assignments[arm] is not None:
            assert Path(run["selection"]["path"]) == destination / "selection.json"
        path = verify_file(run["capture"])
        assert path == destination / "capture.json"
        document = read(path)
        spec = study.STOCK if arm == "ordinary" else study.SETTLED_STOCK if arm == "common_stock" else study.LIVE
        handoff = destination / "handoff.json"
        assert document["handoff"]["spec"] == read(handoff) == spec
        scenario = {"path": registration["scenario_path"], "sha256": registration["sha256"]}
        assert sorted(document["evaluation"]["evidence_before"]["input_files"], key=lambda item: item["path"]) == sorted(
            [scenario, file_receipt(handoff)], key=lambda item: item["path"],
        )
        if main_comparison:
            assert record["boundaries"][arm] == capture_boundaries(document, run)
    if not main_comparison:
        return dict(counts)
    slow, fast = (record["arms"][arm] for arm in ("14", "20"))
    calls_slow, calls_fast = map(call_records, (slow, fast))
    first = next(((a, b) for a, b in zip(calls_slow, calls_fast) if a != b), None)
    if first is None:
        assert calls_slow == calls_fast and slow["command_sha256"] == fast["command_sha256"]
    else:
        a, b = first
        assert a["observation"] == b["observation"]
        assert a["request"] is not None and b["request"] is not None
        assert a["request"][0] == b["request"][0] and a["request"][1] == -14 and b["request"][1] == -20
        counts["changed_pair_requests"] += 1
        if slow["command_sha256"] != fast["command_sha256"]:
            counts["changed_pair_commands"] += 1
        if slow["entry_prefix_sha256"] != fast["entry_prefix_sha256"]:
            counts["different_pre_entry_digest"] += 1
    return dict(counts)


def readback(args):
    data = read(args.flights)
    seal_path = verify_file(data["study_seal"])
    assert seal_path == args.flights.with_name("study-seal.json")
    seal = read(seal_path)
    verify_inputs(seal["inputs"])
    for key in ("binary", "qualification", "roster_seal"):
        verify_file(seal[key])
    for source in seal["source_code"]:
        verify_file(source)
    rows = checked_rows(verify_file(seal["roster"]))
    assert checked_roster_seal(Path(seal["roster"]["path"]), rows) == seal["roster_seal"]
    assert rows == seal["cases"] and FLOWN == seal["assignments"]
    frozen = read(verify_file(seal["prior_decision"]))["selector"]
    assert frozen == FROZEN_RULE == seal["frozen"]
    assert len(data["results"]) == data["cases"] == 64
    assert sum(len(row["arms"]) for row in data["results"]) == data["captures"] == 256
    assert sum(len(row["arms"]) for row in data["identity_checks"]) == data["identity_captures"] == 8
    by_id = {row["id"]: row for row in data["results"]}
    assert len(by_id) == 64 and set(by_id) == {row["id"] for row in rows}
    reg = {row["id"]: row for row in rows}
    capture_root = args.flights.parent
    jobs = [(by_id[row["id"]], row, FLOWN, capture_root / "flights") for row in rows]
    assert [row["id"] for row in data["identity_checks"]] == seal["representative_ids"]
    for replay in data["identity_checks"]:
        ident = replay["id"]
        check_derived_identity(by_id[ident], replay, reg[ident], frozen)
        jobs.append((replay, reg[ident], identity_assignments(reg[ident], frozen), capture_root / "identity-checks/flights"))
    tally = Counter()
    with ProcessPoolExecutor(max_workers=args.workers, initializer=audit.actor_init, initargs=(seal["inputs"],)) as pool:
        for counts in pool.map(independent_case, jobs):
            tally.update(counts)
    write(args.output, {
        "flights": file_receipt(args.flights), "study_seal": data["study_seal"],
        "cases": data["cases"], "captures": data["captures"], "identity_captures": data["identity_captures"],
        "registered_backgrounds": len({row["block"] for row in rows}), "recomputed": tally,
    })


def main():
    if not __debug__:
        raise RuntimeError("Run with proof assertions enabled")
    cli = argparse.ArgumentParser(description=__doc__)
    subparsers = cli.add_subparsers(dest="mode", required=True)
    flying = subparsers.add_parser("fly")
    reading = subparsers.add_parser("readback")
    for parser, fields in ((flying, ("course", "prior", "binary", "manifest", "output")),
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
