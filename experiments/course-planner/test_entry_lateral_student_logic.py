import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import entry_lateral_student_analysis as study
import entry_lateral_student_model as student
from test_entry_crossed_analysis import flight
from test_entry_lateral_confirm_analysis import far_descending, panel


def observation(dx, vy):
    return {
        "target_dx_m": dx,
        "velocity_mps": {"x": 0, "y": vy},
        "touchdown_clearance_m": 80,
        "physics_step": 60,
    }


def examples():
    rows = []
    for dx in (-6, -2, 2, 6):
        for used_script, vy in ((True, -12), (False, -2)):
            rows.append(
                {
                    "case_id": f"case-{dx}-{vy}",
                    "tick": 60,
                    "observation": observation(dx, vy),
                    "actor_x": -49,
                    "emitted_x": dx * 2 if used_script else -49,
                    "used_script": used_script,
                    "panel": "fit1",
                    "block": str(dx),
                    "family": "apex",
                    "distance": "near",
                    "motion": "toward",
                }
            )
    return rows


def student_panel():
    rows = panel()
    for row in rows:
        row["shift"] = "lateral_student_test"
        teacher = f"lateral{row['vertical_target_mps']}"
        for key in ("arms", "boundaries", "interventions"):
            row[key]["student"] = deepcopy(row[key][teacher])
        counts = row["interventions"]["student"]
        counts.pop("script_powered_requests")
        counts["model_requests"] = counts["eligible_requests"]
        row["arms"][teacher]["absolute_center_error_m"] = 0.65
    return rows


class StudentModelTest(unittest.TestCase):
    def test_inference_interpolates_reflects_and_preserves_actor_fallback(self):
        rows = examples()
        model = student.fit(rows)
        self.assertEqual(model, student.fit(reversed(rows)))
        model = json.loads(json.dumps(model))
        for dx, expected in ((0, 0), (4, 8), (-4, -8), (101, 12)):
            self.assertEqual(student.predict(model, observation(dx, -12), 50), expected)
            self.assertEqual(student.predict(model, observation(dx, -2), 50), 50)
        obs = {
            **observation(4, -12),
            "block": "unknown",
            "used_script": False,
            "family": "descending",
            "physics_step": 1200,
        }
        self.assertEqual(student.predict(model, obs, -30), 8)
        self.assertEqual(student.predict(model, observation(4, -2), 0), 0)

    def test_diagnostics_score_actual_emitted_x_with_branch_errors(self):
        rows = examples()
        model = student.fit(rows)
        row = next(r for r in rows if not r["used_script"])
        row["observation"]["velocity_mps"]["y"] = -12
        d = student.diagnostics(rows, model)
        stats = d["by_cell"]["apex/near/toward"]
        self.assertEqual(stats, d["overall"])
        self.assertEqual(stats["count"], 8)
        self.assertEqual(stats["confusion"]["fallback"], {"actor_x": 3, "curve": 1})
        self.assertEqual(
            stats["by_teacher_branch"]["powered"]["mean_absolute_error_mps"], 0
        )
        self.assertEqual(
            stats["by_teacher_branch"]["fallback"]["max_absolute_error_mps"], 37
        )
        self.assertEqual(stats["mean_absolute_error_mps"], 37 / 8)

    def test_bad_training_rows_and_unrepresentative_branch_fail_closed(self):
        for key, value in (
            ("actor_x", True),
            ("actor_x", 80),
            ("emitted_x", 1),
            ("used_script", 0),
        ):
            rows = examples()
            next(r for r in rows if not r["used_script"])[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                student.fit(rows)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            student.fit(examples() + examples())
        with self.assertRaisesRegex(ValueError, "both teacher branches"):
            student.fit(r for r in examples() if r["used_script"])
        rows = examples()
        rows[0]["observation"]["touchdown_clearance_m"] = 59
        with self.assertRaisesRegex(ValueError, "eligible"):
            student.fit(rows)


class StudentAnalysisTest(unittest.TestCase):
    def test_exact_retention_margin_and_half_diagnostics(self):
        rows = student_panel()
        for row in far_descending(rows):
            row["arms"]["lateral14"]["absolute_center_error_m"] = (
                0.45 if row["half"] == "B" else 0.85
            )
            row["arms"]["student"].update(fuel_used_kg=105, time_s=11)
            row["arms"]["ordinary"]["fuel_used_kg"] = 40
        result = study.analyze(rows)
        self.assertTrue(result["verdict"]["all_families_confirmed"])
        cell = result["families"]["descending"]["cells"]["far_toward"]
        gate = cell["gates"]["student_vs_teacher"]
        self.assertEqual(
            (gate["fuel_pct"], gate["time_s"], gate["center_m"]), (5, 1, 0.1)
        )
        self.assertTrue(all(gate["criteria"].values()))
        self.assertTrue(cell["gates"]["student_vs_original_and_stock"]["passes"])
        self.assertFalse(
            cell["replication_halves"]["B"]["comparisons"]["teacher"]["passes"]
        )
        self.assertFalse(cell["comparisons"]["ordinary"]["passes"])
        self.assertEqual(len(cell["omit_one_background"]), 8)

    def test_retention_failure_and_teacher_replication_failure_are_distinct(self):
        rows = student_panel()
        for row in far_descending(rows):
            row["arms"]["14"]["absolute_center_error_m"] = 1.5
            row["arms"]["student"]["absolute_center_error_m"] = 0.750001
        result = study.analyze(rows)
        gate = result["families"]["descending"]["cells"]["far_toward"]["gates"]
        self.assertTrue(gate["teacher_replication"]["passes"])
        self.assertTrue(gate["student_vs_original_and_stock"]["passes"])
        self.assertFalse(gate["student_vs_teacher"]["passes"])
        self.assertEqual(
            result["verdict"]["confirmed_by_family"],
            {"apex": True, "descending": False},
        )
        for row in far_descending(rows):
            row["arms"]["lateral14"]["absolute_center_error_m"] = 1.4
        gate = study.analyze(rows)["families"]["descending"]["cells"]["far_toward"][
            "gates"
        ]
        self.assertFalse(gate["teacher_replication"]["passes"])
        self.assertTrue(gate["student_vs_original_and_stock"]["passes"])
        self.assertTrue(gate["student_vs_teacher"]["passes"])
        self.assertFalse(gate["passes"])

    def test_rescue_does_not_cancel_lost_teacher_landing(self):
        rows = student_panel()
        lost, rescued = far_descending(rows)[:2]
        lost["arms"]["student"].update(flight(landed=False))
        rescued["arms"]["lateral14"].update(flight(landed=False))
        cell = study.analyze(rows)["families"]["descending"]["cells"]["far_toward"]
        gate = cell["gates"]["student_vs_teacher"]
        self.assertEqual(
            (gate["loss_ids"], gate["win_ids"], gate["shared"]),
            ([lost["id"]], [rescued["id"]], 6),
        )
        self.assertFalse(gate["passes"])
        self.assertEqual(
            {r["outcome"] for r in cell["discordant_with_teacher"]}, {"rescued", "lost"}
        )

    def test_rejects_student_identity_eligibility_and_placement_mismatch(self):
        for change in (
            lambda r: r["interventions"]["student"].update(model_requests=1),
            lambda r: r["interventions"]["student"].update(script_powered_requests=1),
            lambda r: r["arms"]["student"].update(action="14"),
            lambda r: r["arms"]["student"].update(verified_target_landing=False),
            lambda r: r.update(shift="lateral_confirmation"),
        ):
            rows = student_panel()
            change(rows[0])
            with self.assertRaises(ValueError):
                study.analyze(rows)

    def test_cli_create_only_and_hashes_exact_flight_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger, output = (
                Path(tmp) / name for name in ("flights.json", "analysis.json")
            )
            ledger.write_text(
                json.dumps({"cases": 48, "captures": 240, "results": student_panel()})
            )
            command = [sys.executable, study.__file__, str(ledger), str(output)]
            subprocess.run(command, check=True)
            saved = output.read_bytes()
            self.assertEqual(
                json.loads(saved)["inputs"]["flights"], study.read_input(ledger)[1]
            )
            repeated = subprocess.run(command, capture_output=True, check=False)
            self.assertNotEqual(repeated.returncode, 0)
            self.assertEqual(saved, output.read_bytes())


if __name__ == "__main__":
    unittest.main()
