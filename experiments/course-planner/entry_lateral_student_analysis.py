"""Score the sealed five-arm student comparison on matched flat lander game starts."""

import json
from argparse import ArgumentParser
from fractions import Fraction
from itertools import product
from pathlib import Path

import entry_lateral_analysis as screen
import entry_lateral_confirm_analysis as confirm
from entry_crossed_analysis import landed, metrics, paired_summary, read_input, require

STUDENT = "student"
TEACHER_CENTER = Fraction(1, 10)


def validate(rows):
    # Both horizontal interventions must independently satisfy the full confirmation
    # schema. Adapt only their key names after validating the new five-arm matrix.
    projections = {"teacher": [], STUDENT: []}
    for row in rows:
        ident = row["id"]
        require(row["shift"] == "lateral_student_test", f"wrong test shift on {ident}")
        require(row["family"] in confirm.TARGETS, f"unknown family on {ident}")
        control = str(confirm.TARGETS[row["family"]])
        teacher = f"lateral{control}"
        reference = {control, *screen.REFERENCES}
        all_arms = {teacher, STUDENT, *reference}
        require(
            set(row["arms"]) == set(row["boundaries"]) == all_arms,
            f"wrong five-arm matrix on {ident}",
        )
        require(
            set(row["interventions"]) == {teacher, STUDENT},
            f"wrong intervention arms on {ident}",
        )
        for name, arm in (("teacher", teacher), (STUDENT, STUDENT)):
            counts = dict(row["interventions"][arm])
            if arm == STUDENT:
                require(
                    "script_powered_requests" not in counts
                    and type(counts.get("model_requests")) is int
                    and counts["model_requests"] == counts["eligible_requests"],
                    f"student model must act on every eligible request on {ident}",
                )
                counts["script_powered_requests"] = counts.pop("model_requests")
            projections[name].append(
                {
                    **row,
                    "shift": "lateral_confirmation",
                    **{
                        k: {**{a: row[k][a] for a in reference}, teacher: row[k][arm]}
                        for k in ("arms", "boundaries")
                    },
                    "interventions": {teacher: counts},
                }
            )
    for projection in projections.values():
        confirm.validate(projection)


def teacher_retention(rows, teacher):
    records = screen.records_for(rows, STUDENT, teacher)
    result = paired_summary(records)
    shared = [diff for *_, diff in records if diff is not None]
    if shared:
        result["within"]["center"] = sum(
            diff[3] for diff in shared
        ) <= TEACHER_CENTER * len(shared)
    criteria = {
        "preserves_teacher_landings": result["losses"] == 0,
        "has_shared_landings": bool(shared),
    }
    for key in ("fuel", "time", "center"):
        criteria[f"within_{key}_band"] = bool(shared) and result["within"][key]
    result.pop("passes_net_count")
    result.update(criteria=criteria, passes=all(criteria.values()))
    return result


def student_comparisons(rows, control, teacher):
    original = screen.compare(rows, STUDENT, control, False)
    # The original gate requires improvement, while stock uses non-inferiority bands.
    for key in ("within", "passes", "passes_net_count"):
        original.pop(key)
    return {
        "teacher": teacher_retention(rows, teacher),
        "original": original,
        **{ref: screen.compare(rows, STUDENT, ref, False) for ref in screen.REFERENCES},
    }


def discordant_with_teacher(rows, teacher, control):
    cases = []
    for row in rows:
        student_landed = landed(row, STUDENT)
        if student_landed == landed(row, teacher):
            continue
        cases.append(
            {
                "id": row["id"],
                "block": row["block"],
                "half": row["half"],
                "outcome": "rescued" if student_landed else "lost",
                "touchdown_center_error_m": {
                    k: float(metrics(row, k)[2]) if landed(row, k) else None
                    for k in (STUDENT, teacher, control, *screen.REFERENCES)
                },
            }
        )
    return cases


def group_summary(rows, control, teacher):
    return {
        "arm_magnitudes": {
            arm: screen.arm_means(rows, arm)
            for arm in (STUDENT, teacher, control, *screen.REFERENCES)
        },
        "comparisons": student_comparisons(rows, control, teacher),
        "teacher_comparisons": {
            arm: screen.compare(rows, teacher, arm, False)
            for arm in (control, *screen.REFERENCES)
        },
        "landmarks": {
            ref: screen.boundary_contrasts(rows, STUDENT, ref)
            for ref in (teacher, control)
        },
        "stock_rescue_diagnostic": confirm.stock_rescue_diagnostic(
            rows, STUDENT, control
        ),
        "discordant_with_teacher": discordant_with_teacher(rows, teacher, control),
    }


def analyze(results):
    rows = sorted(results, key=lambda r: r["id"])
    validate(rows)
    families, passing, confirmed = {}, {}, {}
    for family, target in confirm.TARGETS.items():
        control, teacher = str(target), f"lateral{target}"
        members = [r for r in rows if r["family"] == family]
        cells = {}
        for distance, motion in product(screen.OFFSETS[family], screen.MOTIONS[family]):
            cell = [
                r for r in members if (r["distance"], r["motion"]) == (distance, motion)
            ]
            stats = group_summary(cell, control, teacher)
            original = screen.cell_gate(
                cell, STUDENT, control, stats["comparisons"][screen.PRIMARY]
            )
            replication = screen.cell_gate(
                cell, teacher, control, stats["teacher_comparisons"][screen.PRIMARY]
            )
            retention = stats["comparisons"]["teacher"]
            stats["gates"] = {
                "teacher_replication": replication,
                "student_vs_original_and_stock": original,
                "student_vs_teacher": retention,
                "passes": replication["passes"]
                and original["passes"]
                and retention["passes"],
            }
            stats["replication_halves"] = {
                half: {
                    "comparisons": student_comparisons(
                        [r for r in cell if r["half"] == half], control, teacher
                    )
                }
                for half in screen.HALVES
            }
            stats["omit_one_background"] = {
                block: {
                    "comparisons": student_comparisons(
                        [r for r in cell if r["block"] != block], control, teacher
                    )
                }
                for block in sorted({r["block"] for r in cell})
            }
            cells[f"{distance}_{motion}"] = stats
        passing[family] = [
            name for name, cell in cells.items() if cell["gates"]["passes"]
        ]
        confirmed[family] = len(passing[family]) == len(cells)
        families[family] = {**group_summary(members, control, teacher), "cells": cells}
    return {
        "schema": "entry-lateral-student-analysis-v1",
        "design": {
            "targets_mps": confirm.TARGETS,
            "teacher_bands": {
                "lost_teacher_landings": 0,
                "fuel_pct": 5,
                "time_s": 1,
                "center_m": 0.1,
            },
            "stock_bands": {
                "lost_primary_landings": 0,
                "fuel_pct": 5,
                "time_s": 1,
                "center_m": 0.25,
            },
            "original_gate": "Both teacher and student must preserve every original landing, improve mean "
            "absolute touchdown error by at least 0.25 m, improve in both halves and after "
            "each background omission, and improve on at least five backgrounds with a "
            "command difference before either pilot's native takeover.",
            "decision": "Each cell requires teacher replication, student gains over the original, student "
            "competence against same-terminal stock and student retention of the teacher. "
            "Each family requires all its cells. Ordinary stock is diagnostic.",
            "paired_metrics": "Use shared verified landings for costs. Fuel percent divides the sum of "
            "paired fuel differences by total reference fuel. Time and absolute touchdown "
            "error differences are paired means. Empty shared sets cannot pass.",
            "sensitivity": "Half and single-background original placement improvements enter the decision. "
            "Teacher and stock bands in these subsets describe sensitivity.",
            "proof_basis": "Interpret outcomes with the separate identity, integrity, replay and request "
            "reconstruction readback for all 240 captures.",
        },
        "roster": {
            "starts": len(rows),
            "backgrounds": len({r["block"] for r in rows}),
            "captures": 5 * len(rows),
        },
        "families": families,
        "verdict": {
            "passing_cells": passing,
            "confirmed_by_family": confirmed,
            "all_families_confirmed": all(confirmed.values()),
        },
    }


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("flights", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    flights, receipt = read_input(args.flights)
    require(
        flights["cases"] == 48 and flights["captures"] == 240,
        "wrong held-out flight counts",
    )
    result = analyze(flights["results"])
    result["inputs"] = {"flights": receipt}
    payload = json.dumps(result, indent=2, allow_nan=False) + "\n"
    with args.output.open("x", encoding="utf-8") as output:
        output.write(payload)


if __name__ == "__main__":
    main()
