"""Display-only maintained tree/rich projection over checked saved captures."""
import argparse
import hashlib
import html
import json
from pathlib import Path
import shutil
import time
import pd_coast_native as native

NAMES = {"direct": "Direct · best constant", "rule": "Frozen physical rule",
         "hindsight": "Hindsight menu · not learned", "pilot_braking": "Pilot · strong 4 s goal"}
LABELS = {"direct": "Direct", "t2-b0": "2 s support", "t2-b50": "2 s half brake",
          "t2-b100": "2 s full brake", "t4-b0": "4 s support", "t4-b50": "4 s half brake", "t4-b100": "4 s full brake"}


def read(p):
    return json.loads(Path(p).read_text())


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write(p, v):
    with Path(p).open("x") as f:
        json.dump(v, f, indent=2, allow_nan=False)


def figures(root, output, analysis):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 10, "svg.fonttype": "none"})
    fig, ax = plt.subplots(figsize=(5.8, 4), layout="constrained")
    choices = analysis["choices"]
    ax.barh(range(len(choices)), [analysis["composite_successes"][c] for c in choices], color=["#446f9b"]+["#af8547"]*6)
    for i, c in enumerate(choices):
        ax.text(analysis["composite_successes"][c]+.3, i, str(analysis["composite_successes"][c])+"/24", va="center")
    ax.set(yticks=range(len(choices)), yticklabels=[LABELS[c] for c in choices], xlim=(0, 28),
           xlabel="Complete instruction + native landing in Summary", title="Shorter handoffs preserve more landings")
    ax.invert_yaxis()
    fig.savefig(output/"summary-menu.svg")
    plt.close(fig)
    rows = {r["case"]: r for phase in ("pilot", "development") for r in read(root/phase/"result.json")["rows"]}
    fig, ax = plt.subplots(figsize=(5.8, 4), layout="constrained")
    xs, values, colors = [], [], []
    for i, (sid, cid) in enumerate(sorted(analysis["selected"]["hindsight"].items())):
        direct, candidate = rows[sid+"-direct"], rows[cid]
        good = direct["result"]["success"] and candidate["result"]["success"]
        xs.append(i)
        values.append(direct["result"]["fuel_used_kg"]-candidate["result"]["fuel_used_kg"] if good else 0)
        colors.append("#327f69" if good else "#b5bec8")
        if not good:
            ax.plot(i, -.5, marker="x", color="#737e8c", markersize=5)
    ax.bar(xs, values, color=colors)
    ax.axhline(0, color="#788390", linewidth=.6)
    ax.set(xlabel="Original state index (0–23)", ylabel="Fuel saved vs direct (kg)", ylim=(-1.5, 17),
           title="Six small fuel wins; no recovered direct miss")
    ax.text(.02, .95, "Grey ×: no common verified landing\nHindsight mean: 2.99 kg / 0.395%", transform=ax.transAxes, va="top", fontsize=9)
    fig.savefig(output/"summary-opportunity.svg")
    plt.close(fig)
    fig, ax = plt.subplots(figsize=(5.8, 4), layout="constrained")
    points = [r for r in read(root/"trajectory-analysis.json") if r["handoff"]]
    for success, label, color, marker in ((True, "Reached + landed", "#327f69", "o"), (False, "Reached; no landing", "#b15e55", "x")):
        subset = [p for p in points if p["verified_landing"] == success]
        xx, yy = [], []
        for p in subset:
            case = read(root/"cases"/(p["case"]+".json"))
            s = read(case["scenario_path"])
            direction = 1 if s["initial_state"]["velocity_mps"]["x"] > 0 else -1
            xx.append(-direction*p["handoff"]["position_m"]["x"])
            yy.append(direction*p["handoff"]["velocity_mps"]["x"])
        ax.scatter(xx, yy, c=color, marker=marker, label=label, s=35)
    ax.set(xlabel="Actual handoff distance before pad (m)", ylabel="Horizontal velocity toward pad (m/s)",
           title="A reached goal still needs braking room")
    ax.legend(fontsize=9)
    ax.text(.02, .04, "Selected captured goals + fixed pilot goals only", transform=ax.transAxes, fontsize=8)
    fig.savefig(output/"summary-handoffs.svg")
    plt.close(fig)


def overview(a):
    return f'''<section class="study-view"><h2>Small shaping gains, no new landing capability in this menu</h2>
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,210px),1fr));gap:12px">
<p><strong>16 / 24</strong><br>Verified direct and hindsight landings</p>
<p><strong>0 recovered misses</strong><br>Hindsight adds no landing over direct</p>
<p><strong>0.395% fuel opportunity</strong><br>2.99 kg mean on 16 common successes</p>
<p><strong>Learning closed</strong><br>Below the frozen 1% gate; zero updates</p></div>
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr));gap:12px">
<img src="summary-menu.svg" alt="Summary discovery: direct 16 of 24; two-second goals 13; four-second goals 8, 8 and 11" style="width:100%;height:auto">
<img src="summary-opportunity.svg" alt="Six originals save fuel, maximum 14.36 kg; no direct failure recovered" style="width:100%;height:auto">
<img src="summary-handoffs.svg" alt="Captured actual handoff distance and lateral velocity; reaching alone does not guarantee a landing" style="width:100%;height:auto"></div>
<p><strong>What was tested:</strong> 24 actually descending originals cross height 450/900 m, horizontal speed 100/140/180 m/s, descent speed 20/50 m/s and distance 800/1600 m. Every choice uses the same 132-pair Poly continuation. Six goals combine 2/4 s native endpoint construction with 0/half/full braking; zero braking is a support control. Duration places the goal; the arrival contract still has a deadline, not an exact arrival time.</p>
<p><strong>Evidence boundary:</strong> the seven-choice menu chart is exploratory Summary execution, not 168 fully captured qualification flights. All 144 Summary arrival attempts reach; 66 then land. Complete capture, neutral replay, source integrity and reconstruction verify the selected direct/rule/hindsight comparisons and fixed pilot cases: 42 unique captures. Hindsight knows all menu outcomes and is an opportunity bound, not RL.</p>
<p><strong>Limiter hypothesis:</strong> none of the 16 successful direct flights overshoots the far pad edge or flies back. Maximum actual tilt reaches 72.3°. The arrival bound is 41.3°; final Poly has no identical clamp. All eight direct misses have finite-bank no-plan; most candidates fail thrust admission. This does not establish physical impossibility, global optimality or a causal angle-limit defect.</p>
<p><strong>Read the comparison:</strong> start with Direct → hindsight to inspect the six fuel gains, or Direct → physical rule to inspect its two lost landings. Best constant is direct. The fixed rule lands 14/24; hindsight lands 16/24. The repeated pilot is a separate cohort, not four additional independent states. Each magnitude-grid point has one direction; distance and direction are not crossed, so this is not directional-generalization qualification.</p>
<p><strong>Next question:</strong> characterize landing-compatible braking states and the restrictive continuation family on retained misses before expanding the learned planner. A short support goal supplies some of the small wins; this is not evidence that aggressive lateral braking alone explains improvement.</p>
<p><a href="http://starship:8787/reports/83e97f0c1d1d380afeb51995415b28647313288cd4875f32a5d9050d53aaa7c0/report.html">Earlier arrival-planning report</a> · <a href="evidence.html?file=learning-stop.json">Frozen learning stop</a> · <a href="evidence.html?file=evidence-audit.json">Complete proof/accounting audit</a></p>
</section>'''


def render(root, output):
    assert time.time() < read(root/"allocation.json")["deadline"]
    audit, a = read(root/"evidence-audit.json"), read(root/"discovery.json")
    assert a.get("directional_cases", 24) == 24, "This dated renderer belongs to the closed unpaired study; use the paired correction report."
    assert audit["passed"] and read(root/"learning-stop.json")["closed"]
    rows = []
    for role in ("direct", "rule", "hindsight"):
        for sid, cid in sorted(a["selected"][role].items()):
            s = read(root/"inputs"/(sid+".json"))
            info = read(root/"captures"/cid/"decisions.json")
            arrival = info["arrival"]
            local = "No intermediate request" if arrival is None else f"Arrival {arrival['status']} at {arrival['resolution']['sim_time_s']:.3f} s"
            rows.append({"capture": str(root/"captures"/cid), "population": f"Height {s['metadata']['height_m']} m · lateral {s['metadata']['horizontal_speed_mps']} m/s",
                "label": NAMES[role], "cohort": "development", "variant": role, "mission_index": int(sid.split("-")[-1]),
                "context_html": '<section><h2>Saved planner instruction</h2><p>'+html.escape(NAMES[role]+" selected "+cid+". "+local)+
                    '. Goal resolution preserves actual fuel, attitude, velocity and original clocks. Hindsight uses exposed outcomes; it is not a learned policy.</p><p>Final continuation uses the same 132-pair search. No-plan means no candidate in this bank; it is not physical impossibility. Controller compute clocks are uninstrumented, not measured zero.</p></section>'})
    for row in read(root/"pilot/result.json")["rows"]:
        if row["choice"] not in ("direct", "t4-b100"):
            continue
        role = "direct" if row["choice"] == "direct" else "pilot_braking"
        rows.append({"capture": str(root/"captures"/row["case"]), "population": "Repeated cost pilot",
            "label": NAMES[role], "cohort": "pilot", "variant": role, "mission_index": int(row["state_id"].split("-")[-1]),
            "context_html": "<section><p>Prospectively fixed pilot; the same original also appears in development. This is not another independent mission.</p></section>"})
    bindings = [{"capture": row["capture"], "variant": row["variant"], "cohort": row["cohort"],
        "evaluation_sha256": sha(Path(row["capture"])/"evaluation.json"), "decisions_sha256": sha(Path(row["capture"])/"decisions.json")} for row in rows]
    source = root/"report-source-manifest.json"
    write(source, {"rows": bindings, "audit_sha256": sha(root/"evidence-audit.json"), "discovery_sha256": sha(root/"discovery.json"),
        "physical_runtime_sha256": read(root/"runtime.json")["native_sha256"], "renderer_sha256": sha(__file__)})
    study = {"schema_version": 1, "id": "descending-braking-goals-20261115",
        "question": "Do short braking goals create useful decisions beyond direct Poly timing?",
        "motivation": "Use true descending sideways entries, then separate local goal reach, downstream landing and state-dependent choice value.",
        "changed": ["Independent physical-variable descending-entry grid", "Short optional support/braking goals before fixed Poly continuation"],
        "fixed": ["Native plant/controller, arrival 0.72 rad limit and Poly arithmetic", "Actual handoff state, original clocks and complete 132-pair timing bank"],
        "variants": [{"id": k, "label": v} for k, v in NAMES.items()],
        "contrasts": [{"id": "direct-hindsight", "label": "Direct → hindsight opportunity", "baseline": "direct", "candidate": "hindsight"},
            {"id": "direct-rule", "label": "Direct → frozen physical rule", "baseline": "direct", "candidate": "rule"},
            {"id": "pilot", "label": "Pilot direct → strong 4 s goal", "baseline": "direct", "candidate": "pilot_braking"}],
        "cohorts": [{"id": "development", "label": "Descending development · 24 originals", "role": "Exposed deterministic decision-value study; not population reliability", "originals": 24},
            {"id": "pilot", "label": "Repeated cost pilot · 4 originals", "role": "Repeated development inputs, with only two captured alternatives", "originals": 4}],
        "metrics": [{"id": "fuel_used_kg", "label": "Mission fuel used", "unit": "kg", "lower_is_better": True, "successful_pairs_only": True,
                     "measurement": "Fuel is compared only for complete instructions and verified landing pairs"},
                    {"id": "contact_speed_mps", "label": "Incoming contact speed", "unit": "m/s", "lower_is_better": True, "successful_pairs_only": True,
                     "measurement": "Native incoming contact, before contact state reset"}],
        "claims": [{"label": "Useful learning opportunity", "status": "failed", "detail": "Zero recovered misses and 0.395% hindsight fuel opportunity, below the frozen 1% gate"},
            {"label": "Selected comparison evidence", "status": "passed", "detail": "42 unique complete captures, 84 reconstructions; source, replay, arrival predicates and costs checked"},
            {"label": "Current direct behavior", "status": "descriptive", "detail": "16/24 landings, no successful flyback; actual tilt up to 72.3 degrees"}],
        "effects": [], "performance": [], "links": [{"label": "Learning stop", "href": "evidence.html?file=learning-stop.json"},
            {"label": "Discovery and complete roster", "href": "evidence.html?file=discovery.json"},
            {"label": "Full audit", "href": "evidence.html?file=evidence-audit.json"}],
        "default_cohort": "development", "default_contrast": "direct-hindsight", "default_metric": "fuel_used_kg",
        "condition_axes": ["initial_height_band_m", "initial_horizontal_speed_band_mps"], "timing_explanation": False}
    context = {"schema_version": 1, "references": [{"variant": k, "label": v, "run_id": "braking-goals/"+k,
        "projection_sha256": sha(source)} for k, v in NAMES.items()], "earlier": None, "single_preview_suffix": "-single.svg",
        "targets": [{"id": "native-target-landing", "label": "Verified target landing; instruction assessed separately", "scope": "mission",
            "metric": "verified_target_landing", "unit": "boolean", "operator": "eq", "threshold": 1.0, "observed": None,
            "cohort": None, "source_href": "evidence.html?file=evidence-audit.json", "source_sha256": sha(root/"evidence-audit.json"),
            "method": "Complete physical/mission/integrity/replay tuple with reconstructed controller and regenerated goal"}]}
    spec = {"title": "Descending entries · do braking goals help?", "subtitle": "Direct Poly · fixed physical rule · hindsight opportunity",
        "summary": "Small fuel gains; no recovered direct miss; learning gate closed.", "rows": rows, "grouped": True, "focus_flat": True,
        "max_bytes": 512*1024**2, "study": study, "review_context": context, "require_arrival_for_fuel": True, "overview_html": overview(a)}
    write(root/"report-spec.json", spec)
    native.render_report(json.dumps(spec, allow_nan=False), str(output))
    figures(root, output, a)
    for name in ("discovery.json", "evidence-audit.json", "learning-stop.json", "trajectory-analysis.json", "candidate-diagnostics.json"):
        shutil.copy2(root/name, output/name)
    shutil.copy2(source, output/source.name)
    write(output/"source-bindings.json", {"native_transitions": 0, "renderer_sha256": sha(__file__),
        "presentation_library_sha256": sha(native.__file__), "spec_sha256": sha(root/"report-spec.json"), "bindings": bindings})
    write(output/"source-declarations.json", [{"path": str(root/name), "sha256": sha(root/name)}
        for name in ("discovery.json", "evidence-audit.json", "learning-stop.json", "allocation.json", "continuation-allocation.json")])
    observations = read(output/"study.json")["observations"]
    assert len(observations) == len(rows)
    for observation, row in zip(observations, rows):
        info = read(Path(row["capture"])/"decisions.json")
        local = info["arrival"] is None or info["arrival"]["status"] == "reached"
        assert ("fuel_used_kg" in observation["values"]) == local
        assert observation["verified_landing"] == info["native_success"]
    write(root/"render-receipt.json", {"passed": True, "rows": len(rows), "unique_captures": audit["complete_captures"],
        "renderer_sha256": sha(__file__), "native_transitions": 0, "source_bindings_sha256": sha(output/"source-bindings.json"),
        "native_outcomes_preserved": True, "instruction_fuel_eligibility_checked": True})
    print(json.dumps(read(root/"render-receipt.json")))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    render(args.root.resolve(), args.output.resolve())
