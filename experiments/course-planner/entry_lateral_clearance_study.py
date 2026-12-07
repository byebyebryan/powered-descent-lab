"""Fly and audit a paired initial-height experiment in the flat lander game."""

from __future__ import annotations

import argparse
import math
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
from itertools import product
from pathlib import Path
from time import monotonic

import entry_lateral_student_study as student
from entry_lateral_clearance_analysis import DESIGN
from terminal_handoff_audit import read
from terminal_handoff_study import digest, write

HEIGHTS = {"low": 94.0, "high": 140.0}
TOLERANCE_M = 1e-6
ARMS = ("student", "lateral14", "14", "common_stock", "ordinary")
PRIOR_SHA256 = {
    "registration.json": "cbc70455b00bf9f1df58e342e181e33e96522ef710c626a16fae1fd08e802ae6",
    "train/checkpoint.json": "9c3e4ab226ebf9da29aaf9778917a8d802e546614f3f1a6e5c026a94defacdd5",
    "test/study-seal.json": "e6802de60a74027bdbcad21f34b7ae04970222000d188c2bcb4f24c2e25142e2",
    "test/flights.json": "8e5ff5baa66dd2c6a755b4f40abce28dcf9db0e040b149a5fdc67ad870737f59",
    "readback.json": "e0997f6e7e6280d88dc7eac11db874f5ebcfbdda21366df0177dc38b18bc4f85",
    "analysis.json": "44d9ee2be4776b6c0f2427a07719d70adbd1fb6b80fffeb245459e2476f3b106",
}
SOURCES = (
    "entry_lateral_clearance_study.py",
    "entry_lateral_clearance_roster.py",
    "entry_lateral_clearance_analysis.py",
    "test_entry_lateral_clearance_analysis.py",
    "test_entry_lateral_clearance_study.py",
)
file_receipt = student.file_receipt
verify_file = student.verify_file


def target_pad(scenario):
    target_id = scenario["mission"]["goal"]["target_pad_id"]
    (pad,) = (
        pad for pad in scenario["world"]["landing_pads"] if pad["id"] == target_id
    )
    return pad


def geometric_clearance(scenario):
    state = scenario["initial_state"]
    geom = scenario["vehicle"]["geometry"]
    angle = state["attitude_rad"]
    foot_below_center = geom["touchdown_base_offset_m"] * math.cos(angle) + geom[
        "touchdown_half_span_m"
    ] * abs(math.sin(angle))
    return (
        state["position_m"]["y"]
        - target_pad(scenario)["surface_y_m"]
        - foot_below_center
    )


def normalize_height_only(scenario):
    physical = deepcopy(scenario)
    for key in ("id", "name"):
        physical.pop(key, None)
    del physical["initial_state"]["position_m"]["y"]
    return physical


def checked_pairs(rows):
    groups = defaultdict(dict)
    for row, scenario in rows:
        assert (row["family"], row["distance"], row["motion"]) == (
            "descending",
            "far",
            "toward",
        )
        assert math.isclose(
            geometric_clearance(scenario),
            HEIGHTS[row["clearance_band"]],
            rel_tol=0,
            abs_tol=TOLERANCE_M,
        )
        initial = scenario["initial_state"]
        pad_offset = target_pad(scenario)["center_x_m"] - initial["position_m"]["x"]
        vx, vy = (initial["velocity_mps"][axis] for axis in ("x", "y"))
        assert 50 - TOLERANCE_M <= abs(pad_offset) <= 65 + TOLERANCE_M
        assert pad_offset * vx > 0 and (pad_offset > 0) == (row["side"] == "east")
        ranges = {"low": (4, 6), "high": (8, 10)}
        lower, upper = ranges[row["speed_band"]]
        assert lower <= abs(vx) <= upper and -18 <= vy <= -8
        assert row["clearance_m"] == HEIGHTS[row["clearance_band"]]
        siblings = groups[row["block"]]
        assert row["clearance_band"] not in siblings
        siblings[row["clearance_band"]] = (row, scenario)
    coverage = Counter()
    for paired in groups.values():
        assert paired.keys() == HEIGHTS.keys()
        (low, low_case), (high, high_case) = paired["low"], paired["high"]
        factors = ("half", "side", "speed_band", "replicate")
        assert all(low[key] == high[key] for key in factors)
        assert normalize_height_only(low_case) == normalize_height_only(high_case)
        coverage.update([tuple(low[key] for key in factors)])
    assert len(groups) == 16
    assert coverage == dict.fromkeys(
        product("AB", ("east", "west"), ("low", "high"), (1, 2)), 1
    )


def load_roster(manifest, verification, plan):
    doc = read(manifest)
    seal_path = manifest.with_name("input-seal.json")
    seal, receipt = read(seal_path), read(verification)
    assert doc["schema"] == receipt["schema"] == "entry-lateral-clearance-roster-v1"
    assert seal["schema"] == "entry-lateral-clearance-input-seal-v1"
    assert (
        receipt["status"] == "verified" and Path(receipt["output"]) == manifest.parent
    )
    assert receipt["case_count"] == 32 and receipt["background_count"] == 16
    assert receipt["input_seal_sha256"] == digest(seal_path)
    assert seal["manifest"] == {
        "path": manifest.name,
        "sha256": receipt["manifest_sha256"],
    }
    assert digest(manifest) == receipt["manifest_sha256"]
    assert receipt["all_direct_and_reflected_origin_twins"] == 0
    assert receipt["pair_checks"] == {
        "only_position_y_id_name_byte_matches": 16,
        "same_pair_clearance_free_origin_matches": 16,
        "reconstructed_actual_foot_clearances": 32,
    }
    plan_copy = manifest.with_name(seal["plan"]["path"])
    assert digest(plan_copy) == seal["plan"]["sha256"] == digest(plan)
    assert doc["generator"]["sha256"] == digest(Path(__file__).with_name(SOURCES[1]))
    registered = doc["origin_exclusion"]
    assert (
        digest(manifest.with_name(registered["path"]))
        == registered["sha256"]
        == receipt["origin_exclusion_sha256"]
    )
    rows = doc["cases"]
    assert (
        len(rows)
        == len({r["id"] for r in rows})
        == len({r["sha256"] for r in rows})
        == 32
    )
    assert seal["case_hashes"] == [
        {key: r[key] for key in ("id", "scenario", "sha256")} for r in rows
    ]
    pairs = []
    for row in rows:
        ident = row["id"]
        assert ident not in ("", ".", "..") and Path(ident).name == ident
        path = (manifest.parent / row["scenario"]).resolve(strict=True)
        assert path.is_relative_to(manifest.parent) and digest(path) == row["sha256"]
        scenario = read(path)
        assert scenario["id"] == ident
        row.update(
            scenario_path=str(path),
            panel="test",
            shift="lateral_clearance",
            split=row["half"],
        )
        pairs.append((row, scenario))
    checked_pairs(pairs)
    return rows


def registration(prior, manifest, verification, plan):
    proofs = [
        {"path": str(prior / relative), "sha256": sha}
        for relative, sha in PRIOR_SHA256.items()
    ]
    for receipt in proofs:
        verify_file(receipt)
    seed_registration = prior / "registration.json"
    seed = student.read_registration(seed_registration)
    checkpoint = file_receipt(prior / "train/checkpoint.json")
    prior_test = read(prior / "test/study-seal.json")
    assert prior_test["checkpoint"] == checkpoint
    assert prior_test["registration"] == file_receipt(seed_registration)
    student.frozen_checkpoint(Path(checkpoint["path"]), seed_registration, seed)
    rows = load_roster(manifest, verification, plan)
    assert {r["id"] for r in rows}.isdisjoint(r["id"] for r in seed["cases"])
    return {
        "schema": "entry-lateral-clearance-study-v1",
        "prior": str(prior),
        "proofs": proofs,
        "checkpoint": checkpoint,
        "binary": seed["binary"],
        "script": seed["script"],
        "inputs": seed["inputs"],
        "registered_heights_m": HEIGHTS,
        "registered_scoring": DESIGN,
        "arms": list(ARMS),
        "vertical_target_mps": seed["targets_mps"]["descending"],
        "plan": file_receipt(plan),
        "roster": file_receipt(manifest),
        "roster_seal": file_receipt(manifest.with_name("input-seal.json")),
        "roster_verification": file_receipt(verification),
        "sources": [file_receipt(Path(__file__).with_name(name)) for name in SOURCES],
        "cases": rows,
    }


def crossing(capture, warm, landed):
    final_state = capture["evaluation"]["execution"]["episode"]["final_state"]
    final_dx = (
        target_pad(capture["scenario"])["center_x_m"] - final_state["position_m"]["x"]
    )
    crossed = None
    if warm is not None and warm["target_dx_m"] != 0:
        start = warm["target_dx_m"]
        crossed = start * final_dx < 0 or any(
            start * frame["obs"]["target_dx_m"] < 0
            for frame in capture["trace"]
            if frame["tick"] > warm["tick"]
        )
    return {
        "crossed_center": crossed,
        "signed_touchdown_offset_m": -final_dx if landed else None,
    }


def post_warm(row):
    return {
        arm: crossing(
            read(verify_file(row["arms"][arm]["capture"])),
            row["boundaries"][arm]["first_warm_descending_at_or_below_24m_grid"],
            row["arms"][arm]["verified_target_landing"],
        )
        for arm in ARMS
    }


def fly_case(job):
    *_, row, _model = job
    result = student.test_flight(job)
    assert math.isclose(
        result["initial_features"]["clearance_m"],
        row["clearance_m"],
        rel_tol=0,
        abs_tol=TOLERANCE_M,
    )
    result.update(
        {key: row[key] for key in ("clearance_m", "clearance_band", "replicate")}
    )
    result["post_warm"] = post_warm(result)
    return result


def audit_case(job):
    result, row, *_ = job
    assert all(
        result[key] == row[key]
        for key in ("clearance_m", "clearance_band", "replicate")
    )
    assert math.isclose(
        result["initial_features"]["clearance_m"],
        row["clearance_m"],
        rel_tol=0,
        abs_tol=TOLERANCE_M,
    )
    assert result["post_warm"] == post_warm(result)
    return student.audit_test_flight(job)


def fly(args):
    seal = registration(args.prior, args.manifest, args.verification, args.plan)
    args.output.mkdir()
    path = args.output / "study-seal.json"
    write(path, seal)
    checkpoint = read(verify_file(seal["checkpoint"]))
    inputs = seal["inputs"]
    binary = Path(seal["binary"]["path"])
    jobs = [
        (binary, inputs, args.output / "flights", row, checkpoint["model"])
        for row in seal["cases"]
    ]
    started = monotonic()
    with ProcessPoolExecutor(
        max_workers=args.workers,
        initializer=student.approach.worker_init,
        initargs=(inputs,),
    ) as pool:
        rows = list(pool.map(fly_case, jobs))
    write(
        args.output / "flights.json",
        {
            "study_seal": file_receipt(path),
            "cases": len(rows),
            "captures": sum(len(row["arms"]) for row in rows),
            "results": rows,
            "elapsed_s": monotonic() - started,
        },
    )


def readback(args):
    ledger = read(args.flights)
    path = verify_file(ledger["study_seal"])
    assert path == args.flights.with_name("study-seal.json")
    seal = read(path)
    assert seal == registration(
        Path(seal["prior"]),
        verify_file(seal["roster"]),
        verify_file(seal["roster_verification"]),
        verify_file(seal["plan"]),
    )
    fitted = read(verify_file(seal["checkpoint"]))["model"]
    records = {r["id"]: r for r in ledger["results"]}
    assert (
        len(records)
        == len(ledger["results"])
        == len(seal["cases"])
        == ledger["cases"]
        == 32
    )
    assert (
        sum(len(row["arms"]) for row in records.values()) == ledger["captures"] == 160
    )
    assert records.keys() == {r["id"] for r in seal["cases"]}
    jobs = [
        (records[row["id"]], row, path.parent / "flights", fitted)
        for row in seal["cases"]
    ]
    tally = Counter()
    with ProcessPoolExecutor(
        max_workers=args.workers,
        initializer=student.audit.actor_init,
        initargs=(seal["inputs"],),
    ) as pool:
        for outcome in pool.map(audit_case, jobs):
            tally.update(outcome)
    assert tally["student_flights"] == tally["assisted_flights"] == 32
    write(
        args.output,
        {
            "flights": file_receipt(args.flights),
            "study_seal": ledger["study_seal"],
            "checkpoint": seal["checkpoint"],
            "cases": 32,
            "captures": 160,
            "backgrounds": 16,
            "height_only_pairs_verified": 16,
            "crossing_records_recomputed": 160,
            "recomputed": tally,
        },
    )


def main():
    if not __debug__:
        raise RuntimeError("Run with proof assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(required=True)
    for cmd, fields in (
        (fly, ("prior", "manifest", "verification", "plan", "output")),
        (readback, ("flights", "output")),
    ):
        child = subparsers.add_parser(cmd.__name__)
        for field in fields:
            child.add_argument(field, type=lambda x: Path(x).resolve())
        child.add_argument("--workers", type=int, default=8)
        child.set_defaults(run=cmd)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
