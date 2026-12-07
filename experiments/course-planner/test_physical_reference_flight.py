import inspect
import unittest
from unittest.mock import patch

from physical_reference_flight import _episode, fly, height_m, seal
from transfer_evidence import scenario_for


class PhysicalReferenceTest(unittest.TestCase):
    def test_reflection_and_height_units(self):
        scenario = scenario_for(800, mirror=True)
        for pad in scenario["world"]["landing_pads"]:
            if pad["id"] == "pad_source":
                pad["surface_y_m"] = 80.
        states = []

        def choose(state):
            states.append(state)
            return 50.

        def flight(native, scenario, decide, **kwargs):
            observation = dict(target_dx_m=-800, height_above_target_m=85, velocity_mps=dict(x=-5, y=2),
                               attitude_rad=-.1, angular_rate_radps=-.2, fuel_kg=6300, sim_time_s=0.)
            transitions = []
            decisions = []
            for tick, phase in [(0, "takeoff"), (120, "boost")]:
                observation["sim_time_s"] = tick / 120
                status = dict(tick=tick, phase=phase, observation=observation.copy())
                action = decide(status)
                transitions.append(dict(status=status, action=action))
                decisions.append(dict(tick=tick, phase=phase, requested_height_m=50.,
                                      effective_apex_over_target_m=130.))
            outcome = dict(decisions=decisions, physical_steps=40, boost_projection_steps=50, poly_work=0)
            kwargs["check_decisions"](outcome, transitions)
            return outcome, transitions, None

        with patch("physical_reference_flight._fly_episode", side_effect=flight):
            outcome, _ = fly(None, scenario, choose)
        self.assertEqual((outcome["requests"], outcome["applied"], outcome["work"]), (2, 1, 90))
        self.assertEqual(states[0]["elevation_m"], -80)
        self.assertEqual(states[0]["remaining_distance_m"], 800)
        self.assertEqual(states[0]["along_velocity_mps"], 5)
        self.assertEqual(states[0]["attitude_rad"], .1)
        self.assertIsNone(states[0]["previous_target_m"])
        self.assertEqual(states[1]["previous_target_m"], 50.)

    def test_reject_invalid_physical_heights(self):
        for value in (True, "50", float("nan"), float("inf"), 29.9, 320.01):
            with self.subTest(value=value), self.assertRaises(ValueError):
                height_m(value)

    def test_cargo_opt_in_defaults_off_and_reaches_native_constructor(self):
        for function in (_episode, fly, seal):
            self.assertIs(inspect.signature(function).parameters["allow_cargo"].default, False)

        class Native:
            def __init__(self):
                self.arguments = []

            def TransferExperiment(self, *args):
                self.arguments.append(args)
                return object()

        def run_episode(native, scenario, decide, **kwargs):
            kwargs["construct"]("scenario", ())
            return dict(physical_steps=0, boost_projection_steps=0, poly_work=0), [], None

        native = Native()
        scenario = scenario_for(800)
        with patch("physical_reference_flight._fly_episode", side_effect=run_episode):
            _episode(native, scenario, lambda _: 50., captured=False, input_files=())
            fly(native, scenario, lambda _: 50., allow_cargo=True)

        self.assertEqual([len(args) for args in native.arguments], [5, 6])
        self.assertTrue(native.arguments[0][4])
        self.assertTrue(native.arguments[1][5])

        def run_seal(native, scenario, dest, inputs, run, schema):
            return run(False, inputs)

        with patch("physical_reference_flight._fly_episode", side_effect=run_episode):
            with patch("physical_reference_flight._seal_episode", side_effect=run_seal):
                seal(native, scenario, lambda: (lambda _: 50.), "unused", input_files=(), allow_cargo=True)

        self.assertEqual([len(args) for args in native.arguments], [5, 6, 6])
        self.assertTrue(native.arguments[2][5])

    def test_rejects_non_boolean_cargo_opt_in(self):
        scenario = scenario_for(800)
        for call in (
            lambda: _episode(None, scenario, lambda _: 50., captured=False,
                             input_files=(), allow_cargo=1),
            lambda: fly(None, scenario, lambda _: 50., allow_cargo=1),
            lambda: seal(None, scenario, lambda: (lambda _: 50.), "unused",
                         input_files=(), allow_cargo=1),
        ):
            with self.subTest(call=call), self.assertRaisesRegex(ValueError, "allow_cargo"):
                call()


if __name__ == "__main__":
    unittest.main()
