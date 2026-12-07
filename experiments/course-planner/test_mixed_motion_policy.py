import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import torch

from mixed_motion_policy import (
    FEATURES,
    FEATURE_SCALES,
    REQUEST_LIMIT_MPS,
    Policy,
    observation_features,
)


def observation(
    *,
    dx=400.0,
    height=120.0,
    vx=4.0,
    vy=-2.0,
    sim_time=0.0,
    fuel=6300.0,
    mass=13500.0,
):
    return {
        "sim_time_s": sim_time,
        "physics_step": round(sim_time * 120),
        "position_m": {"x": 10.0, "y": 160.0},
        "velocity_mps": {"x": vx, "y": vy},
        "attitude_rad": 0.15,
        "angular_rate_radps": -0.2,
        "mass_kg": mass,
        "fuel_kg": fuel,
        "gravity_mps2": 1.62,
        "target_dx_m": dx,
        "height_above_target_m": height,
        "target_pad_half_width_m": 32.0,
        "touchdown_clearance_m": max(0.0, height - 2.0),
        "min_hull_clearance_m": max(0.0, height - 1.0),
        "phase": "teacher-must-not-leak",
        "pilot_target": [999.0, 999.0],
        "mission_family": "unknown-to-policy",
    }


class MixedMotionFeatureTests(unittest.TestCase):
    def test_features_use_scaled_signed_physics_and_ignore_unknown_fields(self):
        current = observation(dx=-600.0, height=200.0, sim_time=45.0)
        features = observation_features(current)
        self.assertEqual(len(features), len(FEATURES))
        self.assertAlmostEqual(features[FEATURES.index("target_dx_fraction")], -1.0)
        self.assertAlmostEqual(features[FEATURES.index("height_fraction")], 0.5)
        self.assertAlmostEqual(features[FEATURES.index("elapsed_fraction")], 0.5)
        self.assertAlmostEqual(
            features[FEATURES.index("world_vx_fraction")],
            current["velocity_mps"]["x"] / REQUEST_LIMIT_MPS,
        )
        changed_labels = {
            **current,
            "phase": "different",
            "pilot_target": [-65.0, 65.0],
            "mission_family": "another-family",
            "teacher_action": None,
        }
        self.assertEqual(features, observation_features(changed_labels))
        self.assertEqual(FEATURE_SCALES["target_dx_m"], 600.0)

    def test_invalid_observations_and_requests_are_rejected(self):
        bad = observation()
        bad["target_dx_m"] = float("nan")
        with self.assertRaises(ValueError):
            observation_features(bad)
        with self.assertRaises(ValueError):
            Policy(1, "scripted")
        session = Policy(2, "live").session(True)
        request = session.act(observation())
        if request is not None:
            self.assertEqual(len(request), 2)
            self.assertTrue(all(abs(value) <= REQUEST_LIMIT_MPS for value in request))
        self.assertEqual(len(session.steps), 1)


class MixedMotionViewTests(unittest.TestCase):
    def test_clock_view_reads_only_launch_physics_and_current_time(self):
        first = Policy(12, "live").session(True, view="clock")
        second = Policy(12, "clock").session(True, view="clock")
        launch = observation(dx=500.0, height=250.0)
        self.assertEqual(first.act(launch), second.act(launch))
        future_a = {"sim_time_s": 4.0, "target_dx_m": -9999.0, "phase": "landing"}
        future_b = {"sim_time_s": 4.0, "position_m": None, "pilot_target": [1.0, 2.0]}
        self.assertEqual(first.act(future_a), second.act(future_b))
        self.assertEqual(first.act({"sim_time_s": 8.0}), second.act({"sim_time_s": 8.0}))
        self.assertEqual(len(first.steps), 3)
        dx_index = FEATURES.index("target_dx_fraction")
        time_index = FEATURES.index("elapsed_fraction")
        for step, time_s in zip(first.steps, (0.0, 4.0, 8.0)):
            self.assertAlmostEqual(step["features"][dx_index], 500 / 600)
            self.assertAlmostEqual(step["features"][time_index], time_s / 90.0)

    def test_either_actor_can_be_evaluated_under_the_other_view(self):
        live_actor = Policy(21, "live")
        stale_session = live_actor.session(True, view="clock")
        stale_session.act(observation(dx=300.0))
        stale_session.act({"sim_time_s": 0.5, "target_dx_m": -1000.0})
        self.assertEqual(
            stale_session.steps[0]["features"][FEATURES.index("target_dx_fraction")],
            stale_session.steps[1]["features"][FEATURES.index("target_dx_fraction")],
        )

        clock_actor = Policy(21, "clock")
        live_session = clock_actor.session(True, view="live")
        live_session.act(observation(dx=300.0))
        live_session.act(observation(dx=-300.0, sim_time=0.5))
        self.assertNotEqual(
            live_session.steps[0]["features"][FEATURES.index("target_dx_fraction")],
            live_session.steps[1]["features"][FEATURES.index("target_dx_fraction")],
        )


class MixedMotionLearningTests(unittest.TestCase):
    def test_seeded_initialization_preserves_host_rng_and_save_load_is_exact(self):
        torch.manual_seed(99)
        rng_before = torch.random.get_rng_state().clone()
        first = Policy(33, "live")
        torch.testing.assert_close(torch.random.get_rng_state(), rng_before)
        torch.rand(12)
        second = Policy(33, "live")
        original_session = first.session(True)
        matching_session = second.session(True)
        for time_s in (0.0, 0.5, 1.0):
            obs = observation(dx=500.0 - 50 * time_s, sim_time=time_s)
            self.assertEqual(original_session.act(obs), matching_session.act(obs))
        self.assertEqual(original_session.steps, matching_session.steps)

        with TemporaryDirectory() as temporary:
            checkpoint = Path(temporary) / "policy.json"
            first.save(checkpoint)
            original_bytes = checkpoint.read_bytes()
            restored = Policy.load(checkpoint)
            self.assertEqual(restored.arm, first.arm)
            self.assertEqual(restored.updates, first.updates)
            before = first.session(True)
            after = restored.session(True)
            for time_s in (0.0, 1.5, 3.0):
                obs = observation(dx=350.0, sim_time=time_s)
                self.assertEqual(before.act(obs), after.act(obs))
            self.assertEqual(before.steps, after.steps)
            sampled_before = first.session(False)
            sampled_after = restored.session(False)
            for time_s in (0.0, 0.5, 1.0):
                obs = observation(dx=300.0 - 30 * time_s, sim_time=time_s)
                self.assertEqual(sampled_before.act(obs), sampled_after.act(obs))
            self.assertEqual(sampled_before.steps, sampled_after.steps)
            with self.assertRaises(FileExistsError):
                first.save(checkpoint)
            self.assertEqual(checkpoint.read_bytes(), original_bytes)

    def test_ppo_and_conditional_velocity_imitation_return_finite_json_metrics(self):
        policy = Policy(44, "live")
        sessions = []
        for game_index in range(3):
            session = policy.session(False)
            for decision in range(3):
                session.act(
                    observation(
                        dx=500.0 - 80 * decision,
                        height=200.0 - 20 * decision,
                        sim_time=decision * 0.5,
                    )
                )
            sessions.append((session, [0.1 * (game_index + 1), 0.2, -0.1]))
        before = {
            name: tensor.detach().clone()
            for name, tensor in policy._model.state_dict().items()
        }
        ppo_stats = policy.update(sessions)
        self.assertEqual(ppo_stats["games"], 3)
        self.assertEqual(ppo_stats["decisions"], 9)
        json.dumps(ppo_stats, allow_nan=False)
        self.assertTrue(
            any(
                not torch.equal(before[name], tensor)
                for name, tensor in policy._model.state_dict().items()
            )
        )

        demos = [
            [
                (observation(dx=400.0, sim_time=0.0), None),
                (observation(dx=350.0, sim_time=0.5), [12.0, 18.0]),
                (observation(dx=250.0, sim_time=1.0), [-5.0, 8.0]),
            ],
            [
                (observation(dx=-400.0, sim_time=0.0), [20.0, 15.0]),
                (observation(dx=-350.0, sim_time=0.5), None),
            ],
        ]
        imitation_stats = policy.imitate(demos, epochs=3)
        self.assertEqual(imitation_stats["examples"], 5)
        self.assertEqual(imitation_stats["coast_examples"], 2)
        self.assertEqual(imitation_stats["track_examples"], 3)
        self.assertEqual(imitation_stats["epochs"], 3)
        json.dumps(imitation_stats, allow_nan=False)
        for value in (*ppo_stats.values(), *imitation_stats.values()):
            if isinstance(value, float):
                self.assertTrue(torch.isfinite(torch.tensor(value)))

    def test_clock_imitation_uses_only_launch_state_and_demo_times(self):
        launch = observation(dx=420.0, height=180.0)
        demo_a = [[
            (launch, [10.0, 14.0]),
            ({"sim_time_s": 0.5, "target_dx_m": -5000.0}, None),
        ]]
        demo_b = [[
            (launch, [10.0, 14.0]),
            ({"sim_time_s": 0.5, "position_m": None, "pilot_target": [65.0, -65.0]}, None),
        ]]
        policy_a = Policy(51, "clock")
        policy_b = Policy(51, "clock")
        policy_a.imitate(demo_a, epochs=1)
        policy_b.imitate(demo_b, epochs=1)
        for name, tensor in policy_a._model.state_dict().items():
            torch.testing.assert_close(tensor, policy_b._model.state_dict()[name], rtol=0, atol=0)


if __name__ == "__main__":
    unittest.main()
