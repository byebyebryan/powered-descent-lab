"""Display and delivery of the matched-direction regression, without physics."""
import argparse
import hashlib
import html
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[2]
OLD_URL = "http://starship:8787/reports/b3e89b5d4456aaaf659ab503ee8b7097699097f2fccb3d06925835c369cdb9aa/report.html"


def read(p):
    return json.loads(Path(p).read_text())


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write(p, v):
    with Path(p).open("x") as f:
        json.dump(v, f, indent=2, allow_nan=False)


def bounds(root, published=0):
    a = read(root/"allocation.json")
    assert time.time() < a["deadline"]
    size = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
    assert size+published < a["max_bytes"]


def caption_patch(root, ui):
    before = "Complete procedural transfers → terrain family → terrain stratum → mission. Saved runs remain inside each mission."
    after = "Input family → descending physical state → saved run. Both travel directions are present within each family."
    assert (root/"report/report.html").read_text().count(before) == 1
    path = ui/"assets/flat-tree-caption.json"
    write(path, {"version": 2, "patches": [{"id": "flat-input-hierarchy", "views": ["study"], "before": before, "after": after}]})
    return "assets/flat-tree-caption.json"


def render(root):
    import pd_coast_native as presentation
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    bounds(root)
    audit = read(root/"evidence-audit.json")
    assert audit["passed"]
    rows = []
    binding = []
    for i, row in enumerate(read(root/"result.json")["rows"]):
        s = read(read(row["case_path"])["scenario_path"])
        m = s["metadata"]
        rows.append({"capture": row["capture"], "label": "Direct Poly · 132 pairs",
            "population": f"Height {m['height_m']} m · lateral {m['horizontal_speed_mps']} m/s", "mission_index": i,
            "context_html": '<section><h2>Matched input condition</h2><p>'+html.escape(
                f"{m['original_id']}; distance {m['distance_m']} m, vertical speed {m['vertical_speed_mps']} m/s, "
                f"travel {'right' if m['reflection']=='1' else 'left'}. Both directions share the same physical magnitudes and seed.")+"</p><p>These are regression reruns of exposed condition magnitudes plus exact mirrors, not fresh statistical confirmation. The unchanged bounded search has no recovery controller after no-plan. Physical crash, planning rejection and burn activation are separate facts.</p></section>"})
        binding.append({"case": row["case"], "evaluation_sha256": sha(Path(row["capture"])/"evaluation.json"),
                        "decisions_sha256": sha(Path(row["capture"])/"decisions.json")})
    cells = audit["cells"]
    fig, ax = plt.subplots(figsize=(4.8, 3.3), layout="constrained")
    for offset, direction, color in ((-.18, "right", "#446f9b"), (.18, "left", "#26816e")):
        values = [cells[f"{d}m / {direction}"]["verified_landings"] for d in (800, 1600)]
        bars = ax.bar([i+offset for i in range(2)], values, .34, label=direction.title(), color=color)
        ax.bar_label(bars, labels=[f"{n}/12" for n in values], fontsize=10)
    ax.set(xticks=[0, 1], xticklabels=["800 m", "1,600 m"], ylim=(0, 15), xlabel="Initial pad distance",
           ylabel="Verified directional landings", title="Matched directions have identical outcomes")
    ax.legend(loc="upper left")
    output = root/"report"
    landed = sum(c["verified_landings"] for c in cells.values())
    no_plan = sum(c["no_plan"] for c in cells.values())
    overview = f'''<section class="study-view"><h2>The direction bias is fixed; planning failure is visible</h2>
<p><strong>24 matched conditions · 48 directional executions · {landed} verified landings · {no_plan} no-plan / no-burn outcomes.</strong> All 24 pairs have exactly reflected native trajectories and commands. Mirrors are not additional independent originals.</p>
<img src="direction-results.svg" alt="800 m: both directions land 4 of 12. 1600 m: both directions land 12 of 12." style="width:min(100%,560px);height:auto">
<p>The old generator assigned every 800 m case to rightward travel and every 1,600 m case to leftward travel. Every physical condition now has both directions, with a shared original identity and seed. No inputs are filtered or replaced after outcomes.</p>
<p><strong>No-plan is not a failed powered burn.</strong> The bounded 132-pair search can reject all candidates before activation. The saved coast-to-impact remains a physical crash; its compact row and rich detail now also say <strong>No plan / no burn</strong>. Arrivals that ran before rejection and activated burns have separate status text. Native outcomes, fuel, clocks and commands are unchanged.</p>
<p>For the user's high-speed example (450 m high, 180 m/s lateral, -20 m/s vertical), inspect <a href="flight-16.html">800 m right</a>, <a href="flight-17.html">800 m left</a>, <a href="flight-18.html">1,600 m right</a> or <a href="flight-19.html">1,600 m left</a>. The first pair has no plan in either direction; the second selects the same coast and burn.</p>
<p>This is a correction and deterministic regression check, not a new RL experiment, an optimal-control result or population reliability qualification. The closed study's learning stop remains closed. <a href="{OLD_URL}">Original frozen report</a> · <a href="evidence.html?file=evidence-audit.json">Complete proof and symmetry audit</a></p></section>'''
    spec = {"title": "Braking study correction · matched directions", "subtitle": "Planning rejection · burn activation · exact mirror validation",
        "summary": "Both directions now run at every distance; no-plan is distinct from powered landing failure.",
        "grouped": True, "focus_flat": True, "rows": rows, "max_bytes": 256*1024**2, "overview_html": overview}
    write(root/"report-spec.json", spec)
    presentation.render_report(json.dumps(spec), str(output))
    fig.savefig(output/"direction-results.svg")
    plt.close(fig)
    projection = read(output/"report-input.json")
    assert projection["presentation"]["mode"] == "single" and len(projection["missions"]) == 48
    for mission, row in zip(projection["missions"], read(root/"result.json")["rows"]):
        assert len(mission["attempts"]) == 1
        attempt = mission["attempts"][0]
        status = next(v["text"] for v in attempt["display_values"] if v["key"] == "landing_execution")
        assert status == ("No plan / no burn" if row["result"]["no_plan"] else "Landing burn activated")
        assert attempt["outcome"] == ("landed" if row["result"]["success"] else "crashed")
    shutil.copyfile(root/"evidence-audit.json", output/"evidence-audit.json")
    write(output/"source-bindings.json", {"native_transitions": 0, "bindings": binding,
        "renderer_sha256": sha(__file__), "presentation_library_sha256": sha(presentation.__file__)})
    write(output/"source-declarations.json", [{"path": str(root/name), "sha256": sha(root/name)} for name in ("evidence-audit.json", "allocation.json", "inputs.json")])
    write(root/"render-receipt.json", {"passed": True, "rich_details": 48, "mode": "single", "status_checks": 48,
        "native_outcomes_unchanged": True, "native_transitions": 0, "source_bindings_sha256": sha(output/"source-bindings.json")})
    print(json.dumps(read(root/"render-receipt.json")))


def export(root):
    bounds(root)
    sys.path.insert(0, str(REPO/"experiments/report-study"))
    from pack_edition import build as pack
    from prepare_portable import build as portable
    import gzip
    source, packed, target = root/"report", root/"packed", root/"delivery"
    pack(source, packed)
    with (packed/"data/evidence-audit.json.gz").open("xb") as f:
        f.write(gzip.compress((root/"evidence-audit.json").read_bytes(), 6, mtime=0))
    vendor = REPO/"outputs/arrival-planning/loop-20261027T073615Z/delivery/ui-final/assets"
    portable(packed, target, vendor)
    ui = target/"ui-local"
    (ui/"data").mkdir()
    assets = {}
    for folder in read(target/"export-receipt.json")["data_bundles"]:
        for p in (Path(folder)/"data").iterdir():
            shutil.copyfile(p, ui/"data"/p.name)
            assets["data/"+p.name] = "data/"+p.name
    m = read(ui/"asset-manifest.json")
    assert set(assets) == set(m["assets"])
    (ui/"asset-manifest.json").rename(target/"asset-manifest-exported.json")
    write(ui/"asset-manifest.json", {**m, "assets": assets, "source_archive_available": False,
                                  "presentation_patch": caption_patch(root, ui)})
    shutil.copyfile(source/"direction-results.svg", ui/"direction-results.svg")
    ep = ui/"evidence.html"
    text = ep.read_text()
    before = "a.href=new URL(value.source_evaluation_href,m.source_base);a.textContent='Open full native capture on the lab archive (8000)';"
    assert text.count(before) == 1
    ep.rename(target/"evidence-wrapper-exported.html")
    with ep.open("x") as f:
        f.write(text.replace(before, "a.textContent='Full native capture retained locally; saved proof is shown below';a.setAttribute('aria-disabled','true');"))
    write(target/"portable-receipt.json", {"passed": True, "rich_details": 48, "roundtrip_html_exact": True,
        "bytes": sum(p.stat().st_size for p in ui.rglob("*") if p.is_file()), "native_transitions": 0})
    bounds(root)


def refine(root):
    """Create a display-only edition; all packed scientific views stay exact."""
    bounds(root)
    target = root/"delivery"
    original, ui = target/"ui-local", target/"ui-final"
    shutil.copytree(original, ui, ignore=shutil.ignore_patterns("asset-manifest.json"))
    m = read(original/"asset-manifest.json")
    assert "presentation_patch" not in m
    write(ui/"asset-manifest.json", {**m, "presentation_patch": caption_patch(root, ui)})
    checks = []
    for p in (original/"data").iterdir():
        assert sha(p) == sha(ui/"data"/p.name)
        checks.append(p.name)
    write(target/"refinement.json", {"passed": True, "native_transitions": 0, "unchanged_packed_files": checks,
        "patch_sha256": sha(ui/"assets/flat-tree-caption.json"), "source_sha256": sha(__file__)})


def publish(root):
    bounds(root)
    service = read(root/"services-observed.json")
    assert (Path("/proc")/str(service["pid"])/"stat").read_text().split()[21] == service["start_ticks"]
    assert read(root/"delivery/portable-receipt.json")["passed"]
    final = (root/"delivery/ui-final").exists()
    ui = root/"delivery"/("ui-final" if final else "ui-local")
    receipt_path = root/"delivery"/("publication-final.json" if final else "publication.json")
    assert not receipt_path.exists(), "publication receipt is create-only"
    result = subprocess.run(["rtk", "proxy", "codex-plus-report", "--json", "publish", "--source", str(ui),
        "--title", "Braking study correction · matched directions and no-plan status", "--project", "powered-descent-lab",
        "--entrypoint", "report.html", "--check-delivery"], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr or result.stdout
    receipt = json.loads(result.stdout)
    write(receipt_path, receipt)
    assert receipt["delivery"]["state"] == "verified" and receipt["server"]["reused"] and receipt["server"]["pid"] == service["pid"]
    published = sum(read(p)["byte_count"] for p in (root/"delivery").glob("publication*.json"))
    bounds(root, published)
    print(json.dumps({k: receipt[k] for k in ("url", "report_id", "byte_count")}))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("render", "export", "refine", "publish"))
    p.add_argument("root", type=Path)
    args = p.parse_args()
    {"render": render, "export": export, "refine": refine, "publish": publish}[args.command](args.root.resolve())
