"""Confirm the frozen flat-game lateral intervention on independent starts."""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import monotonic

import entry_approach_audit as audit
import entry_approach_study as approach
import entry_crossed_study as crossed
import entry_lateral_study as lateral
import live_handoff_study as live
from terminal_handoff_audit import read
from terminal_handoff_study import digest, write

TARGETS = {"apex": 20, "descending": 14}
SCHEMA = "entry-lateral-confirmation-v1"
PRIOR_HASHES = {
    "analysis.json": "cb00dce08cf1afc8bce38382841fa2a954a56be65ac7bb341e721b324f929e23",
    "readback.json": "e19a827a9de2620e6ad02447b0dc28c3add3e02fb677247fb188531e3c791229",
    "roster/input-seal.json": "05f4c71ebaa49c41de41bcab399afea9020205e5a05d196cacd67ffa16bde538",
    "screen/study-seal.json": "7c32bbc0faae05c0697c918e118ddfcedf5422d2d4e7d2c666dda6b9cf2a71cc",
    "screen/flights.json": "1c5bdf3fb0d6f37327f96ff27a46ff00309fd7039eeb6bd5d883f8bc5c1f3425",
}
SOURCES = (
    "entry_lateral_confirm_study.py",
    "entry_lateral_confirm_roster.py",
    "entry_lateral_confirm_analysis.py",
    "test_entry_lateral_confirm_analysis.py",
)


def comparison(family):
    speed = str(TARGETS[family])
    return (
        speed,
        f"lateral{speed}",
        {key: crossed.FLOWN[key] for key in (speed, "common_stock", "ordinary")},
    )


def verified_predecessor(development):
    receipts = [
        {"path": str(development / relative), "sha256": sha256}
        for relative, sha256 in PRIOR_HASHES.items()
    ]
    for receipt in receipts:
        audit.verify_file(receipt)
    seal = read(development / "screen/study-seal.json")
    winning = read(development / "analysis.json")["verdict"][
        "fixed_arms_for_independent_family_confirmation"
    ]
    assert winning == {family: [f"lateral{speed}"] for family, speed in TARGETS.items()}
    assert seal["scope_m"] == lateral.THRESHOLD_M
    assert (
        seal["script"]["sha256"]
        == seal["inputs"]["sources"][seal["frozen_script_path"]]
    )
    assert seal["script"]["path"] == str(
        Path(lateral.__file__).with_name("whole_motion_pilot.py")
    )
    for key in ("binary", "qualification", "roster", "roster_seal", "script"):
        audit.verify_file(seal[key])
    for receipt in seal["sources"] + seal["precedents"]:
        audit.verify_file(receipt)
    crossed.verify_inputs(seal["inputs"])
    assert seal["binary"]["sha256"] == seal["inputs"]["binary_sha256"]
    return seal, receipts


def roster_rows(manifest, verification):
    roster = read(manifest)
    input_seal = manifest.with_name("input-seal.json")
    seal = read(input_seal)
    assert (
        roster["schema"] == verification["schema"] == "entry-lateral-confirm-roster-v1"
    )
    assert seal["schema"] == "entry-lateral-confirm-input-seal-v1"
    assert (
        verification["status"] == "verified"
        and Path(verification["output"]) == manifest.parent
    )
    assert verification["case_count"] == 48 and verification["background_count"] == 16
    assert verification["input_seal_sha256"] == digest(input_seal)
    assert seal["manifest"] == {"path": manifest.name, "sha256": digest(manifest)}
    for label, filename in (
        ("readback", "readback.json"),
        ("origin_exclusion", "origin-exclusion.json"),
    ):
        assert seal[label] == {
            "path": filename,
            "sha256": digest(manifest.with_name(filename)),
        }
    assert (
        roster["development_predecessor"]["input_seal_sha256"]
        == PRIOR_HASHES["roster/input-seal.json"]
    )
    assert roster["generator"]["sha256"] == digest(
        Path(__file__).with_name("entry_lateral_confirm_roster.py")
    )
    assert verification["all_direct_and_reflected_origin_twins"] == 0
    origins = verification["origin_exclusions"]
    normalized = verification["matched_normalization_exclusions"]
    assert sorted(result["source_case_count"] for result in origins.values()) == [
        24,
        32,
        48,
        64,
        80,
        84,
        500,
    ]
    assert set(origins) == set(normalized)
    assert all(result["either_match_cases"] == 0 for result in origins.values())
    assert all(
        result["matching_new_backgrounds"] == 0 for result in normalized.values()
    )
    rows = roster["cases"]
    assert (
        len(rows)
        == len({row["id"] for row in rows})
        == len({row["sha256"] for row in rows})
        == 48
    )
    assert sorted(seal["case_hashes"], key=lambda r: r["id"]) == sorted(
        [{key: row[key] for key in ("id", "scenario", "sha256")} for row in rows],
        key=lambda r: r["id"],
    )
    for row in rows:
        case_id = row["id"]
        assert case_id not in ("", ".", "..") and Path(case_id).name == case_id
        scenario = (manifest.parent / row["scenario"]).resolve(strict=True)
        assert (
            scenario.is_relative_to(manifest.parent)
            and digest(scenario) == row["sha256"]
        )
        row.update(
            scenario_path=str(scenario), shift="lateral_confirmation", split=row["half"]
        )
    return rows


def fly_case(job):
    binary, inputs, folder, row = job
    speed, assisted, original = comparison(row["family"])
    record = approach.flight_job((binary, inputs, folder, row, original))
    output = folder / row["id"] / assisted
    pilot = lateral.LateralPilot(approach.ACTOR.session(True), speed)
    capture = live.fly(
        binary,
        inputs,
        Path(row["scenario_path"]),
        row["sha256"],
        approach.LIVE,
        pilot,
        output,
    )
    logged = approach.check_host(capture, approach.LIVE)
    initial = capture["trace"][0]["obs"]
    assert pilot.initial == initial
    assert approach.object_digest(initial) == record["initial_observation_sha256"]
    selection = lateral.selection_record(pilot)
    write(output / "lateral-selection.json", selection)
    arms = record["arms"]
    arms[assisted] = {
        **logged,
        "action": speed,
        "disarmed_tick": selection["disarmed_tick"],
        "capture": approach.file_receipt(output / "capture.json"),
        "protocol": approach.file_receipt(output / "protocol.jsonl"),
        "lateral_selection": approach.file_receipt(output / "lateral-selection.json"),
    }
    crossed.cases_with_boundaries([record], [row])
    record["interventions"] = {
        assisted: lateral.intervention_summary(selection, arms[speed], arms[assisted])
    }
    record["vertical_target_mps"] = int(speed)
    return record


def audit_case(job):
    record, row, root = job
    speed, assisted, original = comparison(row["family"])
    arms = record["arms"]
    assert set(arms) == set(record["boundaries"]) == {*original, assisted}
    assert set(record["interventions"]) == {assisted} and record[
        "vertical_target_mps"
    ] == int(speed)
    assert all(record[key] == row[key] for key in crossed.LABELS)
    baseline = {**record, "arms": {key: arms[key] for key in original}}
    counts = Counter(audit.audit_parent((baseline, row, original)))
    for arm in original:
        run = arms[arm]
        folder = root / row["id"] / arm
        path = audit.verify_file(run["capture"])
        assert path == folder / "capture.json"
        assert Path(run["protocol"]["path"]) == folder / "protocol.jsonl"
        if arm == speed:
            assert Path(run["selection"]["path"]) == folder / "selection.json"
            spec = approach.LIVE
        else:
            spec = approach.SETTLED_STOCK if arm == "common_stock" else approach.STOCK
        capture = read(path)
        handoff = folder / "handoff.json"
        assert capture["handoff"]["spec"] == read(handoff) == spec
        expected = [
            {"path": row["scenario_path"], "sha256": row["sha256"]},
            approach.file_receipt(handoff),
        ]
        sealed_inputs = capture["evaluation"]["evidence_before"]["input_files"]
        assert sorted(sealed_inputs, key=lambda rc: rc["path"]) == sorted(
            expected, key=lambda rc: rc["path"]
        )
        assert record["boundaries"][arm] == crossed.capture_boundaries(capture, run)
    counts.update(lateral.audit_assisted(record, row, assisted, speed, root))
    return counts


def contract(args):
    old, precedents = verified_predecessor(args.development)
    rows = roster_rows(args.manifest, read(args.roster_verification))
    assert {row["id"] for row in old["cases"]}.isdisjoint(row["id"] for row in rows)
    return {
        "schema": SCHEMA,
        "targets_mps": TARGETS,
        "cases": rows,
        "scope_m": lateral.THRESHOLD_M,
        "inputs": old["inputs"],
        "binary": old["binary"],
        "qualification": old["qualification"],
        "script": old["script"],
        "frozen_script_path": old["frozen_script_path"],
        "roster": approach.file_receipt(args.manifest),
        "roster_seal": approach.file_receipt(
            args.manifest.with_name("input-seal.json")
        ),
        "roster_verification": approach.file_receipt(args.roster_verification),
        "development": str(args.development),
        "precedents": precedents,
        "sources": [
            approach.file_receipt(Path(__file__).with_name(name)) for name in SOURCES
        ],
    }


def fly(args):
    seal = contract(args)
    args.output.mkdir()
    seal_path = args.output / "study-seal.json"
    write(seal_path, seal)
    binary = Path(seal["binary"]["path"])
    inputs = seal["inputs"]
    jobs = [(binary, inputs, args.output / "flights", row) for row in seal["cases"]]
    start = monotonic()
    with ProcessPoolExecutor(
        max_workers=args.workers, initializer=approach.worker_init, initargs=(inputs,)
    ) as pool:
        records = list(pool.map(fly_case, jobs))
    write(
        args.output / "flights.json",
        {
            "study_seal": approach.file_receipt(seal_path),
            "cases": 48,
            "captures": 192,
            "results": records,
            "elapsed_s": monotonic() - start,
        },
    )


def readback(args):
    flights = read(args.flights)
    path = audit.verify_file(flights["study_seal"])
    assert path == args.flights.with_name("study-seal.json")
    seal = read(path)
    args.development = Path(seal["development"])
    args.manifest = audit.verify_file(seal["roster"])
    args.roster_verification = audit.verify_file(seal["roster_verification"])
    assert seal == contract(args)
    rows = seal["cases"]
    records = {r["id"]: r for r in flights["results"]}
    assert len(records) == len(flights["results"]) == flights["cases"] == 48
    assert sum(len(r["arms"]) for r in records.values()) == flights["captures"] == 192
    assert records.keys() == {r["id"] for r in rows}
    jobs = [(records[r["id"]], r, args.flights.parent / "flights") for r in rows]
    tally = Counter()
    with ProcessPoolExecutor(
        max_workers=args.workers,
        initializer=audit.actor_init,
        initargs=(seal["inputs"],),
    ) as pool:
        for outcome in pool.map(audit_case, jobs):
            tally.update(outcome)
    assert tally["assisted_flights"] == 48
    write(
        args.output,
        {
            "flights": approach.file_receipt(args.flights),
            "study_seal": flights["study_seal"],
            "cases": 48,
            "captures": 192,
            "backgrounds": 16,
            "recomputed": tally,
        },
    )


def main():
    if not __debug__:
        raise RuntimeError("Run with proof assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    for run, fields in (
        (fly, ("development", "manifest", "roster_verification", "output")),
        (readback, ("flights", "output")),
    ):
        subparser = commands.add_parser(run.__name__)
        for field in fields:
            subparser.add_argument(field, type=lambda value: Path(value).resolve())
        subparser.add_argument("--workers", type=int, default=8)
        subparser.set_defaults(run=run)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
