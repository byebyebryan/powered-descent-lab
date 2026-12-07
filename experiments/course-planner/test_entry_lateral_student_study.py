"""Regression test for the student request boundary and its independent readback."""

import unittest
from unittest.mock import patch

from entry_lateral_student_study import StudentPilot, replay_requests, student_selection


class Actor:
    def __init__(self, requests):
        self.requests = iter(requests)

    def act(self, observation):
        return next(self.requests)


class StudentRequestTest(unittest.TestCase):
    def test_model_only_edits_eligible_x_and_disarm_persists(self):
        raw = [[6, -1], None, [-2, 1], [-2, -3], [-2, -3], [-2, -3]]
        conditions = [(90, 2), (90, -8), (90, -8), (90, -8), (60, -8), (65, -8)]
        pilot = StudentPilot(Actor(raw), "14", {})
        calls = []
        for index, (clearance, vy) in enumerate(conditions):
            obs = {
                "physics_step": index * 60,
                "target_dx_m": 90,
                "mass_kg": 8400,
                "touchdown_clearance_m": clearance,
                "velocity_mps": {"x": -7, "y": vy},
            }
            with patch(
                "entry_lateral_student_study.model.predict", return_value=11.0
            ) as predict:
                calls.append({"observation": obs, "request": pilot.act(obs)})
                self.assertEqual(predict.call_count, int(index == 3))
        self.assertEqual(
            [call["request"] for call in calls],
            [[6, -1], None, [-2, 1], [11, -14], [-2, -3], [-2, -3]],
        )
        self.assertEqual((pilot.disarmed_tick, pilot.eligible), (240, 1))
        with patch(
            "entry_lateral_student_study.model.predict", return_value=11.0
        ) as predict:
            selection, labels = replay_requests(Actor(raw), calls, "14", {})
            self.assertEqual(predict.call_count, 1)
            self.assertEqual(selection, student_selection(pilot))
            self.assertEqual(labels, [])
            calls[3]["request"][1] = -13
            with self.assertRaises(AssertionError):
                replay_requests(Actor(raw), calls, "14", {})
