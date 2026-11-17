"""Scientific schedule and evidence-reuse contract checks; no native flights."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from braking_shape import ablation, audit, bank, flight_parity, matrix, witness


class BrakingShapeContracts(unittest.TestCase):
    def test_failed_mirror_check_cannot_publish_a_qualified_witness(self):
        study = Mock()
        study.root = Path("/not-used")
        study.declaration = {"rows": [{"id": f"braking-paired-{i:03}", "fuel_used_kg": 1853} for i in (8, 9)]}
        study.summary.return_value = {"native_success": True}
        study.qualify.return_value = "/not-used/capture"
        with patch("braking_shape.fuel", return_value=1445), patch("braking_shape.write") as output, \
                patch("braking_shape.mirror_trace", side_effect=AssertionError("mirror")):
            with self.assertRaises(AssertionError):
                witness(study)
            output.assert_not_called()

    def test_later_phases_require_their_upstream_receipts(self):
        with tempfile.TemporaryDirectory() as folder:
            study = Mock(root=Path(folder))
            for phase in (lambda: matrix(study, True), lambda: ablation(study), lambda: audit(study)):
                with self.assertRaises(FileNotFoundError):
                    phase()
            (study.root / "witness.json").write_text(json.dumps({"qualified": True}))
            with self.assertRaises(FileNotFoundError):
                matrix(study)
            study.summary.assert_not_called()

    def incumbent(self):
        return {"landing_search": {"no_plan": False, "chosen_coast_ticks": 60,
                "chosen_duration_ticks": 7920, "chosen_vertical_shape_mps2": None}}

    def test_profiles_share_only_the_declared_unshaped_incumbent(self):
        old = self.incumbent()
        zero, shaped = bank(old, 0), bank(old, 2)
        self.assertEqual(zero[0], shaped[0])
        self.assertEqual(shaped[0]["horizontal_braking_bias"], 0)
        self.assertTrue(all(c["horizontal_braking_bias"] == 2 for c in shaped[1:]))
        timing = lambda cs: {(c["coast_ticks"], c["duration_ticks"]) for c in cs}
        self.assertEqual(timing(zero), timing(shaped))
        self.assertIn((90, 5760), timing(zero))
        self.assertLess(len(shaped), 512)
        self.assertTrue(all(c["coast_ticks"]+c["duration_ticks"]+4 <= 10800 for c in shaped))

    def test_vertical_shape_is_fixed_without_adding_hidden_menu_choices(self):
        old = self.incumbent()
        old["landing_search"]["chosen_vertical_shape_mps2"] = .5
        self.assertTrue(all(c["vertical_shape_mps2"] == .5 for c in bank(old, 1)))
        old["landing_search"].update(no_plan=True, chosen_coast_ticks=None,
                                     chosen_duration_ticks=None, chosen_vertical_shape_mps2=None)
        self.assertTrue(all(c["horizontal_braking_bias"] == 1 and c["vertical_shape_mps2"] is None for c in bank(old, 1)))

    def test_reuse_requires_execution_state_fingerprint_and_selected_timing(self):
        original = {**self.incumbent(), "fingerprint": "a", "physics_steps": 7980,
                    "native_success": True, "observation": {"fuel_kg": 4447.1}}
        changed_label = copy.deepcopy(original)
        changed_label["landing_search"]["selector"] = "new"
        flight_parity(original, changed_label)
        for key, value in (("fingerprint", "b"), ("physics_steps", 7982),
                           ("observation", {"fuel_kg": 4447.0}), ("native_success", False)):
            altered = copy.deepcopy(changed_label)
            altered[key] = value
            with self.assertRaises(AssertionError):
                flight_parity(original, altered)
        altered = copy.deepcopy(changed_label)
        altered["landing_search"]["chosen_duration_ticks"] = 5760
        with self.assertRaises(AssertionError):
            flight_parity(original, altered)


if __name__ == "__main__":
    unittest.main()
