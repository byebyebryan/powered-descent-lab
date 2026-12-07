import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import entry_lateral_clearance_analysis as study
from test_entry_crossed_analysis import flight
from test_entry_lateral_confirm_analysis import far_descending
from test_entry_lateral_student_logic import student_panel


def set_error(row, arm, value):
    row["arms"][arm]["absolute_center_error_m"] = value
    row["post_warm"][arm]["signed_touchdown_offset_m"] = -value


def panel():
    rows = []
    for base in far_descending(student_panel()):
        for replicate in range(2):
            for height, clearance in study.HEIGHTS.items():
                row = deepcopy(base)
                block = f"{base['block']}-{replicate}"
                ident = f"{block}-{height}"
                row.update(
                    block=block,
                    id=ident,
                    shift="lateral_clearance",
                    clearance_band=height,
                    clearance_m=clearance,
                    initial_observation_sha256=sha256(ident.encode()).hexdigest(),
                )
                row["initial_features"]["clearance_m"] = clearance
                row["post_warm"] = {
                    arm: {"crossed_center": False} for arm in study.ARMS
                }
                for arm in study.ARMS:
                    error = 1.25 if height == "low" and arm in study.CANDIDATES else 1
                    set_error(row, arm, error)
                rows.append(row)
    return rows


class ClearanceAnalysisTest(unittest.TestCase):
    def test_exact_threshold_interaction_and_outcome_guards_are_independent(self):
        rows = panel()
        for row in rows:
            if row["clearance_band"] == "low":
                for arm in ("14", "ordinary"):
                    set_error(row, arm, 1.25)
                row["arms"]["student"]["fuel_used_kg"] = 105
                row["arms"]["student"]["time_s"] = 11
        result = study.analyze(rows)
        interaction = result["interactions"]["student"]["common_stock"]
        self.assertEqual(
            (interaction["interaction_m"], interaction["positive_backgrounds"]),
            (0.25, 16),
        )
        self.assertTrue(all(interaction["criteria"].values()))
        verdict = result["verdict"]
        self.assertTrue(verdict["teacher_retained_at_both_heights"])
        self.assertEqual(
            verdict["same_terminal_competent_at_height"], {"low": True, "high": True}
        )
        self.assertTrue(verdict["primary"]["shared_pilot_relative_penalty"])
        self.assertFalse(verdict["corroborating"]["shared_pilot_relative_penalty"])
        for row in rows:
            if row["clearance_band"] == "low":
                set_error(row, "student", 1.4)
        verdict = study.analyze(rows)["verdict"]
        self.assertEqual(
            verdict["primary"]["student_status"], "robust_material_relative_penalty"
        )
        self.assertFalse(verdict["teacher_retained_at_both_heights"])
        self.assertFalse(verdict["primary"]["shared_pilot_relative_penalty"])
        self.assertFalse(verdict["same_terminal_competent_at_height"]["low"])

    def test_sparse_outlier_and_incomplete_pairs_do_not_qualify(self):
        rows = panel()
        low = [r for r in rows if r["clearance_band"] == "low"]
        for row in low:
            set_error(row, "student", 1)
        set_error(low[0], "student", 9)
        summary = study.analyze(rows)["interactions"]["student"]["common_stock"]
        self.assertEqual(summary["interaction_m"], 0.5)
        self.assertEqual(summary["positive_backgrounds"], 1)
        self.assertFalse(summary["criteria"]["both_half_means_positive"])
        self.assertFalse(summary["criteria"]["every_omission_mean_positive"])
        rows = panel()
        lost = rows[0]
        lost["arms"]["student"].update(flight(landed=False))
        lost["post_warm"]["student"]["signed_touchdown_offset_m"] = None
        result = study.analyze(rows)
        stats = result["interactions"]["student"]["common_stock"]
        self.assertEqual(stats["status"], "incomplete_four_way_landings")
        self.assertEqual(stats["complete_backgrounds"], 15)
        self.assertEqual(stats["incomplete_backgrounds"], [lost["block"]])
        self.assertEqual(stats["interaction_m"], 0.25)
        self.assertEqual(
            result["by_height"]["low"]["student_comparisons"]["common_stock"][
                "loss_ids"
            ],
            [lost["id"]],
        )

    def test_relative_penalty_can_come_entirely_from_reference(self):
        rows = panel()
        for row in rows:
            for arm in study.CANDIDATES:
                set_error(row, arm, 1)
            if row["clearance_band"] == "low":
                set_error(row, "common_stock", 0.5)
        stats = study.analyze(rows)["interactions"]["student"]["common_stock"]
        self.assertEqual(
            (
                stats["candidate_low_minus_high_m"],
                stats["reference_low_minus_high_m"],
                stats["interaction_m"],
            ),
            (0, -0.5, 0.5),
        )
        self.assertTrue(stats["passes"])

    def test_paired_mechanism_denominators_and_missing_warm_landmark(self):
        rows = panel()
        for row in rows:
            mark = row["boundaries"]["student"][study.WARM]
            if row["clearance_band"] == "low":
                mark.update(vx_mps=6, targetward_speed_mps=6)
                row["post_warm"]["student"]["crossed_center"] = True
        # Landing-footprint and final body-center placement differ with nonzero attitude.
        rows[1]["post_warm"]["student"]["signed_touchdown_offset_m"] = -0.99
        rows[0]["boundaries"]["student"][study.WARM] = None
        rows[0]["post_warm"]["student"]["crossed_center"] = None
        mechanism = study.analyze(rows)["mechanism"]["student"]
        crossing = mechanism["crossing"]
        self.assertEqual(
            (
                crossing["low"]["crossed"],
                crossing["low"]["missing"],
                crossing["low_only"],
                crossing["complete_pairs"],
            ),
            (15, 1, 15, 15),
        )
        speed = mechanism["measurements"]["warm_targetward_speed_mps"]
        self.assertEqual((speed["shared"], speed["paired_low_minus_high"]), (15, 8))
        self.assertEqual(speed["reached"], {"low": 15, "high": 16})

    def test_rejects_unpaired_roster_inconsistent_proof_and_impossible_crossing(self):
        for mutate, error in (
            (
                lambda r: r["initial_features"].update(clearance_m=94.1),
                "observed clearance",
            ),
            (lambda r: r["initial_features"].update(mass_kg=9999), "unmatched initial"),
            (lambda r: r.update(half="B", split="B"), "background labels"),
            (
                lambda r: r["arms"]["student"].update(verified_target_landing=False),
                "landing tuple",
            ),
            (
                lambda r: r["post_warm"]["student"].update(
                    signed_touchdown_offset_m=1.25
                ),
                "center crossing",
            ),
        ):
            rows = panel()
            mutate(rows[0])
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                study.analyze(rows)

    def test_cli_binds_input_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger, output = (Path(tmp) / n for n in ("flights.json", "analysis.json"))
            ledger.write_text(
                json.dumps({"cases": 32, "captures": 160, "results": panel()})
            )
            cmd = [sys.executable, study.__file__, str(ledger), str(output)]
            subprocess.run(cmd, check=True)
            saved = output.read_bytes()
            self.assertEqual(
                json.loads(saved)["inputs"]["flights"], study.read_input(ledger)[1]
            )
            self.assertNotEqual(
                subprocess.run(cmd, check=False, capture_output=True).returncode, 0
            )
            self.assertEqual(output.read_bytes(), saved)


if __name__ == "__main__":
    unittest.main()
