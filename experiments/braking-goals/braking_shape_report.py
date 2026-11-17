"""Saved-evidence Poly timing versus horizontal-shaping comparison."""
import argparse
import collections
import gzip
import html
import json
import os
from pathlib import Path
import shutil
import statistics
import sys

REPO = Path(os.environ.get("PD_BRAKING_REPO", Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(REPO / "experiments/braking-goals"))
from braking_shape import read, sha, write
from recovery_report import validate_capture

EARLIER = "http://starship:8787/reports/36a94e7cf3031a973d0c722e5d1648ba358c3d89bc46ae99dde4e0f8a370d253/report.html"
LABELS = {"current": "Current recovery", "timing": "Better recovery timing", "shaping": "Best tested shaping · hindsight"}


def measurements(capture):
    e, d, proof = validate_capture(capture)
    run = e["execution"]["episode"]["run"]
    direction = 1 if e["scenario"]["initial_state"]["velocity_mps"]["x"] >= 0 else -1
    samples = run["samples"]
    xx = [direction * s["observation"]["position_m"]["x"] for s in samples]
    crossing = next((s["observation"] for s, x in zip(samples, xx) if x >= 0), None)
    return e, d, proof, {"success": e["verified_target_landing"],
        "fuel_kg": e["scenario"]["vehicle"]["initial_fuel_kg"] - e["execution"]["episode"]["final_state"]["fuel_kg"],
        "duration_s": (d["landing_search"]["chosen_duration_ticks"] or 0) / 120,
        "coast_s": (d["landing_search"]["chosen_coast_ticks"] or 0) / 120,
        "overshoot_m": max(0, max(xx)), "pad_cross_speed_mps": abs(crossing["velocity_mps"]["x"]) if crossing else None,
        "elapsed_s": d["physics_steps"] / 120}


def prepare(root):
    result = read(root / "result.json")
    rows, bindings, metrics, seen = [], [], [], {}
    for variant in LABELS:
        for i, row in enumerate(result["rows"]):
            profile = 0 if variant == "timing" else row["best_profile"]
            capture = Path(row["current_capture"] if variant == "current" else row["profiles"][profile]["capture"])
            e, d, proof, m = measurements(capture)
            if capture not in seen:
                adapter = root / "render-input" / str(len(seen))
                adapter.mkdir(parents=True)
                for name in ("evaluation.json", "decisions.json", "seal.json"):
                    os.symlink((capture / name).resolve(), adapter / name)
                write(adapter / "proof.json", proof)
                seen[capture] = adapter
            adapter = seen[capture]
            reuse = variant != "current" and row["profiles"][profile]["capture_reused"]
            if variant == "current":
                claim = "Retained sealed current recovery flight; no execution in this report."
            elif reuse:
                claim = "Prior capture reused after new finalized Summary execution-fingerprint, final-state and selected-timing parity. Search identity differs; this is not a new captured flight."
            else:
                claim = "New sealed capture: finalized Summary equality, complete physical replay, and one joint controller/selection reconstruction."
            search = d["landing_search"]
            details = (f"Preparation {m['coast_s']:g} s; burn {m['duration_s']:g} s. "
                       f"Selected horizontal bias {search.get('chosen_horizontal_braking_bias', 0):g}; "
                       f"vertical shape {search.get('chosen_vertical_shape_mps2')}. "
                       f"Pad-center overshoot {m['overshoot_m']:.1f} m.")
            context = '<section><h2>Why this flight is here</h2><p>' + html.escape(details) + '</p><p>' + html.escape(claim) + '</p>'
            if variant == "shaping":
                context += '<p><strong>Hindsight benchmark:</strong> this is the best fully evaluated profile for this exposed input. No learned policy chose it.</p>'
            context += '</section>'
            meta = e["scenario"]["metadata"]
            rows.append({"capture": str(adapter), "label": LABELS[variant], "variant": variant,
                "cohort": "exposed", "mission_index": i,
                "population": f"Height {meta['height_m']} m · lateral {meta['horizontal_speed_mps']} m/s", "context_html": context})
            bindings.append({"id": row["id"], "variant": variant, "capture": str(capture),
                "evaluation_sha256": sha(capture / "evaluation.json"), "decisions_sha256": sha(capture / "decisions.json"),
                "proof_sha256": sha(capture / "proof.json"), "capture_reused": reuse, "profile": profile})
            metrics.append({**m, "id": row["id"], "variant": variant, "profile": profile,
                "direction": int(meta["reflection"]), "original": int(meta["condition_index"]),
                "height": int(meta["height_m"]), "vx": int(meta["horizontal_speed_mps"]),
                "vy": int(meta["vertical_speed_mps"]), "distance": int(meta["distance_m"])})
    write(root / "report-bindings.json", {"bindings": bindings, "renderer_sha256": sha(__file__),
          "unique_captures": len(seen), "native_transitions": 0})
    write(root / "report-analysis.json", {"measurements": metrics, "native_transitions": 0})
    rejections, ablation = collections.Counter(), []
    for row in result["fixed_time_ablation"]:
        for i, profile in enumerate(row["profiles"], 1):
            p = root / "summaries" / (row["id"] + f"-fixed-b{i}.json")
            info = read(p)["info"]
            attempts = info["landing_search"]["candidates"]
            assert len(attempts) == 1
            reason = attempts[0].get("admission", {}).get("reason", attempts[0].get("result"))
            rejections[reason] += 1
            ablation.append({"id": row["id"], "beta": profile["beta"], "reason": reason,
                "activated": info["landing_search"]["activation"] is not None,
                "admission_actuation_checks": info["landing_search"]["actuation_checks"],
                "summary_sha256": sha(p), "capture": profile["capture"],
                "evaluation_sha256": sha(Path(profile["capture"]) / "evaluation.json"),
                "proof_sha256": sha(Path(profile["capture"]) / "proof.json")})
    assert all(r["best_profile"] == 0 for r in result["rows"])
    assert len(ablation) == 36 and all(not a["activated"] and a["admission_actuation_checks"] == 0 for a in ablation)
    assert dict(rejections) == {"paired throttle above maximum or unsupported remaining mass": 36}
    write(root / "shape-rejections.json", {"rows": ablation, "counts": rejections, "native_transitions": 0,
          "localization": "First paired-throttle check: full-scan check count is zero. Qualified mass >=7200 kg excludes the unsupported tiny-mass branch."})
    return rows, metrics


def figures(root, values):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 9, "svg.fonttype": "none"})
    result = read(root / "result.json")
    hard = [r for r in result["rows"][::2] if not r["original_success"]]
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.2), layout="constrained")
    for j, row in enumerate(hard):
        ms = {v: next(m for m in values if m["id"] == row["id"] and m["variant"] == v) for v in LABELS}
        if all(m["success"] for m in ms.values()):
            for v, offset, color in (("current", -.24, "#627b99"), ("timing", 0, "#d28c31"), ("shaping", .24, "#258b78")):
                axes[0].bar(j + offset, ms[v]["fuel_kg"], .23, color=color, label=LABELS[v] if j == 0 else None)
        else:
            axes[0].text(j, 40, "no common\nlanding", ha="center", color="#9b5045", fontsize=8)
        for k, p in enumerate(row["profiles"]):
            if p["success"]:
                axes[1].scatter(k, j, s=75, c=[p["fuel_kg"]], cmap="viridis_r", vmin=500, vmax=2500,
                                marker="s", edgecolors="#333" if k == row["best_profile"] else "none")
                axes[1].annotate(f"{p['fuel_kg']:.0f}", (k, j), xytext=(0, 8), textcoords="offset points", ha="center", fontsize=7)
            else:
                axes[1].scatter(k, j, marker="x", color="#b34d40")
    labels = [r["id"].replace("braking-paired-", "") for r in hard]
    axes[0].set(xticks=range(len(hard)), xticklabels=labels, ylabel="Fuel used (kg)",
                xlabel="Hard condition · rightward member shown", title="Timing gain versus additional shaping gain")
    axes[0].legend(fontsize=8)
    axes[1].set(xticks=range(4), xticklabels=["0", "0.5", "1", "2"], yticks=range(len(hard)), yticklabels=labels,
                xlabel="Requested braking-bias profile (with common incumbent)", title="Do different states prefer different profiles?")
    axes[1].set_ylim(-.6, len(hard)-.3)
    fig.savefig(root / "report/braking-effects.svg")
    plt.close(fig)
    selected = next(r for r in result["rows"] if r["id"] == "braking-paired-008")
    fig, axes = plt.subplots(1, 3, figsize=(13, 4), layout="constrained")
    for variant, color in (("current", "#627b99"), ("timing", "#d28c31"), ("shaping", "#258b78")):
        p = 0 if variant == "timing" else selected["best_profile"]
        folder = Path(selected["current_capture"] if variant == "current" else selected["profiles"][p]["capture"])
        samples = read(folder / "evaluation.json")["execution"]["episode"]["run"]["samples"]
        obs = [s["observation"] for s in samples]
        t = [o["sim_time_s"] for o in obs]
        axes[0].plot([o["position_m"]["x"] for o in obs], [o["position_m"]["y"] for o in obs], color=color, label=LABELS[variant])
        axes[1].plot(t, [o["velocity_mps"]["x"] for o in obs], color=color)
        axes[2].plot(t, [o["attitude_rad"]*180/3.141592653589793 for o in obs], color=color)
    axes[0].axvline(0, color="#888", ls="--", lw=.7)
    axes[0].set(xlabel="Horizontal position (m)", ylabel="Altitude (m)", title="Earlier case 56 / paired 008 · flown paths")
    axes[0].legend(fontsize=7)
    axes[1].axhline(0, color="#888", lw=.7)
    axes[1].set(xlabel="Elapsed time (s)", ylabel="Horizontal velocity (m/s)", title="When lateral speed is removed")
    axes[2].set(xlabel="Elapsed time (s)", ylabel="Attitude (degrees)", title="Actual rotation · no new angle relaxation")
    fig.savefig(root / "report/braking-example.svg")
    plt.close(fig)
    fixed = result["fixed_time_ablation"][::2]
    fig, ax = plt.subplots(figsize=(8, 3.8), layout="constrained")
    for j, row in enumerate(fixed):
        for k, p in enumerate(row["profiles"]):
            color = "#258b78" if p["success"] else "#b45e52"
            ax.scatter(j, k, marker="s", s=2200, color=color)
            ax.text(j, k, "land" if p["success"] else "thrust\nguard", ha="center", va="center", color="white", fontsize=9)
    ax.set(xticks=range(len(fixed)), xticklabels=[r["id"].replace("braking-paired-", "") for r in fixed],
           yticks=range(3), yticklabels=["0.5", "1", "2"], ylim=(-.6,2.6),
           xlabel="Hard original condition · same coast and burn duration as timing-only",
           ylabel="Horizontal braking bias", title="Fixed-time shaping requests fail thrust admission")
    fig.savefig(root / "report/braking-fixed.svg")
    plt.close(fig)


def overview(root):
    result = read(root / "result.json")
    witness = read(root / "witness.json")["rows"][0]
    passed = result["opportunity_gate_passed"]
    gate = "passes the diagnostic opportunity screen; fresh design is still required before training" if passed else "fails the prospective learning-value screen; no training follows"
    costs = []
    rejected = collections.Counter()
    for i in range(4):
        hard = [r for r in result["rows"] if not r["original_success"]]
        forecasts, checks, wall = [], [], []
        for row in hard:
            summary = read(root / "summaries" / (row["id"] + f"-b{i}.json"))
            search = summary["info"]["landing_search"]
            forecasts.append(summary["info"]["forecast_steps"])
            checks.append(search["actuation_checks"])
            wall.extend(summary["measurements"]["selection_wall_ns"])
            for candidate in search["candidates"]:
                reason = candidate.get("result")
                if reason is None:
                    reason = str(candidate.get("admission", {}))
                if reason != "predicted_target_landing":
                    rejected[reason] += 1
        successes = sum(r["profiles"][i]["success"] for r in result["rows"])
        costs.append(f"<tr><td>{(0,.5,1,2)[i]:g}</td><td>{successes}/48</td><td>{statistics.median(forecasts):,.0f}</td><td>{statistics.median(checks):,.0f}</td><td>{statistics.median(wall)/1e6:,.1f}</td></tr>")
    reasons = "; ".join(f"{html.escape(reason)}: {count:,}" for reason, count in rejected.most_common(5))
    cost_html = '<div class="braking-cost-scroll"><table><thead><tr><th>Bias profile</th><th>Verified landings</th><th>Median forecast steps</th><th>Median actuation checks</th><th>Median selection ms</th></tr></thead><tbody>'+''.join(costs)+'</tbody></table></div>'
    return f'''<section class="study-view"><h2>Timing first; measure what horizontal shaping adds</h2>
<p><strong>The saved 48-second witness is now captured and replay-verified.</strong> Paired 008 uses {witness['fuel_used_kg']:.1f} kg versus the retained {witness['prior_fuel_used_kg']:.1f} kg 66-second recovery. This is deterministic timing improvement, not RL.</p>
<p>On the common successful hard originals, the best tested shaping saves a median <strong>{result['median_shaping_gain_over_timing_percent']:.2f}%</strong> versus the stronger timing bank. Its median advantage over the best fixed profile is <strong>{result['median_selection_gain_over_fixed_percent']:.2f}%</strong>. The study <strong>{gate}</strong>.</p>
<p><strong>The best tested profile is zero bias on every condition.</strong> At the timing-only schedules, all 36 nonzero-bias requests fail the <strong>initial paired-throttle maximum check</strong> before ignition and before any rotation/preparation rejection. More lateral braking with the same vertical reference exceeds initial thrust capacity. Some shaped references do land after retiming, but use more fuel and time than the timing-only winners. This tests these three positive biases with vertical shape fixed; it does not rule out other trajectory families, joint vertical/horizontal changes or RL generally.</p>
<div class="braking-figures"><figure><img src="braking-effects.svg" alt="Fuel comparisons and per-state profile results"><figcaption>One rightward execution per original condition; exact mirrors are checked separately. Missing common landings are excluded from fuel comparisons. Every nonzero profile retains the same zero-bias recovery incumbent.</figcaption></figure><figure><img src="braking-example.svg" alt="Actual case 56 trajectory, lateral velocity and attitude comparison"><figcaption>Case 56 in the earlier recovery report is paired 008. Current recovery → complete timing bank → best tested horizontal shape. The final variant is a hindsight benchmark, not a learned policy; here it chooses the timing-only path.</figcaption></figure><figure><img src="braking-fixed.svg" alt="Fixed ignition and burn duration rejection matrix"><figcaption>Only horizontal bias changes. Each cell represents two mirrored, fully captured executions. All 36 requests reject admission before ignition: the saved reason is “paired throttle above maximum or unsupported remaining mass.” Qualified dry mass and fuel checks exclude the tiny-mass branch. These are no-plan coasts, not activated burns that failed to brake. <a href="evidence.html?file=shape-rejections.json">Exact requests, reasons and proof identities</a>.</figcaption></figure></div>
<style>.braking-figures figure{{margin:16px 0;overflow-x:auto}}.braking-figures img{{width:100%;height:auto;min-width:760px}}.braking-figures figcaption{{font-size:13px;color:var(--muted,#627083);line-height:1.5}}.braking-cost-scroll{{overflow-x:auto;max-width:100%}}.braking-cost-scroll table{{font-size:13px}}</style>
<details><summary>Search cost and rejection evidence</summary><p>Costs below are medians over the sixteen hard directional inputs, measured in Summary executions. Native forecast steps and algebraic actuation checks are separate quantities; neither is free computation. Selection wall time is a measurement, not a real-time guarantee.</p>{cost_html}<p>Most common rejected candidate classifications, across the four hard-case profiles: {reasons}.</p><p>Total charged scientific work, including captures and reconstruction: {result['charged_steps']:,} steps; {result['counters']['episodes']} episodes; {result['counters']['captures']} new captures. Software tests are separate.</p></details>
<details><summary>Contract, evidence and limits</summary><p>24 exposed condition identities × two travel directions. The original successful 132-pair decisions stay fixed; eight rejected original conditions receive the same finite timing bank under four braking biases. Vertical shape is held fixed per input. All native thrust, fuel, rotation, preparation, body-contact and clock checks remain.</p><p>New captures have finalized Summary equality, physical replay and one joint controller/selection reconstruction. Unchanged flights reuse prior sealed captures after execution-fingerprint, timing and final-state parity; each detail names its evidence. Full enumeration is only optimal within the declared bank, not a global trajectory optimum or a real-time guarantee.</p><p>Gate: preserve 44 existing directional landings; ≥5% median shaping gain over timing and ≥5% per-state choice gain over the best fixed profile, with at least two non-tied winning profiles. No RL updates or fresh population claim.</p></details>
<p><a href="{EARLIER}">Earlier recovery comparison</a> · <a href="evidence.html?file=result.json">Full matrix and gate</a> · <a href="evidence.html?file=witness.json">Qualified shorter-burn witness</a></p></section>'''


def render(root):
    import pd_coast_native as presentation
    rows, values = prepare(root)
    binding = sha(root / "report-bindings.json")
    result = read(root / "result.json")
    study = {"schema_version": 1, "id": "poly-horizontal-braking-20261117",
        "question": "Does horizontal shaping add value after better timing selection?",
        "motivation": "Separate first-feasible search inefficiency from genuine horizontal-shaping opportunity before any learning.",
        "changed": ["Complete declared recovery timing bank", "One exact-discrete horizontal-braking parameter"],
        "fixed": ["Original 48 inputs, physics, clocks, thrust and rotation limits", "Original successful selections; per-input vertical shape; no RL"],
        "variants": [{"id": v, "label": label} for v, label in LABELS.items()],
        "contrasts": [{"id": "timing", "label": "Current recovery → better timing", "baseline": "current", "candidate": "timing"},
                      {"id": "shaping", "label": "Better timing → best tested shaping", "baseline": "timing", "candidate": "shaping"}],
        "cohorts": [{"id": "exposed", "label": "Exposed diagnostics · 24 conditions × 2 directions", "role": "48 directional executions; 24 independent identities, not fresh confirmation", "originals": 48}],
        "metrics": [{"id": "fuel_used_kg", "label": "Mission fuel used", "unit": "kg", "lower_is_better": True,
                     "successful_pairs_only": True, "measurement": "Common verified landings only; no credit for crash fuel"},
                    {"id": "duration_s", "label": "Powered burn duration", "unit": "s", "lower_is_better": True,
                     "successful_pairs_only": True, "measurement": "Exact selected continuous burn duration"}],
        "claims": [{"label": "Known shorter-burn witness", "status": "passed", "detail": "Both directions captured, replayed and reconstructed"},
                   {"label": "Prior landing capability", "status": "passed" if result["retained_landings_preserved"] else "failed", "detail": "All 44 successful directional executions retained"},
                   {"label": "Learning opportunity", "status": "passed" if result["opportunity_gate_passed"] else "limited", "detail": "Prospective diagnostic screen; no training or fresh confirmation"}],
        "effects": [], "performance": [], "links": [{"label": "Structured matrix", "href": "evidence.html?file=result.json"}],
        "default_cohort": "exposed", "default_contrast": "timing", "default_metric": "fuel_used_kg",
        "condition_axes": ["height_m", "horizontal_speed_mps"], "timing_explanation": False}
    context = {"schema_version": 1,
        "references": [{"variant": v, "label": label, "run_id": "poly-braking-shape/"+v, "projection_sha256": binding} for v, label in LABELS.items()],
        "targets": [{"id": "target-landing", "label": "Verified target landing", "scope": "mission",
            "metric": "verified_target_landing", "unit": "boolean", "operator": "eq", "threshold": 1.0,
            "observed": None, "cohort": None, "source_href": "evidence.html?file=result.json",
            "source_sha256": sha(root / "result.json"),
            "method": "Complete native physical/mission/integrity/replay tuple, with captured reconstruction or explicit prior-flight parity provenance"}],
        "earlier": None, "single_preview_suffix": "-single.svg"}
    spec = {"title": "Poly braking · timing quality versus horizontal shaping",
        "subtitle": "Current recovery / better timing / best tested shape · 24 conditions, two directions · zero RL updates",
        "summary": "A verified shorter-burn witness; controlled timing and horizontal-shaping comparisons with a prospective learning gate.",
        "rows": rows, "grouped": True, "focus_flat": True, "max_bytes": 768*1024**2,
        "study": study, "review_context": context, "overview_html": overview(root)}
    write(root / "report-spec.json", spec)
    presentation.render_report(json.dumps(spec, allow_nan=False), str(root / "report"))
    finish(root)


def finish(root):
    """Complete prepared rich pages without repeating native rendering or flights."""
    import pd_coast_native as presentation
    assert not (root / "render-receipt.json").exists()
    assert not list((root / "report").glob("braking-*.svg")), "retain partial figures before a corrective finalizer"
    values = read(root / "report-analysis.json")["measurements"]
    figures(root, values)
    for name in ("result.json", "witness.json", "report-bindings.json", "report-analysis.json", "shape-rejections.json"):
        assert not (root / "report" / name).exists()
        shutil.copyfile(root / name, root / "report" / name)
    projection = read(root / "report/report-input.json")
    assert len(projection["missions"]) == 48 and all(len(m["attempts"]) == 3 for m in projection["missions"])
    write(root / "render-receipt.json", {"rich_views": 144, "missions": 48, "native_transitions": 0,
          "presentation_library_sha256": sha(presentation.__file__), "finalizer_sha256": sha(__file__)})


def export(root):
    sys.path.insert(0, str(REPO / "experiments/report-study"))
    from pack_edition import build as pack
    from prepare_portable import build as portable
    pack(root / "report", root / "packed")
    for name in ("result.json", "witness.json", "report-bindings.json", "report-analysis.json", "shape-rejections.json"):
        with (root / "packed/data" / (name + ".gz")).open("xb") as f:
            f.write(gzip.compress((root / "report" / name).read_bytes(), 6, mtime=0))
    vendor = REPO / "outputs/braking-direction-fix/20261116T190324Z/delivery/ui-final/assets"
    portable(root / "packed", root / "delivery", vendor)
    ui = root / "delivery/ui-local"
    manifest = read(ui / "asset-manifest.json")
    (ui / "data").mkdir()
    assets = {}
    for folder in read(root / "delivery/export-receipt.json")["data_bundles"]:
        for p in (Path(folder) / "data").iterdir():
            shutil.copyfile(p, ui / "data" / p.name)
            assets["data/"+p.name] = "data/"+p.name
    assert set(assets) == set(manifest["assets"])
    (ui / "asset-manifest.json").rename(root / "delivery/asset-manifest-exported.json")
    # Reuse the accepted display-only wording/timing fixes; scientific packs stay exact.
    patch = read(REPO / "outputs/poly-recovery-report/20261116T212349Z/delivery/ui-final/assets/paired-condition-wording.json")
    for item in patch["patches"]:
        pack_name = "compare.html.gz" if "pair" in item["views"] else "report.html.gz"
        assert gzip.decompress((root / "packed/data" / pack_name).read_bytes()).decode().count(item["before"]) == 1
    write(ui / "assets/braking-wording.json", patch)
    write(ui / "asset-manifest.json", {**manifest, "assets": assets, "source_archive_available": False,
          "presentation_patch": "assets/braking-wording.json"})
    for p in (root / "report").glob("braking-*.svg"):
        shutil.copyfile(p, ui / p.name)
    # Keep the established portable wrappers and their honest local-source boundary.
    p = ui / "evidence.html"
    text = p.read_text()
    old = "a.href=new URL(value.source_evaluation_href,m.source_base);a.textContent='Open full native capture on the lab archive (8000)';"
    assert text.count(old) == 1
    p.rename(root / "delivery/evidence-wrapper-exported.html")
    with p.open("x") as f:
        f.write(text.replace(old, "a.textContent='Full native capture retained locally; saved proof and source identity are shown below';a.setAttribute('aria-disabled','true');"))
    size = sum(p.stat().st_size for p in ui.rglob("*") if p.is_file())
    assert size <= read(root / "allocation.json")["max_published_bytes"]
    write(root / "delivery/portable-receipt.json", {"bytes": size, "rich_views": 144, "native_transitions": 0})


def refine(root):
    """Clarify the distinction between side-channel observations and a benchmark."""
    original, ui = root / "delivery/ui-local", root / "delivery/ui-final"
    shutil.copytree(original, ui, copy_function=os.link,
                    ignore=shutil.ignore_patterns("asset-manifest.json", "braking-wording.json"))
    patch = read(original / "assets/braking-wording.json")
    before = "No isolated planning-latency measurements are declared for this study. Whole-episode timings are not substituted."
    after = "Per-selection timing observations are shown in the Search cost and rejection evidence table below. They are not a separate repeated latency benchmark; comparable old-baseline measurements were not collected."
    assert patch["patches"][0]["after"].count(before) == 1
    patch["patches"][0]["after"] = patch["patches"][0]["after"].replace(before, after)
    write(ui / "assets/braking-wording.json", patch)
    write(ui / "asset-manifest.json", read(original / "asset-manifest.json"))
    assert all(sha(p) == sha(ui / "data" / p.name) for p in (original / "data").iterdir())
    write(root / "delivery/refinement.json", {"scientific_packs_unchanged": True, "native_transitions": 0,
        "reason": "Distinguish retained side-channel observations from an independently repeated planning benchmark"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("render", "finish", "export", "refine"))
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    {"render": render, "finish": finish, "export": export, "refine": refine}[args.command](args.root.resolve())
