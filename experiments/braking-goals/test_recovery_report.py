"""Proof and unchanged-flight boundaries for the display-only edition."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import recovery_report as report


class ProofBoundaryTests(unittest.TestCase):
    def capture(self, root):
        e = {"integrity_passed": True, "agent_descriptor_unchanged": True,
             "replay": {"complete_episode_verified": True}, "verified_target_landing": True}
        d = {"native_success": True}
        for name, value in (("evaluation.json", e), ("decisions.json", d)):
            (root / name).write_text(json.dumps(value))
        digest = hashlib.sha256((root / "evaluation.json").read_bytes()).hexdigest()
        (root / "seal.json").write_text(json.dumps({"evaluation_sha256": digest}))
        p = {"evaluation_sha256": digest, "decisions_sha256": report.sha(root / "decisions.json"),
             "physical_replay": True, "summary_equality": True, "verified_target_landing": True,
             "controller_and_selection_reconstruction": True}
        (root / "proof.json").write_text(json.dumps(p))
        return p

    def test_joint_reconstruction_is_preserved_as_one_pass(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            original = self.capture(root)
            _, _, normalized = report.validate_capture(root)
            self.assertEqual(report.read(root / "proof.json"), original)
            self.assertEqual(normalized["additional_replay_or_reconstruction_passes"], 0)
            self.assertEqual(normalized["reconstruction_mode"], "one_joint_controller_and_timing_selection_reconstruction")

    def test_missing_reconstruction_cannot_be_normalized_into_a_pass(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            proof = self.capture(root)
            proof["controller_and_selection_reconstruction"] = False
            proof.update(controller_reconstruction=True, planner_reconstruction=True)
            (root / "proof.json").write_text(json.dumps(proof))
            with self.assertRaises(AssertionError):
                report.validate_capture(root)

    def test_a_changed_capture_cannot_reuse_the_original_seal(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.capture(root)
            (root / "evaluation.json").write_text('{}')
            with self.assertRaises(AssertionError):
                report.validate_capture(root)

    def test_capture_reuse_requires_more_than_matching_outcomes(self):
        baseline = {"native_success": True, "fingerprint": "native-commands-a", "timing_selection": "old",
                    "landing_search": {"selector": "old", "chosen_duration_ticks": 1200}}
        candidate = copy.deepcopy(baseline)
        candidate["timing_selection"] = "new"
        candidate["landing_search"]["selector"] = "new"
        self.assertTrue(report.same_flight(baseline, candidate))
        candidate["fingerprint"] = "native-commands-b"
        self.assertFalse(report.same_flight(baseline, candidate))


if __name__ == "__main__":
    unittest.main()
