"""Focused restart and evidence-binding checks for candidate panel captures."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import physical_reference_panel as panel


class PhysicalReferencePanelTest(unittest.TestCase):
    def test_recorded_input_bindings_require_exact_unique_path_hash_pairs(self):
        expected = {"/inputs/a.json": "a" * 64, "/inputs/b.json": "b" * 64}
        recorded = [
            {"path": "/inputs/a.json", "sha256": "a" * 64},
            {"path": "/inputs/b.json", "sha256": "b" * 64},
        ]
        self.assertTrue(panel._recorded_bindings_match(recorded, expected))
        self.assertTrue(panel._recorded_bindings_match(list(reversed(recorded)), expected))
        self.assertFalse(
            panel._recorded_bindings_match(
                [*recorded, {"path": "/inputs/a.json", "sha256": "a" * 64}],
                expected,
            )
        )
        self.assertFalse(
            panel._recorded_bindings_match(
                [{"path": "/inputs/a.json", "sha256": "c" * 64}, recorded[1]],
                expected,
            )
        )

    def test_partial_archive_is_preserved_and_retried_at_a_new_path(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            corrupt = directory / "route-01.tar.gz"
            corrupt.write_bytes(b"interrupted create-only archive")
            route = {"id": "route-01", "scenario_data": {"scenario": 1}}

            with patch.object(
                panel,
                "_read_verified_archive",
                side_effect=ValueError("interrupted archive"),
            ):
                destination, parsed, rejected = panel._find_archive(
                    directory, route, {"/input": "d" * 64}
                )

            self.assertEqual(destination, directory / "route-01.retry-001.tar.gz")
            self.assertIsNone(parsed)
            self.assertEqual(corrupt.read_bytes(), b"interrupted create-only archive")
            self.assertEqual(rejected[0]["path"], str(corrupt))
            self.assertEqual(len(rejected[0]["sha256"]), 64)

    def test_receipt_output_reuses_only_byte_equivalent_json(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "receipt.json"
            value = {"schema": "test", "verified_landing": False}
            self.assertTrue(panel._write_new_or_match(path, value))
            self.assertTrue(panel._write_new_or_match(path, value))
            self.assertFalse(
                panel._write_new_or_match(path, {"schema": "test", "verified_landing": True})
            )
            self.assertEqual(panel._json(path), value)


if __name__ == "__main__":
    unittest.main()
