import json
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

import entry_lateral_confirm_analysis as confirm
from test_entry_crossed_analysis import flight
from test_entry_lateral_analysis import panel as screen_panel


def panel():
    rows = screen_panel()
    for row in rows:
        apex = row["family"] == "apex"
        target = 20 if apex else 14
        control, assisted = str(target), f"lateral{target}"
        row.update(shift="lateral_confirmation", split=row["half"], vertical_target_mps=target,
                   initial_observation_sha256=sha256(row["id"].encode()).hexdigest())
        row["initial_features"]["downward_speed_mps"] = -1 if apex else 10
        for field in ("arms", "boundaries"):
            row[field] = {a: row[field][a] for a in (control, assisted, "common_stock", "ordinary")}
        for arm in (control, assisted):
            row["arms"][arm]["action"] = control
        row["interventions"] = {assisted: row["interventions"][assisted]}
    return rows


def far_descending(rows):
    return [r for r in rows if (r["family"], r["distance"]) == ("descending", "far")]


class LateralConfirmationTest(unittest.TestCase):
    def test_frozen_targets_match_screen_gate_and_one_failure_holds_only_its_family(self):
        rows = panel()
        old = confirm.screen.analyze(screen_panel())
        good = confirm.analyze(rows)
        self.assertEqual(good["roster"], {"starts": 48, "backgrounds": 16, "captures": 192})
        self.assertTrue(good["verdict"]["all_families_confirmed"])
        for family, target in confirm.TARGETS.items():
            arm = f"lateral{target}"
            for name, cell in good["families"][family]["cells"].items():
                self.assertEqual(cell["gates"][arm], old["families"][family]["cells"][name]["gates"][arm])
        for row in far_descending(rows):
            row["arms"]["lateral14"]["absolute_center_error_m"] = 0.750001
        result = confirm.analyze(rows)
        self.assertEqual(result["verdict"]["confirmed_by_family"], {"apex": True, "descending": False})
        self.assertEqual(result["verdict"]["passing_cells"]["descending"], ["near_toward"])
        self.assertFalse(result["verdict"]["all_families_confirmed"])

    def test_rescue_high_error_half_and_secondary_stock_are_diagnostic(self):
        rows = panel()
        cell = far_descending(rows)
        rescue = next(r for r in cell if r["half"] == "B")
        rescue["arms"]["14"].update(flight(landed=False))
        rescue["arms"]["lateral14"]["absolute_center_error_m"] = 4.75
        for r in cell:
            r["arms"]["lateral14"].update(fuel_used_kg=105, time_s=11)
            r["arms"]["ordinary"]["fuel_used_kg"] = 50
        result = confirm.analyze(rows)
        stats = result["families"]["descending"]["cells"]["far_toward"]
        self.assertTrue(result["verdict"]["all_families_confirmed"])
        self.assertTrue(stats["gates"]["lateral14"]["passes"])
        full = stats["comparisons"]["common_stock"]["lateral14"]
        self.assertEqual((full["shared"], full["center_m"], full["fuel_pct"], full["time_s"]), (8, 0.25, 5, 1))
        self.assertEqual(stats["gates"]["lateral14"]["shared_original_landings"], 7)
        self.assertFalse(stats["replication_halves"]["B"]["comparisons"]["common_stock"]["lateral14"]["passes"])
        self.assertFalse(stats["comparisons"]["ordinary"]["lateral14"]["passes"])
        diag = stats["stock_rescue_diagnostic"]
        subset = diag["same_terminal_stock_excluding_original_rescues"]
        self.assertEqual(subset, diag["same_terminal_stock_on_shared_original_landings"])
        self.assertEqual((subset["shared"], subset["n"], subset["center_m"]), (7, 7, -0.25))
        self.assertEqual(diag["rescued_fraction_of_assisted_total_touchdown_error"], 0.475)
        case, = diag["discordant_with_original"]
        self.assertEqual((case["id"], case["outcome"]), (rescue["id"], "rescued"))
        self.assertEqual(case["touchdown_center_error_m"], {"14": None, "lateral14": 4.75, "common_stock": 1, "ordinary": 1})

    def test_original_loss_and_stock_loss_survive_rescue_and_subset_diagnostics(self):
        rows = panel()
        lost, rescued = far_descending(rows)[:2]
        lost["arms"]["lateral14"].update(flight(landed=False))
        rescued["arms"]["14"].update(flight(landed=False))
        stats = confirm.analyze(rows)["families"]["descending"]["cells"]["far_toward"]
        criteria = stats["gates"]["lateral14"]["criteria"]
        self.assertFalse(criteria["preserves_original_landings"])
        self.assertFalse(criteria["primary_stock_competent"])
        self.assertEqual(stats["contrasts"]["lateral14_minus_14"]["shared"], 6)
        diag = stats["stock_rescue_diagnostic"]
        self.assertEqual({r["outcome"] for r in diag["discordant_with_original"]}, {"rescued", "lost"})
        self.assertEqual(diag["same_terminal_stock_on_shared_original_landings"]["n"], 6)
        self.assertEqual(diag["same_terminal_stock_excluding_original_rescues"]["loss_ids"], [lost["id"]])

    def test_reject_wrong_identity_or_siblings_before_scoring(self):
        mutations = [
            (lambda r: r.update(vertical_target_mps=14), "wrong frozen target"),
            (lambda r: r["arms"].update(lateral14=r["arms"]["lateral20"]), "wrong four-arm matrix"),
            (lambda r: r["arms"]["20"].update(action="14"), "pilot action"),
            (lambda r: r.update(shift="lateral_development"), "wrong confirmation shift"),
            (lambda r: r.update(distance="far"), "offset outside cell"),
            (lambda r: r["initial_features"].update(mass_kg=13001), "unmatched initial"),
            (lambda r: r["interventions"]["lateral20"]["first_differing_request"].update(assisted=[-2, -14]),
             "outside horizontal component"),
        ]
        for mutate, error in mutations:
            rows = panel()
            mutate(rows[0])
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                confirm.analyze(rows)

    def test_cli_hashes_input_and_refuses_existing_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger, output = (Path(tmp) / n for n in ("flights.json", "analysis.json"))
            ledger.write_text(json.dumps({"cases": 48, "captures": 192, "results": panel()}))
            command = [sys.executable, confirm.__file__, ledger, output]
            subprocess.run(command, check=True)
            saved = output.read_bytes()
            self.assertEqual(json.loads(saved)["inputs"]["flights"]["sha256"], sha256(ledger.read_bytes()).hexdigest())
            second = subprocess.run(command, check=False, capture_output=True, text=True)
            self.assertNotEqual(second.returncode, 0)
            self.assertIn("FileExistsError", second.stderr)
            self.assertEqual(output.read_bytes(), saved)


if __name__ == "__main__":
    unittest.main()
