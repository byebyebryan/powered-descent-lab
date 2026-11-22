import unittest

from landing_objective import (
    GATE_MARGINS,
    METRICS,
    REWARD_SPEC,
    comparison,
    cost_kg,
    material_win,
    reward,
)


def outcome(
    *,
    landed=True,
    fuel=100.0,
    flight_time=10.0,
    touchdown_error=0.25,
    overshoot=0.0,
    reverse=0.0,
    work=100,
    requests=0,
    applied=0,
):
    return {
        "landed": landed,
        "fuel_kg": fuel,
        "flight_time_s": flight_time,
        "touchdown_error_m": touchdown_error if landed else None,
        "overshoot_edge_m": overshoot,
        "reverse_travel_m": reverse,
        "work": work,
        "requests": requests,
        "applied": applied,
    }


def row(candidate=None, baseline=None):
    strategies = {}
    if candidate is not ...:
        strategies["candidate"] = {"outcome": candidate}
    if baseline is not ...:
        strategies["baseline"] = {"outcome": baseline}
    return {"strategies": strategies}


class LandingObjectiveTests(unittest.TestCase):
    def test_exact_absolute_cost_and_reward(self):
        sample = outcome(fuel=100.0, flight_time=3.0, touchdown_error=0.75)
        # 100 kg fuel + 30 kg-equivalent elapsed time + 10 kg-equivalent
        # beyond the 0.25 m touchdown tolerance.
        self.assertEqual(cost_kg(sample), 140.0)
        self.assertEqual(reward(sample), 1.0 - 140.0 / 3000.0)
        self.assertEqual(METRICS, ("fuel_kg", "flight_time_s", "touchdown_error_m"))
        self.assertFalse(REWARD_SPEC["requests_charged"])
        self.assertFalse(REWARD_SPEC["search_work_charged"])
        self.assertFalse(REWARD_SPEC["reward_clipped"])
        self.assertFalse(REWARD_SPEC["direct_relative_scoring"])

    def test_touchdown_error_inside_tolerance_has_no_penalty(self):
        at_tolerance = outcome(touchdown_error=0.25)
        within_tolerance = outcome(touchdown_error=0.10)
        self.assertEqual(cost_kg(at_tolerance), 200.0)
        self.assertEqual(cost_kg(within_tolerance), 200.0)

    def test_native_crash_has_fixed_failure_reward_and_no_cost(self):
        crashed = outcome(landed=False, fuel=6300.0, flight_time=90.0)
        crashed["physical_outcome"] = "crashed"
        crashed["mission_outcome"] = "failure"
        self.assertEqual(reward(crashed), -3.0)
        self.assertIsNone(cost_kg(crashed))
        valid_success_at_fuel_and_time_limits = outcome(fuel=6300.0, flight_time=90.0)
        self.assertGreater(reward(valid_success_at_fuel_and_time_limits), reward(crashed))

    def test_validation_rejects_inconsistent_or_out_of_contract_outcomes(self):
        invalid = [
            {},
            outcome(landed=1),
            outcome(fuel=6300.01),
            outcome(flight_time=90.01),
            outcome(touchdown_error=None),
            outcome(landed=False) | {"touchdown_error_m": 0.0},
            outcome(requests=0, applied=1),
            outcome() | {"work": float("nan")},
        ]
        for sample in invalid:
            with self.subTest(sample=sample):
                with self.assertRaises(ValueError):
                    reward(sample)

    def test_time_gain_can_offset_extra_fuel_without_a_request_charge(self):
        baseline = outcome(fuel=100.0, flight_time=20.0, requests=0, applied=0)
        faster_candidate = outcome(fuel=110.0, flight_time=18.0, requests=1, applied=1)
        self.assertEqual(cost_kg(baseline), 300.0)
        self.assertEqual(cost_kg(faster_candidate), 290.0)
        self.assertAlmostEqual(reward(faster_candidate) - reward(baseline), 10.0 / 3000.0)
        self.assertTrue(material_win(faster_candidate, baseline))

    def test_material_win_uses_inclusive_ten_kg_equivalent_savings(self):
        baseline = outcome(fuel=100.0)
        exact = outcome(fuel=90.0)
        short = outcome(fuel=90.01)
        self.assertTrue(material_win(exact, baseline))
        self.assertFalse(material_win(short, baseline))
        self.assertFalse(material_win(outcome(landed=False), baseline))
        self.assertFalse(material_win(exact, outcome(landed=False)))
        self.assertEqual(GATE_MARGINS["material_cost_savings_kg_equivalent"], 10.0)

    def test_comparison_uses_paired_means_and_inclusive_margins(self):
        rows = [
            row(
                outcome(fuel=105.0, flight_time=11.0, touchdown_error=0.50, work=110),
                outcome(fuel=100.0, flight_time=10.0, touchdown_error=0.25, work=100),
            ),
            row(
                outcome(fuel=90.0, flight_time=9.0, touchdown_error=0.00, work=90),
                outcome(fuel=100.0, flight_time=10.0, touchdown_error=0.25, work=100),
            ),
        ]
        result = comparison(rows, "candidate", "baseline")
        self.assertEqual(result["n"], 2)
        self.assertEqual(result["matched"], 2)
        self.assertEqual(result["shared"], 2)
        self.assertEqual(result["missed"], 0)
        self.assertEqual(result["regained"], 0)
        self.assertEqual(result["mean_deltas"]["fuel_kg"], -2.5)
        self.assertEqual(result["mean_deltas"]["flight_time_s"], 0.0)
        self.assertEqual(result["mean_deltas"]["touchdown_error_m"], 0.0)
        self.assertEqual(result["mean_deltas"]["work"], 0.0)
        self.assertEqual(result["mean_deltas"]["cost_kg"], 0.0)
        self.assertEqual(result["mean_work_delta_matched"], 0.0)
        self.assertTrue(result["within_margins"])

    def test_comparison_margin_limits_are_inclusive(self):
        baseline = outcome(fuel=100.0, flight_time=10.0, touchdown_error=0.25)
        exact_limits = outcome(fuel=105.0, flight_time=11.0, touchdown_error=0.50)
        at_limits = comparison([row(exact_limits, baseline)], "candidate", "baseline")
        self.assertTrue(at_limits["within_margins"])
        self.assertEqual(at_limits["mean_deltas"]["fuel_kg"], 5.0)
        self.assertEqual(at_limits["mean_deltas"]["flight_time_s"], 1.0)
        self.assertEqual(at_limits["mean_deltas"]["touchdown_error_m"], 0.25)

        just_over_time = outcome(fuel=105.0, flight_time=11.0001, touchdown_error=0.50)
        over_limits = comparison([row(just_over_time, baseline)], "candidate", "baseline")
        self.assertFalse(over_limits["within_margins"])

    def test_comparison_reports_missing_outcomes_separately_from_losses(self):
        rows = [
            row(outcome(fuel=100.0), outcome(fuel=100.0)),
            row(..., outcome(fuel=100.0)),
            row(outcome(fuel=100.0), outcome(landed=False)),
            row(outcome(landed=False), ...),
        ]
        result = comparison(rows, "candidate", "baseline")
        self.assertEqual(result["n"], 4)
        self.assertEqual(result["matched"], 2)
        self.assertEqual(result["missing"], 2)
        self.assertEqual(result["missing_candidate"], 1)
        self.assertEqual(result["missing_baseline"], 1)
        self.assertEqual(result["shared"], 1)
        self.assertEqual(result["missed"], 1)
        self.assertEqual(result["regained"], 1)
        self.assertFalse(result["within_margins"])

    def test_comparison_fails_when_candidate_loses_a_baseline_landing(self):
        result = comparison(
            [row(outcome(landed=False), outcome(landed=True))],
            "candidate",
            "baseline",
        )
        self.assertEqual(result["shared"], 0)
        self.assertEqual(result["missed"], 1)
        self.assertEqual(result["regained"], 0)
        self.assertIsNone(result["mean_deltas"]["cost_kg"])
        self.assertFalse(result["within_margins"])

    def test_comparison_rejects_invalid_rows_and_strategy_names(self):
        with self.assertRaises(ValueError):
            comparison([], "candidate", "candidate")
        with self.assertRaises(ValueError):
            comparison([{}], "candidate", "baseline")
        with self.assertRaises(ValueError):
            comparison([row(outcome(landed=1), outcome())], "candidate", "baseline")


if __name__ == "__main__":
    unittest.main()
