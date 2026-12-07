import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import entry_away_analysis as study
from test_entry_crossed_analysis import flight


def panel():
    rows = []
    for half, side, speed, rep in itertools.product(study.HALVES, ("east", "west"), study.SPEEDS, (1, 2)):
        block = f"{half}-{side}-{speed}-{rep}"
        for distance in study.OFFSETS:
            rows.append({
                "id": f"{block}-{distance}", "block": block, "half": half, "side": side, "speed_band": speed,
                "distance": distance, "family": "descending", "motion": "away",
                "initial_features": {"abs_offset_m": 16 if distance == "near" else 50,
                                     "targetward_speed_mps": -study.SPEEDS[speed][0], "downward_speed_mps": 10,
                                     "clearance_m": 120, "mass_kg": 14000},
                "arms": {a: flight() for a in study.ACTIONS + study.REFERENCES},
            })
    return rows


class AwayConfirmationTest(unittest.TestCase):
    def test_no_pooled_rescue_and_no_requirement_to_outperform_stock(self):
        rows = panel()
        for r in rows:
            if r["distance"] == "near":
                r["arms"]["14"] = flight(fuel=105, time=11, center=1.26)
            else:
                r["arms"]["20"] = flight(center=0)
        result = study.analyze(rows)
        self.assertTrue(result["overall"]["comparisons"]["common_stock"]["scheduled"]["passes"])
        self.assertFalse(result["verdict"]["schedule_competent_in_both_bands"])
        for r in rows:
            if r["distance"] == "near":
                r["arms"]["14"]["absolute_center_error_m"] = 1.25
        verdict = study.analyze(rows)["verdict"]
        self.assertTrue(verdict["schedule_competent_in_both_bands"])
        self.assertEqual(verdict["global_constants_competent_in_both_bands"], ["14", "20"])
        self.assertFalse(verdict["schedule_adds_value_at_primary_bands"])

    def test_matching_action_value_requires_both_global_failures(self):
        rows = panel()
        rows[0]["arms"]["20"] = flight(landed=False)
        rows[1]["arms"]["14"] = flight(landed=False)
        result = study.analyze(rows)
        self.assertTrue(result["verdict"]["schedule_adds_value_at_primary_bands"])
        self.assertEqual(len(result["verdict"]["background_omissions_passing_both_primary_bands"]), 16)
        contrast = result["matched_distance_interaction"]
        self.assertEqual(contrast["mean_verified_landing_contrast"], 2 / 16)
        self.assertEqual(len(contrast["backgrounds_with_four_landings"]), 15)
        self.assertEqual(result["bands"]["near"]["per_start_primary_coverage_witnesses"]["14"]["witnesses"][0]["id"],
                         rows[0]["id"])
        rows[1]["arms"]["14"] = flight()
        self.assertFalse(study.analyze(rows)["verdict"]["schedule_adds_value_at_primary_bands"])

    def test_net_count_zero_loss_and_shared_denominator(self):
        rows = panel()
        rows[0]["arms"]["14"] = flight(landed=False)
        rows[2]["arms"]["ordinary"] = flight(landed=False)
        expected = {"zero_loss": False, "legacy_net_count": True}
        self.assertEqual(study.analyze(rows)["verdict"]["ordinary_both_bands_by_policy"]["scheduled"], expected)
        for r in rows:
            if r["distance"] == "near":
                r["arms"]["common_stock"] = flight(landed=False)
        data = study.analyze(rows)
        self.assertFalse(data["verdict"]["schedule_competent_in_both_bands"])
        self.assertIsNone(data["bands"]["near"]["comparisons"]["common_stock"]["scheduled"]["center_m"])

    def test_reject_changed_siblings_bad_tuple_and_wrong_membership(self):
        for mutate, message in (
            (lambda r: r["initial_features"].update(mass_kg=14001), "matched initial features"),
            (lambda r: r["initial_features"].update(abs_offset_m=40), "admitted band"),
            (lambda r: r["initial_features"].update(targetward_speed_mps=5), "descending-away"),
            (lambda r: r["initial_features"].update(downward_speed_mps=-1), "descending-away"),
            (lambda r: r["arms"]["14"].update(end_reason="crash"), "landing tuple"),
            (lambda r: r["arms"]["20"].update(absolute_center_error_m=float("nan")), "measurement"),
            (lambda r: r.update(half="B"), "background label"),
        ):
            rows = panel()
            mutate(rows[0])
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                study.analyze(rows)
        rows = panel()
        for r in rows[:2]:
            r["speed_band"] = "high"
            r["initial_features"]["targetward_speed_mps"] = -8
        with self.assertRaisesRegex(ValueError, "unbalanced"):
            study.analyze(rows)

    def test_cli_creates_once_and_binds_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            flights, output = root / "flights.json", root / "analysis.json"
            flights.write_text(json.dumps({"results": panel()}))
            cmd = [sys.executable, study.__file__, flights, output]
            subprocess.run(cmd, check=True)
            original = output.read_bytes()
            self.assertEqual(json.loads(original)["inputs"]["flights"], study.read_input(flights)[1])
            rerun = subprocess.run(cmd, capture_output=True, text=True)
            self.assertNotEqual(rerun.returncode, 0)
            self.assertIn("FileExistsError", rerun.stderr)
            self.assertEqual(output.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
