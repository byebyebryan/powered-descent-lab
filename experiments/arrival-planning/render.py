"""Display-only current common mission tree over sealed frozen-source captures."""
import argparse
import collections
import hashlib
import html
import json
import re
import shutil
from pathlib import Path

import pd_coast_native as native
from arrival import read, sha, write_new

NAMES = {"direct": "Direct · 132 pairs", "support_short": "Support goal · 132 pairs",
         "brake_long": "Braking goal · 132 pairs"}


def rows_for(root):
    rows = []
    for phase in ["comparison", "broad", "pilot"]:
        for row in read(root/phase/"result.json")["rows"]:
            if "capture" not in row:
                continue
            cohort = "exposed" if phase == "comparison" else "pilot" if phase == "pilot" else (
                "core" if row["population"].startswith("core") else "stress")
            rows.append({**row, "cohort": cohort})
    for case, record in read(root/"comparison-inputs/result.json")["reused_directs"].items():
        info = read(Path(record["capture"])/"decisions.json")
        rows.append({"case": case, "state_id": case.removesuffix("-direct"), "choice": "direct",
                     "population": "exposed · "+read(Path(record["capture"])/"evaluation.json")["scenario"]["metadata"]["family"],
                     "capture": record["capture"], "cohort": "exposed", "reused": True,
                     "result": {"success": info["native_success"], "arrival_status": "direct"}})
    return rows


def detail_context(info, row):
    arrival = info["arrival"]
    status = "Direct: no intermediate request." if arrival is None else (
        f'Arrival instruction {arrival["status"]} at {arrival["resolution"]["sim_time_s"]:.3f} s. '
        f'Requested position {arrival["request"]["waypoint"]["position_m"]}; '
        f'outbound velocity bounds {arrival["request"]["waypoint"]}.')
    continuation = "No feasible continuation in the fixed 132-pair bank." if info["landing_search"]["no_plan"] else (
        "Continuation selected from the actual retained handoff, with original fuel, attitude and clocks.")
    return '<section><h2>Instruction and downstream landing</h2><p>'+html.escape(status)+" "+html.escape(continuation)+(
        '</p><p>Native target landing and fulfilling the intermediate instruction are separate results. '
        'Fuel comparison requires both. A finite no-plan is not physical impossibility. '
        'Goals are amber diamonds in the shared-frame previews.</p><p>Clock instrumentation is unavailable '
        'for these captures: legacy zero compute fields are unmeasured, not zero-cost control. '
        'This display performs zero physics transitions.</p></section>')


def figure(root, output, analysis):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    fig, axes = plt.subplots(1, 3, figsize=(14, 4.5), layout="constrained")
    colors = ["#506f91", "#cc9549", "#318375"]
    x = np.arange(3)
    for i, (key, label) in enumerate([("exposed_comparison", "Exposed\n60 states"),
                                     ("broader_core", "Core\n18 states"),
                                     ("broader_stress", "Stress\n18 states")]):
        panel = analysis["panels"][key]
        for j, choice in enumerate(NAMES):
            axes[0].bar(i+(j-1)*.24, panel["successes"][choice]/panel["originals"], .22,
                        color=colors[j], label=list(NAMES.values())[j].split(" · ")[0] if i == 0 else None)
    axes[0].set(xticks=x, xticklabels=["Exposed\n60 states", "Core\n18 states", "Stress\n18 states"],
                ylim=(0, 1.08), ylabel="Instruction fulfilled + verified landing", title="Whole instruction and landing")
    axes[0].legend(fontsize=8, loc="lower left")
    rows = read(root/"broad/result.json")["rows"]
    cells = collections.defaultdict(list)
    for row in rows:
        if row["choice"] == "direct":
            continue
        scenario = read(read(row["case_path"])["scenario_path"])
        cells[(int(scenario["metadata"]["angle_deg"]), scenario["metadata"]["energy"])].append(row)
    for ax, local in zip(axes[1:], [True, False]):
        values = []
        for angle in [0, 30, 60, 80]:
            values.append([sum(r["result"]["arrival_status"] == "reached" and (local or r["result"]["success"])
                               for r in cells[(angle, energy)]) for energy in ["low", "mid", "high"]])
        ax.imshow(values, cmap="YlGnBu", vmin=0, vmax=6, aspect="auto")
        for iy, row in enumerate(values):
            for ix, value in enumerate(row):
                ax.text(ix, iy, f"{value}/6", ha="center", va="center", color="white" if value >= 4 else "black")
        ax.set(xticks=range(3), xticklabels=["Low", "Mid", "High"], yticks=range(4),
               yticklabels=["0° core", "30° core", "60° stress", "80° stress"], xlabel="Declared entry energy",
               title="Arrival reached" if local else "Arrival reached and landed")
    fig.suptitle("Reaching the requested state does not guarantee a landing-compatible handoff", fontsize=13)
    fig.savefig(output/"capability.svg")
    plt.close(fig)
    # Independent panels keep the same axes/data readable when a phone stacks
    # them vertically. The three-panel scientific export remains available.
    fig, ax = plt.subplots(figsize=(4.2, 4.5), layout="constrained")
    for i, key in enumerate(["exposed_comparison", "broader_core", "broader_stress"]):
        panel = analysis["panels"][key]
        for j, choice in enumerate(NAMES):
            ax.bar(i+(j-1)*.24, panel["successes"][choice]/panel["originals"], .22,
                   color=colors[j], label=["Direct", "Support", "Braking"][j] if i == 0 else None)
    ax.set(xticks=x, xticklabels=["Exposed\n60 states", "Core\n18 states", "Stress\n18 states"],
           ylim=(0, 1.08), ylabel="Instruction fulfilled + landing", title="Whole instruction and landing")
    ax.legend(fontsize=10, loc="lower left")
    fig.savefig(output/"capability-overall.svg")
    plt.close(fig)
    for local, name in [(True, "capability-arrival.svg"), (False, "capability-composition.svg")]:
        fig, ax = plt.subplots(figsize=(4.2, 4.5), layout="constrained")
        values = [[sum(r["result"]["arrival_status"] == "reached" and (local or r["result"]["success"])
                       for r in cells[(angle, energy)]) for energy in ["low", "mid", "high"]]
                  for angle in [0, 30, 60, 80]]
        ax.imshow(values, cmap="YlGnBu", vmin=0, vmax=6, aspect="auto")
        for iy, row in enumerate(values):
            for ix, value in enumerate(row):
                ax.text(ix, iy, f"{value}/6", ha="center", va="center", fontsize=12,
                        color="white" if value >= 4 else "black")
        ax.set(xticks=range(3), xticklabels=["Low", "Mid", "High"], yticks=range(4),
               yticklabels=["0° core", "30° core", "60° stress", "80° stress"], xlabel="Declared entry energy",
               title="Arrival reached" if local else "Arrival reached and landed")
        fig.savefig(output/name)
        plt.close(fig)


def overview(root, analysis):
    exposed, core, stress = [analysis["panels"][key] for key in ["exposed_comparison", "broader_core", "broader_stress"]]
    failures = read(root/"failure-summary.json")
    cards = []
    for title, panel in [("Exposed comparison", exposed), ("Broader core", core), ("Broader stress", stress)]:
        n = panel["originals"]
        cards.append('<tr><th>'+title+'</th><td>'+str(n)+'</td>'+''.join(
            '<td>'+str(panel["successes"][c])+"/"+str(n)+'</td>' for c in NAMES)+'</tr>')
    faults = '<p><strong>Retained process exception:</strong> broader native goal construction completed before its intended cost-release receipt. Recipes and the one-million-step cap were already source-frozen; 58,320 construction steps were charged. Controller execution was released prospectively afterward. <a href="evidence.html?file=construction-release-sequence-fault.json">Exact sequence record</a>.</p>'
    return f'''<section class="study-view"><h2>Local control works more broadly than safe composition</h2>
<p>Every comparison uses the same native 132-pair timing continuation. The core/stress split, two goal recipes and release thresholds preceded controller outcomes. These are exposed diagnostic states, not fresh reliability estimates.</p>
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:12px"><img src="capability-overall.svg" alt="Instruction and landing success in three diagnostic populations" style="width:100%;height:auto"><img src="capability-arrival.svg" alt="Arrival reached by angle and energy" style="width:100%;height:auto"><img src="capability-composition.svg" alt="Arrival reached and landed by angle and energy" style="width:100%;height:auto"></div>
<p><a href="capability.svg">Open the combined figure</a></p>
<div style="overflow:auto"><table><thead><tr><th>Population</th><th>Originals</th><th>Direct</th><th>Support + landing</th><th>Brake + landing</th></tr></thead><tbody>{''.join(cards)}</tbody></table></div>
<p>Exposed menu hindsight opportunity: {exposed['hindsight_saving_vs_fixed_kg']:.6f} kg ({100*exposed['hindsight_saving_vs_fixed_fraction']:.6f}%) versus the best constant, direct. One of sixty originals exceeds 1 kg. On all 34 broader originals where direct lands, no offered arrival uses less fuel; neither arrival recovers a direct miss.</p>
<p>All 36 core arrival instructions are reached, but only 24 lead to landing. Stress reaches 35/36 instructions; 24 fulfill the instruction and land. One additional stress flight lands after a missed instruction. The tree's outcome bars show <strong>native landing</strong>; they do not imply instruction fulfillment. Fuel differences exclude an unfulfilled arrival even when that flight lands.</p>
<p>{sum(f['no_plan'] for f in failures)} reached handoffs have no feasible continuation in the fixed timing bank. High-energy core inputs lose twelve composite landings despite reaching their goals. This identifies a landing-compatibility gap; it does not prove physical impossibility or a defect in the Poly burn law.</p>
<p><strong>Confirmation closed:</strong> the prospective core composition and decision-value gates fail. No fresh confirmation inputs, fitted selector or RL update is generated. Existing controller/tilt/tolerances remain unchanged.</p>
{faults}</section>'''


def render(root, output, edition="initial"):
    assert re.fullmatch(r"[a-z0-9-]+", edition)
    prefix = "" if edition == "initial" else edition+"-"
    assert read(root/"evidence-audit.json")["passed"]
    analysis = read(root/"analysis-expanded.json")
    rows = rows_for(root)
    counts = {c: len({r["state_id"] for r in rows if r["cohort"] == c})
              for c in ["exposed", "core", "stress", "pilot"]}
    bindings = [{"row": i, "capture": r["capture"],
                 "capture_sha256": sha(Path(r["capture"])/"evaluation.json"),
                 "decisions_sha256": sha(Path(r["capture"])/"decisions.json")} for i, r in enumerate(rows)]
    manifest = {"variants": {c: [b for b, r in zip(bindings, rows) if r["choice"] == c] for c in NAMES},
                "harness_source": read(root/"harness-freeze.json"), "analysis_sha256": sha(root/"analysis-expanded.json")}
    manifest_path = root/(prefix+"report-source-manifest.json")
    write_new(manifest_path, manifest)
    spec_rows = []
    for row in rows:
        index = int(row["state_id"].rsplit("-", 1)[1])
        spec_rows.append({"capture": row["capture"], "population": row["population"],
            "cohort": row["cohort"], "variant": row["choice"], "mission_index": index,
            "label": NAMES[row["choice"]], "context_html": detail_context(read(Path(row["capture"])/"decisions.json"), row)})
    study = {"schema_version": 1, "id": "arrival-planning-20261027-v1",
        "question": "Do intermediate arrival goals add useful decisions beyond well-timed direct landing?",
        "motivation": "Separate local goal tracking, downstream landing and choice value. The two arrival recipes use the unchanged controller; every choice receives the same 132-pair continuation.",
        "changed": ["Optional support or braking arrival goal before landing", "Broader exposed geometry alongside the earlier 60-state comparison"],
        "fixed": ["Frozen native controller, 0.72 rad tilt bound, vehicle, flat Earth plant and Poly arithmetic", "Original clocks and actual first-resolution handoff; complete capture/replay proof"],
        "variants": [{"id": key, "label": label} for key, label in NAMES.items()],
        "contrasts": [{"id": "direct-support", "label": "Direct → support goal", "baseline": "direct", "candidate": "support_short"},
                      {"id": "direct-brake", "label": "Direct → braking goal", "baseline": "direct", "candidate": "brake_long"}],
        "cohorts": [{"id": key, "label": label, "role": role, "originals": counts[key]} for key, label, role in [
            ("exposed", "Exposed 60-state comparison", "Earlier confirmation is development evidence; direct captures reused"),
            ("core", "Broader core · 0° and 30°", "Prospectively designated exposed engineering core; not fresh qualification"),
            ("stress", "Broader stress · 60° and 80°", "Separate exposed diagnostic population; no reliability denominator"),
            ("pilot", "Repeated cost pilot", "Four captured repetitions; sparse choices and no additional independent states")]],
        "metrics": [{"id": "fuel_used_kg", "label": "Mission fuel used", "unit": "kg", "lower_is_better": True,
                     "successful_pairs_only": True, "measurement": "Both native landings must verify; an arrival must also fulfill its instruction. Unfulfilled arrivals have unavailable fuel comparison."},
                    {"id": "contact_speed_mps", "label": "Incoming contact speed", "unit": "m/s", "lower_is_better": True,
                     "successful_pairs_only": True, "measurement": "Native incoming contact before final velocity reset; successful native landing pairs only"},
                    *[{"id": key, "label": label, "unit": "s", "lower_is_better": None, "successful_pairs_only": True,
                       "measurement": "Recorded continuation timing after actual arrival resolution; no independent optimality claim"}
                      for key, label in [("coast_s", "Selected coast / preparation"), ("duration_s", "Selected Poly duration")]]],
        "claims": [{"label": "Local instruction tracking", "status": "descriptive", "detail": "Broader panel: 71/72 arrivals reached; native goal construction succeeds on all 72"},
                   {"label": "Core composition gate", "status": "failed", "detail": "36/36 core arrivals reached, 24/36 reached and landed; direct 18/18"},
                   {"label": "Decision and confirmation", "status": "failed", "detail": "Exposed menu opportunity 0.016569%; no broader fuel win or recovery. Fresh confirmation and learning remain closed."}],
        "effects": [], "performance": [], "links": [
            {"label": "Checked analysis", "href": "evidence.html?file=analysis-expanded.json"},
            {"label": "Full evidence audit", "href": "evidence.html?file=evidence-audit.json"},
            {"label": "Capture/source bindings", "href": "evidence.html?file=source-bindings.json"}],
        "default_cohort": "core", "default_contrast": "direct-support", "default_metric": "fuel_used_kg",
        "condition_axes": ["initial_height_band_m", "initial_horizontal_speed_band_mps"], "timing_explanation": False}
    source = sha(manifest_path)
    context = {"schema_version": 1, "references": [
        {"variant": key, "label": label, "run_id": "arrival-planning-20261027/"+key,
         "projection_sha256": source} for key, label in NAMES.items()],
        "targets": [{"id": "native-target-landing", "label": "Native verified target landing (instruction separate)",
                     "scope": "mission", "metric": "verified_target_landing", "unit": "boolean", "operator": "eq",
                     "threshold": 1.0, "observed": None, "cohort": None,
                     "source_href": "evidence.html?file=evidence-audit.json", "source_sha256": sha(root/"evidence-audit.json"),
                     "method": "Complete native physical/mission/integrity/replay tuple. Arrival fulfillment is a separate contract."}],
        "earlier": None, "single_preview_suffix": "-single.svg"}
    spec = {"title": "Arrival planning · local goals and downstream landing",
            "subtitle": "Consistent timing reference · instruction tracking · composition · decision value",
            "summary": "Bounded development results; confirmation closed, controller unchanged.",
            "rows": spec_rows, "grouped": True, "focus_flat": True, "max_bytes": 4*1024**3,
            "study": study, "review_context": context, "require_arrival_for_fuel": True,
            "overview_html": overview(root, analysis)}
    spec_path = root/(prefix+"report-spec.json")
    write_new(spec_path, spec)
    native.render_report(json.dumps(spec, allow_nan=False), str(output))
    figure(root, output, analysis)
    for name in ["analysis-expanded.json", "evidence-audit.json", "confirmation-stop.json",
                 "construction-release-sequence-fault.json"]:
        shutil.copy2(root/name, output/name)
    shutil.copy2(manifest_path, output/"report-source-manifest.json")
    source_bindings = {"schema_version": 1, "renderer_sha256": sha(__file__), "native_library_sha256": sha(native.__file__),
                       "spec_sha256": sha(spec_path), "native_transitions": 0, "bindings": bindings}
    write_new(output/"source-bindings.json", source_bindings)
    write_new(output/"source-declarations.json", [{"path": str(root/name), "sha256": sha(root/name)} for name in [
        "analysis-expanded.json", "evidence-audit.json", "confirmation-stop.json", "harness-freeze.json"]])
    # Independently enforce instruction eligibility and unchanged native outcomes.
    observations = read(output/"study.json")["observations"]
    assert len(observations) == len(rows)
    for observation, row in zip(observations, rows):
        info = read(Path(row["capture"])/"decisions.json")
        local = info["arrival"] is None or info["arrival"]["status"] == "reached"
        assert ("fuel_used_kg" in observation["values"]) == local
        assert observation["verified_landing"] == info["native_success"]
    write_new(root/(prefix+"render-receipt.json"), {"passed": True, "flights": len(rows), "cohorts": counts,
        "native_transitions": 0, "bytes": sum(p.stat().st_size for p in output.iterdir() if p.is_file()),
        "source_bindings_sha256": sha(output/"source-bindings.json"),
        "instruction_fuel_eligibility_checked": True, "native_outcomes_preserved": True})
    print(json.dumps({"output": str(output), "flights": len(rows), "cohorts": counts}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--edition", default="initial")
    args = parser.parse_args()
    render(args.root.resolve(), args.output.resolve(), args.edition)
