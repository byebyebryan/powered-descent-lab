"""Checks validation and JSON-safe normalization of live policy decisions."""

import json
import unittest

import numpy

from seq_env import checked_action_index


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


if __name__ == "__main__":
    unittest.main()
