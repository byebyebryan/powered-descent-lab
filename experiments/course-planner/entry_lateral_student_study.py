"""Fit and verify a horizontal-request student in the flat 2D lander simulation."""

from __future__ import annotations

import argparse
import math
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import monotonic

import entry_approach_audit as audit
import entry_approach_policy as policy
import entry_approach_study as approach
import entry_crossed_study as crossed
import entry_lateral_confirm_study as confirmation
import entry_lateral_student_model as model
import entry_lateral_study as lateral
import live_handoff_study as live
from terminal_handoff_audit import read
from terminal_handoff_study import digest, write
from whole_motion_pilot import desired_motion

FIT_PANELS = ("fit01", "fit02")
TEST_PANEL = "test"
PRIOR_SHA256 = {
    "confirmation/study-seal.json": "08cf027b5c4c44bd321ff5e09c0a89b9c2647cf5f76bfdaa8dcb63161173c7d0",
    "confirmation/flights.json": "7a021b59232a0ac55ab7eaff3cc249676ad94b86b133a138d350fccffca94096",
    "analysis.json": "fa6eda7d41d18dc4701a142d4aa2a14da0760d81d96333a48f12db7308bd4fa7",
    "readback.json": "e5170d2fca0cad446485c514ba8a1a74a3cfb82cc0c7138964abb2a9a01ec31b",
}
SOURCES = (
    "entry_lateral_student_study.py",
    "entry_lateral_student_roster.py",
    "entry_lateral_student_model.py",
    "entry_lateral_student_analysis.py",
    "test_entry_lateral_student_logic.py",
    "test_entry_lateral_student_study.py",
)
file_receipt = approach.file_receipt
verify_file = audit.verify_file


class StudentPilot(approach.ApproachPilot):
    """The original adapter owns eligibility, coast and the vertical request."""

    def __init__(self, actor, speed, fitted):
        super().__init__(actor, {"action": speed})
        self.fitted = fitted
        self.horizontal = []

    def act(self, obs):
        calls_before = self.eligible
        baseline = super().act(obs)
        if self.eligible == calls_before:
            return baseline
        x = model.predict(self.fitted, obs, baseline[0])
        assert math.isfinite(x) and abs(x) <= 65
        if x != baseline[0]:
            self.horizontal.append(x_change(obs, baseline, x))
        return [x, baseline[1]]


def x_change(obs, baseline, x):
    return {
        "tick": obs["physics_step"],
        "original_x": baseline[0],
        "learned_x": x,
        "applied_y": baseline[1],
    }


def student_selection(pilot):
    return {
        "initial_observation_sha256": approach.object_digest(pilot.initial),
        "features": policy.features(pilot.initial),
        "target": pilot.target,
        "disarmed_tick": pilot.disarmed_tick,
        "eligible_requests": pilot.eligible,
        "model_requests": pilot.eligible,
        "vertical": pilot.changes,
        "horizontal": pilot.horizontal,
    }


def intervention(selection, original, student):
    # The comparison helper traces the actual first request and command
    # difference. Its field names refer to the earlier scripted intervention.
    compatible = {
        "eligible_requests": selection["eligible_requests"],
        "script_powered_requests": selection["model_requests"],
        "horizontal": [
            {
                "tick": event["tick"],
                "original_x": event["original_x"],
                "script_x": event["learned_x"],
                "applied_y": event["applied_y"],
            }
            for event in selection["horizontal"]
        ],
    }
    result = lateral.intervention_summary(compatible, original, student)
    result["model_requests"] = result.pop("script_powered_requests")
    return result


def pilot_capture(binary, inputs, row, output, pilot):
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
    assert pilot.initial == capture["trace"][0]["obs"]
    return {
        **logged,
        "action": pilot.target,
        "disarmed_tick": pilot.disarmed_tick,
        "capture": file_receipt(output / "capture.json"),
        "protocol": file_receipt(output / "protocol.jsonl"),
    }


def teacher_flight(job):
    binary, inputs, root, row = job
    assert row["panel"] in FIT_PANELS
    output = root / row["id"]
    speed = str(confirmation.TARGETS[row["family"]])
    pilot = lateral.LateralPilot(approach.ACTOR.session(True), speed)
    logged = pilot_capture(binary, inputs, row, output, pilot)
    selection = output / "lateral-selection.json"
    write(selection, lateral.selection_record(pilot))
    return {"id": row["id"], **logged, "lateral_selection": file_receipt(selection)}


def checked_calls(run, row, output, selection_key, selection_file):
    capture_path = verify_file(run["capture"])
    assert capture_path == output / "capture.json"
    assert Path(run["protocol"]["path"]) == output / "protocol.jsonl"
    selection = verify_file(run[selection_key])
    assert selection == output / selection_file
    document = read(capture_path)
    handoff = output / "handoff.json"
    assert document["handoff"]["spec"] == read(handoff) == approach.LIVE
    assert (
        document["scenario_sha256"] == row["sha256"] and document["proof"] == live.PROOF
    )
    snapshot = document["evaluation"]["evidence_before"]
    assert document["evaluation"]["evidence_after"] == snapshot
    assert (
        snapshot["executable_sha256"],
        snapshot["source_files"],
    ) == audit.NATIVE_IDENTITY
    expected = [
        {"path": row["scenario_path"], "sha256": row["sha256"]},
        file_receipt(handoff),
    ]
    assert sorted(snapshot["input_files"], key=lambda item: item["path"]) == sorted(
        expected, key=lambda item: item["path"]
    )
    checked = approach.check_host(document, approach.LIVE)
    assert checked == {key: run[key] for key in checked}
    assert read(output / "receipt.json") == {
        "capture_sha256": run["capture"]["sha256"],
        "native_start_tick": run["native_tick"],
    }
    calls = crossed.call_records(run)
    trace = document["trace"]
    if run["native_tick"] is not None:
        trace = trace[: run["native_tick"] // 2]
    assert calls == [
        {"observation": line["obs"], "request": line["request"]} for line in trace[::30]
    ]
    return calls, read(selection), document


def replay_requests(actor, calls, speed, fitted=None):
    """Independently derive eligibility and replay expected wire requests."""
    initial = calls[0]["observation"]
    result = {
        "initial_observation_sha256": approach.object_digest(initial),
        "features": policy.features(initial),
        "target": speed,
        "disarmed_tick": None,
        "eligible_requests": 0,
        "vertical": [],
        "horizontal": [],
    }
    labels = []
    count_key = "script_powered_requests" if fitted is None else "model_requests"
    result[count_key] = 0
    for index, call in enumerate(calls):
        obs = call["observation"]
        tick = obs["physics_step"]
        assert tick == 60 * index
        raw = actor.act(obs)
        falling = obs["velocity_mps"]["y"] < 0
        if (
            falling
            and obs["touchdown_clearance_m"] <= lateral.THRESHOLD_M
            and result["disarmed_tick"] is None
        ):
            result["disarmed_tick"] = tick
        expected = raw
        if (
            falling
            and result["disarmed_tick"] is None
            and raw is not None
            and raw[1] < 0
        ):
            result["eligible_requests"] += 1
            baseline = [raw[0], -float(speed)]
            if baseline != raw:
                result["vertical"].append(
                    {"tick": tick, "raw": raw, "emitted": baseline}
                )
            if fitted is None:
                script = desired_motion(obs)
                x = baseline[0] if script is None else script[0]
                result[count_key] += script is not None
                labels.append(
                    {
                        "observation": obs,
                        "actor_x": baseline[0],
                        "emitted_x": x,
                        "used_script": script is not None,
                        "tick": tick,
                    }
                )
            else:
                x = model.predict(fitted, obs, baseline[0])
                assert math.isfinite(x) and abs(x) <= 65
                result[count_key] += 1
            if x != baseline[0]:
                event = x_change(obs, baseline, x)
                if fitted is None:
                    event["script_x"] = event.pop("learned_x")
                result["horizontal"].append(event)
            expected = [x, baseline[1]]
        assert call["request"] == expected, (tick, expected, call["request"])
    return result, labels


def audited_training_examples(job):
    run, row, root = job
    assert run["id"] == row["id"] and row["panel"] in FIT_PANELS
    calls, selection, _ = checked_calls(
        run, row, root / row["id"], "lateral_selection", "lateral-selection.json"
    )
    speed = str(confirmation.TARGETS[row["family"]])
    expected, labels = replay_requests(audit.ACTOR.session(True), calls, speed)
    assert selection == expected and run["action"] == speed
    assert run["disarmed_tick"] == expected["disarmed_tick"]
    fields = ("panel", "block", "family", "distance", "motion")
    return [
        {**label, **{key: row[key] for key in fields}, "case_id": row["id"]}
        for label in labels
    ]


def test_flight(job):
    binary, inputs, root, row, fitted = job
    assert row["panel"] == TEST_PANEL
    result = confirmation.fly_case((binary, inputs, root, row))
    speed = str(result["vertical_target_mps"])
    output = root / row["id"] / "student"
    pilot = StudentPilot(approach.ACTOR.session(True), speed, fitted)
    logged = pilot_capture(binary, inputs, row, output, pilot)
    selection = student_selection(pilot)
    assert (
        selection["initial_observation_sha256"] == result["initial_observation_sha256"]
    )
    path = output / "student-selection.json"
    write(path, selection)
    result["arms"]["student"] = {**logged, "student_selection": file_receipt(path)}
    result["interventions"]["student"] = intervention(
        selection, result["arms"][speed], result["arms"]["student"]
    )
    result["boundaries"]["student"] = crossed.capture_boundaries(
        read(Path(logged["capture"]["path"])), logged
    )
    return result


def audit_test_flight(job):
    record, row, root, fitted = job
    assert row["panel"] == TEST_PANEL
    references = {
        **record,
        **{
            field: {
                key: value for key, value in record[field].items() if key != "student"
            }
            for field in ("arms", "boundaries", "interventions")
        },
    }
    tally = Counter(confirmation.audit_case((references, row, root)))
    student = record["arms"]["student"]
    output = root / row["id"] / "student"
    calls, selection, capture = checked_calls(
        student, row, output, "student_selection", "student-selection.json"
    )
    speed = str(confirmation.TARGETS[row["family"]])
    replayed, label_rows = replay_requests(
        audit.ACTOR.session(True), calls, speed, fitted
    )
    assert not label_rows and replayed == selection and student["action"] == speed
    assert student["disarmed_tick"] == selection["disarmed_tick"]
    assert (
        selection["initial_observation_sha256"] == record["initial_observation_sha256"]
    )
    assert selection["features"] == record["initial_features"]
    assert record["boundaries"]["student"] == crossed.capture_boundaries(
        capture, student
    )
    compared = intervention(selection, record["arms"][speed], student)
    assert compared == record["interventions"]["student"]
    tally.update(
        {
            "student_flights": 1,
            "student_actor_requests": len(calls),
            "student_model_requests": selection["model_requests"],
            "student_changed_x_requests": compared["changed_x_requests"],
            "student_changed_command_tapes": int(compared["command_tape_changed"]),
        }
    )
    return tally


def frozen_inputs(prior):
    receipts = [
        {"path": str(prior / relative), "sha256": sha}
        for relative, sha in PRIOR_SHA256.items()
    ]
    for receipt in receipts:
        verify_file(receipt)
    seal = read(prior / "confirmation/study-seal.json")
    old, old_receipts = confirmation.verified_predecessor(Path(seal["development"]))
    for key in ("inputs", "binary", "qualification", "script", "scope_m"):
        assert seal[key] == old[key]
    assert seal["targets_mps"] == confirmation.TARGETS
    assert read(prior / "analysis.json")["verdict"]["all_families_confirmed"]
    for key in ("roster", "roster_seal", "roster_verification"):
        verify_file(seal[key])
    for receipt in seal["sources"]:
        verify_file(receipt)
    return seal, [*receipts, *old_receipts, seal["roster_seal"]]


def sealed_roster(manifest, verified, plan):
    roster = read(manifest)
    input_seal = manifest.with_name("input-seal.json")
    seal = read(input_seal)
    receipt = read(verified)
    assert roster["schema"] == receipt["schema"] == "entry-lateral-student-roster-v1"
    assert seal["schema"] == "entry-lateral-student-input-seal-v1"
    assert (
        receipt["status"] == "verified" and Path(receipt["output"]) == manifest.parent
    )
    assert receipt["case_count"] == 144 and receipt["background_count"] == 48
    assert receipt["input_seal_sha256"] == digest(input_seal)
    assert seal["manifest"] == {
        "path": manifest.name,
        "sha256": receipt["manifest_sha256"],
    }
    assert digest(manifest) == receipt["manifest_sha256"]
    assert receipt["all_direct_and_reflected_origin_twins"] == 0
    assert receipt["physical_normalization_overlaps"] == 0
    exclusion = manifest.with_name(roster["origin_exclusion"]["path"])
    assert digest(exclusion) == roster["origin_exclusion"]["sha256"]
    registry = seal["plan"]
    assert registry["sha256"] == digest(plan)
    assert digest(manifest.with_name(registry["path"])) == registry["sha256"]
    assert roster["generator"]["sha256"] == digest(
        Path(__file__).with_name("entry_lateral_student_roster.py")
    )
    rows = roster["cases"]
    assert (
        len(rows)
        == len({r["id"] for r in rows})
        == len({r["sha256"] for r in rows})
        == 144
    )
    assert seal["case_hashes"] == [
        {key: r[key] for key in ("id", "scenario", "sha256")} for r in rows
    ]
    assert Counter(r["panel"] for r in rows) == dict.fromkeys(
        (*FIT_PANELS, TEST_PANEL), 48
    )
    assert len({r["block"] for r in rows}) == 48
    for row in rows:
        case_id = row["id"]
        assert case_id not in ("", ".", "..") and Path(case_id).name == case_id
        scenario = (manifest.parent / row["scenario"]).resolve(strict=True)
        assert (
            scenario.is_relative_to(manifest.parent)
            and digest(scenario) == row["sha256"]
        )
        row.update(
            scenario_path=str(scenario),
            shift=f"lateral_student_{row['panel']}",
            split=row["half"],
        )
    return rows


def registration(prior, manifest, verification, plan):
    old, receipts = frozen_inputs(prior)
    rows = sealed_roster(manifest, verification, plan)
    previous = read(manifest)["predecessors"]["final_independent_entry_lateral_48"]
    assert previous["input_seal_sha256"] == old["roster_seal"]["sha256"]
    assert {r["id"] for r in rows}.isdisjoint(r["id"] for r in old["cases"])
    return {
        "schema": "entry-lateral-student-registration-v1",
        "fit_panels": list(FIT_PANELS),
        "test_panel": TEST_PANEL,
        "training_rule": "Teacher-only closed loop. Two reciprocal panel diagnostics. One final fit, no selection by test.",
        "test_arms": ["student", "scripted", "original", "common_stock", "ordinary"],
        "targets_mps": confirmation.TARGETS,
        "scope_m": lateral.THRESHOLD_M,
        "inputs": old["inputs"],
        "binary": old["binary"],
        "script": old["script"],
        "prior": str(prior),
        "precedents": receipts,
        "roster": file_receipt(manifest),
        "roster_seal": file_receipt(manifest.with_name("input-seal.json")),
        "roster_verification": file_receipt(verification),
        "plan": file_receipt(plan),
        "sources": [file_receipt(Path(__file__).with_name(name)) for name in SOURCES],
        "cases": rows,
    }


def read_registration(path):
    seal = read(path)
    assert seal == registration(
        Path(seal["prior"]),
        verify_file(seal["roster"]),
        verify_file(seal["roster_verification"]),
        verify_file(seal["plan"]),
    )
    return seal


def register(args):
    write(
        args.output,
        registration(args.prior, args.manifest, args.verification, args.plan),
    )


def training_examples(runs, rows, root, inputs, workers):
    keyed = {run["id"]: run for run in runs}
    assert len(runs) == len(keyed) == len(rows) == 96
    assert keyed.keys() == {row["id"] for row in rows}
    jobs = [(keyed[row["id"]], row, root) for row in rows]
    with ProcessPoolExecutor(
        max_workers=workers, initializer=audit.actor_init, initargs=(inputs,)
    ) as pool:
        examples = [
            example
            for batch in pool.map(audited_training_examples, jobs)
            for example in batch
        ]
    assert {example["case_id"] for example in examples} == keyed.keys()
    for panel in FIT_PANELS:
        panel_examples = [example for example in examples if example["panel"] == panel]
        for used_script in (False, True):
            assert (
                len(
                    {
                        r["block"]
                        for r in panel_examples
                        if r["used_script"] is used_script
                    }
                )
                >= 2
            )
        assert (
            len({(r["family"], r["distance"], r["motion"]) for r in panel_examples})
            == 6
        )
    return examples


def panel_diagnostics(examples):
    panels = {
        panel: [r for r in examples if r["panel"] == panel] for panel in FIT_PANELS
    }
    return {
        held: {
            "fit_panel": fit,
            "held_panel": held,
            "stats": model.diagnostics(panels[held], model.fit(panels[fit])),
        }
        for fit, held in (FIT_PANELS, FIT_PANELS[::-1])
    }


def train(args):
    seal = read_registration(args.registration)
    inputs = seal["inputs"]
    binary = Path(seal["binary"]["path"])
    rows = [r for r in seal["cases"] if r["panel"] in FIT_PANELS]
    args.output.mkdir()
    root = args.output / "flights"
    jobs = [(binary, inputs, root, row) for row in rows]
    begin = monotonic()
    with ProcessPoolExecutor(
        max_workers=args.workers, initializer=approach.worker_init, initargs=(inputs,)
    ) as pool:
        runs = list(pool.map(teacher_flight, jobs))
    ledger = args.output / "teacher-flights.json"
    write(
        ledger,
        {
            "registration": file_receipt(args.registration),
            "captures": len(runs),
            "runs": runs,
            "elapsed_s": monotonic() - begin,
        },
    )
    examples = training_examples(runs, rows, root, inputs, args.workers)
    labels = args.output / "training-labels.json"
    write(labels, {"teacher_flights": file_receipt(ledger), "examples": examples})
    start = monotonic()
    diagnostics = panel_diagnostics(examples)
    fitted = model.fit(examples)
    write(
        args.output / "checkpoint.json",
        {
            "schema": "entry-lateral-student-checkpoint-v1",
            "registration": file_receipt(args.registration),
            "teacher_flights": file_receipt(ledger),
            "training_labels": file_receipt(labels),
            "fit_cases": len(rows),
            "fit_backgrounds": len({row["block"] for row in rows}),
            "examples": len(examples),
            "fallback_examples": sum(not r["used_script"] for r in examples),
            "diagnostic_folds": diagnostics,
            "fit_elapsed_s": monotonic() - start,
            "model": fitted,
        },
    )


def frozen_checkpoint(path, registration_path, seal):
    checkpoint = read(path)
    assert checkpoint["schema"] == "entry-lateral-student-checkpoint-v1"
    assert verify_file(checkpoint["registration"]) == registration_path
    ledger = read(verify_file(checkpoint["teacher_flights"]))
    labels = read(verify_file(checkpoint["training_labels"]))
    assert labels["teacher_flights"] == checkpoint["teacher_flights"]
    assert ledger["registration"] == checkpoint["registration"]
    fit_ids = {r["id"] for r in seal["cases"] if r["panel"] in FIT_PANELS}
    assert {run["id"] for run in ledger["runs"]} == fit_ids
    assert {r["case_id"] for r in labels["examples"]} == fit_ids
    assert ledger["captures"] == checkpoint["fit_cases"] == len(fit_ids) == 96
    assert checkpoint["fit_backgrounds"] == 32
    assert checkpoint["examples"] == len(labels["examples"])
    return checkpoint


def fly(args):
    seal = read_registration(args.registration)
    checkpoint = frozen_checkpoint(args.checkpoint, args.registration, seal)
    rows = [r for r in seal["cases"] if r["panel"] == TEST_PANEL]
    assert len(rows) == 48
    args.output.mkdir()
    study_path = args.output / "study-seal.json"
    write(
        study_path,
        {
            "schema": "entry-lateral-student-test-v1",
            "registration": file_receipt(args.registration),
            "checkpoint": file_receipt(args.checkpoint),
            "roster": seal["roster"],
            "cases": rows,
            "inputs": seal["inputs"],
            "targets_mps": seal["targets_mps"],
        },
    )
    binary = Path(seal["binary"]["path"])
    inputs = seal["inputs"]
    jobs = [
        (binary, inputs, args.output / "flights", row, checkpoint["model"])
        for row in rows
    ]
    begin = monotonic()
    with ProcessPoolExecutor(
        max_workers=args.workers, initializer=approach.worker_init, initargs=(inputs,)
    ) as pool:
        results = list(pool.map(test_flight, jobs))
    write(
        args.output / "flights.json",
        {
            "study_seal": file_receipt(study_path),
            "cases": len(rows),
            "captures": sum(len(r["arms"]) for r in results),
            "results": results,
            "elapsed_s": monotonic() - begin,
        },
    )


def readback(args):
    flights = read(args.flights)
    study_path = verify_file(flights["study_seal"])
    assert study_path == args.flights.with_name("study-seal.json")
    study_seal = read(study_path)
    registration_path = verify_file(study_seal["registration"])
    seal = read_registration(registration_path)
    checkpoint = frozen_checkpoint(
        verify_file(study_seal["checkpoint"]), registration_path, seal
    )
    assert all(study_seal[k] == seal[k] for k in ("roster", "inputs", "targets_mps"))
    training = verify_file(checkpoint["teacher_flights"])
    fit_rows = [r for r in seal["cases"] if r["panel"] in FIT_PANELS]
    verified = training_examples(
        read(training)["runs"],
        fit_rows,
        training.parent / "flights",
        seal["inputs"],
        args.workers,
    )
    assert verified == read(verify_file(checkpoint["training_labels"]))["examples"]
    assert checkpoint["fallback_examples"] == sum(
        not r["used_script"] for r in verified
    )
    assert model.fit(verified) == checkpoint["model"]
    assert panel_diagnostics(verified) == checkpoint["diagnostic_folds"]
    rows = [r for r in seal["cases"] if r["panel"] == TEST_PANEL]
    assert study_seal["cases"] == rows
    records = {r["id"]: r for r in flights["results"]}
    assert (
        len(records) == len(flights["results"]) == len(rows) == flights["cases"] == 48
    )
    assert sum(len(r["arms"]) for r in records.values()) == flights["captures"] == 240
    assert records.keys() == {r["id"] for r in rows}
    jobs = [
        (records[r["id"]], r, args.flights.parent / "flights", checkpoint["model"])
        for r in rows
    ]
    tally = Counter()
    with ProcessPoolExecutor(
        max_workers=args.workers,
        initializer=audit.actor_init,
        initargs=(seal["inputs"],),
    ) as pool:
        for result in pool.map(audit_test_flight, jobs):
            tally.update(result)
    assert tally["student_flights"] == tally["assisted_flights"] == 48
    write(
        args.output,
        {
            "flights": file_receipt(args.flights),
            "study_seal": flights["study_seal"],
            "checkpoint": study_seal["checkpoint"],
            "cases": 48,
            "captures": 240,
            "backgrounds": 16,
            "training_captures": len(fit_rows),
            "training_labels_recomputed": len(verified),
            "deterministic_refit": True,
            "recomputed": tally,
        },
    )


def main():
    if not __debug__:
        raise RuntimeError("Run with proof assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    for run, fields in (
        (register, ("prior", "manifest", "verification", "plan", "output")),
        (train, ("registration", "output")),
        (fly, ("registration", "checkpoint", "output")),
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
