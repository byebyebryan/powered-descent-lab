import unittest

from paired_landing_metrics import score_pairs


def landed(*, fuel=100.0, time=10.0, center=0.25):
    return {
        "verified_landing": True,
        "fuel_kg": fuel,
        "time_s": time,
        "abs_center_m": center,
    }


def failed():
    return {"verified_landing": False}


class PairedLandingMetricsTests(unittest.TestCase):
    def test_requires_exact_route_sets_and_unique_expected_routes(self):
        with self.assertRaisesRegex(ValueError, "missing routes"):
            score_pairs(["a", "b"], {"a": landed()}, {"a": landed(), "b": landed()})
        with self.assertRaisesRegex(ValueError, "unexpected routes"):
            score_pairs(
                ["a"], {"a": landed(), "other": landed()}, {"a": landed()}
            )
        with self.assertRaisesRegex(ValueError, "duplicate"):
            score_pairs(["a", "a"], {"a": landed()}, {"a": landed()})

    def test_counts_gains_losses_both_failures_and_shared_denominator(self):
        routes = ["shared", "candidate-only", "baseline-only", "both-failed"]
        candidate = {
            "shared": landed(fuel=90.0),
            "candidate-only": landed(fuel=80.0),
            "baseline-only": failed(),
            "both-failed": failed(),
        }
        baseline = {
            "shared": landed(fuel=100.0),
            "candidate-only": failed(),
            "baseline-only": landed(fuel=110.0),
            "both-failed": failed(),
        }

        result = score_pairs(routes, candidate, baseline)

        self.assertEqual(
            result["candidate"],
            {
                "expected_count": 4,
                "verified_count": 2,
                "failed_count": 2,
                "gains": 1,
                "losses": 1,
                "both_failed": 1,
                "shared_denominator": 1,
                "reliability_pass": False,
            },
        )
        self.assertEqual(result["baseline"]["gains"], 1)
        self.assertEqual(result["baseline"]["losses"], 1)
        self.assertEqual(result["baseline"]["shared_denominator"], 1)
        self.assertEqual(
            result["paired_counts"]["candidate_only_routes"], ["candidate-only"]
        )
        self.assertEqual(
            result["paired_counts"]["baseline_only_routes"], ["baseline-only"]
        )
        self.assertEqual(result["paired_counts"]["both_failed_routes"], ["both-failed"])
        self.assertEqual(result["comparison"]["route_deltas"][0]["route"], "shared")

    def test_requires_boolean_verification_and_finite_nonnegative_verified_metrics(self):
        bad_entries = (
            ({"verified_landing": 1}, "verified_landing must be a bool"),
            ({"verified_landing": True, "fuel_kg": 10.0, "time_s": 2.0}, "abs_center_m"),
            (landed(fuel=-1.0), "finite and nonnegative"),
            (landed(time=float("nan")), "finite and nonnegative"),
            (landed(center=True), "finite number"),
            (landed(fuel=6300.01), "must not exceed 6300"),
            (landed(time=90.01), "must not exceed 90"),
            (landed(center=10**400), "finite number"),
        )
        for row, message in bad_entries:
            with self.subTest(row=row, message=message):
                with self.assertRaisesRegex(ValueError, message):
                    score_pairs(["r"], {"r": row}, {"r": landed()})

    def test_nonlanding_rows_may_omit_physical_metrics(self):
        result = score_pairs(["r"], {"r": failed()}, {"r": failed()})

        self.assertEqual(result["candidate"]["verified_count"], 0)
        self.assertEqual(result["paired_counts"]["both_failed"], 1)
        self.assertEqual(result["comparison"]["status"], "no_shared_verified_routes")
        self.assertFalse(result["passed"])

    def test_inclusive_threshold_equality_passes_all_three_margins(self):
        routes = ["r1", "r2"]
        candidate = {route: landed(fuel=105.0, time=11.0, center=0.5) for route in routes}
        baseline = {route: landed(fuel=100.0, time=10.0, center=0.25) for route in routes}

        result = score_pairs(routes, candidate, baseline)

        self.assertEqual(result["comparison"]["mean_fuel_change_percent"], 5.0)
        self.assertEqual(result["comparison"]["mean_time_delta_s"], 1.0)
        self.assertEqual(result["comparison"]["mean_abs_center_delta_m"], 0.25)
        self.assertTrue(result["comparison"]["fuel_margin_pass"])
        self.assertTrue(result["comparison"]["time_margin_pass"])
        self.assertTrue(result["comparison"]["abs_center_margin_pass"])
        self.assertTrue(result["passed"])

    def test_means_and_deltas_use_only_shared_verified_routes(self):
        routes = ["shared-a", "candidate-only", "baseline-only", "shared-b", "both-failed"]
        candidate = {
            "shared-a": landed(fuel=80.0, time=12.0, center=0.5),
            "candidate-only": landed(fuel=6300.0, time=90.0, center=100.0),
            "baseline-only": failed(),
            "shared-b": landed(fuel=120.0, time=12.0, center=0.5),
            "both-failed": failed(),
        }
        baseline = {
            "shared-a": landed(fuel=100.0, time=10.0, center=0.25),
            "candidate-only": failed(),
            "baseline-only": landed(fuel=1.0, time=0.0, center=0.0),
            "shared-b": landed(fuel=100.0, time=14.0, center=0.75),
            "both-failed": failed(),
        }

        result = score_pairs(routes, candidate, baseline)
        comparison = result["comparison"]

        self.assertEqual(comparison["shared_denominator"], 2)
        self.assertEqual(comparison["mean_candidate_fuel_kg"], 100.0)
        self.assertEqual(comparison["mean_baseline_fuel_kg"], 100.0)
        self.assertEqual(comparison["mean_fuel_change_percent"], 0.0)
        self.assertEqual(comparison["mean_time_delta_s"], 0.0)
        self.assertEqual(comparison["mean_abs_center_delta_m"], 0.0)
        self.assertEqual(
            [row["route"] for row in comparison["route_deltas"]], ["shared-a", "shared-b"]
        )

    def test_missing_comparison_is_not_a_full_pass(self):
        no_shared = score_pairs(
            ["a", "b"], {"a": landed(), "b": failed()}, {"a": failed(), "b": landed()}
        )
        self.assertFalse(no_shared["comparison"]["available"])
        self.assertIsNone(no_shared["comparison"]["mean_time_delta_s"])
        self.assertFalse(no_shared["comparison"]["passed"])
        self.assertFalse(no_shared["passed"])

        zero_reference = score_pairs(
            ["a"], {"a": landed(fuel=10.0)}, {"a": landed(fuel=0.0)}
        )
        self.assertEqual(zero_reference["comparison"]["status"], "zero_reference_fuel")
        self.assertFalse(zero_reference["comparison"]["available"])
        self.assertIsNone(zero_reference["comparison"]["mean_fuel_change_percent"])
        self.assertIsNone(zero_reference["comparison"]["worst_regressions"]["fuel_percent"])
        self.assertFalse(zero_reference["passed"])

        unrepresentable = score_pairs(
            ["a"], {"a": landed(fuel=6300.0)}, {"a": landed(fuel=1e-320)}
        )
        self.assertEqual(
            unrepresentable["comparison"]["status"], "unrepresentable_fuel_change"
        )
        self.assertFalse(unrepresentable["comparison"]["available"])
        self.assertIsNone(unrepresentable["comparison"]["mean_fuel_change_percent"])
        self.assertIsNone(
            unrepresentable["comparison"]["worst_regressions"]["fuel_percent"]
        )

    def test_worst_delta_ties_are_lexical_and_undefined_percent_rows_are_excluded(self):
        routes = ["z-route", "a-route", "zero-baseline"]
        candidate = {
            "z-route": landed(fuel=105.0, time=11.0, center=0.5),
            "a-route": landed(fuel=205.0, time=12.0, center=0.75),
            "zero-baseline": landed(fuel=4.0, time=10.0, center=0.25),
        }
        baseline = {
            "z-route": landed(fuel=100.0, time=10.0, center=0.25),
            "a-route": landed(fuel=200.0, time=11.0, center=0.5),
            "zero-baseline": landed(fuel=0.0, time=10.0, center=0.25),
        }

        result = score_pairs(routes, candidate, baseline)
        worst = result["comparison"]["worst_regressions"]

        self.assertEqual(worst["fuel_kg"]["delta_kg"], 5.0)
        self.assertEqual(worst["fuel_kg"]["tied_routes"], ["a-route", "z-route"])
        self.assertEqual(worst["fuel_kg"]["route"], "a-route")
        self.assertEqual(worst["fuel_percent"]["delta_percent"], 5.0)
        self.assertEqual(worst["fuel_percent"]["route"], "z-route")
        self.assertEqual(worst["fuel_percent"]["tied_routes"], ["z-route"])
        self.assertEqual(worst["time_s"]["delta_s"], 1.0)
        self.assertEqual(worst["time_s"]["tied_routes"], ["a-route", "z-route"])
        self.assertEqual(worst["abs_center_m"]["delta_m"], 0.25)
        self.assertEqual(worst["abs_center_m"]["tied_routes"], ["a-route", "z-route"])
        self.assertTrue(result["comparison"]["available"])


if __name__ == "__main__":
    unittest.main()
