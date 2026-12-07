"""Score the registered wide student comparison without running any flights."""

from collections import Counter, defaultdict
from math import ceil

from entry_crossed_analysis import landed, metrics, paired_summary, require
from entry_lateral_analysis import arm_means

STUDENT = "student"
SCRIPTED = "scripted"
ORIGINAL = "original"
COMMON_STOCK = "common_stock"
ORDINARY = "ordinary"
CORE_ARMS = (STUDENT, SCRIPTED, ORIGINAL, COMMON_STOCK, ORDINARY)
COVERAGE_ARMS = ("fallback", ORDINARY)
REFERENCES = (SCRIPTED, ORIGINAL, COMMON_STOCK, ORDINARY)
CORE_PANELS = ("nominal", "shifted")
SHIFT_FACTORS = ("distance-only", "clearance-speed", "load", "combined")
CELL_SPECS = (
    ("apex", "near", "toward"),
    ("apex", "near", "away"),
    ("apex", "far", "toward"),
    ("apex", "far", "away"),
    ("descending", "near", "toward"),
    ("descending", "far", "toward"),
)
CELL_NAMES = {cell: "_".join(cell) for cell in CELL_SPECS}
EXPECTED_CORE_ROWS = len(CELL_SPECS) * len(CORE_PANELS) * 8
EXPECTED_COVERAGE_ROWS = 24
METRIC_NAMES = ("fuel_used_kg", "time_s", "absolute_center_error_m")
TAIL_QUANTILES = {"p50": 0.50, "p90": 0.90, "p95": 0.95}

# The runner binds this JSON-serializable declaration before any flight work.
SCORING = {
    "schema": "entry-lateral-wide-scoring-v1",
    "core": {
        "cells": [
            {"name": CELL_NAMES[cell], "family": cell[0], "distance": cell[1], "motion": cell[2]}
            for cell in CELL_SPECS
        ],
        "panels": list(CORE_PANELS),
        "rows_per_cell_panel": 8,
        "shifted_rows_per_factor": 2,
        "shift_factors": list(SHIFT_FACTORS),
        "expected_rows": EXPECTED_CORE_ROWS,
        "arms": list(CORE_ARMS),
    },
    "coverage": {
        "expected_rows": EXPECTED_COVERAGE_ROWS,
        "arms": list(COVERAGE_ARMS),
        "shift_factor": "probe",
        "route": {"mode": "ordinary", "student_invoked": False},
        "scored_with_core": False,
    },
    "primary_stock_competence_gate": {
        "candidate": STUDENT,
        "reference": COMMON_STOCK,
        "maximum_lost_reference_landings": 0,
        "minimum_shared_verified_landings": 1,
        "maximum_fuel_increase_pct": 5,
        "maximum_mean_time_increase_s": 1,
        "maximum_mean_absolute_touchdown_error_increase_m": 0.25,
        "fuel_formula": "100 * sum(student fuel - reference fuel) / sum(reference fuel) over shared verified landings",
        "empty_shared_set_passes": False,
    },
    "paired_comparisons": {
        "candidate": STUDENT,
        "references": list(REFERENCES),
        "fuel_formula": "100 * sum(candidate fuel - reference fuel) / sum(reference fuel) over shared verified landings",
        "time_and_placement": "Mean paired difference over shared verified landings",
        "landing_discrepancy_directions": ["candidate_only", "reference_only"],
    },
    "placement_tails": {
        "measured_on": "verified target landings",
        "quantiles": TAIL_QUANTILES,
        "quantile_method": "nearest rank",
        "also_report_paired_center_delta_tails": True,
    },
    "activation": {
        "student_model_field": "model_requests",
        "command_change_fields": ["changed_x_requests", "command_tape_changed", "first_differing_command_tick"],
        "scripted_teacher_reported_separately": True,
    },
}


def _cell(row):
    value = (row["family"], row["distance"], row["motion"])
    require(value in CELL_NAMES, f"unsupported family/distance/motion on {row.get('id')}: {value}")
    return value


def _check_landing_rows(rows, arms):
    for row in rows:
        ident = row["id"]
        for arm in arms:
            run = row["arms"][arm]
            tuple_landing = (run["physical"], run["mission"], run["end_reason"]) == (
                "landed_on_target",
                "success",
                "touchdown_on_target",
            )
            require(
                type(run["verified_target_landing"]) is bool
                and run["verified_target_landing"] is tuple_landing,
                f"inconsistent landing tuple on {ident}/{arm}",
            )
            if tuple_landing:
                require(
                    run["center_error_basis"] == "touchdown_center_offset_m",
                    f"missing touchdown placement basis on {ident}/{arm}",
                )
                fuel, duration, error = metrics(row, arm)
                require(fuel > 0 and duration >= 0 and error >= 0, f"invalid landed metrics on {ident}/{arm}")


def validate(records):
    require(len(records) == EXPECTED_CORE_ROWS + EXPECTED_COVERAGE_ROWS, "expected 96 core and 24 coverage rows")
    require(
        len({row["id"] for row in records}) == len(records),
        "duplicate row IDs across core and coverage",
    )
    require(
        len({row.get("block") for row in records}) == len(records),
        "expected 120 unique parent/background blocks",
    )
    core = [row for row in records if row.get("panel") in CORE_PANELS]
    coverage = [row for row in records if row.get("panel") == "coverage"]
    require(len(core) == EXPECTED_CORE_ROWS, "expected 96 nominal/shifted core rows")
    require(len(coverage) == EXPECTED_COVERAGE_ROWS, "expected 24 coverage rows")
    require(len(core) + len(coverage) == len(records), "unknown panel value")

    by_cell_panel = defaultdict(list)
    for row in core:
        ident = row["id"]
        cell = _cell(row)
        panel = row["panel"]
        factor = row["shift_factor"]
        if panel == "nominal":
            require(factor == "nominal", f"nominal row has shifted factor on {ident}")
        else:
            require(factor in SHIFT_FACTORS, f"unknown shift factor on {ident}: {factor}")
        require(type(row.get("block")) is str and row["block"], f"missing parent/background block on {ident}")
        require(
            set(row["arms"]) == set(row.get("boundaries", {})) == set(CORE_ARMS),
            f"wrong five-arm matrix on {ident}",
        )
        require(
            set(row.get("interventions", {})) == {STUDENT, SCRIPTED},
            f"wrong intervention matrix on {ident}",
        )
        _check_landing_rows([row], CORE_ARMS)
        by_cell_panel[cell, panel].append(row)

    for cell in CELL_SPECS:
        for panel in CORE_PANELS:
            members = by_cell_panel[cell, panel]
            label = f"{CELL_NAMES[cell]}/{panel}"
            require(len(members) == 8, f"expected eight rows in {label}")
            require(len({row["block"] for row in members}) == 8, f"expected eight unique parents in {label}")
            if panel == "shifted":
                factor_counts = Counter(row["shift_factor"] for row in members)
                require(
                    factor_counts == Counter({factor: 2 for factor in SHIFT_FACTORS}),
                    f"wrong shift-factor allocation in {label}: {dict(factor_counts)}",
                )

    for row in coverage:
        ident = row["id"]
        require(row.get("coverage_route") == SCORING["coverage"]["route"], f"wrong coverage route on {ident}")
        require(row.get("shift_factor") == "probe", f"wrong coverage shift factor on {ident}")
        require(set(row["arms"]) == set(COVERAGE_ARMS), f"wrong coverage arm matrix on {ident}")
        if "boundaries" in row:
            require(set(row["boundaries"]) == set(COVERAGE_ARMS), f"wrong coverage boundaries on {ident}")
        require(type(row.get("block")) is str and row["block"], f"missing coverage parent/background block on {ident}")
        _check_landing_rows([row], COVERAGE_ARMS)

    return core, coverage


def _parent_ids(rows):
    return sorted({row["block"] for row in rows})


def _paired_records(rows, candidate, reference):
    records = []
    for row in rows:
        candidate_landed = landed(row, candidate)
        reference_landed = landed(row, reference)
        values = None
        if candidate_landed and reference_landed:
            candidate_metrics = metrics(row, candidate)
            reference_metrics = metrics(row, reference)
            values = (
                candidate_metrics[0] - reference_metrics[0],
                reference_metrics[0],
                candidate_metrics[1] - reference_metrics[1],
                candidate_metrics[2] - reference_metrics[2],
            )
        records.append((row["id"], row["block"], candidate_landed, reference_landed, values))
    return records


def _comparison(rows, candidate, reference):
    paired = paired_summary(_paired_records(rows, candidate, reference))
    paired.update(
        parent_ids=_parent_ids(rows),
        candidate_only_landing_ids=paired["win_ids"],
        reference_only_landing_ids=paired["loss_ids"],
        directional_landing_discrepancies={
            "candidate_landed_reference_missed": paired["wins"],
            "reference_landed_candidate_missed": paired["losses"],
        },
    )
    return paired


def _stock_gate(comparison):
    shared = comparison["shared"]
    within = comparison["within"]
    criteria = {
        "zero_lost_common_stock_landings": comparison["losses"] == 0,
        "has_shared_verified_landings": shared > 0,
        "fuel_increase_at_most_5_pct": shared > 0 and within is not None and within["fuel"],
        "mean_time_increase_at_most_1_s": shared > 0 and within is not None and within["time"],
        "mean_absolute_touchdown_error_increase_at_most_0_25_m": shared > 0
        and within is not None
        and within["center"],
    }
    failed = [name for name, passes in criteria.items() if not passes]
    return {
        "reference": COMMON_STOCK,
        "passes": not failed,
        "status": "pass" if not failed else "fail",
        "criteria": criteria,
        "failed_criteria": failed,
        "shared_verified_landings": shared,
        "paired_means": {
            "fuel_delta_pct": comparison["fuel_pct"],
            "fuel_delta_kg": comparison["fuel_kg"],
            "time_delta_s": comparison["time_s"],
            "absolute_touchdown_error_delta_m": comparison["center_m"],
        },
    }


def _tail(values):
    ordered = sorted(values)
    if not ordered:
        return {"n": 0, "quantiles": {name: None for name in TAIL_QUANTILES}, "min": None, "max": None}
    quantiles = {
        name: float(ordered[max(0, ceil(probability * len(ordered)) - 1)])
        for name, probability in TAIL_QUANTILES.items()
    }
    return {"n": len(ordered), "quantiles": quantiles, "min": float(ordered[0]), "max": float(ordered[-1])}


def _placement_tails(rows):
    output = {}
    for arm in CORE_ARMS:
        errors = [metrics(row, arm)[2] for row in rows if landed(row, arm)]
        worst = sorted(
            (
                {"id": row["id"], "parent": row["block"], "absolute_center_error_m": float(metrics(row, arm)[2])}
                for row in rows
                if landed(row, arm)
            ),
            key=lambda item: (-item["absolute_center_error_m"], item["id"]),
        )
        output[arm] = {
            "starts": len(rows),
            "verified_landings": len(errors),
            "misses": len(rows) - len(errors),
            "absolute_center_error_m": _tail(errors),
            "worst_cases": worst[:3],
        }

    paired = {}
    for reference in REFERENCES:
        errors = []
        for row in rows:
            if landed(row, STUDENT) and landed(row, reference):
                errors.append(metrics(row, STUDENT)[2] - metrics(row, reference)[2])
        paired[reference] = {
            "shared_verified_landings": len(errors),
            "student_minus_reference_absolute_center_error_m": _tail(errors),
        }
    return {"per_arm": output, "paired_student_deltas": paired}


def _activation_arm(rows, arm, request_key):
    audits = [row["interventions"][arm] for row in rows]
    require(request_key in ("model_requests", "script_powered_requests"), "invalid activation request field")
    for row, audit in zip(rows, audits, strict=True):
        ident = f"{row['id']}/{arm}"
        for key in ("eligible_requests", request_key, "changed_x_requests"):
            require(type(audit.get(key)) is int and audit[key] >= 0, f"missing or invalid {key} on {ident}")
        require(
            audit[request_key] <= audit["eligible_requests"]
            and audit["changed_x_requests"] <= audit[request_key],
            f"inconsistent activation counts on {ident}",
        )
        require(type(audit.get("command_tape_changed")) is bool, f"missing command-tape result on {ident}")
        tick = audit.get("first_differing_command_tick")
        require(
            (tick is not None) == audit["command_tape_changed"],
            f"command-tape flag/tick mismatch on {ident}",
        )
        if tick is not None:
            require(type(tick) is int and tick >= 0, f"invalid first command-difference tick on {ident}")

    native_ticks = [row["arms"][arm]["native_tick"] for row in rows]
    changed_ticks = [audit.get("first_differing_command_tick") for audit in audits]
    pre_native = 0
    for native_tick, changed_tick in zip(native_ticks, changed_ticks, strict=True):
        if changed_tick is not None and (native_tick is None or changed_tick < native_tick):
            pre_native += 1
    return {
        "eligible_requests": sum(a["eligible_requests"] for a in audits),
        request_key: sum(a[request_key] for a in audits),
        "starts_with_observed_activation": sum(a[request_key] > 0 for a in audits),
        "changed_x_requests": sum(a["changed_x_requests"] for a in audits),
        "starts_with_changed_x_request": sum(a["changed_x_requests"] > 0 for a in audits),
        "starts_with_actual_command_tape_change": sum(a["command_tape_changed"] for a in audits),
        "starts_with_pre_native_command_change": pre_native,
        "first_differing_command_ticks": changed_ticks,
    }


def _activation(rows):
    return {
        "student": _activation_arm(rows, STUDENT, "model_requests"),
        "scripted": _activation_arm(rows, SCRIPTED, "script_powered_requests"),
        "interpretation": "Observed model/script request counts and emitted horizontal changes are separate from command-tape changes that reached the native flight input.",
    }


def summarize_group(rows):
    comparisons = {reference: _comparison(rows, STUDENT, reference) for reference in REFERENCES}
    attribution = {
        "student_vs_scripted_teacher": comparisons[SCRIPTED],
        "scripted_teacher_vs_original": _comparison(rows, SCRIPTED, ORIGINAL),
        "student_vs_original": comparisons[ORIGINAL],
        "interpretation": "Descriptive contrasts separate model retention, teacher behavior, and the original request baseline; they are not independent causal estimates.",
    }
    return {
        "denominators": {
            "starts": len(rows),
            "parents": len(_parent_ids(rows)),
            "parent_ids": _parent_ids(rows),
            "verified_landings": {
                arm: sum(landed(row, arm) for row in rows) for arm in CORE_ARMS
            },
        },
        "arm_results": {arm: arm_means(rows, arm) for arm in CORE_ARMS},
        "comparisons": comparisons,
        "stock_competence": _stock_gate(comparisons[COMMON_STOCK]),
        "attribution_diagnostics": attribution,
        "placement_tails": _placement_tails(rows),
        "activation": _activation(rows),
    }


def _coverage_native_metrics(run):
    return {key: run.get(key) for key in (*METRIC_NAMES, "center_error_basis")}


def _coverage_summary(rows):
    paired = _comparison(rows, "fallback", ORDINARY)
    details = []
    for row in sorted(rows, key=lambda item: item["id"]):
        fallback = row["arms"]["fallback"]
        ordinary = row["arms"][ORDINARY]
        fallback_outcome = tuple(fallback.get(key) for key in ("physical", "mission", "end_reason", "verified_target_landing"))
        ordinary_outcome = tuple(ordinary.get(key) for key in ("physical", "mission", "end_reason", "verified_target_landing"))
        fallback_metrics = _coverage_native_metrics(fallback)
        ordinary_metrics = _coverage_native_metrics(ordinary)
        metric_fields = [key for key in fallback_metrics if key in fallback or key in ordinary]
        missing_fields = [key for key in METRIC_NAMES[:2] if key not in fallback or key not in ordinary]
        metrics_equal = not missing_fields and all(fallback_metrics[key] == ordinary_metrics[key] for key in metric_fields)
        entry = {
            "id": row["id"],
            "parent": row["block"],
            "outcomes_equal": fallback_outcome == ordinary_outcome,
            "command_hashes_equal": bool(fallback.get("command_sha256"))
            and fallback.get("command_sha256") == ordinary.get("command_sha256"),
            "native_metrics_equal": metrics_equal,
            "native_metric_fields_compared": metric_fields,
            "fallback_outcome": dict(zip(("physical", "mission", "end_reason", "verified_target_landing"), fallback_outcome, strict=True)),
            "ordinary_outcome": dict(zip(("physical", "mission", "end_reason", "verified_target_landing"), ordinary_outcome, strict=True)),
            "fallback_native_metrics": fallback_metrics,
            "ordinary_native_metrics": ordinary_metrics,
        }
        details.append(entry)
    all_equal = all(
        item["outcomes_equal"] and item["command_hashes_equal"] and item["native_metrics_equal"]
        for item in details
    )
    return {
        "route": SCORING["coverage"]["route"],
        "denominators": {"starts": len(rows), "parents": len(_parent_ids(rows)), "parent_ids": _parent_ids(rows)},
        "paired_fallback_vs_ordinary": paired,
        "native_parity": {
            "all_rows_equal": all_equal,
            "outcome_equal_rows": sum(item["outcomes_equal"] for item in details),
            "command_hash_equal_rows": sum(item["command_hashes_equal"] for item in details),
            "native_metric_equal_rows": sum(item["native_metrics_equal"] for item in details),
            "mismatches": [
                item["id"]
                for item in details
                if not (item["outcomes_equal"] and item["command_hashes_equal"] and item["native_metrics_equal"])
            ],
            "per_row": details,
        },
    }


def analyze(records):
    """Return scored core groups and a separate native-parity coverage summary."""
    core_rows, coverage_rows = validate(records)
    core = sorted(core_rows, key=lambda row: row["id"])
    by_cell_panel = defaultdict(list)
    by_family_panel = defaultdict(list)
    by_shift_factor = defaultdict(list)
    for row in core:
        cell = _cell(row)
        by_cell_panel[cell, row["panel"]].append(row)
        by_family_panel[row["family"], row["panel"]].append(row)
        by_shift_factor[row["shift_factor"]].append(row)

    cell_results = {}
    for cell in CELL_SPECS:
        cell_results[CELL_NAMES[cell]] = {
            panel: summarize_group(by_cell_panel[cell, panel]) for panel in CORE_PANELS
        }

    family_shift_results = {}
    for family in ("apex", "descending"):
        family_shift_results[family] = {
            panel: summarize_group(by_family_panel[family, panel]) for panel in CORE_PANELS
        }

    shift_type_results = {
        factor: summarize_group(rows)
        for factor, rows in sorted(by_shift_factor.items())
    }
    scored_groups = {
        f"{cell}/{panel}": values[panel]["stock_competence"]
        for cell, values in cell_results.items()
        for panel in CORE_PANELS
    }
    overall = summarize_group(core)
    return {
        "schema": "entry-lateral-wide-analysis-v1",
        "scoring": SCORING,
        "roster": {
            "core_starts": len(core),
            "core_parents": len(_parent_ids(core)),
            "coverage_starts": len(coverage_rows),
            "coverage_parents": len(_parent_ids(coverage_rows)),
            "total_starts": len(records),
            "core_captures": len(core) * len(CORE_ARMS),
            "coverage_captures": len(coverage_rows) * len(COVERAGE_ARMS),
            "total_captures": len(core) * len(CORE_ARMS) + len(coverage_rows) * len(COVERAGE_ARMS),
        },
        "core": {
            "overall": overall,
            "by_cell": cell_results,
            "by_family_shift": family_shift_results,
            "by_shift_type": shift_type_results,
        },
        "coverage": _coverage_summary(coverage_rows),
        "verdict": {
            "all_core_cell_panels_stock_competent": all(
                group["passes"] for group in scored_groups.values()
            ),
            "failed_core_cell_panels": [
                name for name, group in scored_groups.items() if not group["passes"]
            ],
            "overall_core_stock_competent": overall["stock_competence"]["passes"],
            "coverage_native_parity": _coverage_summary(coverage_rows)["native_parity"]["all_rows_equal"],
            "coverage_included_in_core_gate": False,
        },
    }
