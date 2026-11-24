import unittest

from transfer_update_analysis import index_heldout
from transfer_update_study import (
    ANCHORS,
    BANDS,
    INTERIOR,
    MENU,
    OUTER,
    SEEDS,
    Guidance,
    select_fixed,
    train_draws,
)


class Probe:
    def __init__(self):
        self.inputs = []

    def act(self, features, *_):
        self.inputs.append(features)
        return (2 if features[1] or features[0] > 0.5 else 0), 0.0, 0.0


def status(tick, vx):
    return dict(
        tick=tick,
        phase="boost",
        observation=dict(
            target_dx_m=800.0,
            height_above_target_m=70.0,
            velocity_mps=dict(x=vx, y=25.0),
            attitude_rad=0.1,
            angular_rate_radps=0.02,
            fuel_kg=6000.0,
        ),
    )


class TransferTimingTest(unittest.TestCase):
    def test_heldout_panel_requires_declared_arms_and_archives(self):
        protocol = dict(interior=[400], outer=[1200], seeds=[419], modes=["live"], menu=[1.0])
        held = [
            dict(distance=d, arm=arm, archive=f"{arm}-{d}.tar.gz")
            for d in [400, 1200] for arm in ["fixed-1.0", "live-419", "intact"]
        ]

        def declaration(rows):
            return {"rows": [[r["distance"], r["arm"], r["archive"]] for r in rows]}

        indexed, arms = index_heldout(held, declaration(held), protocol, use_intact=False)
        self.assertEqual(set(indexed), {400, 1200})
        self.assertEqual(set(arms), {"fixed-1.0", "live-419", "intact"})
        reduced = [r for r in held if r["arm"] != "intact"]
        with self.assertRaises(ValueError):
            index_heldout(reduced, declaration(reduced), protocol, use_intact=False)
        # When all arms use the intact backend, the protocol omits the separate reference.
        index_heldout(reduced, declaration(reduced), protocol, use_intact=True)
        for invalid in (held + [held[0]], [dict(held[0], archive="other.tar.gz"), *held[1:]]):
            with self.subTest(invalid=invalid[0]), self.assertRaises(ValueError):
                index_heldout(held, declaration(invalid), protocol, use_intact=False)

    def test_observation_access_after_identical_launch(self):
        models = [Probe() for _ in range(3)]
        controllers = [
            Guidance(m, 800, model=p, prepare=0.75)
            for m, p in zip(("launch", "scheduled", "live"), models)
        ]
        for ctrl in controllers:
            self.assertEqual(ctrl(status(0, 0)), 0.75)
            self.assertEqual(ctrl(status(60, 40)), 0.75)
            self.assertEqual(ctrl(status(480, 60)), 1.25)
        self.assertEqual([p.inputs[0] for p in models], [models[0].inputs[0]] * 3)
        self.assertEqual([len(p.inputs) for p in models], [1, 3, 3])
        self.assertEqual(models[1].inputs[2][:3], models[2].inputs[2][:3])
        self.assertEqual(
            models[1].inputs[2][2], 1.0
        )  # Remembers 1.25, despite the forced 0.75.
        self.assertEqual(models[1].inputs[2][3:], [0.0] * 8)
        self.assertNotEqual(models[2].inputs[2][3:], [0.0] * 8)
        for ctrl in controllers:
            ctrl(status(0, 0))
            self.assertEqual(len(ctrl.trace), 1)

    def test_geometry_bands_and_development_selection(self):
        held = set((*INTERIOR, *OUTER))
        self.assertTrue(all(not low <= d <= high for d in held for low, high in BANDS))
        self.assertFalse(held.intersection(ANCHORS))
        for s in SEEDS:
            self.assertEqual(train_draws(s), train_draws(s))
            self.assertFalse(any(d in held for batch in train_draws(s) for d in batch))
        rows = [
            dict(arm=f"fixed-{m}", mirror=False, cost=(None if m == 0.75 else 5.0))
            for d in ANCHORS
            for m in MENU
        ]
        self.assertEqual(select_fixed(rows), 1.0)
