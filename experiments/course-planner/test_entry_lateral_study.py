"""Regression checks for request ownership and the permanent lateral disarm."""

import unittest
from copy import deepcopy

from entry_lateral_study import LateralPilot, recompute_selection, selection_record


class Actor:
    def __init__(self, requests):
        self.requests = iter(requests)

    def act(self, obs):
        return next(self.requests)


class LateralRequestTest(unittest.TestCase):
    def test_override_preserves_coast_and_vertical_rules_and_cannot_rearm(self):
        requests = [[6, -1], None, [-1, 2], [-2, -3], [-2, -3], [-2, -3], [-2, -3]]
        samples = [
            (90, -7, 2),
            (90, -7, -8),
            (90, -7, -8),
            (90, -7, -8),
            (90, 8, -3),
            (60, -7, -8),
            (65, -7, -8),
        ]
        pilot = LateralPilot(Actor(requests), "14")
        calls = []
        for index, (clearance, vx, vy) in enumerate(samples):
            obs = {
                "physics_step": index * 60,
                "target_dx_m": 90,
                "mass_kg": 8400,
                "touchdown_clearance_m": clearance,
                "velocity_mps": {"x": vx, "y": vy},
            }
            calls.append({"observation": obs, "request": pilot.act(obs)})

        self.assertEqual(
            [call["request"] for call in calls],
            [[6, -1], None, [-1, 2], [20, -14], [-2, -14], [-2, -3], [-2, -3]],
        )
        self.assertEqual(pilot.disarmed_tick, 300)
        self.assertEqual(
            (pilot.eligible, pilot.script_powered, len(pilot.horizontal)), (2, 1, 1)
        )
        self.assertEqual(
            recompute_selection(Actor(requests), calls, "14"), selection_record(pilot)
        )

        altered = deepcopy(calls)
        altered[3]["request"][1] = -13
        with self.assertRaises(AssertionError):
            recompute_selection(Actor(requests), altered, "14")
