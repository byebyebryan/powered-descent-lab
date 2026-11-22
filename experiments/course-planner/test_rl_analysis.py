import json
import unittest

from learner import ACTIONS
from rl_analysis import MARGINS, analyze


BASELINES = ("direct", "always-combined", "pilot-tree")


def outcome(*, landed=True, fuel=100.0, overshoot=100.0, reverse=100.0,
            applied=False, previews=0, work=500):
    return {
        "landed": landed,
        "fuel_kg": fuel,
        "overshoot_edge_m": overshoot,
        "reverse_travel_m": reverse,
        "applied": applied,
        "preview_count": previews,
        "work": work,
    }


def row(origin, family, *, direct=None, lateral=None, time=None, combined=None,
        selected=None):
    outcomes = {
        "direct": direct or outcome(applied=False),
        "lateral": lateral or outcome(applied=True, previews=1),
        "time": time or outcome(applied=True, previews=1),
        "combined": combined or outcome(applied=True, previews=2),
    }
    strategies = {
        "direct": "direct",
        "always-combined": "time",
        "pilot-tree": "combined",
        "rl-101": "lateral",
    }
    strategies.update(selected or {})
    assert set(ACTIONS) == set(outcomes)
    return {
        "origin": origin,
        "family": family,
        "outcomes": outcomes,
        "selected": strategies,
    }


class AnalysisTests(unittest.TestCase):
    def test_lost_baseline_landing_fails_comparability(self):
        first = row("a", "shift", selected={"rl-101": "lateral"})
        second = row(
            "b",
            "shift",
            lateral=outcome(landed=False, fuel=110.0, applied=True, previews=1),
        )

        result = analyze(
            [first, second],
            primary="rl-101",
            baselines=BASELINES,
            shifted_families=("shift",),
        )
        contrast = result["groups"]["shift"]["contrasts"]["direct"]
        self.assertEqual(contrast["lost_baseline_landings"], 1)
        self.assertEqual(contrast["shared_landings"]["count"], 1)
        self.assertFalse(contrast["comparability"]["comparable"])
        self.assertFalse(result["verdict"]["comparable_all_shifts"])

    def test_empty_pairs_and_empty_cohort_are_finite_json(self):
        missed = outcome(landed=False)
        no_shared = row(
            "miss",
            "shift",
            direct=missed,
            lateral=outcome(landed=False, applied=True, previews=1),
            time=outcome(landed=False, applied=True, previews=1),
            combined=outcome(landed=False, applied=True, previews=2),
        )
        result = analyze(
            [no_shared],
            primary="rl-101",
            baselines=BASELINES,
            shifted_families=("shift", "empty"),
        )
        self.assertIsNone(
            result["groups"]["shift"]["contrasts"]["direct"]["shared_landings"]
            ["primary_minus_baseline_mean"]["fuel_kg"]
        )
        self.assertEqual(result["groups"]["empty"]["origins"], 0)
        self.assertIsNone(result["groups"]["empty"]["strategies"]["rl-101"]["mean_utility"])
        self.assertFalse(result["verdict"]["comparable_all_shifts"])
        json.dumps(result, allow_nan=False)

        empty = analyze(
            [], primary="rl-101", baselines=BASELINES, shifted_families=()
        )
        self.assertEqual(empty["verdict"]["status"], "no-shift-families")
        self.assertFalse(empty["verdict"]["comparable_all_shifts"])
        json.dumps(empty, allow_nan=False)

    def test_comparability_includes_declared_boundary_values(self):
        sample = row(
            "edge",
            "shift",
            direct=outcome(fuel=100.0, overshoot=100.0, reverse=100.0),
            lateral=outcome(
                fuel=105.0, overshoot=125.0, reverse=125.0, applied=True, previews=1
            ),
            time=outcome(fuel=100.0, overshoot=100.0, reverse=100.0),
            combined=outcome(fuel=100.0, overshoot=100.0, reverse=100.0),
        )
        result = analyze(
            [sample], primary="rl-101", baselines=BASELINES, shifted_families=("shift",)
        )
        self.assertEqual(result["margins"], MARGINS)
        for baseline in BASELINES:
            self.assertTrue(
                result["groups"]["shift"]["contrasts"][baseline]["comparability"]["comparable"]
            )
        self.assertEqual(
            result["verdict"]["status"], "comparable-across-shifts-no-material-advantage"
        )

        too_much_fuel = row(
            "over",
            "shift",
            direct=outcome(fuel=100.0),
            lateral=outcome(fuel=105.01, applied=True, previews=1),
            time=outcome(fuel=100.0),
            combined=outcome(fuel=100.0),
        )
        failed = analyze(
            [too_much_fuel],
            primary="rl-101",
            baselines=BASELINES,
            shifted_families=("shift",),
        )
        self.assertFalse(
            failed["groups"]["shift"]["contrasts"]["direct"]["comparability"]["comparable"]
        )

    def test_material_advantage_requires_both_strong_baselines_and_all_shifts(self):
        better = row(
            "better",
            "shift-a",
            direct=outcome(),
            lateral=outcome(fuel=94.0, applied=True, previews=1),
            time=outcome(),
            combined=outcome(),
        )
        parity = row(
            "parity",
            "shift-b",
            direct=outcome(),
            lateral=outcome(applied=True, previews=1),
            time=outcome(),
            combined=outcome(),
        )
        result = analyze(
            [better, parity],
            primary="rl-101",
            baselines=BASELINES,
            shifted_families=("shift-a", "shift-b"),
        )
        self.assertTrue(result["verdict"]["comparable_all_shifts"])
        self.assertEqual(result["verdict"]["material_transfer_families"], ["shift-a"])
        self.assertTrue(result["verdict"]["material_transfer_advantage"])
        self.assertEqual(result["verdict"]["status"], "material-transfer-advantage")

    def test_declared_primary_controls_verdict_other_seeds_are_diagnostics(self):
        sample = row(
            "seed-case",
            "shift",
            direct=outcome(fuel=100.0),
            lateral=outcome(fuel=108.0, applied=True, previews=1),
            time=outcome(fuel=100.0),
            combined=outcome(fuel=50.0, overshoot=0.0, reverse=10.0),
            selected={"rl-202": "combined"},
        )
        result = analyze(
            [sample],
            primary="rl-101",
            baselines=BASELINES,
            shifted_families=("shift",),
        )
        self.assertEqual(result["primary"], "rl-101")
        self.assertEqual(result["diagnostic_strategies"], ["rl-202"])
        self.assertEqual(result["groups"]["shift"]["strategies"]["rl-202"]["landed_count"], 1)
        self.assertFalse(result["verdict"]["comparable_all_shifts"])
        self.assertEqual(result["verdict"]["material_transfer_families"], [])
        self.assertEqual(result["evidence_scope"]["proof_assessment"], "not_assessed")


if __name__ == "__main__":
    unittest.main()
