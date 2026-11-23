"""Compare the live candidate against the retained airborne landing matrices.

This is a post-study regression check, not a new population declaration. It
reuses the exact saved scenarios, exposure clocks, and six PPO checkpoints from
the retained studies. Declare a fresh output directory, run the one-arc witness
first, then run the full airborne and repaired-panel stages from the frozen
source copy in that directory.
"""

import argparse
import fcntl
import json
from pathlib import Path
import shutil

from airborne_pass import check_hashes, write_once
from airborne_pass_audit import audit_stage
from airborne_pass_flights import collect
from executor import Executor, digest, read
from handoff_value_study import PHASES as REPAIRED_PHASES, offset_for
from study import bindings


DEFAULT_OUTPUTS = Path("/home/bryan/code/powered-descent-lab/outputs/course-planner")
DEFAULT_REFERENCE = DEFAULT_OUTPUTS / "airborne-selection-20261122T035943Z"
DEFAULT_REPAIRED = DEFAULT_OUTPUTS / "rl-vs-repaired-poly.3ANfhXwH"
DEFAULT_TRAINING = DEFAULT_OUTPUTS / "handoff-value-ppo.UM6eCBgc"
WITNESS_ORIGIN = "heldout-steep-undershoot-21"
IDENTITY_FIELDS = {"schema_version", "executable_sha256", "native_sha256", "source_files"}
TRANSITION_STATE = ("tick", "next_tick", "action", "applied")
NON_PROGRAM_FIELDS = {"features", "eligible", "logp", "value"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def regular_file(path):
    path = Path(path)
    require(not path.is_symlink(), f"evidence input cannot be a symlink: {path}")
    path = path.resolve(strict=True)
    require(path.is_file(), f"evidence input must be a regular file: {path}")
    return path


def stage_offset(cell, phase, deltas):
    require(phase in deltas, f"unknown frozen exposure {phase}")
    tick = cell["coast_lead_ticks"] + deltas[phase]
    require(tick >= 0 and tick % 60 == 0, f"unaligned frozen exposure {cell['origin']} {phase}")
    return tick


def _result_files(run, names):
    return {name: regular_file(run / name) for name in names}


def _verified_rows(rows, arms, phases, cells, *, label):
    require(isinstance(rows, list), f"{label} rows must be a list")
    expected = {(cell["origin"], phase) for cell in cells for phase in phases}
    indexed = {}
    for row in rows:
        key = (row.get("origin"), row.get("phase"))
        require(key in expected and key not in indexed, f"{label} has an unexpected or duplicate row {key}")
        require(row.get("offset") is not None, f"{label} has no original exposure offset for {key}")
        strategies = row.get("strategies")
        require(isinstance(strategies, dict) and set(strategies) == set(arms),
                f"{label} arms differ for {key}")
        for arm, record in strategies.items():
            _validate_record(record, f"{label} {key} {arm}")
        indexed[key] = row
    require(set(indexed) == expected, f"{label} does not cover its frozen starts")
    return indexed


def _validate_record(record, label):
    require(isinstance(record, dict), f"{label} is not an outcome record")
    outcome, proof = record.get("outcome"), record.get("proof")
    require(isinstance(outcome, dict) and isinstance(outcome.get("landed"), bool),
            f"{label} has no target-landing classification")
    require(isinstance(record.get("steps"), list), f"{label} has no transition record")
    require(isinstance(proof, dict), f"{label} has no sealed proof")
    for field in ("integrity_passed", "physical_replay", "controller_reconstruction", "planner_reconstruction"):
        require(proof.get(field) is True, f"{label} proof does not establish {field}")
    require(proof.get("neutral_replay_passes") == 3, f"{label} proof has the wrong replay count")
    require(proof.get("verified_target_landing") is outcome["landed"],
            f"{label} proof and outcome disagree on target landing")
    require(isinstance(outcome.get("commands_sha256"), str) and len(outcome["commands_sha256"]) == 64,
            f"{label} has no native command-tape identity")


def _reference_inputs(reference_run, repaired_run, training_run, runtime, identity):
    ref_files = _result_files(reference_run, (
        "protocol.json", "heldout-outcomes.json", "heldout-result.json", "closeout.json"))
    old_files = _result_files(repaired_run, (
        "comparison-protocol.json", "independent-outcomes.json", "transfer-outcomes.json",
        "result.json", "evidence-audit.json"))
    training_files = _result_files(training_run, ("protocol.json", "policies.json"))
    ref_protocol = read(ref_files["protocol.json"])
    ref_result = read(ref_files["heldout-result.json"])
    closeout = read(ref_files["closeout.json"])
    training_protocol = read(training_files["protocol.json"])
    comparison_protocol = read(old_files["comparison-protocol.json"])
    old_result = read(old_files["result.json"])
    old_audit = read(old_files["evidence-audit.json"])

    require(ref_protocol.get("schema") == "airborne-selection-v1", "unexpected airborne reference protocol")
    check_hashes(ref_protocol.get("files", {}))
    require(ref_protocol.get("phases") == {"early": -240, "late": 60},
            "airborne reference exposures differ from the retained study")
    require(ref_result.get("protocol_sha256") == digest(ref_files["protocol.json"]),
            "airborne reference result is bound to another protocol")
    require(ref_result.get("table_sha256") == digest(ref_files["heldout-outcomes.json"]),
            "airborne reference result is bound to another outcome table")
    require(ref_result.get("audit", {}).get("passed") is True
            and ref_result["audit"].get("starts") == 144
            and ref_result["audit"].get("archives") == 1296
            and ref_result["audit"].get("neutral_replay_passes") == 3888,
            "airborne reference does not contain the complete audited 144-start matrix")
    require(closeout.get("complete") is True
            and closeout.get("results", {}).get(str(ref_files["heldout-result.json"])) == digest(ref_files["heldout-result.json"]),
            "airborne reference closeout does not bind its heldout result")

    require(training_protocol.get("schema") == "poly-handoff-value-ppo-v1",
            "unexpected repaired-panel source protocol")
    check_hashes(training_protocol.get("sources", {}))
    require(comparison_protocol.get("schema") == "rl-vs-repaired-poly-v1"
            and comparison_protocol.get("earlier_fixed_schedule") == ["time", 0, 0],
            "repaired-panel fixed schedule is not the retained immediate time request")
    check_hashes(comparison_protocol.get("inputs", {}))
    require(old_result.get("complete") is True and old_result.get("starts") == 102
            and old_result.get("sealed_flights") == 816,
            "repaired-panel comparison is incomplete")
    require(old_audit.get("passed") is True and old_audit.get("paired_starts") == 102
            and old_audit.get("verified_archive_hashes") == 816
            and old_audit.get("neutral_replay_passes") == 2448
            and old_audit.get("result_sha256") == digest(old_files["result.json"]),
            "repaired-panel evidence audit is incomplete or stale")
    require(training_files["policies.json"] == regular_file(ref_protocol["weights"]),
            "retained airborne pass does not use the original six-policy checkpoint")
    policy_arms = ref_protocol.get("policy_arms")
    require(isinstance(policy_arms, list) and len(policy_arms) == 6
            and len(set(policy_arms)) == 6
            and set(policy_arms) == {"sequential-419", "sequential-773", "sequential-947",
                                    "single-419", "single-773", "single-947"},
            "retained airborne checkpoint does not contain the six expected policies")
    require(ref_protocol.get("files", {}).get(str(training_files["policies.json"]))
            == digest(training_files["policies.json"]), "original policy checkpoint hash changed")
    require(ref_result.get("arms") == ["direct", "time", "lateral", *policy_arms],
            "retained heldout arm order differs from the nine-arm comparison")
    require(set(comparison_protocol.get("strategies", []))
            == {"direct", "fixed", *policy_arms}, "repaired-panel baseline does not contain its eight arms")

    reference_cells = ref_protocol.get("cohorts", {}).get("heldout")
    panel_cells = [*training_protocol.get("cohorts", {}).get("independent", []),
                   *training_protocol.get("cohorts", {}).get("transfer", [])]
    require(isinstance(reference_cells, list) and len(reference_cells) == 72,
            "retained airborne panel must contain 72 original heldout arcs")
    require(len(panel_cells) == 34 and len({cell["origin"] for cell in panel_cells}) == 34,
            "repaired-panel input must contain its 34 original arcs")

    reference_phases = list(ref_protocol["phases"])
    panel_deltas = training_protocol["phase_ticks_relative_to_nominal_anchor"]
    panel_phases = list(REPAIRED_PHASES)
    require(panel_deltas == {"early": -240, "near": -60, "late": 60},
            "repaired-panel exposure clocks differ from the original three-offset study")
    for cell in reference_cells:
        regular_file(cell["path"])
        require(digest(cell["path"]) == cell["sha256"], f"heldout scenario changed: {cell['path']}")
    for cell in panel_cells:
        regular_file(cell["path"])
        require(digest(cell["path"]) == cell["sha256"], f"repaired-panel scenario changed: {cell['path']}")
        for phase in panel_phases:
            require(offset_for(cell, phase) == stage_offset(cell, phase, panel_deltas),
                    f"repaired-panel exposure clock changed for {cell['origin']} {phase}")

    identity_path = regular_file(identity)
    runtime_path = regular_file(runtime)
    native = Executor(runtime_path)
    identity_doc = read(identity_path)
    require(set(identity_doc) >= IDENTITY_FIELDS
            and identity_doc["native_sha256"] == digest(runtime_path)
            and identity_doc["schema_version"] == native.identity["schema_version"]
            and identity_doc["executable_sha256"] == native.identity["executable_sha256"]
            and identity_doc["source_files"] == native.identity["source_files"],
            "candidate runtime identity receipt does not match the live native module")

    code_source = Path(__file__).resolve().parent
    return dict(reference_files=ref_files, repaired_files=old_files, training_files=training_files,
                reference_protocol=ref_protocol, training_protocol=training_protocol,
                comparison_protocol=comparison_protocol, panel_cells=panel_cells,
                panel_deltas=panel_deltas, reference_cells=reference_cells,
                reference_deltas=ref_protocol["phases"], policy_arms=policy_arms,
                reference_arms=ref_result["arms"], native_identity=native.identity,
                code_source=code_source, weights=training_files["policies.json"])


def _source_snapshot(source, destination):
    destination.mkdir()
    copied = []
    for path in sorted(source.glob("*.py")):
        if path.name.startswith("test_"):
            continue
        target = destination / path.name
        shutil.copyfile(path, target)
        copied.append(target)
    require("airborne_repair_check.py" in {path.name for path in copied},
            "frozen runner source was not copied")
    return copied


def declare(args):
    out = Path(args.output).resolve()
    require(not out.exists(), f"create-only output path already exists: {out}")
    runtime = Path(args.runtime).resolve(strict=True)
    identity = Path(args.identity).resolve(strict=True) if args.identity else runtime.parent.parent / "runtime-source-identity.json"
    inputs = _reference_inputs(args.reference_run.resolve(strict=True), args.repaired_run.resolve(strict=True),
                              args.training_run.resolve(strict=True), runtime, identity)
    require(WITNESS_ORIGIN in {cell["origin"] for cell in inputs["reference_cells"]},
            f"required witness origin is absent: {WITNESS_ORIGIN}")

    out.mkdir(parents=False)
    source = _source_snapshot(inputs["code_source"], out / "source")
    bound = [runtime, identity, inputs["weights"], *source,
             *inputs["reference_files"].values(), *inputs["repaired_files"].values(),
             *inputs["training_files"].values()]
    bound.extend(Path(path) for path in inputs["reference_protocol"]["files"])
    bound.extend(Path(path) for path in inputs["training_protocol"]["sources"])
    bound.extend(Path(path) for path in inputs["comparison_protocol"]["inputs"])
    bound.extend(Path(cell["path"]) for cell in (*inputs["reference_cells"], *inputs["panel_cells"]))
    file_map = bindings(dict.fromkeys(Path(path).resolve(strict=True) for path in bound))
    protocol = dict(
        schema="airborne-repair-comparison-v1",
        runtime=str(runtime),
        candidate=dict(runtime=str(runtime), runtime_sha256=digest(runtime), identity=str(identity),
                       identity_sha256=digest(identity), source_files=inputs["native_identity"]["source_files"]),
        reference_study=dict(root=str(args.reference_run.resolve()), protocol=str(inputs["reference_files"]["protocol.json"]),
                             outcomes=str(inputs["reference_files"]["heldout-outcomes.json"]),
                             result=str(inputs["reference_files"]["heldout-result.json"]),
                             closeout=str(inputs["reference_files"]["closeout.json"]),
                             protocol_sha256=digest(inputs["reference_files"]["protocol.json"]),
                             outcomes_sha256=digest(inputs["reference_files"]["heldout-outcomes.json"])),
        repaired_study=dict(root=str(args.repaired_run.resolve()),
                            comparison_protocol=str(inputs["repaired_files"]["comparison-protocol.json"]),
                            independent_outcomes=str(inputs["repaired_files"]["independent-outcomes.json"]),
                            transfer_outcomes=str(inputs["repaired_files"]["transfer-outcomes.json"]),
                            protocol=str(inputs["training_files"]["protocol.json"]),
                            policies=str(inputs["training_files"]["policies.json"]),
                            fixed_schedule=inputs["comparison_protocol"]["earlier_fixed_schedule"],
                            candidate_arm_for_fixed="time"),
        files=file_map,
        source_directory=str(out / "source"),
        runner=str(out / "source" / "airborne_repair_check.py"),
        capture_bindings=[str(path.resolve(strict=True)) for path in source],
        capture_identity=str(identity),
        weights=str(inputs["weights"]),
        witness_origin=WITNESS_ORIGIN,
        cohorts=dict(heldout=inputs["reference_cells"], repaired_panel=inputs["panel_cells"]),
        exposures=dict(heldout=inputs["reference_deltas"], repaired_panel=inputs["panel_deltas"]),
        arms=dict(heldout=inputs["reference_arms"], repaired_panel=["direct", "time", *inputs["policy_arms"]],
                  repaired_reference_mapping={"direct": "direct", "fixed": "time",
                                              **{arm: arm for arm in inputs["policy_arms"]}}),
        budget=dict(witness_starts=2, witness_seals=18, heldout_starts=144, heldout_seals=1296,
                    repaired_panel_starts=102, repaired_panel_seals=816, neutral_replays_per_seal=3),
    )
    write_once(out / "protocol.json", protocol)
    protocol["protocol_sha256"] = digest(out / "protocol.json")
    print(f"Declared {out}/protocol.json  {protocol['protocol_sha256']}", flush=True)


def _semantic_trace(steps):
    return [{field: step.get(field) for field in TRANSITION_STATE} for step in steps]


def _program_trace(steps):
    """Keep execution decisions and extra native guard metadata verbatim."""
    return [{key: value for key, value in step.items() if key not in NON_PROGRAM_FIELDS}
            for step in steps]


def compare_rows(candidate_rows, reference_rows, arm_pairs, *, stage):
    losses, gains, differences = [], [], []
    counts = {candidate: dict(reference_successes=0, candidate_successes=0,
                              command_tapes_identical=0, command_tapes_different=0,
                              decision_traces_identical=0, decision_traces_different=0,
                              transition_metadata_changed=0)
              for _reference, candidate in arm_pairs}
    require(set(candidate_rows) == set(reference_rows), f"{stage} comparison start keys differ")
    for key in sorted(candidate_rows):
        current_row, old_row = candidate_rows[key], reference_rows[key]
        require(current_row["offset"] == old_row["offset"], f"{stage} original clock differs at {key}")
        for reference_arm, candidate_arm in arm_pairs:
            current = current_row["strategies"][candidate_arm]
            old = old_row["strategies"][reference_arm]
            _validate_record(current, f"candidate {stage} {key} {candidate_arm}")
            old_outcome, current_outcome = old["outcome"], current["outcome"]
            counts[candidate_arm]["reference_successes"] += old_outcome["landed"]
            counts[candidate_arm]["candidate_successes"] += current_outcome["landed"]
            descriptor = dict(stage=stage, origin=key[0], family=current_row["family"], phase=key[1],
                              offset=current_row["offset"], reference_arm=reference_arm,
                              candidate_arm=candidate_arm)
            if old_outcome["landed"] and not current_outcome["landed"]:
                losses.append(dict(descriptor, reference_landing=True,
                                   candidate_outcome=current_outcome.get("outcome"),
                                   candidate_mission=current_outcome.get("mission"),
                                   candidate_stop=current_outcome.get("stop")))
            elif not old_outcome["landed"] and current_outcome["landed"]:
                gains.append(dict(descriptor, candidate_landing=True))
            old_tape = old_outcome["commands_sha256"]
            current_tape = current_outcome["commands_sha256"]
            tape_equal = old_tape == current_tape
            old_trace, current_trace = _semantic_trace(old["steps"]), _semantic_trace(current["steps"])
            trace_equal = old_trace == current_trace
            metadata_equal = _program_trace(old["steps"]) == _program_trace(current["steps"])
            counts[candidate_arm]["command_tapes_identical" if tape_equal else "command_tapes_different"] += 1
            counts[candidate_arm]["decision_traces_identical" if trace_equal else "decision_traces_different"] += 1
            if not metadata_equal:
                counts[candidate_arm]["transition_metadata_changed"] += 1
            if not tape_equal or not trace_equal or not metadata_equal:
                differences.append(dict(
                    descriptor,
                    command_tape_identical=tape_equal,
                    reference_commands_sha256=old_tape,
                    candidate_commands_sha256=current_tape,
                    decision_trace_identical=trace_equal,
                    transition_metadata_identical=metadata_equal,
                    reference_program=_program_trace(old["steps"]),
                    candidate_program=_program_trace(current["steps"]),
                    outcomes=dict(reference=dict(landed=old_outcome["landed"],
                                                 physical=old_outcome.get("outcome"),
                                                 mission=old_outcome.get("mission"),
                                                 fuel_kg=old_outcome.get("fuel_kg"),
                                                 flight_time_s=old_outcome.get("flight_time_s"),
                                                 work=old_outcome.get("work")),
                                  candidate=dict(landed=current_outcome["landed"],
                                                 physical=current_outcome.get("outcome"),
                                                 mission=current_outcome.get("mission"),
                                                 fuel_kg=current_outcome.get("fuel_kg"),
                                                 flight_time_s=current_outcome.get("flight_time_s"),
                                                 work=current_outcome.get("work")))))
    return dict(stage=stage, passed_no_prior_success_losses=not losses,
                reference_successes=sum(value["reference_successes"] for value in counts.values()),
                candidate_successes=sum(value["candidate_successes"] for value in counts.values()),
                lost_prior_successes=losses, gained_successes=gains, by_arm=counts,
                nonidentical_program_count=sum(not item["command_tape_identical"]
                                               or not item["decision_trace_identical"] for item in differences),
                changed_transition_metadata_count=sum(not item["transition_metadata_identical"]
                                                      for item in differences),
                difference_rows=len(differences)), differences


def _historical_rows(protocol, stage):
    if stage in ("witness", "heldout"):
        reference = read(protocol["reference_study"]["outcomes"])
        cells = protocol["cohorts"]["heldout"]
        phases = list(protocol["exposures"]["heldout"])
        row_index = _verified_rows(reference["rows"], protocol["arms"]["heldout"], phases,
                                   cells, label="retained airborne matrix")
        for cell in cells:
            for phase in phases:
                require(row_index[(cell["origin"], phase)]["offset"]
                        == stage_offset(cell, phase, protocol["exposures"]["heldout"]),
                        f"retained airborne exposure changed for {cell['origin']} {phase}")
        require(all(sum(row["strategies"][arm]["outcome"]["landed"] for row in row_index.values()) == 143
                    for arm in protocol["arms"]["heldout"]),
                "heldout reference landing counts differ from its result")
        if stage == "witness":
            origin = protocol["witness_origin"]
            witness = {key: row for key, row in row_index.items() if key[0] == origin}
            require(set(witness) == {(origin, "early"), (origin, "late")}
                    and all(witness[(origin, "early")]["strategies"][arm]["outcome"]["landed"]
                            for arm in protocol["arms"]["heldout"])
                    and all(not witness[(origin, "late")]["strategies"][arm]["outcome"]["landed"]
                            for arm in protocol["arms"]["heldout"]),
                    "required witness no longer contains nine early landings and nine late failures")
            cells = [cell for cell in cells if cell["origin"] == origin]
            row_index = witness
        arms = [(arm, arm) for arm in protocol["arms"]["heldout"]]
        return cells, phases, list(protocol["arms"]["heldout"]), row_index, arms

    old = protocol["repaired_study"]
    training = read(old["protocol"])
    aliases = protocol["arms"]["repaired_reference_mapping"]
    prior_arms = list(aliases)
    repaired_rows = {}
    for name, cohort in (("independent_outcomes", "independent"), ("transfer_outcomes", "transfer")):
        table = read(old[name])
        phases = list(REPAIRED_PHASES)
        local = _verified_rows(table["rows"], prior_arms,
                               phases,
                               training["cohorts"][cohort], label=f"repaired {cohort} matrix")
        for cell in training["cohorts"][cohort]:
            for phase in phases:
                require(local[(cell["origin"], phase)]["offset"]
                        == offset_for(cell, phase)
                        == stage_offset(cell, phase, protocol["exposures"]["repaired_panel"]),
                        f"repaired-panel exposure changed for {cell['origin']} {phase}")
                fixed_steps = local[(cell["origin"], phase)]["strategies"]["fixed"]["steps"]
                require(len(fixed_steps) == 2 and fixed_steps[0]["action"] == "time"
                        and fixed_steps[0]["tick"] == local[(cell["origin"], phase)]["offset"]
                        and fixed_steps[1]["action"] == "direct",
                        "repaired-panel fixed arm differs from its frozen immediate-time schedule")
        repaired_rows.update(local)
    require(len(repaired_rows) == 102
            and all(row["strategies"][arm]["outcome"]["landed"]
                    for row in repaired_rows.values() for arm in prior_arms),
            "repaired-panel reference must preserve all 102 target successes for all eight arms")
    arm_pairs = [(arm, alias) for arm, alias in aliases.items()]
    candidate_arms = [candidate for _reference, candidate in arm_pairs]
    require(candidate_arms == protocol["arms"]["repaired_panel"],
            "repaired-panel candidate arm mapping differs from the declaration")
    return (protocol["cohorts"]["repaired_panel"], list(REPAIRED_PHASES),
            candidate_arms, repaired_rows, arm_pairs)


def _stage_inputs(out, protocol, stage):
    cells, phases, arms, reference_rows, arm_pairs = _historical_rows(protocol, stage)
    if stage == "witness":
        stage_name = "witness"
    elif stage == "heldout":
        stage_name = "heldout"
    else:
        stage_name = "repaired-panel"
    return cells, phases, arms, reference_rows, arm_pairs, stage_name


def _witness_gate(candidate_rows, reference_rows, arm_pairs, origin):
    expected = {(WITNESS_ORIGIN, "early"), (WITNESS_ORIGIN, "late")}
    if origin != WITNESS_ORIGIN or set(candidate_rows) != expected or set(reference_rows) != expected:
        return dict(passed=False, witness_origin=origin, expected_origin=WITNESS_ORIGIN,
                    starts=len(candidate_rows), expected_starts=2, reason="wrong witness or exposure set")
    rescues, candidate_landings, prior_early, prior_late = [], 0, 0, 0
    for old_arm, candidate_arm in arm_pairs:
        early = candidate_rows[(origin, "early")]["strategies"][candidate_arm]
        late = candidate_rows[(origin, "late")]["strategies"][candidate_arm]
        old_early = reference_rows[(origin, "early")]["strategies"][old_arm]
        old_late = reference_rows[(origin, "late")]["strategies"][old_arm]
        early_landed, late_landed = early["outcome"]["landed"], late["outcome"]["landed"]
        candidate_landings += early_landed + late_landed
        prior_early += old_early["outcome"]["landed"]
        prior_late += old_late["outcome"]["landed"]
        if not old_late["outcome"]["landed"] and late_landed:
            rescues.append(candidate_arm)
    passed = (len(arm_pairs) == 9 and candidate_landings == 18
              and prior_early == 9 and prior_late == 0 and len(rescues) == 9)
    return dict(passed=passed, witness_origin=origin, starts=2, arms=len(arm_pairs),
                candidate_target_landings=candidate_landings, expected_target_landings=18,
                prior_early_target_landings=prior_early, prior_late_target_landings=prior_late,
                late_failures_rescued=rescues, expected_late_rescues=9)


def _audited_witness_gate(candidate_rows, reference_rows, arm_pairs, origin, audit):
    gate = _witness_gate(candidate_rows, reference_rows, arm_pairs, origin)
    gate.update(native_verified_target_landings=audit.get("target_landings"),
                native_archives=audit.get("archives"),
                native_neutral_replay_passes=audit.get("neutral_replay_passes"))
    gate["passed"] = (gate["passed"] and audit.get("passed") is True
                      and audit.get("starts") == 2 and audit.get("strategies") == 9
                      and audit.get("archives") == 18 and audit.get("target_landings") == 18
                      and audit.get("neutral_replay_passes") == 54)
    return gate


def _stage_passed(audit, preservation, witness_passed):
    # audit_stage checks exact start and arm membership before counting landings.
    return (witness_passed and preservation["passed_no_prior_success_losses"]
            and audit["passed"] and 0 < audit["archives"] == audit["target_landings"])


def _witness_receipts(rows):
    receipts = []
    for row in rows:
        for arm, record in sorted(row["strategies"].items()):
            proof = record["proof"]
            receipts.append(dict(origin=row["origin"], phase=row["phase"], arm=arm,
                                 archive_sha256=proof["archive_sha256"],
                                 capture_sha256=proof["capture_sha256"],
                                 decisions_sha256=proof["decisions_sha256"],
                                 verified_target_landing=proof["verified_target_landing"]))
    return sorted(receipts, key=lambda item: (item["origin"], item["phase"], item["arm"]))


def _write_witness_decision(out, protocol, protocol_sha256, result, table_path):
    table = read(table_path)
    receipts = _witness_receipts(table["rows"])
    gate = result["witness_gate"]
    passed = (result["complete"] is True and gate.get("passed") is True
              and result["preservation"].get("passed_no_prior_success_losses") is True)
    decision = dict(schema="airborne-repair-witness-decision-v1", protocol_sha256=protocol_sha256,
                    witness_result_sha256=digest(out / "witness-result.json"),
                    outcomes_sha256=digest(table_path),
                    program_differences_sha256=result["program_differences_sha256"],
                    witness_origin=protocol["witness_origin"], gate=gate,
                    preservation=result["preservation"], receipt_hashes=receipts, passed=passed)
    write_once(out / "witness-decision.json", decision)
    return passed


def _validate_witness_decision(out, protocol, protocol_sha256):
    result_path, table_path = out / "witness-result.json", out / "witness-outcomes.json"
    decision_path = out / "witness-decision.json"
    require(result_path.is_file() and table_path.is_file() and decision_path.is_file(),
            "the sealed both-exposure, all-arm witness decision is required before broader panels")
    result, table, decision = read(result_path), read(table_path), read(decision_path)
    require(result.get("protocol_sha256") == protocol_sha256
            and result.get("complete") is True
            and decision.get("protocol_sha256") == protocol_sha256
            and decision.get("witness_result_sha256") == digest(result_path)
            and decision.get("outcomes_sha256") == digest(table_path)
            and decision.get("program_differences_sha256") == result.get("program_differences_sha256")
            and decision.get("receipt_hashes") == _witness_receipts(table["rows"])
            and decision.get("passed") is True,
            "the persisted witness decision is stale or failed")
    require(decision.get("gate", {}).get("passed") is True
            and decision.get("preservation", {}).get("passed_no_prior_success_losses") is True,
            "witness retention and rescue gates must both pass")
    return True


def run_stage(out, protocol_sha256, stage, workers):
    protocol_path = out / "protocol.json"
    require(digest(protocol_path) == protocol_sha256, "protocol digest differs from declaration")
    protocol = read(protocol_path)
    require(protocol.get("schema") == "airborne-repair-comparison-v1", "unexpected repair comparison protocol")
    require(protocol.get("runtime") == protocol.get("candidate", {}).get("runtime"),
            "top-level candidate runtime differs from its identity record")
    require(Path(__file__).resolve() == Path(protocol["runner"]),
            "execute the frozen study source recorded in protocol.json")
    check_hashes(protocol["files"])
    require(stage in {"witness", "heldout", "repaired-panel"}, f"unknown stage {stage}")
    if stage == "heldout":
        require(verify_stage(out, protocol_sha256, "witness").get("verified") is True,
                "the sealed witness and its archive proofs must verify before broad flights")
    elif stage == "repaired-panel":
        require(verify_stage(out, protocol_sha256, "heldout").get("verified") is True,
                "the complete nine-arm heldout matrix must pass preservation before the repaired panel")
    cells, phases, arms, reference_rows, arm_pairs, output_name = _stage_inputs(out, protocol, stage)
    runtime, weights = Path(protocol["candidate"]["runtime"]), Path(protocol["weights"])
    ex = Executor(runtime)
    require(ex.identity["source_files"] == protocol["candidate"]["source_files"],
            "live candidate native source identity differs from the declaration")
    bound_paths = [Path(path) for path in protocol["capture_bindings"]]
    bound_paths.extend((Path(protocol["capture_identity"]), weights, protocol_path))
    rows_dir, captures_dir = out / f"{output_name}-rows", out / f"{output_name}-captures"
    rows = collect(rows_dir, captures_dir, cells, phases, arms, runtime, weights, bound_paths, workers)
    audit = audit_stage(rows, cells, phases, arms, captures_dir,
                        required_bindings=bindings([*bound_paths, runtime]),
                        phase_ticks=protocol["exposures"]["repaired_panel" if stage == "repaired-panel" else "heldout"])
    candidate_index = {(row["origin"], row["phase"]): row for row in rows}
    require(len(candidate_index) == len(rows), f"{stage} candidate rows contain duplicate starts")
    preservation, differences = compare_rows(candidate_index, reference_rows, arm_pairs, stage=stage)
    witness_gate = (_audited_witness_gate(candidate_index, reference_rows, arm_pairs,
                                          protocol["witness_origin"], audit)
                    if stage == "witness" else None)
    table_path = out / f"{output_name}-outcomes.json"
    diff_path = out / f"{output_name}-program-differences.json"
    write_once(table_path, dict(schema="airborne-repair-outcomes-v1", protocol_sha256=protocol_sha256,
                                candidate_runtime=protocol["candidate"], rows=rows))
    write_once(diff_path, dict(schema="airborne-repair-program-differences-v1",
                               protocol_sha256=protocol_sha256, stage=stage, rows=differences))
    witness_passed = (witness_gate["passed"] if stage == "witness"
                      else _validate_witness_decision(out, protocol, protocol_sha256))
    complete = _stage_passed(audit, preservation, witness_passed)
    result = dict(schema="airborne-repair-stage-result-v1", stage=stage,
                  protocol_sha256=protocol_sha256, complete=complete, audit=audit,
                  outcomes_sha256=digest(table_path), program_differences_sha256=digest(diff_path),
                  preservation=preservation, witness_gate=witness_gate)
    write_once(out / f"{output_name}-result.json", result)
    if stage == "witness":
        _write_witness_decision(out, protocol, protocol_sha256, result, table_path)
    check_hashes(protocol["files"])
    print(json.dumps(result, sort_keys=True), flush=True)
    _maybe_close(out, protocol_sha256)
    require(complete, f"{stage} requires prior-success retention, a passing witness, and a verified "
                      f"target landing for every archive ({audit['target_landings']}/{audit['archives']} landed)")


def _maybe_close(out, protocol_sha256):
    paths = [out / "witness-result.json", out / "heldout-result.json", out / "repaired-panel-result.json"]
    if not all(path.is_file() for path in paths):
        return
    results = {str(path): digest(path) for path in paths}
    values = [read(path) for path in paths]
    witness = read(out / "witness-result.json")
    decision = read(out / "witness-decision.json")
    preservation_passed = all(value["preservation"]["passed_no_prior_success_losses"]
                              for value in values)
    witness_passed = witness.get("complete") is True and decision.get("passed") is True
    closeout = dict(schema="airborne-repair-closeout-v1", protocol_sha256=protocol_sha256,
                    complete=preservation_passed and witness_passed
                    and all(result.get("complete") is True for result in values),
                    results=results, witness_decision_sha256=digest(out / "witness-decision.json"),
                    witness_gate_passed=witness_passed,
                    preserves_all_prior_target_successes=preservation_passed)
    write_once(out / "closeout.json", closeout)


def verify_stage(out, protocol_sha256, stage):
    protocol_path = out / "protocol.json"
    require(digest(protocol_path) == protocol_sha256, "protocol digest differs from declaration")
    protocol = read(protocol_path)
    check_hashes(protocol["files"])
    require(protocol.get("runtime") == protocol.get("candidate", {}).get("runtime"),
            "top-level candidate runtime differs from its identity record")
    if stage == "heldout":
        require(verify_stage(out, protocol_sha256, "witness").get("verified") is True,
                "the sealed witness and its archive proofs must verify")
    elif stage == "repaired-panel":
        require(verify_stage(out, protocol_sha256, "heldout").get("verified") is True,
                "the complete nine-arm heldout matrix must pass preservation")
    cells, phases, arms, reference_rows, arm_pairs, output_name = _stage_inputs(out, protocol, stage)
    table_path, diff_path = out / f"{output_name}-outcomes.json", out / f"{output_name}-program-differences.json"
    result_path = out / f"{output_name}-result.json"
    rows_file, diffs_file, result = read(table_path), read(diff_path), read(result_path)
    require(rows_file.get("protocol_sha256") == protocol_sha256
            and rows_file.get("schema") == "airborne-repair-outcomes-v1"
            and rows_file.get("candidate_runtime") == protocol["candidate"]
            and result.get("protocol_sha256") == protocol_sha256
            and result.get("stage") == stage
            and result.get("outcomes_sha256") == digest(table_path)
            and result.get("program_differences_sha256") == digest(diff_path),
            f"{stage} result does not bind its outcome and difference files")
    rows = rows_file.get("rows")
    require(isinstance(rows, list), f"{stage} outcome table has no rows")
    captures = out / f"{output_name}-captures"
    capture_bindings = [*(Path(path) for path in protocol["capture_bindings"]),
                        Path(protocol["capture_identity"]), Path(protocol["weights"]), protocol_path,
                        Path(protocol["candidate"]["runtime"])]
    audit = audit_stage(rows, cells, phases, arms, captures,
                        required_bindings=bindings(capture_bindings),
                        phase_ticks=protocol["exposures"]["repaired_panel" if stage == "repaired-panel" else "heldout"])
    candidate_index = {(row["origin"], row["phase"]): row for row in rows}
    preservation, differences = compare_rows(candidate_index, reference_rows, arm_pairs, stage=stage)
    witness_gate = (_audited_witness_gate(candidate_index, reference_rows, arm_pairs,
                                          protocol["witness_origin"], audit)
                    if stage == "witness" else None)
    witness_passed = _validate_witness_decision(out, protocol, protocol_sha256)
    require(_stage_passed(audit, preservation, witness_passed),
            f"{stage} no longer satisfies the retention, witness and full-panel landing requirements")
    require(diffs_file.get("rows") == differences and result.get("preservation") == preservation
            and result.get("audit") == audit and result.get("witness_gate") == witness_gate
            and result.get("complete") is True,
            f"{stage} comparison or existing archive audit no longer matches saved receipts")
    return dict(stage=stage, verified=True, audit=audit, preservation=preservation)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    declare_parser = commands.add_parser("declare", help="freeze inputs and the current Python experiment source")
    declare_parser.add_argument("--output", type=Path, required=True)
    declare_parser.add_argument("--runtime", type=Path, required=True)
    declare_parser.add_argument("--identity", type=Path)
    declare_parser.add_argument("--reference-run", type=Path, default=DEFAULT_REFERENCE)
    declare_parser.add_argument("--repaired-run", type=Path, default=DEFAULT_REPAIRED)
    declare_parser.add_argument("--training-run", type=Path, default=DEFAULT_TRAINING)

    for command in ("run", "verify"):
        sub = commands.add_parser(command)
        sub.add_argument("--output", type=Path, required=True)
        sub.add_argument("--protocol-sha256", required=True)
        sub.add_argument("--stage", choices=("witness", "heldout", "repaired-panel"), required=True)
        if command == "run":
            sub.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    if args.command == "declare":
        declare(args)
    else:
        out = args.output.resolve(strict=True)
        require(args.stage in {"witness", "heldout", "repaired-panel"}, "invalid stage")
        if args.command == "run":
            require(type(args.workers) is int and args.workers > 0, "positive --workers required")
            with (out / "execution.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                run_stage(out, args.protocol_sha256, args.stage, args.workers)
        else:
            print(json.dumps(verify_stage(out, args.protocol_sha256, args.stage), sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
