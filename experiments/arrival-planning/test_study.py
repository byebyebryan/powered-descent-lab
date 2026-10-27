import copy
import json
import tempfile
import time
import unittest
from pathlib import Path

from analyze import compare
from study import Budget, assert_selection, capture, invoke, recipe, sha, write_new

REPO = Path(__file__).resolve().parents[2]


def row(state, choice, success=True, fuel=100, status=None):
    return {"state_id": state, "choice": choice, "result": {"success": success,
            "fuel_used_kg": fuel, "arrival_status": status or ("direct" if choice == "direct" else "reached")}}


class AnalysisTests(unittest.TestCase):
    def test_crash_and_unfulfilled_landing_cannot_earn_fuel_credit(self):
        rows = [row("a", "direct"), row("a", "support_short", False, 0),
                row("a", "brake_long", True, 1, "plane_miss")]
        result = compare(rows)
        self.assertEqual(result["successes"], {"direct": 1, "support_short": 0, "brake_long": 0})
        self.assertIsNone(result["hindsight_saving_vs_fixed_kg"])
        self.assertFalse(result["confirmation_release"])

    def test_constant_winner_has_no_selection_headroom(self):
        rows = [row(s, c, fuel=f) for s in ["a", "b"] for c, f in
                [("direct", 100), ("support_short", 80), ("brake_long", 90)]]
        result = compare(rows)
        self.assertEqual(result["best_fixed"], "support_short")
        self.assertEqual(result["hindsight_saving_vs_direct_kg"], 20)
        self.assertEqual(result["hindsight_saving_vs_fixed_kg"], 0)
        self.assertFalse(result["confirmation_release"])

    def test_originals_and_missing_construction_keep_their_denominators(self):
        rows = [row("a", "direct"), row("a", "support_short", fuel=80), row("a", "brake_long", fuel=110)]
        result = compare(rows, [{"state_id": "a"}, {"state_id": "b"}])
        self.assertEqual(result["originals"], 2)
        self.assertEqual(result["complete_successful_originals"], 1)
        self.assertFalse(result["confirmation_release"])

    def test_failed_third_choice_does_not_hide_available_choice_opportunity(self):
        rows = [row("a", "direct"), row("a", "support_short", fuel=80),
                row("a", "brake_long", False, 0)]
        result = compare(rows)
        self.assertEqual(result["complete_successful_originals"], 0)
        self.assertEqual(result["available_choice_oracle"]["mean_saving_kg"], 20)
        self.assertFalse(result["confirmation_release"])

    def test_recipes_use_physical_state_without_metadata_and_reflect(self):
        s = {"initial_state": {"velocity_mps": {"x": 40, "y": -30}}, "metadata": {"family": "a"}}
        first = recipe(s, "brake_long")
        s["metadata"] = {"family": "different", "id": "different"}
        self.assertEqual(first, recipe(s, "brake_long"))
        s["initial_state"]["velocity_mps"]["x"] = -40
        self.assertEqual(-first["thrust_accel_mps2"]["x"], recipe(s, "brake_long")["thrust_accel_mps2"]["x"])

    def test_native_end_before_selection_is_a_result(self):
        assert_selection({"landing_search": {"selector": "", "selection_observation": None,
                                            "candidates": []}, "arrival": {"status": "native_end"}})


class NativeTests(unittest.TestCase):
    def test_failed_landing_gets_complete_capture_and_reconstruction(self):
        with tempfile.TemporaryDirectory(prefix="pd-arrival-plan-test-") as folder:
            root = Path(folder)
            scenario = json.loads((REPO/"fixtures/scenarios/flat_terminal_descent.json").read_text())
            scenario["sim"].update(max_time_s=90, sample_hz=120)
            scenario["initial_state"].update(position_m={"x": 0, "y": 30},
                                               velocity_mps={"x": 0, "y": -80}, attitude_rad=0)
            write_new(root/"scenario.json", scenario)
            case = {"id": "failed-software-flight", "state_id": "software", "choice": "direct",
                    "population": "software", "scenario_path": str(root/"scenario.json")}
            case["scenario_sha256"] = sha(case["scenario_path"])
            write_new(root/"case.json", case)
            allocation = {"max_steps": 20_000_000, "deadline": time.time()+120,
                          "harness_files": {}, "study_root": str(root)}
            write_new(root/"allocation.json", allocation)
            budget = Budget(root, allocation)
            episode, _, _ = invoke(budget, case)
            result = json.loads(episode.finish_json())
            assert_selection(result["info"])
            self.assertFalse(result["info"]["native_success"])
            proof = capture(budget, case, {"path": str(root/"case.json")}, root/"allocation.json", result)
            self.assertFalse(proof["verified_target_landing"])
            self.assertTrue(proof["physical_replay"])
            self.assertTrue(proof["controller_reconstruction"])
            self.assertTrue(proof["planner_reconstruction"])


if __name__ == "__main__":
    unittest.main()
