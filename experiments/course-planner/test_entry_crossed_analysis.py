import itertools
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

import entry_crossed_analysis as study


def flight(fuel=100, time=10, center=1, landed=True):
    return {
        "verified_target_landing": landed,
        "physical": "landed_on_target" if landed else "crashed",
        "mission": "success" if landed else "failure",
        "end_reason": "touchdown_on_target" if landed else "crash",
        "center_error_basis": "touchdown_center_offset_m" if landed else "unavailable",
        "fuel_used_kg": fuel, "time_s": time, "absolute_center_error_m": center,
    }


def roster():
    rows = []
    for fam, half, side, speed in itertools.product(
            study.FAMILIES, ("A", "B"), ("east", "west"), ("low", "high")):
        b = "-".join((fam, half, side, speed))
        for d, m in study.CELLS:
            dx = (120 if d == "near" else 150) if fam == "apex" else (20 if d == "near" else 55)
            vx = (5 if speed == "low" else 9) * (1 if m == "toward" else -1)
            rows.append({"id": f"{b}-{d}-{m}", "block": b, "half": half, "side": side,
                         "motion": m, "distance": d, "family": fam, "speed_band": speed,
                         "initial_features": {"abs_offset_m": dx, "targetward_speed_mps": vx},
                         "arms": {a: flight() for a in study.ACTIONS + study.REFERENCES}})
    return rows


class CrossedStudyTest(unittest.TestCase):
    def test_no_offsetting_losses_and_no_empty_denominator(self):
        x, y = roster()[:2]
        x["arms"]["14"] = flight(landed=False)
        y["arms"]["ordinary"] = flight(landed=False)
        rows = [x, y]
        def summary():
            return study.paired_summary(study.paired_records(
                rows, study.constant(rows, "14"), study.constant(rows, "ordinary")))
        out = summary()
        self.assertEqual((out["wins"], out["losses"], out["shared"]), (1, 1, 0))
        self.assertFalse(out["passes_net_count"])
        rows.append(roster()[2])
        self.assertTrue(summary()["passes_net_count"])
        self.assertFalse(summary()["passes"])
        x["arms"]["20"] = flight(landed=False)
        failure = study.oracle(rows, "ordinary")
        self.assertEqual(failure["uncoverable_ids"], [x["id"]])
        self.assertIsNone(failure["minimum_placement"])
        self.assertEqual(study.oracle([y], "ordinary")["joint_status"], "unassessable")

    def test_oracle_incompatible_independent_minima_and_real_joint_witness(self):
        r = roster()[0]
        r["arms"].update({"14": flight(fuel=106, center=1), "20": flight(fuel=100, center=2)})
        rejected = study.oracle([r], "common_stock")
        self.assertFalse(rejected["failed_independent_bounds"])
        self.assertEqual(rejected["joint_method"], "exhaustive_binary_dominance")
        self.assertEqual(rejected["joint_status"], "infeasible")
        r["arms"]["20"] = flight(fuel=105, time=11, center=1.25)
        accepted = study.oracle([r], "common_stock")
        self.assertEqual(accepted["joint_method"], "exact_binary_dominance_witness")
        self.assertEqual(accepted["assignment"]["choices"][r["id"]], "20")
        self.assertTrue(accepted["assignment"]["comparison"]["passes"])
        r["arms"]["20"]["absolute_center_error_m"] = 1.250000000000001
        self.assertEqual(study.oracle([r], "common_stock")["joint_status"], "infeasible")

    def test_exact_search_matches_small_exhaustive_cartesian_products(self):
        rng = random.Random(419)
        for draw in range(80):
            n = rng.randrange(1, 9)
            options = [[(a, tuple(study.exact(rng.randint(-7, 10)) / (j + 1) for j in range(3)))
                        for a in ("14", "20")] for _ in range(n)]
            if draw % 2 == 0:
                options[0] = options[0][1:]
            brute = any(all(sum(v[j] for _, v in subset) <= 0 for j in range(3))
                        for subset in itertools.product(*options))
            answer = study.exact_assignment(options)
            self.assertEqual(answer is not None, brute)
            if answer:
                vectors = [dict(o)[a] for o, a in zip(options, answer)]
                self.assertTrue(all(sum(v[j] for v in vectors) <= 0 for j in range(3)))

    def test_block_witnesses_do_not_inflate_by_start_count_or_soft_win(self):
        rows = [r for r in roster() if r["family"] == "apex"]
        blocks = sorted({r["block"] for r in rows})
        both_halves = (blocks[0], blocks[1], blocks[-1])
        for r in rows:
            # Soft utility differences when both actions meet bands do not qualify.
            r["arms"]["20"]["fuel_used_kg"] = 79
            if r["block"] in both_halves:
                r["arms"]["20" if r["distance"] == "near" else "14"]["absolute_center_error_m"] = 2
        op = study.opportunity(rows, "common_stock")
        self.assertTrue(op["both_actions_replicated"])
        self.assertEqual(len(op["actions"]["14"]["background_ids"]), 3)
        self.assertGreater(len(op["actions"]["20"]["soft_wins_at_least_0_5"]), 0)
        self.assertFalse(study.opportunity([r for r in rows if r["half"] == "A"],
                                           "common_stock")["both_actions_replicated"])

    def test_full_roster_policy_cartesian_cell_and_create_only_cli(self):
        rows = roster()
        for r in rows:
            if r["motion"] == "away":
                r["arms"]["20"]["time_s"] += 2 if r["distance"] == "far" else 1
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "flights.json").write_text(json.dumps({"results": rows}))
            (path / "decision.json").write_text(json.dumps({"selector": study.FROZEN}))
            cmd = [sys.executable, study.__file__, path / "flights.json", path / "decision.json", path / "out.json"]
            subprocess.run(cmd, check=True)
            original = (path / "out.json").read_bytes()
            rerun = subprocess.run(cmd, stderr=subprocess.PIPE, text=True)
            self.assertNotEqual(rerun.returncode, 0)
            self.assertIn("FileExistsError", rerun.stderr)
            self.assertEqual(original, (path / "out.json").read_bytes())
        data = json.loads(original)
        for fam in study.FAMILIES:
            group = data["families"][fam]
            self.assertEqual(len(group["cells"]), 4)
            contrast = group["crossed_20_minus_14_contrasts"]["far_minus_near_in_away_minus_toward"]
            self.assertEqual(contrast["mean_paired_differences"]["time_s"], 1)
            for cell in group["cells"].values():
                pair = cell["comparisons"]["ordinary"]["family_schedule"]
                self.assertEqual((pair["shared"], pair["backgrounds"]), (8, 8))
            self.assertTrue(group["simple_competence"]["common_stock"]["family_schedule_passes"])
        self.assertEqual(list(data["selections"]["frozen_stump"].values()).count("20"), 48)
        self.assertEqual(list(data["selections"]["family_schedule"].values()).count("20"), 32)
        with self.assertRaisesRegex(ValueError, "64 unique"):
            study.analyze(rows[:-1], study.FROZEN)
        with self.assertRaisesRegex(ValueError, "landing tuple"):
            rows[0]["arms"]["14"]["physical"] = "crashed"
            study.analyze(rows, study.FROZEN)


if __name__ == "__main__":
    unittest.main()
