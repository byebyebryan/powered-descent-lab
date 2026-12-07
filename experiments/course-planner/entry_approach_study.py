"""Run the sealed one-shot terminal approach comparison in the game simulator."""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
from statistics import mean
from time import monotonic

import entry_approach_policy as policy
import live_handoff_study as live
from terminal_centering_study import outcome_metrics
from terminal_handoff_audit import command_hash, episode, read
from terminal_handoff_study import digest, write

FROZEN_SEED = 419
LIVE = {**live.LIVE, "settled_centering_live": True}
STOCK = {"arm": "terminal", "branch_tick": 0}
SETTLED_STOCK = {**STOCK, "settled_centering_live": True}
FINAL = ("selected", "fixed", "raw", "ordinary", "common_stock")
QUALIFICATION_CASES = (
    "settled-centering-apex-shifted-000",
    "settled-centering-contact-nominal-001",
)
CONTRACT = {
    "seed": FROZEN_SEED, "menu": policy.MENU, "features": policy.FEATURES,
    "fuel_units_kg": policy.FUEL_UNITS, "time_unit_s": policy.TIME_UNIT,
    "center_error_unit_m": policy.ERROR_UNIT, "min_leaf": policy.MIN_LEAF,
    "min_cost_saving": policy.MIN_SAVING, "min_rescues": policy.MIN_RESCUES,
    "min_fresh_contributors": policy.MIN_FRESH_CONTRIBUTORS,
    "oracle_margin": policy.ORACLE_MARGIN, "oracle_wins_per_action": policy.ORACLE_WINS_PER_ACTION,
    "cost_tolerance": policy.COST_TOLERANCE, "scope_clearance_m": policy.MIN_FOOT_CLEARANCE,
    "ordinary_bands": live.THRESHOLDS,
    "centering_clearance_m": 24, "late_suppression_clearance_m": 8,
    "fresh_arms": FINAL,
}
ACTOR = None


class ApproachPilot:
    def __init__(self, actor, selector):
        self.actor = actor
        self.selector = selector
        self.initial = None
        self.target = None
        self.disarmed_tick = None
        self.eligible = 0
        self.changes = []

    def act(self, obs):
        tick = obs["physics_step"]
        if self.initial is None:
            assert tick == 0
            self.initial = obs
            self.target = policy.choose(self.selector, policy.features(obs))
            assert self.target in policy.MENU
        request = self.actor.act(obs)
        descending = obs["velocity_mps"]["y"] < 0
        if descending and obs["touchdown_clearance_m"] <= policy.MIN_FOOT_CLEARANCE:
            if self.disarmed_tick is None:
                self.disarmed_tick = tick
        if self.disarmed_tick is not None or not descending or request is None or request[1] >= 0:
            return request
        self.eligible += 1
        if self.target == "identity":
            return request
        updated = [request[0], -float(self.target)]
        if updated != request:
            self.changes.append({"tick": tick, "raw": request, "emitted": updated})
        return updated


def file_receipt(path):
    return {"path": str(path), "sha256": digest(path)}


def object_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def inputs_for(course, binary):
    inputs = live.inputs_for(course, binary)
    inputs["sources"].update({
        str(path.resolve()): digest(path)
        for path in (Path(__file__), Path(policy.__file__), Path(__file__).with_name("terminal_centering_study.py"))
    })
    inputs["models"] = {str(FROZEN_SEED): inputs["models"][str(FROZEN_SEED)]}
    return inputs


def check_host(document, spec):
    trace = document["trace"]
    execution = document["evaluation"]["execution"]
    e = episode(document)
    assert document["evaluation"]["integrity_passed"]
    assert document["evaluation"]["replay"]["complete_episode_verified"]
    assert e["failure"] is None
    assert e["stop"] in ("mission_terminal", "scenario_horizon_reached")
    assert e["final_state"]["physical_outcome"] == e["run"]["manifest"]["physical_outcome"]
    assert e["final_state"]["mission_outcome"] == e["run"]["manifest"]["mission_outcome"]
    assert e["final_state"]["end_reason"] == e["run"]["manifest"]["end_reason"]
    assert document["command_sha256"] == command_hash(e["run"]["actions"])
    start = live.first_window(trace) if spec.get("live") else 0
    assert start == live.boundary_tick(document)
    for row, action, update in zip(trace, e["run"]["actions"], execution["controller_updates"], strict=True):
        assert row["command"] == action["command"] == update["frame"]["command"]
        assert row["tick"] == action["physics_step"] == update["physics_step"]
        if start is not None and row["tick"] >= start:
            assert row["owner"] == "terminal_pdg" and row["request"] is None
        else:
            assert row["owner"] == ("coast" if row["request"] is None else "tracker")
    bound = document["handoff"]["boundary"]
    if start is not None:
        assert bound["observation"] == trace[start // 2]["obs"]
        assert bound["prefix_command_sha256"] == command_hash(e["run"]["actions"][:start // 2])
    b24, b8 = None, None
    if spec.get("settled_centering_live") and start is not None:
        for row in trace[::30]:
            obs = row["obs"]
            if row["tick"] <= start or obs["velocity_mps"]["y"] >= 0:
                continue
            clearance = obs["touchdown_clearance_m"]
            if b24 is None and 0 < clearance <= 24:
                b24 = row["tick"]
            if b24 is not None and 0 < clearance <= 8:
                b8 = row["tick"]
                break
    late = document.get("late_braking")
    settled = document.get("settled_centering")
    if b24 is None:
        assert late is None and settled is None
    else:
        assert late["spec"] == {"branch_tick": b24, "mode": "settled_centering"}
        assert late["boundary"]["observation"] == trace[b24 // 2]["obs"]
        assert settled["late_suppression_tick"] == b8
    result = outcome_metrics(document)
    assert result["verified_target_landing"] == document["evaluation"]["verified_target_landing"]
    if result["verified_target_landing"]:
        assert result["center_error_basis"] == "touchdown_center_offset_m"
    entering = bound["observation"] if bound is not None else None
    return {
        **result, "command_sha256": document["command_sha256"], "native_tick": start,
        "centering_tick": b24, "suppression_tick": b8,
        "entry_vy_mps": entering["velocity_mps"]["y"] if entering is not None else None,
        "entry_clearance_m": entering["touchdown_clearance_m"] if entering is not None else None,
        "entry_fuel_used_kg": trace[0]["obs"]["fuel_kg"] - entering["fuel_kg"] if entering is not None else None,
        "entry_prefix_sha256": bound["prefix_command_sha256"] if bound is not None else document["command_sha256"],
    }


def qualify(course, binary, output, previous):
    inputs = inputs_for(course, binary)
    output.mkdir()
    prior = previous / "fresh"
    summary = read(prior / "summary.json")
    roster = {row["id"]: row for row in read(previous / "fresh-roster/manifest.json")["cases"]}
    entries = []
    for ident in QUALIFICATION_CASES:
        scenario = previous / "fresh-roster" / roster[ident]["scenario"]
        for owner, old_arm, spec in (
            ("live", "centering", LIVE), ("stock", "centering", SETTLED_STOCK),
            ("stock", "ordinary", STOCK),
        ):
            old_path = prior / "results" / ident / owner / old_arm / "capture.json"
            old_summary, = (item for item in summary["results"] if item["id"] == ident and item["history"] == owner)
            assert digest(old_path) == old_summary["arms"][old_arm]["capture_sha256"]
            retained = read(old_path)
            requests = iter(retained["trace"][::30])
            class RetainedActor:
                def act(self, observation):
                    row = next(requests)
                    assert observation == row["obs"]
                    return row["request"]

            destination = output / ident / owner / old_arm
            document = live.fly(
                binary, inputs, scenario, roster[ident]["sha256"], spec,
                RetainedActor() if owner == "live" else None, destination,
            )
            check_host(document, spec)
            for key in ("scenario", "trace", "command_sha256", "proof", "late_braking", "settled_centering"):
                assert document.get(key) == retained.get(key), (ident, owner, old_arm, key)
            assert document["handoff"]["boundary"] == retained["handoff"]["boundary"]
            assert episode(document) == episode(retained)
            frames = lambda d: [row["frame"] for row in d["evaluation"]["execution"]["controller_updates"]]
            assert frames(document) == frames(retained)
            sources = document["evaluation"]["evidence_before"]["source_files"]
            if "native_sources" in inputs:
                assert inputs["native_sources"] == sources
            inputs["native_sources"] = sources
            entries.append({
                "id": ident, "owner": owner, "arm": old_arm, "source": file_receipt(old_path),
                "capture": file_receipt(destination / "capture.json"), "command_sha256": document["command_sha256"],
            })
    write(output / "qualification.json", {"inputs": inputs, "parity": entries})
    print(f"{len(entries)} retained histories exactly qualified", flush=True)


def roster_rows(manifest):
    rows = [
        {**row, "scenario_path": str((manifest.parent / row["scenario"]).resolve())}
        for row in read(manifest)["cases"]
    ]
    counts = Counter((r["split"], r["family"], r["shift"]) for r in rows)
    assert counts == {
        (split, family, shift): count
        for split, count in (("fit", 8), ("validation", 4), ("fresh", 6))
        for family in (("apex", "descending", "contact") if split == "fresh" else ("apex", "descending"))
        for shift in ("nominal", "shifted")
    }, counts
    assert len({row["sha256"] for row in rows}) == len({row["id"] for row in rows}) == 84
    for row in rows:
        assert digest(Path(row["scenario_path"])) == row["sha256"]
    return rows


def worker_init(inputs):
    global ACTOR
    ACTOR = live.load_actors(inputs, {FROZEN_SEED})[FROZEN_SEED]


def flight_job(args):
    binary, inputs, results, row, assignments = args
    scenario = Path(row["scenario_path"])
    arms = {}
    initial = None
    for arm, selector in assignments.items():
        spec = STOCK if arm == "ordinary" else SETTLED_STOCK if arm == "common_stock" else LIVE
        pilot = ApproachPilot(ACTOR.session(True), selector) if selector is not None else None
        output = results / row["id"] / arm
        document = live.fly(binary, inputs, scenario, row["sha256"], spec, pilot, output)
        obs = document["trace"][0]["obs"]
        assert obs["physics_step"] == 0 and (initial is None or obs == initial)
        initial = obs
        result = check_host(document, spec)
        if pilot is not None:
            assert pilot.initial == initial
            result.update({
                "action": pilot.target, "eligible_requests": pilot.eligible,
                "changed_requests": len(pilot.changes), "disarmed_tick": pilot.disarmed_tick,
            })
            write(output / "selection.json", {
                "initial_observation_sha256": object_digest(initial), "features": policy.features(initial),
                "selector": selector, "action": pilot.target, "changes": pilot.changes,
                "disarmed_tick": pilot.disarmed_tick, "eligible_requests": pilot.eligible,
            })
            result["selection"] = file_receipt(output / "selection.json")
        result["capture"] = file_receipt(output / "capture.json")
        result["protocol"] = file_receipt(output / "protocol.jsonl")
        arms[arm] = result
    mediated = [result for result in arms.values() if "action" in result]
    identical = {}
    for arm in mediated:
        same = identical.setdefault(arm["action"], arm["command_sha256"])
        assert arm["command_sha256"] == same
    if row["family"] == "contact":
        assert all(result["changed_requests"] == 0 for result in mediated)
        assert len({result["command_sha256"] for result in mediated}) == 1
    print(f"{row['id']}: {len(arms)} proof-qualified captures", flush=True)
    return {
        "id": row["id"], "family": row["family"], "shift": row["shift"], "split": row["split"],
        "initial_features": policy.features(initial), "initial_observation_sha256": object_digest(initial),
        "arms": arms,
    }


def fly_panel(binary, inputs, output, rows, assignments, workers):
    jobs = [(binary, inputs, output / "flights", row, assignments) for row in rows]
    with ProcessPoolExecutor(max_workers=workers, initializer=worker_init, initargs=(inputs,)) as pool:
        return list(pool.map(flight_job, jobs))


def develop(course, binary, output, qualification, manifest, workers):
    inputs = inputs_for(course, binary)
    qualified = read(qualification)
    assert len(qualified["parity"]) == 6
    inputs["native_sources"] = qualified["inputs"]["native_sources"]
    assert qualified["inputs"] == inputs
    for source in inputs["native_sources"]:
        assert digest(Path(source["path"])) == source["sha256"]
    rows = roster_rows(manifest)
    output.mkdir()
    write(output / "study-seal.json", {
        "inputs": inputs, "roster": file_receipt(manifest), "parents": rows,
        "qualification": file_receipt(qualification), "contract": CONTRACT,
    })
    assignments = {action: {"action": action} for action in policy.MENU}
    start = monotonic()
    results = fly_panel(binary, inputs, output, [row for row in rows if row["split"] != "fresh"], assignments, workers)
    write(output / "development.json", {"results": results, "elapsed_s": monotonic() - start})
    fit_rows = [row for row in results if row["split"] == "fit"]
    validation_rows = [row for row in results if row["split"] == "validation"]
    start_fit = monotonic()
    decision = policy.fit(fit_rows)
    fit_seconds = monotonic() - start_fit
    write(output / "decision.json", {
        **decision, "fit_seconds": fit_seconds, "fit_parents": [row["id"] for row in fit_rows],
        "validation_parents": [row["id"] for row in validation_rows],
        "validation": {key: policy.split_score(validation_rows, decision[key]) for key in ("fixed", "selector")},
        "development": file_receipt(output / "development.json"), "seal": file_receipt(output / "study-seal.json"),
    })


def compare(rows, whose, baseline):
    both, rescues, losses = [], [], []
    for row in rows:
        first, second = (row["arms"][arm] for arm in (whose, baseline))
        if first["verified_target_landing"] and second["verified_target_landing"]:
            both.append((first, second))
        elif first["verified_target_landing"]:
            rescues.append(row["id"])
        elif second["verified_target_landing"]:
            losses.append(row["id"])
    offsets = None
    if both:
        offsets = {
            field: mean(first[field] - second[field] for first, second in both)
            for field in ("fuel_used_kg", "time_s", "absolute_center_error_m")
        }
        mean_baseline = mean(second["fuel_used_kg"] for _, second in both)
        offsets["fuel_fraction"] = offsets["fuel_used_kg"] / mean_baseline if mean_baseline > 0 else None
    bands = live.THRESHOLDS
    return {
        "candidate_landings": len(both) + len(rescues), "baseline_landings": len(both) + len(losses),
        "shared": len(both), "rescues": rescues, "losses": losses, "delta": offsets,
        "competent": (
            len(rescues) >= len(losses) and offsets is not None and offsets["fuel_fraction"] is not None
            and offsets["fuel_fraction"] <= bands["mean_fuel_fraction"]
            and offsets["time_s"] <= bands["mean_time_s"]
            and offsets["absolute_center_error_m"] <= bands["mean_abs_center_error_m"]
        ),
    }


def adaptive_summary(rows):
    active = [row for row in rows if row["family"] != "contact"]
    matched = []
    contributors = set()
    for row in active:
        select, fixed = (row["arms"][arm] for arm in ("selected", "fixed"))
        selected_score, fixed_score = [policy.cost(row["family"], run) for run in (select, fixed)]
        if selected_score is not None and fixed_score is not None:
            gain = fixed_score - selected_score
            matched.append(gain)
            if gain > policy.COST_TOLERANCE:
                contributors.add(row["id"])
    comparison = compare(active, "selected", "fixed")
    gain = mean(matched) if matched else None
    contributors.update(comparison["rescues"])
    changed = [
        row["id"] for row in active
        if row["arms"]["selected"]["action"] != row["arms"]["fixed"]["action"]
        and row["arms"]["selected"]["entry_prefix_sha256"] != row["arms"]["fixed"]["entry_prefix_sha256"]
    ]
    return {
        **comparison, "mean_cost_saving": gain, "contributors": sorted(contributors),
        "changed_pre_entry_commands": changed,
        "passes": (
            not comparison["losses"] and len(contributors.intersection(changed)) >= policy.MIN_FRESH_CONTRIBUTORS
            and (len(comparison["rescues"]) >= policy.MIN_RESCUES
                 or (gain is not None and gain >= policy.MIN_SAVING))
        ),
    }


def fresh(course, binary, output, development, workers):
    decision_path = development / "decision.json"
    decision = read(decision_path)
    for key in ("development", "seal"):
        path = Path(decision[key]["path"])
        assert file_receipt(path) == decision[key]
    seal = read(Path(decision["seal"]["path"]))
    inputs = inputs_for(course, binary)
    inputs["native_sources"] = seal["inputs"]["native_sources"]
    assert seal["inputs"] == inputs
    assert seal["contract"] == json.loads(json.dumps(CONTRACT))
    for key in ("qualification", "roster"):
        assert file_receipt(Path(seal[key]["path"])) == seal[key]
    assert roster_rows(Path(seal["roster"]["path"])) == seal["parents"]
    for source in inputs["native_sources"]:
        assert digest(Path(source["path"])) == source["sha256"]
    rows = [row for row in seal["parents"] if row["split"] == "fresh"]
    for split in ("fit", "validation"):
        assert decision[f"{split}_parents"] == [
            row["id"] for row in seal["parents"] if row["split"] == split
        ]
    used_for_development = set(decision["fit_parents"]) | set(decision["validation_parents"])
    assert used_for_development.isdisjoint(row["id"] for row in rows)
    assignments = {
        "selected": decision["selector"], "fixed": decision["fixed"], "raw": {"action": "identity"},
        "ordinary": None, "common_stock": None,
    }
    if decision["selector"] is None:
        del assignments["selected"]
    assert tuple(assignments) == tuple(arm for arm in FINAL if arm in assignments)
    output.mkdir()
    write(output / "fresh-seal.json", {"decision": file_receipt(decision_path), "assignments": assignments})
    start = monotonic()
    results = fly_panel(binary, inputs, output, rows, assignments, workers)
    cohorts = {"overall": results}
    for family in policy.FUEL_UNITS:
        for shift in ("nominal", "shifted"):
            cohorts[f"{family}/{shift}"] = [row for row in results if (row["family"], row["shift"]) == (family, shift)]
    comparisons = {
        group: {
            f"{candidate}_vs_{baseline}": compare(items, candidate, baseline)
            for candidate, baseline in (
                ("selected", "ordinary"), ("selected", "common_stock"), ("selected", "raw"),
                ("fixed", "ordinary"), ("fixed", "common_stock"), ("fixed", "raw"),
                ("raw", "ordinary"), ("raw", "common_stock"), ("common_stock", "ordinary"),
            )
            if candidate in assignments
        }
        for group, items in cohorts.items()
    }
    write(output / "summary.json", {
        "fresh_seal": file_receipt(output / "fresh-seal.json"), "elapsed_s": monotonic() - start,
        "parents": len(results), "captures": len(results) * len(assignments),
        "adaptive": adaptive_summary(results) if "selected" in assignments else None,
        "comparisons": comparisons, "results": results,
    })


def main():
    if not __debug__:
        raise RuntimeError("Run with proof assertions enabled")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("qualify", "develop", "fresh"))
    for name in ("course", "binary", "output", "reference"):
        cli.add_argument(name, type=lambda raw: Path(raw).resolve())
    cli.add_argument("--manifest", type=lambda raw: Path(raw).resolve())
    cli.add_argument("--workers", type=int, default=8)
    args = cli.parse_args()
    assert args.workers > 0
    common = (args.course, args.binary, args.output, args.reference)
    if args.mode == "qualify":
        qualify(*common)
    elif args.mode == "develop":
        assert args.manifest is not None
        develop(*common, args.manifest, args.workers)
    else:
        fresh(*common, args.workers)


if __name__ == "__main__":
    main()
