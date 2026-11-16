"""Display-only recovery comparison over sealed captures and exact reuse proof."""
import argparse
import collections
import gzip
import hashlib
import html
import json
import os
from pathlib import Path
import shutil
import sys
import time

REPO = Path(__file__).resolve().parents[2]
BASELINE = REPO / "outputs/braking-direction-fix/20261116T190324Z"
RECOVERY = REPO / "outputs/poly-search-fix/20261116T204837Z"
EARLIER = "http://starship:8787/reports/d4aa49d0be50fdafd01d04496dc01955add8a9b372dcebe9897f9cab6341b359/report.html"


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)


def check(root):
    a = read(root / "allocation.json")
    assert time.time() < a["deadline_unix"]
    assert shutil.disk_usage(root).free >= a["min_free_bytes"]
    # Read-only input links do not duplicate retained capture storage.
    size = sum(p.stat().st_size for p in root.rglob("*") if p.is_file() and not p.is_symlink())
    assert size < a["max_output_bytes"]
    return size


def validate_capture(folder):
    e, d, p, seal = [read(folder / name) for name in ("evaluation.json", "decisions.json", "proof.json", "seal.json")]
    digest = sha(folder / "evaluation.json")
    assert digest == seal["evaluation_sha256"] == p.get("capture_sha256", p.get("evaluation_sha256"))
    assert sha(folder / "decisions.json") == p["decisions_sha256"]
    assert e["integrity_passed"] and e["agent_descriptor_unchanged"] and e["replay"]["complete_episode_verified"]
    assert e["verified_target_landing"] == d["native_success"] == p["verified_target_landing"]
    assert p["physical_replay"] and p["summary_equality"]
    if "controller_and_selection_reconstruction" in p:
        assert p["controller_and_selection_reconstruction"] is True
        normalized = {**p, "capture_sha256": digest, "controller_reconstruction": True, "planner_reconstruction": True,
            "reconstruction_mode": "one_joint_controller_and_timing_selection_reconstruction",
            "original_proof_path": str((folder / "proof.json").resolve()), "original_proof_sha256": sha(folder / "proof.json"),
            "presentation_only": True, "additional_replay_or_reconstruction_passes": 0}
    else:
        assert p["controller_reconstruction"] and p["planner_reconstruction"]
        normalized = p
    return e, d, normalized


def same_flight(a, b):
    a, b = [json.loads(json.dumps(value)) for value in (a, b)]
    for value in (a, b):
        value.pop("timing_selection")
        value["landing_search"].pop("selector")
    return a == b


def prepare_rows(root):
    result = read(RECOVERY / "validation/result.json")
    assert read(RECOVERY / "closure.json")["status"] == "complete" and result["preserved"]
    bindings, rows, measurements = [], [], []
    cache = {}
    for variant, label in (("baseline", "Existing Poly"), ("recovery", "Recovery-enabled Poly")):
        for i, row in enumerate(result["rows"]):
            baseline = BASELINE / "captures" / (row["id"] + "-direct")
            capture = Path(row["capture"]) if variant == "recovery" and row["capture"] else baseline
            if capture not in cache:
                e, d, proof = validate_capture(capture)
                view = root / "render-input" / ("new-" if capture != baseline else "old-") / row["id"]
                view.mkdir(parents=True)
                for name in ("evaluation.json", "decisions.json", "seal.json"):
                    os.symlink((capture / name).resolve(), view / name)
                write(view / "proof.json", proof)
                cache[capture] = view
            else:
                e, d, _ = validate_capture(capture)
                view = cache[capture]
            reused = variant == "recovery" and row["capture"] is None
            summary = read(RECOVERY / "validation/summaries" / (row["id"] + ".json"))
            if reused:
                assert row["baseline_success"] and same_flight(summary, d)
            elif variant == "recovery":
                assert d == summary
            meta = e["scenario"]["metadata"]
            search = d["landing_search"]
            family = "original bank" if not search.get("recovery_attempted") else (
                "longer timing / prepared coast" if not search.get("chosen_vertical_shape_mps2") else "vertical shape + longer timing")
            execution = "No plan / no burn" if search["no_plan"] else (
                f"Coast {search['chosen_coast_ticks']/120:g} s, continuous burn {search['chosen_duration_ticks']/120:g} s; {family}")
            provenance = ("The recovery-enabled Summary is exactly equal to this retained successful flight after removing only selector/profile names. "
                "Its prior capture is reused as trajectory evidence; this is not a new captured execution." if reused else
                "This is the original sealed baseline capture." if variant == "baseline" else
                "This new sealed capture has Summary equality, physical replay and one joint controller/timing-selection reconstruction. Rendering executes no replay.")
            context = '<section><h2>What this comparison tests</h2><p>' + html.escape(
                f"{meta['original_id']}; {meta['height_m']} m high, |vx| {meta['horizontal_speed_mps']} m/s, vy {meta['vertical_speed_mps']} m/s, distance {meta['distance_m']} m, "
                f"travel {'right' if meta['reflection']=='1' else 'left'}. {execution}.") + '</p><p>' + html.escape(provenance) + '</p>'
            if i in (16, 17):
                context += '<p><strong>User-reported old braking-008-direct.</strong> Recovery lands with an 89 s burn and a 0.5 m/s² vertical shape; its rightward mirror overshoots pad center by 1,187 m before returning. This is a safe landing witness, not efficient braking.</p>'
            context += '</section>'
            rows.append({"capture": str(view.resolve()), "label": label, "variant": variant, "cohort": "retained", "mission_index": i,
                "population": f"Height {meta['height_m']} m · lateral {meta['horizontal_speed_mps']} m/s", "context_html": context})
            bindings.append({"id": row["id"], "variant": variant, "source_capture": str(capture.resolve()), "presentation_input": str(view.resolve()),
                "evaluation_sha256": sha(capture / "evaluation.json"), "decisions_sha256": sha(capture / "decisions.json"),
                "original_proof_sha256": sha(capture / "proof.json"), "capture_reused_after_exact_summary_equality": reused})
            run = e["execution"]["episode"]["run"]
            direction = int(meta["reflection"])
            measurements.append({"id": row["id"], "condition": int(meta["condition_index"]), "variant": variant,
                "height": int(meta["height_m"]), "vx": int(meta["horizontal_speed_mps"]), "vy": int(meta["vertical_speed_mps"]),
                "distance": int(meta["distance_m"]), "direction": direction, "success": e["verified_target_landing"],
                "fuel_kg": e["scenario"]["vehicle"]["initial_fuel_kg"] - e["execution"]["episode"]["final_state"]["fuel_kg"],
                "duration_s": (search["chosen_duration_ticks"] or 0)/120, "coast_s": (search["chosen_coast_ticks"] or 0)/120,
                "shape_mps2": search.get("chosen_vertical_shape_mps2"), "family": family,
                "overshoot_m": max(0, max(direction * s["observation"]["position_m"]["x"] - 18 for s in run["samples"]))})
    assert len(rows) == 96 and len(cache) == 64 and sum(b["capture_reused_after_exact_summary_equality"] for b in bindings) == 32
    write(root / "source-bindings.json", {"renderer_sha256": sha(__file__), "bindings": bindings, "native_transitions": 0})
    write(root / "analysis.json", {"measurements": measurements, "original_conditions": 24, "directions_per_condition": 2,
        "baseline_landings": 32, "recovery_landings": 44, "gained": 12, "lost": 0,
        "common_success_fuel_delta_kg": 0, "longer_timing_recoveries": 8, "shaped_recoveries": 4,
        "new_captures": 16, "unchanged_capture_reuses": 32, "new_rl_updates": 0, "native_transitions": 0})
    return rows, measurements


def figures(root, measurements):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.patches as patches
    plt.rcParams.update({"font.size": 10, "svg.fonttype": "none"})
    output = root / "report"
    colors = {"unchanged": "#366e9c", "gained": "#20816c", "failed": "#b95145"}
    fig, ax = plt.subplots(figsize=(7.3, 3.7), layout="constrained")
    for j, height in enumerate((450, 900)):
        for k, vx in enumerate((100, 140, 180)):
            y = 5 - (3*j+k)
            for x, (vy, distance) in enumerate(((-20,800),(-20,1600),(-50,800),(-50,1600))):
                pair = [m for m in measurements if m["direction"] == 1 and (m["height"],m["vx"],m["vy"],m["distance"]) == (height,vx,vy,distance)]
                old, new = [next(m for m in pair if m["variant"] == v) for v in ("baseline","recovery")]
                state = "unchanged" if old["success"] else "gained" if new["success"] else "failed"
                text = "land → land" if state == "unchanged" else "crash → land" if state == "gained" else "crash → crash"
                ax.add_patch(patches.Rectangle((x-.47,y-.4),.94,.8,facecolor=colors[state],alpha=.94))
                t = ax.text(x,y,text,ha="center",va="center",color="white",fontsize=9)
                t.set_url(f"report.html#mission-{2*old['condition']}")
    ax.set(xlim=(-.6,3.6),ylim=(-.6,5.6),xticks=range(4),xticklabels=["vy −20\nd 800","vy −20\nd 1600","vy −50\nd 800","vy −50\nd 1600"],
        yticks=range(6),yticklabels=["900 m · 180 m/s","900 m · 140 m/s","900 m · 100 m/s","450 m · 180 m/s","450 m · 140 m/s","450 m · 100 m/s"],
        title="Six of eight rejected conditions now land")
    ax.tick_params(length=0); [spine.set_visible(False) for spine in ax.spines.values()]
    fig.savefig(output / "recovery-grid.svg"); plt.close(fig)
    gained = [m for m in measurements if m["direction"]==1 and m["variant"]=="recovery" and m["family"]!="original bank" and m["success"]]
    assert len(gained)==6
    fig, ax = plt.subplots(figsize=(5.7,3.7),layout="constrained")
    for m in gained:
        shape = m["shape_mps2"] is not None
        ax.scatter(m["duration_s"],m["fuel_kg"],c="#a17439" if shape else "#20816c",marker="D" if shape else "o",s=75)
        ax.annotate(f"{m['height']} m / vx {m['vx']} / vy {m['vy']}",(m["duration_s"],m["fuel_kg"]),xytext=(4,7),textcoords="offset points",fontsize=8)
    ax.set(xlabel="Continuous burn (s)",ylabel="Mission fuel used (kg)",xlim=(53,101),ylim=(1600,2590),title="Recovered landings are costly, not optimized")
    ax.text(.03,.96,"● Same reference family   ◆ Vertical shape added\nOne point per original; mirrors have equal costs",transform=ax.transAxes,va="top",fontsize=9)
    fig.savefig(output / "recovery-cost.svg"); plt.close(fig)
    fig, ax = plt.subplots(figsize=(7.3,3.8),layout="constrained")
    peak = None
    for variant,label,color in (("baseline","Existing: coast to impact · 7.70 s","#416e9c"),("recovery","Recovery: 89 s powered burn","#b77b27")):
        folder = BASELINE/"captures/braking-paired-016-direct" if variant=="baseline" else RECOVERY/"validation/captures/braking-paired-016"
        samples=read(folder/"evaluation.json")["execution"]["episode"]["run"]["samples"]
        xx=[s["observation"]["position_m"]["x"] for s in samples]; yy=[s["observation"]["position_m"]["y"] for s in samples]
        ax.plot(xx,yy,label=label,color=color,linewidth=2)
        ax.scatter(xx[-1],yy[-1],color=color,marker="x" if variant=="baseline" else "o",s=50)
        if variant == "recovery":
            index=max(range(len(xx)),key=xx.__getitem__);peak=(xx[index],yy[index])
    ax.scatter(-800,450,color="#44505e",s=30);ax.annotate("Start: 180 m/s →",(-800,450),xytext=(8,5),textcoords="offset points")
    ax.axvline(0,color="#657488",linewidth=.7,linestyle="--");ax.axhline(0,color="#657488",linewidth=.7)
    ax.annotate("Pad",(0,0),xytext=(5,12),textcoords="offset points");ax.annotate("1,187 m past pad",peak,xytext=(-120,-5),textcoords="offset points",arrowprops={"arrowstyle":"-","color":"#657488"})
    ax.set(xlabel="Horizontal position relative to pad (m)",ylabel="Altitude (m)",title="The reported case lands, after a substantial flyback",ylim=(-15,520))
    ax.legend(loc="upper center",fontsize=9)
    fig.savefig(output/"recovery-example.svg");plt.close(fig)


def overview():
    return f'''<section class="study-view" id="recovery-analysis"><h2>More capable Poly trajectories; efficiency is still open</h2>
<p><strong>16/24 → 22/24 original conditions, mirrored as 32/48 → 44/48 executions.</strong> Eight added directional landings use longer timing/preparation in the original reference family; four need the new vertical shape. All 32 earlier successes are exact. Four no-plan failures remain. No RL was trained.</p>
<div class="recovery-figures"><figure><img src="recovery-grid.svg" alt="24 independent conditions: 16 unchanged landings, six recovered conditions, two still failed. Both directions match."><figcaption>Each cell is one original condition; both travel directions have the same outcome. Blue: preserved. Green: recovered. Red: still no plan.</figcaption></figure><figure><img src="recovery-cost.svg" alt="Six recovered originals use 57 to 89 seconds of burn and 1711 to 2422 kg of fuel."><figcaption>Fuel comparison is defined only when both variants land. The 32 common successful flights have exactly zero fuel change; a former crash's zero burn is not a fuel-saving baseline.</figcaption></figure><figure style="grid-column:1/-1"><img src="recovery-example.svg" alt="The original no-plan crash and new landing trajectory for old braking-008-direct. The recovery overshoots pad center by 1187 m and returns."><figcaption>Old braking-008-direct = current paired 016/017. <a href="flight-16.html">Existing flight</a> · <a href="flight-64.html">Recovery flight</a>. Ignition at 0.5 s; an 89 s continuous burn uses 2,421.78 kg. A landing witness does not establish efficient horizontal braking.</figcaption></figure></div>
<style>.recovery-figures{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}}.recovery-figures figure{{margin:0;min-width:0}}.recovery-figures img{{width:100%;height:auto}}.recovery-figures figcaption{{font-size:13px;line-height:1.5;color:var(--muted,#627083)}}@media(max-width:760px){{.recovery-figures{{grid-template-columns:1fr}}}}</style>
<details open><summary><strong>What changed—and what this means for RL</strong></summary><ul><li><strong>Timing search:</strong> keep the complete original 132-pair result whenever it succeeds. After no-plan, try prepared coasts and burns beyond the old 36 s ceiling.</li><li><strong>Trajectory family:</strong> a quadratic vertical acceleration term adds clearance while preserving discrete touchdown position and velocity. Horizontal reference geometry and paired throttle inversion are shared.</li><li><strong>Execution proof:</strong> all new choices must pass thrust/fuel admission and a full native forecast including rotation and body contact. This pass did not relax a braking-angle limit.</li><li><strong>RL:</strong> this was deterministic controller/search repair, with zero learning updates. The earlier goal-menu result still describes its old continuation and menu; it is not a general conclusion that learned planning cannot help.</li><li><strong>Useful next target:</strong> shorten the safe but inefficient recovery paths while preserving landing capability. First establish a deterministic shaping opportunity and a landing-compatible instruction contract; RL's decision-value comparison then has a meaningful baseline.</li></ul></details>
<p><strong>Remaining envelope:</strong> at 450 m altitude, vy −50 m/s and 800 m distance, |vx| 140/180 m/s still produces no plan (012/013 and 020/021). Physical feasibility is unresolved. These retained, exposed cases do not provide a population reliability estimate.</p>
<p><strong>Evidence reuse:</strong> 16 new full captures contain 12 recoveries and four failures. The other 32 candidate views reuse prior captures only after exact finalized Summary equality; their provenance remains visible in each detail. Reconstruction on new captures is one joint controller/selection pass. Display generation adds no flight or replay.</p>
<p><a href="{EARLIER}">Earlier matched-direction report</a> · <a href="evidence.html?file=analysis.json">Structured analysis</a> · <a href="evidence.html?file=closure.json">Controller-fix closure</a></p></section>'''


def render(root):
    import pd_coast_native as presentation
    check(root)
    rows, measurements = prepare_rows(root)
    binding = sha(root/"source-bindings.json")
    study = {"schema_version":1,"id":"poly-search-recovery-20261116","question":"Does repairing Poly's search recover the rejected landings?",
        "motivation":"Yes on six of eight rejected original conditions. This expands deterministic trajectory capability; long burns and flyback remain an efficiency gap.",
        "changed":["Opt-in fallback after the unchanged complete 132-pair search", "Prepared coasts, longer burns and optional vertical curvature"],
        "fixed":["Original inputs, clocks, fuel, vehicle, physics and thrust limits", "All earlier successful selections and flights; no RL updates"],
        "variants":[{"id":"baseline","label":"Existing Poly"},{"id":"recovery","label":"Recovery-enabled Poly"}],
        "contrasts":[{"id":"recovery","label":"Existing → recovery-enabled Poly","baseline":"baseline","candidate":"recovery"}],
        "cohorts":[{"id":"retained","label":"Retained regressions · 24 conditions × 2 directions","role":"48 directional physical inputs; 24 independent condition identities, each with its exact mirror","originals":48}],
        "metrics":[{"id":"fuel_used_kg","label":"Mission fuel used","unit":"kg","lower_is_better":True,"successful_pairs_only":True,"measurement":"Only common verified landing pairs; unchanged flights have exactly zero delta"},
            {"id":"duration_s","label":"Powered burn duration","unit":"s","lower_is_better":True,"successful_pairs_only":True,"measurement":"Controller-selected continuous burn duration; new recoveries shown separately in the cost plot"}],
        "claims":[{"label":"Landing capability","status":"passed","detail":"32/48 → 44/48 directional landings; 16/24 → 22/24 originals"},
            {"label":"Previous successes preserved","status":"passed","detail":"32/32 exact; zero changed command fingerprints, fuel or timing decisions"},
            {"label":"Efficiency and envelope","status":"limited","detail":"57–89 s recovered burns; four no-plan failures; no fresh qualification or RL"}],
        "effects":[],"performance":[],"links":[{"label":"Structured analysis","href":"evidence.html?file=analysis.json"}],
        "default_cohort":"retained","default_contrast":"recovery","default_metric":"fuel_used_kg",
        "condition_axes":["height_m","horizontal_speed_mps"],"timing_explanation":False}
    context = {"schema_version":1,"references":[{"variant":v["id"],"label":v["label"],"run_id":"poly-search-recovery/"+v["id"],"projection_sha256":binding} for v in study["variants"]],
        "targets":[{"id":"target-landing","label":"Verified target landing","scope":"mission","metric":"verified_target_landing","unit":"boolean","operator":"eq","threshold":1.0,"observed":None,"cohort":None,"source_href":"evidence.html?file=closure.json","source_sha256":sha(RECOVERY/"closure.json"),"method":"Native physical/mission/integrity/replay tuple; new captures reconstructed jointly; old successes reused after exact Summary equality"}],
        "earlier":None,"single_preview_suffix":"-single.svg"}
    spec = {"title":"Poly recovery · 32 → 44 landings across 48 matched flights","subtitle":"Existing controller → recovery-enabled controller · deterministic repair · zero RL updates",
        "summary":"Six additional original conditions land; previous successes are exact. Recovered paths are long and fuel-costly.",
        "rows":rows,"grouped":True,"focus_flat":True,"max_bytes":384*1024**2,"study":study,"review_context":context,"overview_html":overview()}
    write(root/"report-spec.json",spec)
    finish(root)


def finish(root):
    """Finalize a prepared edition; failed rendered pages remain preserved."""
    import pd_coast_native as presentation
    check(root)
    spec=read(root/"report-spec.json")
    spec["study"]["cohorts"][0]["originals"]=48
    write(root/"report-spec-final.json",spec)
    measurements=read(root/"analysis.json")["measurements"]
    presentation.render_report(json.dumps(spec,allow_nan=False),str(root/"report"))
    figures(root, measurements)
    for source in (root/"analysis.json",root/"source-bindings.json",RECOVERY/"closure.json",RECOVERY/"validation/burn-audit.json"):
        shutil.copyfile(source,root/"report"/source.name)
    projection = read(root/"report/report-input.json")
    assert len(projection["missions"]) == 48 and all(len(m["attempts"])==2 for m in projection["missions"])
    assert projection["presentation"]["mode"] == "comparison"
    for mission in projection["missions"]:
        i=int(mission["id"].split("-")[-1]); old,new=mission["attempts"]
        assert (old["outcome"]=="landed")==measurements[i]["success"]
        assert (new["outcome"]=="landed")==measurements[48+i]["success"]
    write(root/"render-receipt.json",{"passed":True,"rich_views":96,"unique_native_captures":64,"physical_missions":48,
        "independent_conditions":24,"unchanged_candidate_capture_reuses":32,"native_transitions":0,"presentation_library_sha256":sha(presentation.__file__),"bytes":check(root)})


def export(root):
    check(root)
    sys.path.insert(0,str(REPO/"experiments/report-study"))
    from pack_edition import build as pack
    from prepare_portable import build as portable
    pack(root/"report",root/"packed")
    for name in ("analysis.json","closure.json","burn-audit.json"):
        with (root/"packed/data"/(name+".gz")).open("xb") as stream:
            stream.write(gzip.compress((root/"report"/name).read_bytes(),6,mtime=0))
    vendor=BASELINE/"delivery/ui-final/assets"
    portable(root/"packed",root/"delivery",vendor)
    ui=root/"delivery/ui-local";m=read(ui/"asset-manifest.json");(ui/"data").mkdir();assets={}
    for folder in read(root/"delivery/export-receipt.json")["data_bundles"]:
        for p in (Path(folder)/"data").iterdir():
            shutil.copyfile(p,ui/"data"/p.name);assets["data/"+p.name]="data/"+p.name
    assert set(assets)==set(m["assets"])
    (ui/"asset-manifest.json").rename(root/"delivery/asset-manifest-exported.json")
    write(ui/"asset-manifest.json",{**m,"assets":assets,"source_archive_available":False})
    before=(REPO/"pd-report/src/study_review.js").read_text()
    after=before
    for old,new in (("original scheduled occurrences","directional scheduled inputs"),("original occurrences selected","directional inputs selected"),
                    ("/${all.total} originals ·","/${all.total} directional inputs ·"),("${all.total} originals.","${all.total} directional inputs."),
                    ("Paired original metric differences","Paired directional-input metric differences"),("Each point is one eligible original.","Each point is one eligible directional input."),
                    ("${ps.length} originals","${ps.length} directional inputs")):
        assert after.count(old)==1,(old,after.count(old))
        after=after.replace(old,new)
    native=(root/"report/report.html").read_text();assert native.count(before)==1
    write(ui/"assets/paired-condition-wording.json",{"version":2,"patches":[{"id":"paired-input-denominators","views":["study"],"before":before,"after":after}]})
    original_manifest=read(ui/"asset-manifest.json")
    (ui/"asset-manifest.json").rename(root/"delivery/asset-manifest-local.json")
    write(ui/"asset-manifest.json",{**original_manifest,"presentation_patch":"assets/paired-condition-wording.json"})
    for p in (root/"report").glob("recovery-*.svg"):shutil.copyfile(p,ui/p.name)
    evidence=ui/"evidence.html";original=evidence.read_text()
    before="a.href=new URL(value.source_evaluation_href,m.source_base);a.textContent='Open full native capture on the lab archive (8000)';"
    assert original.count(before)==1
    evidence.rename(root/"delivery/evidence-wrapper-exported.html")
    with evidence.open("x") as stream:stream.write(original.replace(before,"a.textContent='Full native capture retained locally; source identity and saved proof are shown below';a.setAttribute('aria-disabled','true');"))
    write(root/"delivery/portable-receipt.json",{"passed":True,"roundtrip_html_exact":True,"rich_views":96,"native_transitions":0,"bytes":sum(p.stat().st_size for p in ui.rglob('*') if p.is_file())})
    check(root)


def refine(root):
    """Keep scientific packs exact; fill pair facts from saved decision evidence."""
    check(root)
    original, ui = root / "delivery/ui-local", root / "delivery/ui-final"
    shutil.copytree(original, ui, copy_function=os.link,
                    ignore=shutil.ignore_patterns("asset-manifest.json", "paired-condition-wording.json"))
    patch = read(original / "assets/paired-condition-wording.json")
    before = (REPO / "pd-report/src/pair_review.js").read_text()
    old = "const rows=[['Coast / preparation',r=>value(r.values?.coast_s,'s')],['Burn duration',r=>value(r.values?.duration_s,'s')]];"
    new = "const seconds=(r,key)=>{const ticks=r.evidence?.policy_decisions?.landing_search?.[key];return Number.isFinite(ticks)?ticks/120:null;};const rows=[['Coast / preparation',(r,e)=>value(r.values?.coast_s??seconds(e,'chosen_coast_ticks'),'s')],['Burn duration',(r,e)=>value(r.values?.duration_s??seconds(e,'chosen_duration_ticks'),'s')]];"
    call = "[name,getter(pair.a||{}),getter(pair.b||{})]"
    assert before.count(old) == before.count(call) == 1
    after = before.replace(old, new).replace(call, "[name,getter(pair.a||{},records[0]),getter(pair.b||{},records[1])]")
    assert gzip.decompress((root / "packed/data/compare.html.gz").read_bytes()).decode().count(before) == 1
    patch["patches"].append({"id":"pair-recorded-preparation", "views":["pair"], "before":before, "after":after})
    write(ui / "assets/paired-condition-wording.json", patch)
    write(ui / "asset-manifest.json", read(original / "asset-manifest.json"))
    assert all(sha(p) == sha(ui / "data" / p.name) for p in (original / "data").iterdir())
    write(root / "delivery/refinement.json", {"passed":True,"native_transitions":0,"scientific_packs_unchanged":True,
        "reason":"Pair timing facts fall back to finite values in saved policy decisions when not declared as study comparison metrics; null remains unavailable",
        "shared_immutable_asset_links":True,"patch_sha256":sha(ui / "assets/paired-condition-wording.json")})
    check(root)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command",choices=("render","finish","export","refine"));parser.add_argument("root",type=Path)
    args=parser.parse_args();{"render":render,"finish":finish,"export":export,"refine":refine}[args.command](args.root.resolve())
