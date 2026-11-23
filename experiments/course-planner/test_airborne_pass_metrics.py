import unittest

from airborne_pass_metrics import (
    ALL_REQUESTS,
    BOOTSTRAP_DRAWS,
    IMMEDIATE,
    PPO_ARMS,
    development,
    evaluation,
    _bootstrap_shared_saving,
)


def outcome(*, landed=True, fuel=100.0, work=100, requests=0, applied=0, rejected=0, command="tape"):
    return {
        "landed": landed,
        "fuel_kg": fuel,
        "flight_time_s": 0.0,
        "touchdown_error_m": 0.25 if landed else None,
        "overshoot_edge_m": 0.0,
        "reverse_travel_m": 0.0,
        "work": work,
        "requests": requests,
        "applied": applied,
        "rejected": rejected,
        "commands_sha256": command,
    }


def entry(result, *, steps=()):
    return {"outcome": result, "steps": list(steps), "proof": {"commands_sha256": result["commands_sha256"]}
            if result is not None else {}}


def row(origin, family, phase, strategies):
    return {"origin": origin, "family": family, "phase": phase,
            "offset": 100 if phase == "early" else 200, "strategies": strategies}


def development_rows():
    rows = []
    for index in range(8):
        family = "f1" if index < 4 else "f2"
        time_wins = index in (0, 1, 4, 5)
        direct_fuel = 100.0 if time_wins else 88.0
        time_fuel = 78.0 if time_wins else 100.0
        delayed_time_fuel = 60.0 if time_wins else 100.0
        for phase in ("early", "late"):
            strategies = {}
            direct = outcome(fuel=direct_fuel, command="direct-tape")
            time = outcome(fuel=time_fuel, command="time-tape")
            strategies["direct"] = entry(direct)
            strategies["time"] = entry(time)
            strategies["lateral"] = entry(outcome(fuel=time_fuel, command="time-tape"))
            strategies["combined"] = entry(outcome(fuel=time_fuel, command="time-tape"))
            strategies["direct-after-2"] = entry(outcome(fuel=150.0, command="delay-other"))
            strategies["time-after-2"] = entry(
                outcome(fuel=delayed_time_fuel, command="time-delay-tape"),
                steps=({"action": "wait"}, {"action": "time", "applied": True}),
            )
            strategies["lateral-after-2"] = entry(outcome(fuel=150.0, command="delay-other"))
            strategies["combined-after-2"] = entry(outcome(fuel=150.0, command="delay-other"))
            rows.append(row(f"arc-{index}", family, phase, strategies))
    return rows


class AirborneDevelopmentMetricsTests(unittest.TestCase):
    def test_fixed_ranking_uses_landing_count_then_cost_then_stable_tie_order(self):
        strategies = {}
        for arm, result in (
            ("direct", outcome(fuel=100.0, command="d")),
            ("time", outcome(fuel=90.0, command="t")),
            ("lateral", outcome(fuel=0.0, command="l")),
            ("combined", outcome(fuel=100.0, command="c")),
        ):
            strategies[arm] = entry(result)
        strategies.update({arm: entry(outcome(landed=False, command=arm)) for arm in ALL_REQUESTS[4:]})
        first = row("arc-0", "f1", "early", strategies)
        second_strategies = dict(strategies)
        second_strategies["time"] = entry(outcome(fuel=110.0, command="t"))
        second_strategies["lateral"] = entry(outcome(landed=False, command="l"))
        second = row("arc-0", "f1", "late", second_strategies)

        result = development([first, second])

        self.assertEqual(result["fixed"], "direct")
        self.assertEqual(result["ranking"][0]["verified_landings"], 2)
        self.assertEqual(result["strategies"]["lateral"]["verified_landings"], 1)
        self.assertEqual(result["strategies"]["lateral"]["mean_cost_kg"], 0.0)

        second_strategies["time"] = entry(outcome(fuel=100.0, command="t"))
        second_strategies["lateral"] = entry(outcome(landed=False, command="l"))
        tied = development([first, row("arc-0", "f1", "late", second_strategies)])
        self.assertEqual(tied["fixed"], "time")  # lower mean than the other immediate arms in this panel

    def test_release_counts_opposition_aliases_and_timing_separately(self):
        result = development(development_rows())

        self.assertEqual(result["fixed"], "time")
        self.assertEqual(result["immediate_vs_fixed"]["improving"]["arcs"], 4)
        self.assertEqual(result["immediate_vs_fixed"]["improving"]["families"], ["f1", "f2"])
        self.assertEqual(result["immediate_vs_fixed"]["opposing_choices"]["arcs"], 4)
        self.assertIn("direct", result["immediate_vs_fixed"]["material_challenger_arms"])
        self.assertNotIn("lateral", result["immediate_vs_fixed"]["material_challenger_arms"])
        self.assertTrue(result["release"])
        self.assertTrue(result["timing_supported"])
        self.assertEqual(result["timing"]["benefiting"]["exposures"], 8)
        self.assertEqual(result["timing"]["benefiting"]["arcs"], 4)
        self.assertEqual(result["strategies"]["time-after-2"]["waited_exposures"], 16)


class AirborneEvaluationMetricsTests(unittest.TestCase):
    def eval_rows(self):
        rows = []
        for index in range(12):
            family = "f1" if index < 6 else "f2"
            for phase in ("early", "late"):
                strategies = {
                    "direct": entry(outcome(fuel=100.0, command="direct")),
                    "time": entry(outcome(fuel=50.0, command="time")),
                    "fixed": entry(outcome(fuel=100.0, command="fixed")),
                }
                for arm in PPO_ARMS:
                    failed = arm == "sequential-947" and index == 0 and phase == "early"
                    missing = arm == "single-419" and index == 0 and phase == "early"
                    if missing:
                        strategies[arm] = entry(None)
                    elif failed:
                        strategies[arm] = entry(outcome(landed=False, fuel=6300.0, command=arm))
                    else:
                        fuel = 80.0 if arm == "sequential-419" else 100.0
                        strategies[arm] = entry(
                            outcome(fuel=fuel, work=40, requests=1, applied=1, command=arm),
                            steps=({"action": "wait"},) if arm == "sequential-419" else (),
                        )
                rows.append(row(f"arc-{index}", family, phase, strategies))
        return rows

    def test_physical_gate_uses_direct_only_and_reports_other_comparisons_as_diagnostics(self):
        result = evaluation(self.eval_rows(), "fixed")
        primary = result["physical_gates"]["f1"]["sequential-419"]

        self.assertTrue(primary["passed"])
        self.assertTrue(primary["direct_within_margins"])
        self.assertFalse(primary["other_baseline_margins_diagnostic"]["historical_time"])
        self.assertTrue(primary["other_baseline_margins_diagnostic"]["fixed"])

    def test_primary_adaptive_value_and_sequential_seed_consistency(self):
        result = evaluation(self.eval_rows(), "fixed")

        self.assertTrue(result["seed_consistency"]["passed"])
        self.assertEqual(result["seed_consistency"]["passing_sequential_seeds"],
                         ["sequential-419", "sequential-773"])
        self.assertTrue(result["adaptive_value_supported"])
        self.assertEqual(result["adaptive_value"]["mean_shared_cost_saving_kg_equivalent"], 20.0)
        self.assertGreater(result["adaptive_value"]["bootstrap"]["lower_one_sided_95_kg_equivalent"], 0.0)
        self.assertIn("not an IID reliability guarantee", result["adaptive_value"]["bootstrap"]["method"])
        self.assertFalse(result["timing_causal_claim"])

    def test_missing_outcome_and_physical_failure_are_distinct(self):
        result = evaluation(self.eval_rows(), "fixed")
        single = result["strategies"]["all"]["single-419"]

        self.assertEqual(single["missing_outcomes"], 1)
        self.assertEqual(single["physical_failures"], 0)
        self.assertEqual(single["outcomes_present"], single["exposures"] - 1)

        failed_rows = self.eval_rows()
        failed_rows[1]["strategies"]["single-419"] = entry(
            outcome(landed=False, fuel=6300.0, command="failed"))
        failed_rows[2]["strategies"].pop("single-419")
        single_with_failure = evaluation(failed_rows, "fixed")["strategies"]["all"]["single-419"]
        self.assertEqual(single_with_failure["missing_outcomes"], 2)
        self.assertEqual(single_with_failure["physical_failures"], 1)

    def test_bootstrap_resamples_full_family_clusters_including_zero_shared_origins(self):
        rows = []
        for origin in ("shared", "no-shared"):
            for phase in ("early", "late"):
                shared = origin == "shared"
                strategies = {
                    "candidate": entry(outcome(fuel=90.0, command="candidate") if shared
                                       else outcome(landed=False, command="candidate")),
                    "fixed": entry(outcome(fuel=100.0, command="fixed") if shared
                                   else outcome(landed=False, command="fixed")),
                }
                rows.append(row(origin, "f1", phase, strategies))

        result = _bootstrap_shared_saving(rows, "candidate", "fixed")

        self.assertEqual(result["origin_clusters"], 2)
        self.assertEqual(result["shared_origin_clusters"], 1)
        self.assertEqual(result["shared_landing_exposures"], 2)
        self.assertEqual(result["draws"], BOOTSTRAP_DRAWS)
        self.assertLess(result["valid_draws"], BOOTSTRAP_DRAWS)
        self.assertGreater(result["valid_draws"], 0)
        self.assertEqual(result["lower_one_sided_95_kg_equivalent"], 10.0)

    def test_no_shared_landings_reports_no_interval_or_adaptive_value(self):
        rows = []
        for index in range(2):
            for phase in ("early", "late"):
                strategies = {
                    "direct": entry(outcome(command="direct")),
                    "time": entry(outcome(command="time")),
                    "fixed": entry(outcome(landed=False, fuel=6300.0, command="fixed")),
                }
                for arm in PPO_ARMS:
                    strategies[arm] = entry(outcome(landed=False, fuel=6300.0, command=arm))
                rows.append(row(f"arc-{index}", f"f{index}", phase, strategies))

        result = evaluation(rows, "fixed")

        self.assertFalse(result["adaptive_value_supported"])
        self.assertEqual(result["adaptive_value"]["shared_landing_exposures"], 0)
        self.assertIsNone(result["adaptive_value"]["mean_shared_cost_saving_kg_equivalent"])
        self.assertIsNone(result["adaptive_value"]["bootstrap"]["lower_one_sided_95_kg_equivalent"])

    def test_lost_fixed_landing_blocks_adaptive_value_without_changing_direct_gate(self):
        rows = self.eval_rows()
        rows[0]["strategies"]["direct"] = entry(
            outcome(landed=False, fuel=6300.0, command="direct-failure"))
        rows[0]["strategies"]["sequential-419"] = entry(
            outcome(landed=False, fuel=6300.0, command="primary-failure"))

        result = evaluation(rows, "fixed")

        self.assertTrue(result["physical_gates"]["f1"]["sequential-419"]["passed"])
        self.assertEqual(result["adaptive_value"]["lost_fixed_landings"], 1)
        self.assertFalse(result["adaptive_value"]["zero_lost_fixed_landings"])
        self.assertFalse(result["adaptive_value_supported"])


if __name__ == "__main__":
    unittest.main()
