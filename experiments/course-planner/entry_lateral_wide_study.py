"""Evaluate the frozen flat-game approach on an independently sealed wide roster."""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from math import isclose
from pathlib import Path
from time import monotonic

import entry_lateral_clearance_study as clearance
import entry_lateral_student_study as student
import entry_lateral_wide_analysis as scoring
from terminal_handoff_audit import read
from terminal_handoff_study import write

SCHEMA = "entry-lateral-wide-study-v1"
CORE_ARMS = ("student", "scripted", "original", "common_stock", "ordinary")
COVERAGE_ARMS = ("fallback", "ordinary")
COVERAGE_ROUTE = {"mode": "ordinary", "student_invoked": False}
ROW_FIELDS = (
    "id",
    "family",
    "distance",
    "motion",
    "block",
    "half",
    "side",
    "speed_band",
    "clearance_m",
    "shift",
    "split",
    "shift_factor",
)
file_receipt = student.file_receipt
verify_file = student.verify_file
approach = student.approach
live = approach.live


def rows_for_flight(manifest):
    rows = read(manifest)["cases"]
    assert (
        len(rows)
        == len({r["id"] for r in rows})
        == len({r["block"] for r in rows})
        == 120
    )
    assert len({r["sha256"] for r in rows}) == 120
    for row in rows:
        assert row["id"] not in ("", ".", "..") and Path(row["id"]).name == row["id"]
        path = (manifest.parent / row["scenario"]).resolve(strict=True)
        assert (
            path.is_relative_to(manifest.parent)
            and clearance.digest(path) == row["sha256"]
        )
        row.update(scenario_path=str(path), split=row["half"], shift=row["panel"])
    return rows


def check_roster(manifest, verification):
    roster = read(manifest)
    assert roster["schema"] == "entry-lateral-wide-roster-v1"
    roster_source = Path(__file__).with_name("entry_lateral_wide_roster.py")
    assert roster["generator"]["sha256"] == clearance.digest(roster_source)
    path = manifest.with_name("input-seal.json")
    seal, receipt = read(path), read(verification)
    assert seal["schema"] == "entry-lateral-wide-input-seal-v1"
    assert receipt["schema"] == "entry-lateral-wide-readback-v1"
    assert receipt["status"] == "verified"
    assert receipt["case_count"] == receipt["background_count"] == 120
    assert (receipt["scored_case_count"], receipt["coverage_case_count"]) == (96, 24)
    assert receipt["all_direct_and_reflected_origin_twins"] == 0
    assert receipt["normalized_background_overlaps_between_new_backgrounds"] == 0
    assert not any(receipt["normalized_background_overlaps_by_source"].values())
    assert not any(receipt["normalized_origin_overlaps_by_source"].values())
    assert receipt["manifest_sha256"] == clearance.digest(manifest)
    assert seal["origin_exclusion"]["sha256"] == receipt["origin_exclusion_sha256"]
    for key, item in {
        "manifest": manifest,
        "readback": verification,
        "plan": manifest.with_name("plan.json"),
        "origin_exclusion": manifest.with_name("origin-exclusion.json"),
    }.items():
        assert item.parent == manifest.parent
        assert seal[key] == {"path": item.name, "sha256": clearance.digest(item)}
    assert (
        seal["case_hashes"]
        == receipt["case_hashes"]
        == [
            {key: row[key] for key in ("id", "scenario", "sha256")}
            for row in roster["cases"]
        ]
    )
    return file_receipt(path)


def registration(prior, manifest, verification, regressions):
    proofs = [
        {"path": str(prior / name), "sha256": sha}
        for name, sha in clearance.PRIOR_SHA256.items()
    ]
    for receipt in proofs:
        verify_file(receipt)
    prior_path = prior / "registration.json"
    seed = student.read_registration(prior_path)
    checkpoint = file_receipt(prior / "train/checkpoint.json")
    prior_test = read(prior / "test/study-seal.json")
    assert prior_test["checkpoint"] == checkpoint and prior_test[
        "registration"
    ] == file_receipt(prior_path)
    student.frozen_checkpoint(Path(checkpoint["path"]), prior_path, seed)
    assert seed["binary"]["sha256"] == seed["inputs"]["binary_sha256"]
    verify_file(seed["binary"])
    for path, sha in seed["inputs"]["sources"].items():
        verify_file({"path": path, "sha256": sha})
    for model in seed["inputs"]["models"].values():
        verify_file(model)
    roster_seal = check_roster(manifest, verification)
    rows = rows_for_flight(manifest)
    assert {r["id"] for r in rows}.isdisjoint(r["id"] for r in seed["cases"])
    for row in rows:
        if row["panel"] == "coverage":
            fallback_spec(row)
            assert row["vertical_target_mps"] is None
        else:
            assert row["panel"] in ("nominal", "shifted")
            assert row["vertical_target_mps"] == seed["targets_mps"][row["family"]]
    regression_readback = read(regressions)
    regression_ledger = read(verify_file(regression_readback["flights"]))
    assert regression_readback["captures"] == 160
    assert regression_readback["recomputed"]["student_flights"] == 32
    assert regression_ledger["study_seal"] == regression_readback["study_seal"]
    verify_file(regression_readback["study_seal"])
    assert regression_readback["checkpoint"] == checkpoint
    return {
        "schema": SCHEMA,
        "prior": str(prior),
        "proofs": proofs,
        "checkpoint": checkpoint,
        "inputs": seed["inputs"],
        "binary": seed["binary"],
        "script": seed["script"],
        "targets_mps": seed["targets_mps"],
        "covered_route": COVERAGE_ROUTE,
        "core_arms": list(CORE_ARMS),
        "coverage_arms": list(COVERAGE_ARMS),
        "scoring": scoring.SCORING,
        "roster": file_receipt(manifest),
        "roster_seal": roster_seal,
        "roster_verification": file_receipt(verification),
        "retained_regressions": file_receipt(regressions),
        "sources": [
            file_receipt(path)
            for path in (Path(__file__).resolve(), Path(scoring.__file__).resolve())
        ],
        "cases": rows,
    }


def student_row(row):
    return {**row, "panel": student.TEST_PANEL}


def projected_row(row):
    return {**{key: row[key] for key in ROW_FIELDS}, "panel": row["panel"]}


def core_record(record, row, reverse=False):
    """Translate the prior runner's speed-coded arm keys for reports and scoring."""
    speed, script, _ = student.confirmation.comparison(row["family"])
    aliases = {speed: "original", script: "scripted"}
    if reverse:
        aliases = {semantic: source for source, semantic in aliases.items()}
    return {
        **record,
        **{
            field: {
                aliases.get(key, key): value for key, value in record[field].items()
            }
            for field in ("arms", "boundaries", "interventions")
        },
    }


def fallback_spec(row):
    # This is the evaluation adapter's declared scope. Probes exercise native
    # pass-through, including flights that later enter approach-like states.
    assert row["panel"] == "coverage"
    assert row["family"] in ("pad", "rising", "contact") or (
        row["family"] == "descending" and row["motion"] == "away"
    )
    return approach.STOCK


def native_projection(document, output):
    metrics = approach.check_host(document, approach.STOCK)
    return {
        **metrics,
        "capture": file_receipt(output / "capture.json"),
        "protocol": file_receipt(output / "protocol.jsonl"),
    }


def coverage_result(row, arms, captures):
    observation, reference = (captures[key]["trace"][0]["obs"] for key in COVERAGE_ARMS)
    assert observation == reference and observation["physics_step"] == 0
    return {
        **projected_row(row),
        "initial_observation_sha256": approach.object_digest(observation),
        "initial_features": approach.policy.features(observation),
        "vertical_target_mps": None,
        "arms": arms,
        "boundaries": {
            key: student.crossed.capture_boundaries(captures[key], arms[key])
            for key in COVERAGE_ARMS
        },
        "interventions": {},
        "coverage_route": COVERAGE_ROUTE,
    }


def fly_case(job):
    binary, inputs, root, row, fitted = job
    if row["panel"] == "coverage":
        fallback = fallback_spec(row)
        captures, arms = {}, {}
        for key, spec in (("fallback", fallback), ("ordinary", approach.STOCK)):
            output = root / row["id"] / key
            captures[key] = live.fly(
                binary,
                inputs,
                Path(row["scenario_path"]),
                row["sha256"],
                spec,
                None,
                output,
            )
            arms[key] = native_projection(captures[key], output)
        return coverage_result(row, arms, captures)

    result = student.test_flight((binary, inputs, root, student_row(row), fitted))
    result = core_record(result, row)
    result.update(projected_row(row))
    result["post_warm"] = post_warm(result)
    return result


def post_warm(result):
    return {
        key: clearance.crossing(
            read(verify_file(run["capture"])),
            result["boundaries"][key]["first_warm_descending_at_or_below_24m_grid"],
            run["verified_target_landing"],
        )
        for key, run in result["arms"].items()
    }


def audit_coverage(record, row, root):
    assert set(record["arms"]) == set(COVERAGE_ARMS)
    captures = {}
    for key in COVERAGE_ARMS:
        run = record["arms"][key]
        output = root / row["id"] / key
        path = verify_file(run["capture"])
        protocol = verify_file(run["protocol"])
        assert path == output / "capture.json" and protocol == output / "protocol.jsonl"
        assert protocol.read_bytes() == b""
        document = read(path)
        assert (
            document["proof"] == live.PROOF
            and document["scenario_sha256"] == row["sha256"]
        )
        handoff = output / "handoff.json"
        spec = fallback_spec(row) if key == "fallback" else approach.STOCK
        assert document["handoff"]["spec"] == read(handoff) == spec
        before = document["evaluation"]["evidence_before"]
        assert before == document["evaluation"]["evidence_after"]
        assert (
            before["executable_sha256"],
            before["source_files"],
        ) == student.audit.NATIVE_IDENTITY
        expected = [
            {"path": row["scenario_path"], "sha256": row["sha256"]},
            file_receipt(handoff),
        ]
        assert sorted(before["input_files"], key=lambda item: item["path"]) == sorted(
            expected, key=lambda item: item["path"]
        )
        assert read(output / "receipt.json") == {
            "capture_sha256": run["capture"]["sha256"],
            "native_start_tick": 0,
        }
        assert run == native_projection(document, output)
        captures[key] = document
    assert record == coverage_result(row, record["arms"], captures)
    return {"coverage_flights": len(captures), "coverage_probes": 1}


def audit_case(job):
    record, row, root, fitted = job
    assert all(record[key] == value for key, value in projected_row(row).items())
    assert isclose(
        record["initial_features"]["clearance_m"],
        row["clearance_m"],
        rel_tol=0,
        abs_tol=1e-6,
    )
    if row["panel"] == "coverage":
        return audit_coverage(record, row, root)
    assert set(record["arms"]) == set(CORE_ARMS)
    assert record["vertical_target_mps"] == row["vertical_target_mps"]
    assert record["post_warm"] == post_warm(record)
    result = core_record(record, row, reverse=True)
    return student.audit_test_flight((result, student_row(row), root, fitted))


def register(args):
    seal = registration(args.prior, args.manifest, args.verification, args.regressions)
    write(args.output, seal)


def checked_registration(path):
    seal = read(path)
    assert seal == registration(
        Path(seal["prior"]),
        verify_file(seal["roster"]),
        verify_file(seal["roster_verification"]),
        verify_file(seal["retained_regressions"]),
    )
    return seal


def fly(args):
    seal = checked_registration(args.seal)
    args.output.mkdir()
    fitted = read(verify_file(seal["checkpoint"]))["model"]
    inputs, binary = seal["inputs"], Path(seal["binary"]["path"])
    jobs = [
        (binary, inputs, args.output / "flights", row, fitted) for row in seal["cases"]
    ]
    started = monotonic()
    with ProcessPoolExecutor(
        max_workers=args.workers, initializer=approach.worker_init, initargs=(inputs,)
    ) as pool:
        rows = list(pool.map(fly_case, jobs))
    assert len(rows) == 120 and sum(len(row["arms"]) for row in rows) == 528
    write(
        args.output / "flights.json",
        {
            "study_seal": file_receipt(args.seal),
            "cases": len(rows),
            "captures": 528,
            "results": rows,
            "elapsed_s": monotonic() - started,
        },
    )


def readback(args):
    ledger = read(args.flights)
    seal = checked_registration(verify_file(ledger["study_seal"]))
    fitted = read(verify_file(seal["checkpoint"]))["model"]
    records = {r["id"]: r for r in ledger["results"]}
    assert (
        len(records)
        == len(ledger["results"])
        == len(seal["cases"])
        == ledger["cases"]
        == 120
    )
    assert (
        ledger["captures"] == sum(len(row["arms"]) for row in records.values()) == 528
    )
    assert records.keys() == {r["id"] for r in seal["cases"]}
    jobs = [
        (records[row["id"]], row, args.flights.parent / "flights", fitted)
        for row in seal["cases"]
    ]
    tally = Counter()
    with ProcessPoolExecutor(
        max_workers=args.workers,
        initializer=student.audit.actor_init,
        initargs=(seal["inputs"],),
    ) as pool:
        for result in pool.map(audit_case, jobs):
            tally.update(result)
    assert tally["student_flights"] == tally["assisted_flights"] == 96
    assert tally["coverage_flights"] == 48 and tally["coverage_probes"] == 24
    write(
        args.output,
        {
            "status": "verified",
            "flights": file_receipt(args.flights),
            "study_seal": ledger["study_seal"],
            "checkpoint": seal["checkpoint"],
            "cases": 120,
            "captures": 528,
            "recomputed": tally,
        },
    )


def analyze(args):
    audit = read(args.readback)
    assert (
        audit["status"] == "verified" and verify_file(audit["flights"]) == args.flights
    )
    ledger = read(args.flights)
    assert ledger["study_seal"] == audit["study_seal"]
    seal = checked_registration(verify_file(audit["study_seal"]))
    assert (
        audit["checkpoint"] == seal["checkpoint"] and seal["scoring"] == scoring.SCORING
    )
    write(
        args.output,
        {
            **scoring.analyze(ledger["results"]),
            "inputs": {
                "flights": audit["flights"],
                "readback": file_receipt(args.readback),
                "seal": audit["study_seal"],
            },
        },
    )


def main():
    if not __debug__:
        raise RuntimeError("Proof assertions must be enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    stages = parser.add_subparsers(required=True)
    for run, fields in (
        (register, ("prior", "manifest", "verification", "regressions", "output")),
        (fly, ("seal", "output")),
        (readback, ("flights", "output")),
        (analyze, ("flights", "readback", "output")),
    ):
        stage = stages.add_parser(run.__name__)
        for field in fields:
            stage.add_argument(field, type=lambda value: Path(value).resolve())
        if run in (fly, readback):
            stage.add_argument("--workers", default=8, type=int)
        stage.set_defaults(run=run)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
