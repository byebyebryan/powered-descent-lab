"""Focused checks for post-study preservation gates and transition metadata."""

import unittest

from airborne_repair_check import (
    WITNESS_ORIGIN, _audited_witness_gate, _stage_passed, _witness_gate, compare_rows,
)


def _record(landed, *, tape="a" * 64, steps=None):
    outcome = dict(landed=landed, commands_sha256=tape, outcome="landed_on_target" if landed else "crashed",
                   mission="success" if landed else "failed_crash", fuel_kg=10., flight_time_s=2., work=30,
                   stop="mission_terminal" if landed else "failed_crash")
    proof = dict(integrity_passed=True, physical_replay=True, controller_reconstruction=True,
                 planner_reconstruction=True, neutral_replay_passes=3,
                 verified_target_landing=landed, archive_sha256="b" * 64,
                 capture_sha256="c" * 64, decisions_sha256="d" * 64)
    return dict(outcome=outcome, proof=proof,
                steps=steps if steps is not None else [dict(tick=0, next_tick=180, action="direct", applied=False)])


def _witness_rows(arms, *, late_landings=None, origin=WITNESS_ORIGIN):
    late_landings = set(arms) if late_landings is None else set(late_landings)
    rows = {}
    for phase in ("early", "late"):
        rows[(origin, phase)] = dict(origin=origin, family="steep-undershoot", phase=phase,
                                     offset=240 if phase == "early" else 540,
                                     strategies={arm: _record(phase == "early" or arm in late_landings)
                                                 for arm in arms})
    return rows


class WitnessGateTests(unittest.TestCase):
    def setUp(self):
        self.arms = ["direct", "time", "lateral", "sequential-419", "sequential-773",
                     "sequential-947", "single-419", "single-773", "single-947"]
        self.pairs = [(arm, arm) for arm in self.arms]
        self.reference = _witness_rows(self.arms, late_landings=set())

    def test_accepts_both_exposures_and_all_nine_rescues(self):
        result = _witness_gate(_witness_rows(self.arms), self.reference, self.pairs, WITNESS_ORIGIN)
        self.assertTrue(result["passed"])
        self.assertEqual(result["candidate_target_landings"], 18)
        self.assertEqual(len(result["late_failures_rescued"]), 9)

    def test_wrong_witness_cannot_pass(self):
        rows = _witness_rows(self.arms)
        result = _witness_gate(rows, self.reference, self.pairs, "heldout-slow-crossings-01")
        self.assertFalse(result["passed"])

    def test_missing_late_rescue_cannot_pass(self):
        candidate = _witness_rows(self.arms, late_landings=set(self.arms[:-1]))
        result = _witness_gate(candidate, self.reference, self.pairs, WITNESS_ORIGIN)
        self.assertFalse(result["passed"])
        self.assertEqual(result["candidate_target_landings"], 17)

    def test_full_panel_must_repeat_every_rescue_even_after_the_witness_passes(self):
        witness = _witness_gate(_witness_rows(self.arms), self.reference, self.pairs, WITNESS_ORIGIN)
        self.assertTrue(witness["passed"])
        for missing in (0, 1, 9):
            with self.subTest(missing=missing):
                candidate = _witness_rows(self.arms, late_landings=self.arms[:len(self.arms) - missing])
                preservation, _ = compare_rows(candidate, self.reference, self.pairs, stage="heldout")
                self.assertTrue(preservation["passed_no_prior_success_losses"])
                audit = dict(passed=True, archives=1296, target_landings=1296 - missing)
                self.assertEqual(_stage_passed(audit, preservation, witness["passed"]), missing == 0)

    def test_all_candidate_outcomes_need_native_verified_replay_receipts(self):
        candidate = _witness_rows(self.arms)
        audit = dict(passed=True, starts=2, strategies=9, archives=18,
                     target_landings=17, neutral_replay_passes=54)
        result = _audited_witness_gate(candidate, self.reference, self.pairs, WITNESS_ORIGIN, audit)
        self.assertFalse(result["passed"])
        self.assertEqual(result["native_verified_target_landings"], 17)


class TransitionMetadataTests(unittest.TestCase):
    def test_extra_native_guard_fields_are_retained_in_program_differences(self):
        old = _record(True)
        current = _record(True, steps=[dict(tick=0, next_tick=180, action="direct", applied=False,
                                           native_guard={"search_rejected": True, "handoff_tick": 180})])
        row_key = (WITNESS_ORIGIN, "early")
        old_row = dict(origin=WITNESS_ORIGIN, family="steep-undershoot", phase="early", offset=240,
                       strategies={"direct": old})
        current_row = dict(old_row, strategies={"direct": current})
        summary, differences = compare_rows({row_key: current_row}, {row_key: old_row},
                                            [("direct", "direct")], stage="witness")
        self.assertTrue(summary["passed_no_prior_success_losses"])
        self.assertEqual(summary["changed_transition_metadata_count"], 1)
        self.assertEqual(differences[0]["candidate_program"][0]["native_guard"],
                         {"search_rejected": True, "handoff_tick": 180})


if __name__ == "__main__":
    unittest.main()
