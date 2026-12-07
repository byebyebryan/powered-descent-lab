"""Checks for frozen physical-reference route draws and scenario geometry."""

from copy import deepcopy
import json
import math
from pathlib import Path
import tempfile
import unittest

import physical_reference_draws as draws


class WithheldCellTests(unittest.TestCase):
    def test_audit_counterexamples_are_excluded_as_whole_cells(self):
        self.assertTrue(draws.is_withheld_cell(454.647, 96.569))
        self.assertTrue(draws.is_withheld_cell(966.476, -121.883))
        self.assertTrue(draws.is_withheld_cell(-454.647, 96.569))
        self.assertFalse(draws.is_withheld_cell(454.647, -96.569))
        self.assertFalse(draws.is_withheld_cell(966.476, 121.883))

    def test_band_edges_match_the_registered_short_middle_long_bounds(self):
        self.assertTrue(draws.is_withheld_cell(649.999, 1.0))
        self.assertFalse(draws.is_withheld_cell(650.0, 1.0))
        self.assertFalse(draws.is_withheld_cell(949.999, -1.0))
        self.assertTrue(draws.is_withheld_cell(950.0, -1.0))
        self.assertTrue(draws.is_withheld_cell(1200.0, -1.0))
        self.assertFalse(draws.is_withheld_cell(1200.001, -1.0))


class PhysicalReferenceDrawTests(unittest.TestCase):
    def setUp(self):
        self.historical = {
            draws.geometry_key(403.757, 108.186),
            draws.geometry_key(800.0, 0.0),
            draws.geometry_key(1040.5, -73.0),
        }
        self.reserved = {
            draws.geometry_key(541.0, 0.0),
            draws.geometry_key(541.0, 108.0),
            draws.geometry_key(966.0, -114.0),
        }
        self.development = {
            draws.geometry_key(400.0, 0.0),
            draws.geometry_key(800.0, 214.35935394489815),
            draws.geometry_key(800.0, -214.35935394489815),
            draws.geometry_key(1200.0, 0.0),
        }

    def test_ordered_draws_are_deterministic_and_match_all_allocations(self):
        first = draws.build_training_geometry(self.historical, self.reserved, self.development)
        second = draws.build_training_geometry(self.historical, self.reserved, self.development)
        self.assertEqual(first, second)
        self.assertEqual(
            set(first),
            {f"{branch}-{seed}" for branch in draws.BRANCHES for seed in draws.SEEDS},
        )
        for seed in draws.SEEDS:
            for branch in draws.BRANCHES:
                rows = first[f"{branch}-{seed}"]
                self.assertEqual(len(rows), 384)
                categories = {
                    "flat": sum(row["elevation_m"] == 0 for row in rows),
                    "uphill": sum(row["elevation_m"] > 0 for row in rows),
                    "downhill": sum(row["elevation_m"] < 0 for row in rows),
                }
                if branch == "B":
                    self.assertEqual(categories, {"flat": 192, "uphill": 96, "downhill": 96})
                else:
                    self.assertEqual(categories, {"flat": 384, "uphill": 0, "downhill": 0})

                for row in rows:
                    route = row["geometry"]
                    self.assertGreaterEqual(route.distance_mm, 400_000)
                    self.assertLessEqual(route.distance_mm, 1_200_000)
                    key = draws.geometry_key(row["distance_m"], row["elevation_m"])
                    self.assertNotIn(key, self.historical)
                    self.assertNotIn(key, self.reserved)
                    self.assertNotIn(key, self.development)
                    self.assertFalse(draws.is_withheld_cell(row["distance_m"], row["elevation_m"]))

            b_rows = first[f"B-{seed}"]
            c_rows = first[f"C-{seed}"]
            self.assertEqual(len(b_rows), len(c_rows))
            for b_row, c_row in zip(b_rows, c_rows):
                self.assertEqual(b_row["distance_m"], c_row["distance_m"])
                self.assertEqual(c_row["elevation_m"], 0.0)

    def test_training_geometry_is_unique_except_the_matched_flat_pair(self):
        manifests = draws.build_training_geometry(
            self.historical, self.reserved, self.development
        )
        seen = {}
        for seed in draws.SEEDS:
            for branch in draws.BRANCHES:
                for slot, row in enumerate(manifests[f"{branch}-{seed}"]):
                    key = draws.geometry_key(row["distance_m"], row["elevation_m"])
                    if key in seen:
                        self.assertEqual(branch, "C")
                        self.assertEqual(seen[key], ("B", seed, slot))
                    else:
                        seen[key] = (branch, seed, slot)

    def test_reflected_geometry_key_matches_the_reserved_case(self):
        self.assertEqual(
            draws.geometry_key(-541.0, 108.0),
            draws.geometry_key(541.0, 108.0),
        )


class ScenarioPreparationTests(unittest.TestCase):
    def setUp(self):
        template_path = Path(__file__).resolve().parents[2] / "fixtures" / "scenarios" / "flat_terminal_descent.json"
        self.template = json.loads(template_path.read_text(encoding="utf-8"))

    def test_signed_scenario_uses_corrected_probe_pad_and_terrain_shape(self):
        for elevation_mm in (214_359, -214_359):
            geometry = draws.Geometry(800_000, elevation_mm)
            scenario = draws.scenario_for(self.template, geometry)
            distance, elevation = draws.scenario_geometry(scenario)
            self.assertEqual(distance, geometry.distance_m)
            self.assertEqual(elevation, geometry.elevation_m)

            route = scenario["mission"]["transfer_route"]
            self.assertAlmostEqual(route["route_radius_m"], (800.0**2 + elevation**2) ** 0.5)
            self.assertAlmostEqual(
                route["route_angle_deg"],
                math.degrees(math.atan2(elevation, 800.0)),
            )
            points = scenario["world"]["terrain"]["points_m"]
            self.assertEqual(len(points), 6)
            self.assertEqual([point["y"] for point in points[:3]], [-elevation] * 3)
            self.assertEqual([point["y"] for point in points[3:]], [0.0] * 3)

    def test_manifest_geometry_is_verified_against_actual_pad_positions(self):
        geometry = draws.Geometry(800_000, 90_000)
        scenario = draws.scenario_for(self.template, geometry)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "route.json"
            path.write_bytes(draws.json_bytes(scenario))
            digest = draws.validate_scenario_record(
                {
                    "distance_m": geometry.distance_m,
                    "elevation_m": geometry.elevation_m,
                },
                path,
            )
            self.assertEqual(digest, draws.sha256_file(path))
            with self.assertRaisesRegex(ValueError, "pad distance"):
                draws.validate_scenario_record(
                    {"distance_m": 800.001, "elevation_m": geometry.elevation_m}, path
                )

    def test_actual_pad_positions_canonicalize_left_right_reflections(self):
        geometry = draws.Geometry(454_647, 96_569)
        scenario = draws.scenario_for(self.template, geometry)
        reflected = deepcopy(scenario)
        for pad in reflected["world"]["landing_pads"]:
            pad["center_x_m"] = -pad["center_x_m"]
        distance, elevation = draws.scenario_geometry(reflected)
        self.assertEqual(
            draws.geometry_key(distance, elevation),
            draws.geometry_key(geometry.distance_m, geometry.elevation_m),
        )
        self.assertTrue(draws.is_withheld_cell(distance, elevation))


if __name__ == "__main__":
    unittest.main()
