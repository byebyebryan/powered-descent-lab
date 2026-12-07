import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import torch

from velocity_ppo_policy import (
    ACTION_DELTA_LIMIT_MPS,
    DECISION_TICKS,
    FEATURES,
    FEATURE_SCALES,
    SETTINGS,
    Policy,
    Session,
    _hybrid_log_prob,
    observation_features,
)


def state(
    *,
    distance_m=800.0,
    elevation_m=40.0,
    cargo_kg=250.0,
    remaining_distance_m=800.0,
    height_above_target_m=100.0,
    along_velocity_mps=0.0,
    vertical_velocity_mps=0.0,
    fuel_kg=5000.0,
    attitude_rad=0.0,
    angular_rate_radps=0.0,
):
    return {
        "distance_m": distance_m,
        "elevation_m": elevation_m,
        "cargo_kg": cargo_kg,
        "remaining_distance_m": remaining_distance_m,
        "height_above_target_m": height_above_target_m,
        "along_velocity_mps": along_velocity_mps,
        "vertical_velocity_mps": vertical_velocity_mps,
        "fuel_kg": fuel_kg,
        "attitude_rad": attitude_rad,
        "angular_rate_radps": angular_rate_radps,
    }


class VelocityPpoFeatureTests(unittest.TestCase):
    def test_fixed_feature_scales_cover_native_inputs_and_ignore_extra_flags(self):
        initial = state()
        features = observation_features(initial, 7.0)
        self.assertEqual(len(features), len(FEATURES))
        self.assertAlmostEqual(features[FEATURES.index("distance_fraction")], 800 / 1200)
        self.assertAlmostEqual(features[FEATURES.index("cargo_fraction")], 0.25)
        self.assertAlmostEqual(
            features[FEATURES.index("scheduled_time_fraction")], 7.0 / 17.0
        )
        changed = {**initial, "disturbance_flag": True, "live_disturbance": 0.99}
        self.assertEqual(features, observation_features(changed, 7.0))
        with self.assertRaises(TypeError):
            SETTINGS["learning_rate"] = 0.1
        self.assertEqual(FEATURE_SCALES["fuel_kg"], 6300.0)


class VelocityPpoArmTests(unittest.TestCase):
    def test_launch_and_clock_use_only_launch_state_and_clock(self):
        launch = state(distance_m=700.0, cargo_kg=400.0)
        launch_session = Session(Policy(12), "launch", launch, training=True)
        self.assertEqual(len(launch_session.steps), 1)
        self.assertEqual(launch_session.steps[0]["tick"], 0)
        self.assertEqual(launch_session.steps[0]["scheduled_time_s"], 0.0)
        responses = [
            launch_session.respond(tick, {"untrusted_live_state": tick})
            for tick in DECISION_TICKS
        ]
        self.assertTrue(all(response == responses[0] for response in responses))
        self.assertEqual(len(launch_session.steps), 1)

        clock_session = Session(Policy(13), "clock", launch, training=True)
        for tick in DECISION_TICKS:
            clock_session.respond(tick, {"untrusted_live_state": tick})
        self.assertEqual(len(clock_session.steps), len(DECISION_TICKS))
        for step, tick in zip(clock_session.steps, DECISION_TICKS):
            self.assertAlmostEqual(step["features"][FEATURES.index("distance_fraction")], 700 / 1200)
            self.assertAlmostEqual(
                step["features"][FEATURES.index("scheduled_time_fraction")],
                (tick / 120.0) / 17.0,
            )

    def test_single_refreshes_at_seven_seconds_then_caches_while_clock_advances(self):
        launch = state(distance_m=700.0, cargo_kg=100.0)
        refresh = state(
            distance_m=680.0,
            cargo_kg=300.0,
            along_velocity_mps=25.0,
            vertical_velocity_mps=12.0,
        )
        session = Session(Policy(14), "single", launch, training=True)
        for tick in DECISION_TICKS:
            current = refresh if tick == 840 else state(distance_m=10_000.0 + tick)
            if tick == DECISION_TICKS[0]:
                current = {"must_be_ignored": True}
            session.respond(tick, current)

        self.assertEqual(len(session.steps), len(DECISION_TICKS))
        distance_index = FEATURES.index("distance_fraction")
        time_index = FEATURES.index("scheduled_time_fraction")
        cargo_index = FEATURES.index("cargo_fraction")
        self.assertAlmostEqual(session.steps[0]["features"][distance_index], 700 / 1200)
        self.assertAlmostEqual(session.steps[0]["features"][time_index], 4 / 17)
        for step, tick in zip(session.steps[1:], DECISION_TICKS[1:]):
            self.assertAlmostEqual(step["features"][distance_index], 680 / 1200)
            self.assertAlmostEqual(step["features"][cargo_index], 0.3)
            self.assertAlmostEqual(
                step["features"][time_index], (tick / 120.0) / 17.0
            )

    def test_repeated_normal_observes_each_slot_and_stale_uses_launch_plus_clock(self):
        launch = state(distance_m=700.0)
        current_states = [
            state(distance_m=500.0 + index * 10.0, along_velocity_mps=index)
            for index, _ in enumerate(DECISION_TICKS)
        ]
        normal = Session(Policy(15), "repeated", launch, training=True)
        stale = Session(
            Policy(16), "repeated", launch, training=True, observations="stale"
        )
        for tick, current in zip(DECISION_TICKS, current_states):
            normal.respond(tick, current)
            stale.respond(tick, current)

        distance_index = FEATURES.index("distance_fraction")
        velocity_index = FEATURES.index("along_velocity_fraction")
        time_index = FEATURES.index("scheduled_time_fraction")
        for index, (live_step, stale_step, tick) in enumerate(
            zip(normal.steps, stale.steps, DECISION_TICKS)
        ):
            self.assertAlmostEqual(
                live_step["features"][distance_index], current_states[index]["distance_m"] / 1200
            )
            self.assertAlmostEqual(
                live_step["features"][velocity_index], index / 80.0
            )
            self.assertAlmostEqual(stale_step["features"][distance_index], 700 / 1200)
            self.assertAlmostEqual(stale_step["features"][velocity_index], 0.0)
            self.assertAlmostEqual(
                stale_step["features"][time_index], (tick / 120.0) / 17.0
            )

    def test_single_keeps_launch_snapshot_when_seven_second_slot_is_skipped(self):
        launch = state(distance_m=700.0)
        session = Session(Policy(22), "single", launch, training=True)
        session.respond(480, state(distance_m=600.0))
        session.respond(1080, state(distance_m=100.0))
        self.assertEqual(len(session.steps), 2)
        self.assertAlmostEqual(
            session.steps[1]["features"][FEATURES.index("distance_fraction")],
            700 / 1200,
        )
        self.assertAlmostEqual(
            session.steps[1]["features"][FEATURES.index("scheduled_time_fraction")],
            9 / 17,
        )

    def test_only_scheduled_physics_ticks_are_eligible(self):
        session = Session(Policy(17), "clock", state(), training=False)
        self.assertIsNone(session.respond(479, None))
        self.assertIsNone(session.respond(481, None))
        self.assertIsNone(session.respond(2041, None))


class VelocityPpoLearningTests(unittest.TestCase):
    def test_hybrid_log_probability_and_ppo_ratio_are_per_decision(self):
        old_logits = torch.tensor([[0.2, -0.1], [-0.3, 0.4], [0.1, 0.2]])
        new_logits = torch.tensor([[0.0, 0.3], [0.2, -0.1], [-0.4, 0.5]])
        old_mean = torch.tensor([[0.1, -0.2], [0.0, 0.4], [-0.2, 0.3]])
        new_mean = old_mean + 0.15
        log_std = torch.full((3, 2), -0.5)
        latent = torch.tensor([[1.0, -0.5], [-0.3, 0.2], [0.4, -0.1]])
        modes = torch.tensor([0, 1, 1])
        old_logp = _hybrid_log_prob(old_logits, old_mean, log_std, modes, latent)
        new_logp = _hybrid_log_prob(new_logits, new_mean, log_std, modes, latent)
        ratio = torch.exp(new_logp - old_logp)
        self.assertEqual(tuple(old_logp.shape), (3,))
        self.assertEqual(tuple(ratio.shape), (3,))
        expected_release_ratio = torch.exp(
            torch.log_softmax(new_logits[0], dim=-1)[0]
            - torch.log_softmax(old_logits[0], dim=-1)[0]
        )
        torch.testing.assert_close(ratio[0], expected_release_ratio)

        shifted_release_mean = old_mean.clone()
        shifted_release_mean[0] += 100.0
        shifted_logp = _hybrid_log_prob(
            old_logits, shifted_release_mean, log_std, modes, latent
        )
        torch.testing.assert_close(shifted_logp[0], old_logp[0])

    def test_tracking_outputs_are_bounded_tanh_velocity_deltas(self):
        policy = Policy(20)
        with torch.no_grad():
            policy._model.mode_logits.weight.zero_()
            policy._model.mode_logits.bias.copy_(torch.tensor([-20.0, 20.0]))
            policy._model.delta_mean.weight.zero_()
            policy._model.delta_mean.bias.copy_(torch.tensor([100.0, -100.0]))
        session = Session(policy, "clock", state(), training=False)
        action = session.respond(480, None)
        self.assertIsInstance(action, list)
        self.assertEqual(len(action), 2)
        self.assertLessEqual(abs(action[0]), ACTION_DELTA_LIMIT_MPS)
        self.assertLessEqual(abs(action[1]), ACTION_DELTA_LIMIT_MPS)

    def test_updates_use_saved_whole_episode_rewards_and_return_json_scalars(self):
        policy = Policy(18)
        before = {
            name: value.detach().clone()
            for name, value in policy._model.state_dict().items()
        }
        flights = []
        for reward in (-1.0, 0.5, 2.0):
            session = Session(policy, "launch", state(), training=True)
            flights.append({"steps": session.steps, "reward": reward})
        result = policy.update(flights)

        self.assertEqual(policy.updates, 1)
        self.assertEqual(result["updates"], 1)
        self.assertEqual(result["flights"], 3)
        self.assertEqual(result["decisions"], 3)
        json.dumps(result, allow_nan=False)
        self.assertTrue(
            any(
                not torch.equal(before[name], value)
                for name, value in policy._model.state_dict().items()
            )
        )

    def test_seeded_sampling_restore_determinism_and_create_only_save(self):
        launch = state()
        first = Policy(19)
        same_seed = Policy(19)
        first_session = Session(first, "clock", launch, training=True)
        same_seed_session = Session(same_seed, "clock", launch, training=True)
        for tick in DECISION_TICKS[:2]:
            self.assertEqual(
                first_session.respond(tick, state(distance_m=1.0)),
                same_seed_session.respond(tick, state(distance_m=2.0)),
            )
        self.assertEqual(first_session.steps, same_seed_session.steps)

        with TemporaryDirectory() as temporary:
            checkpoint = Path(temporary) / "policy.json"
            first.save(checkpoint)
            original_bytes = checkpoint.read_bytes()
            restored = Policy.load(checkpoint)
            self.assertEqual(restored.updates, first.updates)
            before_compare = Session(first, "repeated", launch, training=False)
            after_compare = Session(restored, "repeated", launch, training=False)
            for tick in DECISION_TICKS:
                observed = state(distance_m=900.0 - tick / 10.0)
                self.assertEqual(
                    before_compare.respond(tick, observed),
                    after_compare.respond(tick, observed),
                )
            with self.assertRaises(FileExistsError):
                first.save(checkpoint)
            self.assertEqual(checkpoint.read_bytes(), original_bytes)

            next_a = Session(first, "clock", launch, training=True)
            next_b = Session(restored, "clock", launch, training=True)
            self.assertEqual(next_a.respond(480, None), next_b.respond(480, None))
            self.assertEqual(next_a.steps, next_b.steps)


if __name__ == "__main__":
    unittest.main()
