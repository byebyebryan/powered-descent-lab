import json
import unittest

import learner


def outcome(fuel=1000.0, overshoot=200.0, reverse=225.0, landed=True, applied=True, previews=1):
    return dict(
        fuel_kg=fuel,
        overshoot_edge_m=overshoot,
        reverse_travel_m=reverse,
        landed=landed,
        applied=applied,
        preview_count=previews,
        work=5000,
    )


def row(origin=0, x=0.0, y=0.0):
    outcomes = {a: outcome(applied=False) for a in learner.ACTIONS}
    outcomes["direct"]["preview_count"] = 0
    return dict(origin=str(origin), family="test", features=[x, y, 800.0, 50.0, 8.0], outcomes=outcomes)


class ScoringTests(unittest.TestCase):
    def test_material_separate_from_acceptance_and_capped_savings(self):
        r = row()
        self.assertEqual(learner.utility(r, "direct"), 0)
        self.assertFalse(learner.material(r, "direct"))
        r["outcomes"]["lateral"] = outcome(fuel=950.0, overshoot=125.0)
        self.assertAlmostEqual(learner.utility(r, "lateral"), 0.6 * 0.5 + 0.4 * 0.75 - 0.06)
        self.assertTrue(learner.material(r, "lateral"))
        r["outcomes"]["time"] = outcome(fuel=999.0, overshoot=199.0)
        self.assertTrue(learner.safe(r, "time"))
        self.assertFalse(learner.material(r, "time"))
        r["outcomes"]["combined"] = outcome(fuel=1.0, overshoot=0)
        self.assertAlmostEqual(learner.utility(r, "combined"), 0.94)

    def test_landing_quality_and_preview_cost(self):
        r = row()
        for key, value in (("landed", False), ("fuel_kg", 1101),
                           ("overshoot_edge_m", 226), ("reverse_travel_m", 251)):
            with self.subTest(key=key):
                r["outcomes"]["time"] = outcome()
                r["outcomes"]["time"][key] = value
                self.assertFalse(learner.safe(r, "time"))
                self.assertLess(learner.utility(r, "time"), -3.0)
                self.assertFalse(learner.material(r, "time"))
        r["outcomes"]["time"] = outcome(fuel=1100, overshoot=225, reverse=250)
        self.assertTrue(learner.safe(r, "time"))
        r["outcomes"]["time"] = outcome(applied=False, previews=4)
        self.assertAlmostEqual(learner.utility(r, "time"), -0.09)
        self.assertFalse(learner.material(r, "time"))
        r["outcomes"]["direct"]["landed"] = False
        r["outcomes"]["time"] = outcome(previews=2)
        self.assertAlmostEqual(learner.utility(r, "time"), 1.93)
        self.assertTrue(learner.material(r, "time"))
        r["outcomes"]["time"]["landed"] = False
        self.assertAlmostEqual(learner.utility(r, "time"), -0.07)
        self.assertFalse(learner.material(r, "time"))


class TreeTests(unittest.TestCase):
    def test_depth_two_finds_interaction_without_a_greedy_root_improvement(self):
        rows = []
        for x in (0.0, 1.0):
            for y in (0.0, 1.0):
                for _ in range(12):
                    r = row(len(rows), x, y)
                    action = "lateral" if x == y else "combined"
                    r["outcomes"][action] = outcome(fuel=800, overshoot=0)
                    rows.append(r)
        fixed = learner.fit(rows, 0)
        stump = learner.fit(rows, 1)
        tree = learner.fit(rows, 2)
        self.assertNotIn("feature", stump["tree"])
        self.assertEqual(learner.choose(fixed, rows[0]["features"]), "lateral")
        for r in rows:
            expected = "lateral" if r["features"][0] == r["features"][1] else "combined"
            self.assertEqual(learner.choose(tree, r["features"]), expected)
        self.assertEqual(tree, learner.fit(reversed(rows), 2))
        self.assertEqual(learner.choose(json.loads(json.dumps(tree)), rows[0]["features"]), "lateral")
        self.assertEqual(learner.choose(tree, rows[0]["features"], threshold=1.0), "direct")

    def test_leaf_size_unsafe_actions_ties_and_validation(self):
        rows = [row(i, float(i == 0)) for i in range(12)]
        for r in rows:
            for a in ("lateral", "time"):
                r["outcomes"][a] = outcome(fuel=800, overshoot=0)
        tied = learner.fit(rows)
        self.assertNotIn("feature", tied["tree"])
        self.assertEqual(learner.choose(tied, rows[0]["features"]), "lateral")
        rows[0]["outcomes"]["lateral"]["landed"] = False
        model = learner.fit(rows)
        self.assertGreater(model["tree"]["mean_utilities"]["lateral"], 0)
        self.assertNotIn("lateral", model["tree"]["eligible_actions"])
        self.assertEqual(learner.choose(model, rows[0]["features"]), "time")
        with self.assertRaises(ValueError):
            learner.fit(rows[:-1])
        with self.assertRaises(ValueError):
            learner.fit(rows + [rows[0]])
        with self.assertRaises(ValueError):
            learner.choose(model, [float("nan")] * 5)
        with self.assertRaises(ValueError):
            learner.choose(model, rows[0]["features"], threshold=-0.1)

    def test_neutral_or_unapplied_arms_yield_direct(self):
        rows = [row(i) for i in range(24)]
        model = learner.fit(rows)
        self.assertNotIn("feature", model["tree"])
        self.assertEqual(learner.choose(model, rows[0]["features"]), "direct")


if __name__ == "__main__":
    unittest.main()
