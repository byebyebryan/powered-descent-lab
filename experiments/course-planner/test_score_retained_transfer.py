"""Evidence checks specific to the retrospective flat-transfer benchmark."""

import unittest
from hashlib import sha256

from score_retained_transfer import metric_row


class RetainedOutcomeTests(unittest.TestCase):
    def setUp(self):
        self.inputs = {("model.json", "frozen-weights")}
        self.row = {
            "archive": "case.tar.gz",
            "distance": 100,
            "intact": True,
            "mirror": False,
            "prepare": None,
            "trace": [{"tick": 0, "request": 1.0}],
            "proof": {
                "verified_target_landing": True,
                "input_files": [
                    {"path": "/original/run/model.json", "sha256": "frozen-weights"}
                ],
            },
            "outcome": {
                "physical": "landed_on_target",
                "mission": "success",
                "landed": True,
                "fuel_kg": 100.0,
                "flight_time_s": 15.0,
                "touchdown_error_m": 0.3,
                "commands_sha256": "recorded-commands",
                "poly_work": 0,
                "first_poly_command": None,
                "handoff": {},
                "first_terminal_transfer_command_applied": True,
            },
        }
        trace_hash = sha256(b'[{"request":1.0,"tick":0}]\n').hexdigest()
        self.audit = {
            "request_trace_digest_by_distance": {"100": trace_hash},
            "command_digest_by_distance": {"100": "recorded-commands"},
        }

    def score(self):
        return metric_row(self.row, self.audit, self.inputs)

    def test_reads_landing_and_keeps_verified_failure(self):
        self.assertEqual(
            self.score(),
            {
                "verified_landing": True,
                "fuel_kg": 100.0,
                "time_s": 15.0,
                "abs_center_m": 0.3,
            },
        )
        self.row["outcome"].update(
            physical="crashed", mission="failure", landed=False, touchdown_error_m=None
        )
        self.row["proof"]["verified_target_landing"] = False
        self.assertFalse(self.score()["verified_landing"])

    def test_rejects_mission_and_landing_flag_disagreement(self):
        self.row["outcome"]["mission"] = "failure"
        with self.assertRaisesRegex(ValueError, "landing evidence"):
            self.score()

    def test_rejects_wrong_policy_and_mismatched_request_history(self):
        self.row["proof"]["input_files"][0]["sha256"] = "other-weights"
        with self.assertRaisesRegex(ValueError, "input binding"):
            self.score()
        self.row["trace"][0]["request"] = 0.75
        with self.assertRaisesRegex(ValueError, "audited flight"):
            self.score()
