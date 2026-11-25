import json
import unittest

from score_generalization_panel import PANEL, SEEDS, score_panel, unique_fields


class GeneralizationPanelTest(unittest.TestCase):
    def setUp(self):
        rows = json.loads(PANEL.read_bytes())["rows"]
        self.arms = {
            arm: {
                row["id"]: {
                    "verified_landing": True,
                    "fuel_kg": 100.0,
                    "time_s": 10.0,
                    "abs_center_m": 0.5,
                }
                for row in rows
            }
            for arm in [
                "ordinary",
                "constant",
                *(f"{stage}-{seed}" for stage in "ABC" for seed in SEEDS),
            ]
        }

    def test_reproducibility_requires_same_two_seeds_across_signs(self):
        self.arms["B-773"]["short-01-uphill"] = {"verified_landing": False}
        self.arms["B-947"]["long-01-downhill"]["time_s"] = 40.0
        self.arms["A-419"]["short-01-uphill"] = {"verified_landing": False}
        result = score_panel(self.arms)
        self.assertTrue(result["competence"]["A_flat"]["reproducible"])
        self.assertFalse(result["competence"]["A_all_signs"]["reproducible"])
        self.assertTrue(result["competence"]["C_all_signs"]["reproducible"])
        self.assertEqual(result["competence"]["B_all_signs"]["passing_seeds"], [419])
        self.assertFalse(result["competence"]["B_all_signs"]["reproducible"])
        subgroup = result["versus_ordinary"]["B-773"]["short/uphill"]
        self.assertEqual(subgroup["expected_count"], 8)
        self.assertEqual(subgroup["candidate"]["failed_count"], 1)
        self.assertEqual(subgroup["comparison"]["shared_denominator"], 7)
        pair = result["paired_training_comparisons"]["B-419/A-419"]["uphill"]
        self.assertEqual(
            pair["paired_counts"]["candidate_only_routes"], ["short-01-uphill"]
        )

    def test_primary_seed_is_required(self):
        self.arms["B-419"]["short-01-downhill"] = {"verified_landing": False}
        report = score_panel(self.arms)["competence"]["B_all_signs"]
        self.assertEqual(report["passing_seeds"], [773, 947])
        self.assertFalse(report["reproducible"])

    def test_missing_route_and_missing_arm_leave_no_verdict(self):
        del self.arms["C-947"]["short-01-flat"]
        with self.assertRaisesRegex(ValueError, "C-947.*72"):
            score_panel(self.arms)
        del self.arms["C-947"]
        with self.assertRaisesRegex(ValueError, "nine named checkpoints"):
            score_panel(self.arms)

    def test_duplicate_json_keys_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            json.loads(
                '{"A-419": {"one": {}, "one": {}}}', object_pairs_hook=unique_fields
            )
