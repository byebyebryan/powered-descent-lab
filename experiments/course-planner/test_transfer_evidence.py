"""Focused checks for flat transfer scenario geometry and proof helpers."""

import hashlib
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import transfer_evidence


class TransferScenarioTests(unittest.TestCase):
    def test_seed_zero_empty_radius_anchors_match_resolver_geometry(self):
        template_path = transfer_evidence._template_path()
        template = json.loads(template_path.read_text(encoding="utf-8"))
        width = template["world"]["landing_pads"][0]["width_m"]
        half_width = width / 2
        for distance, tier in ((400.0, "short"), (800.0, "nominal"), (1200.0, "long")):
            with self.subTest(distance=distance):
                scenario = transfer_evidence.scenario_for(distance)
                margin = max(distance * 0.15, 160.0)
                self.assertEqual(scenario["id"],
                                 f"transfer_guidance_radius_tiers_empty__r00__{tier}__seed_00__current")
                self.assertEqual(scenario["seed"], 0)
                self.assertEqual(
                    scenario["name"],
                    f"{template['name']} [signed_route_arc_transfer_v1 empty r00 {tier} seed 0 current]",
                )
                self.assertEqual(
                    scenario["description"],
                    f"{template['description']} (transfer_matrix signed_route_arc_transfer_v1 "
                    f"empty r00 {tier} seed 0 lane current)",
                )
                self.assertEqual(scenario["vehicle"], template["vehicle"])
                self.assertEqual(scenario["sim"]["max_time_s"], 90.0)
                self.assertEqual(scenario["world"]["gravity_mps2"], 9.81)
                self.assertEqual(
                    scenario["world"]["terrain"]["points_m"],
                    [
                        {"x": -distance - margin, "y": 0.0},
                        {"x": -distance - half_width, "y": 0.0},
                        {"x": -distance + half_width, "y": 0.0},
                        {"x": -half_width, "y": 0.0},
                        {"x": half_width, "y": 0.0},
                        {"x": margin, "y": 0.0},
                    ],
                )
                self.assertEqual(
                    scenario["world"]["landing_pads"],
                    [
                        {"id": "pad_source", "center_x_m": -distance,
                         "surface_y_m": 0.0, "width_m": width},
                        {"id": "pad_main", "center_x_m": 0.0,
                         "surface_y_m": 0.0, "width_m": width},
                    ],
                )
                self.assertEqual(scenario["initial_state"], {
                    "position_m": {"x": -distance, "y": 5.0},
                    "velocity_mps": {"x": 0.0, "y": 0.0},
                    "attitude_rad": 0.0,
                    "angular_rate_radps": 0.0,
                })
                self.assertEqual(scenario["mission"]["goal"], {
                    "kind": "landing_on_pad", "target_pad_id": "pad_main"
                })
                self.assertEqual(scenario["mission"]["transfer_route"], {
                    "source_pad_id": "pad_source", "target_pad_id": "pad_main",
                    "route_angle_deg": 0.0, "route_radius_m": distance, "waypoints": [],
                })
                self.assertEqual(scenario["metadata"]["vehicle_variant"], "empty")
                self.assertEqual(scenario["metadata"]["resolved_seed"], "0")

    def test_signed_and_mirrored_geometry_reflects_about_target_pad(self):
        forward = transfer_evidence.scenario_for(617.25)
        reversed_route = transfer_evidence.scenario_for(-617.25)
        mirrored = transfer_evidence.scenario_for(617.25, mirror=True)
        self.assertEqual(reversed_route, mirrored)
        self.assertEqual(reversed_route["mission"]["transfer_route"]["route_angle_deg"], 180.0)
        self.assertEqual(reversed_route["world"]["landing_pads"][0]["center_x_m"], 617.25)
        self.assertEqual(
            [point["x"] for point in reversed_route["world"]["terrain"]["points_m"]],
            sorted(point["x"] for point in reversed_route["world"]["terrain"]["points_m"]),
        )
        reflected_xs = sorted(-point["x"] for point in forward["world"]["terrain"]["points_m"])
        self.assertEqual(
            [point["x"] for point in reversed_route["world"]["terrain"]["points_m"]],
            reflected_xs,
        )

    def test_invalid_or_overlapping_distances_fail_closed(self):
        for value in (0, float("nan"), float("inf"), True, "400", 36.0):
            with self.subTest(value=value), self.assertRaises(ValueError):
                transfer_evidence.scenario_for(value)
        with self.assertRaises(ValueError):
            transfer_evidence.scenario_for(400.0, mirror=1)


class _FakeExperiment:
    def __init__(self, scenario_json, intact, captured, input_files):
        self.scenario = json.loads(scenario_json)
        self.captured = captured
        self.input_files = input_files
        self.index = 0
        self.decisions = []
        self.statuses = [
            {"done": False, "tick": 0, "observation": {"x": 0},
             "phase": "boost", "active_multiplier": 1.0},
            {"done": False, "tick": 2, "observation": {"x": 1},
             "phase": "boost", "active_multiplier": None},
            {"done": True, "tick": 4, "observation": {"x": 2},
             "phase": "terminal", "active_multiplier": None},
        ]

    def status_json(self):
        return json.dumps(self.statuses[self.index])

    def advance(self, multiplier):
        current = self.statuses[self.index]
        self.index += 1
        status = dict(self.statuses[self.index])
        status["active_multiplier"] = multiplier
        self.statuses[self.index] = status
        self.decisions.append({
            "tick": current["tick"],
            "requested_multiplier": multiplier,
            "applied_multiplier": multiplier,
            "phase": current["phase"],
        })
        return json.dumps(status)

    def finish_json(self):
        outcome = {
            "physical": "landed_on_target", "mission": "success", "landed": True,
            "commands_sha256": "c" * 64, "prefix_sha256": "p" * 64,
            "handoff": {"tick": 2, "x": 1}, "fuel_kg": 100.0,
            "decisions": self.decisions,
        }
        if not self.captured:
            return json.dumps({"outcome": outcome, "evaluation": None})
        inputs = []
        for path in self.input_files:
            inputs.append({"path": path, "sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest()})
        evaluation = {
            "scenario": self.scenario,
            "physical_sha256": "f" * 64,
            "execution": {},
            "evidence_before": {"input_files": inputs, "source_files": []},
            "evidence_after": {"input_files": inputs, "source_files": []},
            "agent_descriptor_unchanged": True,
            "integrity_passed": True,
            "replay": {"physical_prefix_verified": True, "complete_episode_verified": True},
            "verified_target_landing": True,
        }
        return json.dumps({"outcome": outcome, "evaluation": evaluation})


class _FakeNative:
    def __init__(self):
        self.verify_calls = 0
        self.identity_calls = 0

    def source_identity_json(self):
        self.identity_calls += 1
        return json.dumps({"source_files": []})

    @staticmethod
    def TransferExperiment(scenario_json, intact, captured, input_files):
        return _FakeExperiment(scenario_json, intact, captured, input_files)

    def verify_evaluation_json(self, evaluation_json):
        self.verify_calls += 1
        return evaluation_json


class TransferFlightTests(unittest.TestCase):
    def setUp(self):
        self.scenario = transfer_evidence.scenario_for(400)
        self.native = _FakeNative()

    def test_fly_records_every_input_action_and_next_status(self):
        seen = []

        def decide(status):
            seen.append(status)
            return 1.25 if status["tick"] == 0 else 0.75

        outcome, transitions, evaluation = transfer_evidence.fly(
            self.native, self.scenario, decide
        )
        self.assertIsNone(evaluation)
        self.assertEqual(len(transitions), 2)
        self.assertEqual([row["action"] for row in transitions], [1.25, 0.75])
        self.assertEqual([row["status"] for row in transitions], seen)
        self.assertEqual(transitions[0]["next_status"]["tick"], 2)
        self.assertEqual(outcome["commands_sha256"], "c" * 64)
        self.assertEqual(self.native.identity_calls, 0)

    def test_fly_rejects_non_contract_policy_action(self):
        with self.assertRaisesRegex(ValueError, "exactly 0.75"):
            transfer_evidence.fly(self.native, self.scenario, lambda _status: 1.1)

    def test_seal_reconstructs_and_writes_create_only_archive(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scenario_path = root / "scenario.json"
            scenario_path.write_text(json.dumps(self.scenario), encoding="utf-8")
            archive_path = root / "capture.tar.gz"
            result = transfer_evidence.seal(
                self.native, self.scenario, lambda _status: 1.0,
                archive_path, input_files=(scenario_path,),
            )
            self.assertEqual(result["outcome"]["landed"], True)
            self.assertEqual(result["proof"]["neutral_replay_passes"], 3)
            self.assertTrue(result["proof"]["integrity_passed"])
            self.assertTrue(result["proof"]["physical_replay"])
            self.assertTrue(result["proof"]["controller_reconstruction"])
            self.assertTrue(result["proof"]["planner_reconstruction"])
            self.assertEqual(self.native.verify_calls, 2)
            self.assertEqual(result["proof"]["archive_sha256"],
                             hashlib.sha256(archive_path.read_bytes()).hexdigest())
            with tarfile.open(archive_path, "r:gz") as archive:
                self.assertEqual(
                    set(archive.getnames()),
                    {"scenario.json", "outcome.json", "transitions.json", "evaluation.json",
                     "reconstruction.json", "proof.json"},
                )
            with self.assertRaises(FileExistsError):
                transfer_evidence.seal(
                    self.native, self.scenario, lambda _status: 1.0,
                    archive_path, input_files=(scenario_path,),
                )


if __name__ == "__main__":
    unittest.main()
