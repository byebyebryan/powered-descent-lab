import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import entry_lateral_analysis as study
from test_entry_crossed_analysis import flight, roster


def panel():
    rows = [r for r in roster() if r["family"] == "apex" or r["motion"] == "toward"]
    for r in rows:
        r["initial_features"].update(clearance_m=200, downward_speed_mps=4, mass_kg=13000)
        r["boundaries"], r["interventions"] = {}, {}
        for arm in study.ARMS:
            r["arms"][arm] = {**flight(center=0.75 if arm in study.ASSISTED else 1),
                              "native_tick": 120, "command_sha256": arm}
            signed = -2 if arm in study.ASSISTED else 1
            r["boundaries"][arm] = {k: {"target_dx_m": 4, "vx_mps": signed, "targetward_speed_mps": signed,
                                          "vy_mps": -6, "time_s": 10} for k in study.LANDMARKS}
        for arm, control in study.LATERAL_PAIRS:
            y = -int(control)
            r["interventions"][arm] = {
                "eligible_requests": 2, "script_powered_requests": 1, "changed_x_requests": 1,
                "changed_x_sign_requests": 1, "changed_x_from_zero_requests": 0,
                "changed_x_to_zero_requests": 0, "changed_x_same_sign_requests": 0,
                "first_x_change_tick": 60, "first_differing_request": {"tick": 60, "original": [1, y], "assisted": [-2, y]},
                "first_differing_command_tick": 60, "command_tape_changed": True,
            }
    return rows


def near_toward(rows):
    return [r for r in rows if (r["family"], r["distance"], r["motion"]) == ("descending", "near", "toward")]


class LateralScoringTest(unittest.TestCase):
    def test_inclusive_thresholds_paired_boundaries_and_missing_landmark(self):
        rows = panel()
        cell = near_toward(rows)
        for r in cell:
            r["arms"]["lateral14"].update(fuel_used_kg=105, time_s=11)
        cell[0]["boundaries"]["lateral14"]["native_takeover"] = None
        result = study.analyze(rows)
        self.assertTrue(result["verdict"]["advance_any_family"])
        stats = result["families"]["descending"]["cells"]["near_toward"]
        self.assertTrue(stats["gates"]["lateral14"]["passes"])
        boundary = stats["contrasts"]["lateral14_minus_14"]["landmarks"]["native_takeover"]
        self.assertEqual((boundary["candidate_reached"], boundary["reference_reached"], boundary["shared"]), (7, 8, 7))
        self.assertEqual(boundary["measurements"]["horizontal_speed_magnitude_mps"]["paired_delta"], 1)
        self.assertEqual(boundary["measurements"]["signed_targetward_speed_mps"]["paired_delta"], -3)

    def test_differing_cell_winners_cannot_form_qualifying_family(self):
        rows = panel()
        for r in rows:
            slower_bad = r["distance"] == "near"
            r["arms"]["lateral14" if slower_bad else "lateral20"]["absolute_center_error_m"] = 0.751
        result = study.analyze(rows)
        self.assertFalse(result["verdict"]["advance_any_family"])
        self.assertEqual(result["verdict"]["passing_cells"]["descending"],
                         {"lateral14": ["far_toward"], "lateral20": ["near_toward"]})

    def test_lost_landings_cannot_be_offset_by_rescues_or_cheap_costs(self):
        rows = panel()
        a, b = near_toward(rows)[:2]
        a["arms"]["lateral14"].update(flight(landed=False))
        b["arms"]["14"].update(flight(landed=False))
        stats = study.analyze(rows)["families"]["descending"]["cells"]["near_toward"]
        gate = stats["gates"]["lateral14"]
        self.assertFalse(gate["criteria"]["preserves_original_landings"])
        self.assertFalse(gate["criteria"]["primary_stock_competent"])
        self.assertEqual(gate["shared_original_landings"], 6)
        self.assertFalse(gate["passes"])

    def test_insufficient_background_and_omission_support(self):
        rows = near_toward(panel())
        for r in rows:
            r["arms"]["14"]["absolute_center_error_m"] = 3
            r["arms"]["lateral14"]["absolute_center_error_m"] = 3
        rows[0]["arms"]["lateral14"]["absolute_center_error_m"] = 0
        gate = study.cell_gate(rows, "lateral14", "14", {"passes": True})["criteria"]
        self.assertTrue(gate["mean_placement_gain_at_least_0_25m"])
        self.assertFalse(gate["every_single_background_omission_improves"])
        self.assertFalse(gate["both_halves_improve"])
        for r in rows:
            r["arms"]["lateral14"]["absolute_center_error_m"] = 2
        for r in rows[:4]:
            r["interventions"]["lateral14"]["first_differing_command_tick"] = 120
        gate = study.cell_gate(rows, "lateral14", "14", {"passes": True})
        self.assertFalse(gate["criteria"]["five_backgrounds_improve_with_pre_entry_command_change"])
        self.assertEqual(len(gate["command_supported_improving_backgrounds"]), 4)

    def test_reject_inconsistent_signs_y_command_and_matched_start(self):
        for mutate, pattern in [
            (lambda r: r["interventions"]["lateral20"].update(changed_x_sign_requests=0), "sign partition"),
            (lambda r: r["interventions"]["lateral20"]["first_differing_request"].update(assisted=[-2, -14]), "horizontal component"),
            (lambda r: r["interventions"]["lateral20"].update(command_tape_changed=False), "command divergence"),
            (lambda r: r["boundaries"]["14"]["native_takeover"].update(targetward_speed_mps=3), "speed sign"),
            (lambda r: r["initial_features"].update(mass_kg=13001), "unmatched initial"),
        ]:
            rows = panel()
            mutate(rows[0])
            with self.subTest(pattern=pattern), self.assertRaisesRegex(ValueError, pattern):
                study.validate(rows)

    def test_cli_refuses_overwrite_and_binds_input_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            flights, analysis = (Path(tmp) / n for n in ("flights.json", "analysis.json"))
            flights.write_text(json.dumps({"results": panel()}))
            cmd = [sys.executable, study.__file__, flights, analysis]
            subprocess.run(cmd, check=True)
            original = analysis.read_bytes()
            self.assertEqual(json.loads(original)["inputs"]["flights"], study.read_input(flights)[1])
            second = subprocess.run(cmd, capture_output=True, text=True, check=False)
            self.assertNotEqual(second.returncode, 0)
            self.assertIn("FileExistsError", second.stderr)
            self.assertEqual(analysis.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
