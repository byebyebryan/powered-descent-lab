"""Focused provenance regressions for the airborne-pass audit."""

from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from airborne_pass_audit import _check_arm_binding, _hash_map, audit_stage


def write_json(path, value):
    path.write_text(json.dumps(value, allow_nan=False, sort_keys=True) + "\n", encoding="utf-8")


def file_sha256(path):
    return sha256(path.read_bytes()).hexdigest()


class ArmBindingAuditTests(unittest.TestCase):
    def test_near_clock_requires_the_original_panel_offset(self):
        with tempfile.TemporaryDirectory() as root:
            args = ([], [dict(origin="arc-01", family="steep", coast_lead_ticks=300)],
                    ["near"], ["direct"], root)
            with self.assertRaisesRegex(ValueError, "supported airborne phases"):
                audit_stage(*args)
            with self.assertRaisesRegex(ValueError, "exposure clocks differ"):
                audit_stage(*args, phase_ticks={"near": 0})
            with self.assertRaisesRegex(ValueError, "outcome rows do not cover"):
                audit_stage(*args, phase_ticks={"near": -60})

    def test_rejects_a_learned_strategy_bound_to_a_direct_arm(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            captures = root / "development-captures"
            rows = root / "development-rows"
            captures.mkdir()
            rows.mkdir()

            runtime = root / "pd_coast_native.so"
            runtime.write_bytes(b"synthetic native runtime")
            weights = root / "policies.json"
            write_json(weights, {"weights": {}})
            protocol = root / "protocol.json"
            write_json(protocol, {"runtime": str(runtime), "weights": str(weights)})
            required = {
                str(protocol): file_sha256(protocol),
                str(weights): file_sha256(weights),
                str(runtime): file_sha256(runtime),
            }

            scenario = root / "inputs" / "arc-01.json"
            scenario.parent.mkdir()
            write_json(scenario, {"id": "arc-01", "metadata": {"family": "synthetic"}})
            cell = {
                "origin": "arc-01",
                "family": "synthetic",
                "path": str(scenario),
                "sha256": file_sha256(scenario),
                "coast_lead_ticks": 300,
            }
            stage = {
                "schema": "airborne-pass-stage-v1",
                "rows_dir": str(rows),
                "captures_dir": str(captures),
                "runtime": {"path": str(runtime), "sha256": required[str(runtime)]},
                "bindings": {key: value for key, value in required.items() if key != str(runtime)},
                "phases": ["early"],
                "arms": ["direct"],
                "weights_sha256": {},
                "cells": [cell],
                "phase_offsets": [{"origin": "arc-01", "phase": "early", "offset": 60}],
            }
            stage_path = rows / "stage.json"
            write_json(stage_path, stage)

            binding_path = captures / "arc-01--early--direct.binding.json"
            write_json(binding_path, {
                "schema": "airborne-pass-arm-binding-v1",
                "stage_sha256": file_sha256(stage_path),
                "origin": "arc-01",
                "family": "synthetic",
                "phase": "early",
                "offset": 60,
                "arm": "direct",
                "strategy": {"kind": "learned", "mode": "sequential", "seed": 419},
                "weights_sha256": None,
                "scenario": {"path": str(scenario), "sha256": cell["sha256"]},
                "runtime": stage["runtime"],
                "declared_inputs": stage["bindings"],
            })
            input_hashes = dict(required)
            input_hashes[str(stage_path)] = file_sha256(stage_path)
            input_hashes[str(scenario)] = cell["sha256"]
            input_hashes[str(binding_path)] = file_sha256(binding_path)

            with self.assertRaisesRegex(ValueError, "strategy kind or seed differs"):
                _check_arm_binding(
                    captures,
                    cell,
                    "early",
                    60,
                    "direct",
                    scenario,
                    cell["sha256"],
                    _hash_map(required, "test required inputs"),
                    input_hashes,
                    {},
                    [cell],
                    ["early"],
                    ["direct"],
                    [None],
                )


if __name__ == "__main__":
    unittest.main()
