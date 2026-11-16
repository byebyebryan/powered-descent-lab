"""Decision-gate and failed-flight proof checks, outside campaign inputs."""
import copy
import math
from pathlib import Path
import tempfile
import time
import unittest
import study


class StudyChecks(unittest.TestCase):
    def test_grid_varies_physical_coordinates_and_is_actually_descending(self):
        anchor = study.read(study.REPO/"fixtures/scenarios/flat_terminal_descent.json")
        cases = list(study.scenarios(anchor))
        self.assertEqual(len(cases), 48)
        physical = {(s["initial_state"]["position_m"]["y"], abs(s["initial_state"]["position_m"]["x"]),
                     abs(s["initial_state"]["velocity_mps"]["x"]), s["initial_state"]["velocity_mps"]["y"]) for s in cases}
        self.assertEqual(len(physical), 24)
        for right, left in zip(cases[::2], cases[1::2]):
            self.assertNotEqual(right["id"], left["id"])
            self.assertEqual(right["metadata"]["original_id"], left["metadata"]["original_id"])
            self.assertEqual(right["seed"], left["seed"])
            for key in ("position_m", "velocity_mps"):
                self.assertEqual(right["initial_state"][key]["x"], -left["initial_state"][key]["x"])
                self.assertEqual(right["initial_state"][key]["y"], left["initial_state"][key]["y"])
        for distance in (800, 1600):
            for direction in (-1, 1):
                self.assertEqual(sum(float(s["metadata"]["distance_m"]) == distance and int(s["metadata"]["reflection"]) == direction for s in cases), 12)
        self.assertTrue(all(s["initial_state"]["velocity_mps"]["y"] < 0 for s in cases))
        for s in cases:
            r = study.recipe(s, "t4-b100")
            a = r["thrust_accel_mps2"]
            self.assertLessEqual(abs(math.atan2(a["x"], a["y"])), .72+1e-12)
            self.assertLess(a["x"]*s["initial_state"]["velocity_mps"]["x"], 0)

    def artificial(self, vary=False):
        # Synthetic unpaired inputs exercise the historical gate. The paired
        # generator has a separate regression prohibiting inherited release.
        cases = {s["id"]: s for s in list(study.scenarios(study.read(study.REPO/"fixtures/scenarios/flat_terminal_descent.json")))[::2]}
        for s in cases.values():
            s["metadata"].pop("grid_version")
        rows = []
        for i, sid in enumerate(cases):
            for choice in study.CHOICES:
                fuel = 500.0 if choice == "direct" else 600.0
                if vary and choice == ("t2-b50" if i % 2 else "t4-b100"):
                    fuel = 400.0
                rows.append({"case": sid+"-"+choice, "state_id": sid, "choice": choice,
                    "result": {"success": True, "arrival_status": "direct" if choice == "direct" else "reached", "fuel_used_kg": fuel}})
        return rows, cases

    def test_failure_and_unfulfilled_arrival_never_receive_fuel_credit(self):
        rows, cases = self.artificial()
        for r in rows:
            if r["choice"] == "t2-b50":
                r["result"].update(success=False, fuel_used_kg=0)
            if r["choice"] == "t4-b100":
                r["result"].update(arrival_status="plane_miss", fuel_used_kg=0)
        a = study.analyze(rows, cases)
        self.assertFalse(a["learning_value_gate"])
        self.assertEqual(a["best_constant"], "direct")
        self.assertEqual(a["hindsight_distinct_choices"], ["direct"])

    def test_constant_winner_does_not_establish_a_selection_problem(self):
        rows, cases = self.artificial()
        for r in rows:
            if r["choice"] == "t2-b50":
                r["result"]["fuel_used_kg"] = 300
        a = study.analyze(rows, cases)
        self.assertFalse(a["learning_value_gate"])
        self.assertEqual(a["best_constant"], "t2-b50")

    def test_real_choice_headroom_can_release_gate(self):
        rows, cases = self.artificial(vary=True)
        self.assertTrue(study.analyze(rows, cases)["learning_value_gate"])

    def test_paired_inputs_cannot_inherit_the_closed_learning_gate(self):
        rows, cases = self.artificial(vary=True)
        for s in cases.values():
            s["metadata"]["grid_version"] = "paired_v2"
        a = study.analyze(rows, cases)
        self.assertFalse(a["learning_value_gate"])
        self.assertEqual(a["learning_gate_status"], "not_declared_for_paired_grid")

    def native_proof(self, success):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            study.write_new(root/"allocation.json", {"deadline": time.time()+60, "max_steps": 8_000_000,
                "max_captures": 1, "max_bytes": 128*1024**2, "min_free_bytes": 1024**3, "harness_files": {}})
            s = copy.deepcopy(study.read(study.REPO/"fixtures/scenarios/flat_terminal_descent.json"))
            s["initial_state"].update(position_m={"x": -200.0, "y": 600.0 if success else 100.0},
                                     velocity_mps={"x": 25.0 if success else 120.0, "y": -15.0 if success else -100.0})
            sp = root/"scenario.json"
            study.write_new(sp, s)
            case = {"id": "software-failed-proof", "state_id": "software-failed-proof", "choice": "direct",
                    "scenario_path": str(sp), "scenario_sha256": study.sha(sp), "program": {"arrival": None, "land": True}}
            study.write_new(root/"cases"/(case["id"]+".json"), case)
            b = study.Budget(root)
            _, result, _ = study.invoke(case, b)
            self.assertEqual(result["info"]["native_success"], success)
            proof = study.capture(case, b, result["info"])
            e = study.read(Path(proof["capture"])/"evaluation.json")
            self.assertEqual(proof["verified_target_landing"], success)
            self.assertTrue(e["integrity_passed"] and e["replay"]["complete_episode_verified"])
            self.assertGreater(b.total(), 0)

    def test_complete_failed_native_capture_and_reconstruction(self):
        self.native_proof(False)

    def test_complete_successful_native_capture_finalizes_feedback(self):
        self.native_proof(True)


if __name__ == "__main__":
    unittest.main()
