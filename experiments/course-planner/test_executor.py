"""Checks for create-only course-planner evidence writes."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from executor import read, shortlist, write


class EvidenceWriterTests(unittest.TestCase):
    def test_write_refuses_to_replace_existing_artifact(self):
        with tempfile.TemporaryDirectory() as directory:
            artifact = Path(directory) / "result.json"
            write(artifact, {"generation": 1})

            with self.assertRaises(FileExistsError):
                write(artifact, {"generation": 2})

            self.assertEqual(read(artifact), {"generation": 1})

    def test_executor_refuses_optimized_python_without_assertions(self):
        module_dir = Path(__file__).resolve().parent
        code = "from executor import Executor; Executor(None)"
        result = subprocess.run(
            [sys.executable, "-B", "-O", "-c", code],
            cwd=module_dir,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("flight replay assertions must be enabled", result.stderr)

    def test_shortlist_deduplicates_profile_aliases_before_six_entry_cap(self):
        endpoints = [_endpoint(index) for index in range(6)]
        alias = dict(endpoints[0], endpoint_id="profile-alias", residual=0.5)
        endpoints.insert(1, alias)
        endpoints.append(_endpoint(6, kind="retrograde"))

        selected = shortlist({"endpoints": endpoints})

        self.assertEqual(len(selected), 6)
        self.assertEqual(sum(item["command_sha256"] == "command-0" for item in selected), 1)
        self.assertNotIn("profile-alias", {item["endpoint_id"] for item in selected})

    def test_shortlist_rejects_aliases_with_inconsistent_handoffs(self):
        canonical = _endpoint(0)
        alias = dict(canonical, endpoint_id="profile-alias", residual=0.5,
                     predicted_handoff={"attitude_rad": 1., "velocity_mps": {"x": 99., "y": -99.}})

        with self.assertRaisesRegex(ValueError, "identical course tapes disagree on handoff"):
            shortlist({"endpoints": [canonical, alias]})


def _endpoint(index, kind="constant"):
    return dict(
        status="reached",
        endpoint_id=f"endpoint-{index}",
        cutoff_tick=(index + 1) * 24,
        fuel_used_kg=100. + index,
        residual=float(index),
        command_sha256=f"command-{index}",
        predicted_handoff={"attitude_rad": index * .01,
                           "velocity_mps": {"x": float(index), "y": -float(index)}},
        profile={"kind": kind, "index": index},
    )


if __name__ == "__main__":
    unittest.main()
