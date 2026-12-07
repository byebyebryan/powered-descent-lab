import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import torch

import physical_reference_fit as fit
from executor import digest
from physical_reference_policy import (
    ACTION_MAX_M,
    ACTION_MIN_M,
    FEATURES,
    PhysicalReferencePolicy,
    _transformed_log_prob,
    evaluation_decider,
    observation_features,
    restore_policy,
)


def state(*, phase="takeoff", previous_target_m=None, elapsed_s=0.0):
    return {
        "distance_m": 800.0,
        "elevation_m": 80.0,
        "remaining_distance_m": 800.0,
        "height_above_target_m": 100.0,
        "along_velocity_mps": 0.0,
        "vertical_velocity_mps": 0.0,
        "attitude_rad": 0.0,
        "angular_rate_radps": 0.0,
        "fuel_kg": 6300.0,
        "elapsed_s": elapsed_s,
        "phase": phase,
        "previous_target_m": previous_target_m,
    }


def scenario_json(distance, elevation):
    return {
        "mission": {
            "transfer_route": {"source_pad_id": "source", "target_pad_id": "target"}
        },
        "world": {
            "landing_pads": [
                {"id": "source", "center_x_m": 0.0, "surface_y_m": 0.0},
                {
                    "id": "target",
                    "center_x_m": distance,
                    "surface_y_m": elevation,
                },
            ]
        },
    }


class PhysicalReferencePolicyTest(unittest.TestCase):
    def test_features_use_fixed_scales_and_distinguish_missing_previous_target(self):
        features = observation_features(state())
        self.assertEqual(len(features), len(FEATURES))
        self.assertAlmostEqual(features[0], 800.0 / 1200.0)
        self.assertAlmostEqual(features[1], 80.0 / 160.0)
        self.assertEqual(features[FEATURES.index("previous_target_fraction")], 0.0)
        self.assertEqual(features[FEATURES.index("has_previous_target")], 0.0)
        self.assertEqual(features[FEATURES.index("phase_takeoff")], 1.0)
        self.assertEqual(features[FEATURES.index("phase_boost")], 0.0)

        with_previous = observation_features(
            state(phase="boost", previous_target_m=320.0)
        )
        self.assertEqual(with_previous[FEATURES.index("previous_target_fraction")], 1.0)
        self.assertEqual(with_previous[FEATURES.index("has_previous_target")], 1.0)
        self.assertEqual(with_previous[FEATURES.index("phase_boost")], 1.0)
        self.assertEqual(with_previous[FEATURES.index("phase_takeoff")], 0.0)

    def test_batched_transformed_log_probability_is_per_decision(self):
        torch.set_num_threads(1)
        policy = PhysicalReferencePolicy()
        observations = torch.tensor(
            [observation_features(state()), observation_features(state(phase="boost"))],
            dtype=torch.float32,
        )
        mean, log_std, _ = policy(observations)
        latent = torch.tensor([0.2, -0.4], dtype=torch.float32)
        batched = _transformed_log_prob(mean, log_std, latent)
        self.assertEqual(tuple(batched.shape), (2,))
        singles = torch.stack(
            [
                _transformed_log_prob(mean[i], log_std[i], latent[i])
                for i in range(2)
            ]
        )
        torch.testing.assert_close(batched, singles)

    def test_actor_is_bounded_and_evaluation_callbacks_are_fresh_and_deterministic(self):
        policy = PhysicalReferencePolicy()
        generator = torch.Generator().manual_seed(83)
        actions = [policy.act(state(phase="boost"), generator)[0] for _ in range(200)]
        self.assertTrue(all(ACTION_MIN_M <= action <= ACTION_MAX_M for action in actions))

        weights = policy.weights()
        first = evaluation_decider(weights)
        second = evaluation_decider(weights)
        self.assertIsNot(first, second)
        self.assertEqual(first(state(phase="boost")), second(state(phase="boost")))

        with TemporaryDirectory() as tmp:
            checkpoint = Path(tmp) / "weights.json"
            checkpoint.write_text(json.dumps({"weights": weights}))
            self.assertEqual(restore_policy(checkpoint).weights(), weights)

    def test_rejects_phases_outside_frozen_takeoff_and_boost_vocabulary(self):
        with self.assertRaisesRegex(ValueError, "unsupported.*phase"):
            observation_features(state(phase="coast"))


class PhysicalReferenceFitTest(unittest.TestCase):
    def test_mock_fit_checkpoint_can_fork_weights_and_optimizer(self):
        torch.set_num_threads(1)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            native_path = root / "pd_coast_native.so"
            native_path.write_bytes(b"mock native module")
            scenarios = []
            rows = []
            for index in range(2):
                scenario = root / f"scenario-{index}.json"
                scenario.write_text(json.dumps(scenario_json(800.0 + index, 80.0)))
                scenarios.append(scenario)
                rows.append(
                    {
                        "distance_m": 800.0 + index,
                        "elevation_m": 80.0,
                        "scenario": str(scenario),
                    }
                )
            manifest = root / "routes.json"
            manifest.write_text(json.dumps(rows))
            qualification_path = root / "qualification.json"
            qualification_path.write_text(
                json.dumps(
                    {"qualified": True, "native_sha256": digest(native_path)}
                )
            )
            qualification = fit._qualification_binding(
                qualification_path, native_path
            )
            manifest, routes = fit.load_route_manifest(manifest, expected_rows=2)

            source_bindings = {
                name: "a" * 64
                for name in fit.SOURCE_FILES
            }
            source_bindings["physical_reference_policy.py"] = digest(
                fit.HERE / "physical_reference_policy.py"
            )
            flight_calls = []

            def fake_fly(_native, scenario, decide, *, captured):
                self.assertIs(captured, False)
                distance = fit._scenario_geometry(scenario)[0]
                call_state = state(phase="takeoff")
                call_state["distance_m"] = distance
                target = decide(call_state)
                call_state = state(
                    phase="boost", previous_target_m=target, elapsed_s=1.0
                )
                call_state["distance_m"] = distance
                next_target = decide(call_state)
                flight_calls.append((target, next_target))
                outcome = {
                    "landed": True,
                    "fuel_kg": 1400.0,
                    "flight_time_s": 55.0,
                    "touchdown_error_m": 0.2,
                    "overshoot_edge_m": 0.0,
                    "reverse_travel_m": 0.0,
                    "work": 12.0,
                    "requests": 2,
                    "applied": 2,
                }
                return outcome, [
                    {"requested_target_m": target},
                    {"requested_target_m": next_target},
                ]

            output_a = root / "A.json"
            output_b = root / "B.json"
            output_c = root / "C.json"
            progress = []
            with (
                patch.object(fit, "FLIGHTS_PER_FIT", 2),
                patch.object(fit, "UPDATE_FLIGHTS", 1),
                patch.object(fit, "PPO_UPDATES", 2),
                patch.object(fit, "_source_bindings", return_value=source_bindings),
            ):
                fit.fit_routes(
                    object(),
                    routes,
                    route_manifest=manifest,
                    qualification=qualification,
                    native_path=native_path,
                    output_path=output_a,
                    seed=419,
                    flight_fn=fake_fly,
                    progress=progress.append,
                    expected_rows=2,
                )
                checkpoint_a = json.loads(output_a.read_bytes())
                self.assertEqual(checkpoint_a["summary"]["flights"], 2)
                self.assertEqual(checkpoint_a["summary"]["decisions"], 4)
                self.assertEqual(checkpoint_a["summary"]["simulator_work"], 24.0)
                self.assertEqual(checkpoint_a["summary"]["failures"], 0)
                self.assertEqual(len(progress), 2)
                self.assertEqual(checkpoint_a["payload_sha256"], fit._checkpoint_payload_sha256(checkpoint_a))

                fit.fit_routes(
                    object(),
                    routes,
                    route_manifest=manifest,
                    qualification=qualification,
                    native_path=native_path,
                    output_path=output_b,
                    seed=419,
                    resume_checkpoint=output_a,
                    flight_fn=fake_fly,
                    expected_rows=2,
                )
                fit.fit_routes(
                    object(),
                    routes,
                    route_manifest=manifest,
                    qualification=qualification,
                    native_path=native_path,
                    output_path=output_c,
                    seed=419,
                    resume_checkpoint=output_a,
                    flight_fn=fake_fly,
                    expected_rows=2,
                )
                checkpoint_b = json.loads(output_b.read_bytes())
                checkpoint_c = json.loads(output_c.read_bytes())
                self.assertEqual(checkpoint_b["cumulative_flights"], 4)
                self.assertEqual(checkpoint_b["bindings"]["parent_checkpoint"]["sha256"], digest(output_a))
                self.assertEqual(checkpoint_b["weights"], checkpoint_c["weights"])
                self.assertEqual(checkpoint_b["optimizer_state"], checkpoint_c["optimizer_state"])

                decide_a = fit.evaluation_decider(output_a)
                decide_b = fit.evaluation_decider(output_a)
                self.assertIsNot(decide_a, decide_b)
                self.assertEqual(decide_a(state(phase="boost")), decide_b(state(phase="boost")))

            self.assertTrue(all(ACTION_MIN_M <= a <= ACTION_MAX_M for pair in flight_calls for a in pair))

    def test_route_manifest_requires_384_rows_and_absolute_scenarios(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            scenario = root / "scenario.json"
            scenario.write_text(json.dumps(scenario_json(800.0, 0.0)))
            relative_manifest = root / "relative.json"
            relative_manifest.write_text(
                json.dumps(
                    [
                        {
                            "distance_m": 800.0,
                            "elevation_m": 0.0,
                            "scenario": "scenario.json",
                        }
                    ]
                )
            )
            with self.assertRaisesRegex(ValueError, "exactly 384"):
                fit.load_route_manifest(relative_manifest)
            with self.assertRaisesRegex(ValueError, "absolute path"):
                fit.load_route_manifest(relative_manifest, expected_rows=1)


if __name__ == "__main__":
    unittest.main()
