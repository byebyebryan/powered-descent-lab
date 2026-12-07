"""Exercise the height-only and post-warm proof boundaries."""

import unittest
from copy import deepcopy
from itertools import product
from math import cos, sin

from entry_lateral_clearance_study import HEIGHTS, checked_pairs, crossing


def scenarios():
    rows = []
    for half, side, speed, replicate in product(
        "AB", ("east", "west"), ("low", "high"), (1, 2)
    ):
        sign = 1 if side == "east" else -1
        for band, height in HEIGHTS.items():
            block = f"{half}-{side}-{speed}-{replicate}"
            row = {
                "block": block,
                "half": half,
                "side": side,
                "speed_band": speed,
                "replicate": replicate,
                "clearance_band": band,
                "clearance_m": height,
                "family": "descending",
                "distance": "far",
                "motion": "toward",
            }
            doc = {
                "id": f"{block}-{band}",
                "name": f"{block}-{band}",
                "initial_state": {
                    "position_m": {
                        "x": -sign * 56,
                        "y": height + 3 * cos(0.05) + 2 * sin(0.05),
                    },
                    "velocity_mps": {
                        "x": sign * (5 if speed == "low" else 9),
                        "y": -12,
                    },
                    "attitude_rad": 0.05,
                },
                "vehicle": {
                    "geometry": {
                        "touchdown_base_offset_m": 3,
                        "touchdown_half_span_m": 2,
                    }
                },
                "mission": {"goal": {"target_pad_id": "target"}},
                "world": {
                    "landing_pads": [
                        {"id": "target", "center_x_m": 0, "surface_y_m": 0}
                    ]
                },
            }
            rows.append((row, doc))
    return rows


class ClearanceProofTest(unittest.TestCase):
    def test_rejects_other_matched_state_changes(self):
        data = scenarios()
        checked_pairs(data)
        changed = deepcopy(data)
        changed[0][1]["initial_state"]["velocity_mps"]["x"] += 0.1
        with self.assertRaises(AssertionError):
            checked_pairs(changed)

    def test_crossing_includes_last_contact_state(self):
        document = {
            "scenario": scenarios()[0][1],
            "trace": [{"tick": 31, "obs": {"target_dx_m": 0.1}}],
            "evaluation": {
                "execution": {
                    "episode": {
                        "final_state": {"position_m": {"x": 0.25}},
                    }
                }
            },
        }
        observation = {"tick": 30, "target_dx_m": 1.0}
        self.assertEqual(
            crossing(document, observation, True),
            {
                "crossed_center": True,
                "signed_touchdown_offset_m": 0.25,
            },
        )
        self.assertEqual(
            crossing(document, None, False),
            {
                "crossed_center": None,
                "signed_touchdown_offset_m": None,
            },
        )
