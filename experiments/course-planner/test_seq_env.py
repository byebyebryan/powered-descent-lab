"""Checks validation and JSON-safe normalization of live policy decisions."""

import json
import unittest
from unittest.mock import patch

import numpy

from seq_env import checked_action_index, try_correction


class DecisionIndexTests(unittest.TestCase):
    def test_rejects_invalid_action_indices(self):
        for malformed in (-1, 5, True, 1.5):
            with self.subTest(action_index=malformed), self.assertRaisesRegex(
                ValueError, "invalid high-level request index"
            ):
                checked_action_index(malformed)

    def test_normalizes_numpy_integer_to_json_safe_python_int(self):
        action_index = checked_action_index(numpy.int64(1))

        self.assertIs(type(action_index), int)
        self.assertEqual(json.dumps({"action_index": action_index}, allow_nan=False), '{"action_index": 1}')

    def test_correction_trace_carries_native_guard_and_budget_skips(self):
        guard = {"decision": "commit_current", "reason": "delayed_preview_work_limited"}
        requested_previews = []

        class Episode:
            def sequential_catalog(self, request, bank, limit):
                return json.dumps({"endpoints": [
                    {"endpoint_id": "candidate-0"},
                    {"endpoint_id": "candidate-1"},
                    {"endpoint_id": "candidate-2"},
                ]})

            def sequential_preview(self, endpoint_id, limit):
                if endpoint_id is None:
                    return json.dumps({"origin_tick": 60})
                requested_previews.append(endpoint_id)
                if endpoint_id == "candidate-0":
                    return json.dumps({"origin_tick": 60, "endpoint_id": endpoint_id})
                return json.dumps({"preview_skipped": True,
                                   "reason": "preview_work_limit_preserving_direct_fallback",
                                   "work_used": 120})

            def sequential_reject(self, limit):
                return json.dumps({"rejection_guard": guard})

        with patch("seq_env.comparable", return_value=False), \
             patch("seq_env.projected_crossing", return_value=(1.0, 2.0)), \
             patch("seq_env.requested_course", return_value={"lateral": None}), \
             patch("seq_env.shortlist", side_effect=lambda catalog: catalog["endpoints"]):
            status, applied, count, observed_guard, skipped = try_correction(
                Episode(), {"physics_step": 60}, "time", False
            )

        self.assertFalse(applied)
        self.assertEqual(count, 1)
        self.assertEqual(requested_previews, ["candidate-0", "candidate-1"])
        self.assertEqual(status["rejection_guard"], guard)
        self.assertEqual(observed_guard, guard)
        self.assertEqual(skipped, [{"endpoint_id": "candidate-1",
                                    "reason": "preview_work_limit_preserving_direct_fallback",
                                    "work_used": 120}])


if __name__ == "__main__":
    unittest.main()
