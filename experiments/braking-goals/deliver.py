"""Prepare one portable established report and explicitly publish it once."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO/"experiments/report-study"))
from pack_edition import build as pack, split_html
from prepare_portable import build as export


def read(p):
    return json.loads(Path(p).read_text())


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write(p, value):
    with Path(p).open("x") as f:
        json.dump(value, f, indent=2)


def check(root):
    a = read(root/"allocation.json")
    assert time.time() < a["deadline"]
    assert sum(p.stat().st_size for p in root.rglob("*") if p.is_file()) < a["max_bytes"]
    service = read(root/"services-observed.json")
    stat = Path("/proc")/str(service["pid"])/"stat"
    assert stat.read_text().split()[21] == service["start_ticks"], "shared serving process changed"


def prepare(root):
    check(root)
    source, packed, target = root/"report", root/"packed", root/"delivery"
    assert read(root/"render-receipt.json")["passed"]
    pack(source, packed)
    for name in ("discovery.json", "evidence-audit.json", "learning-stop.json", "trajectory-analysis.json",
                 "candidate-diagnostics.json", "report-source-manifest.json"):
        p = packed/"data"/(name+".gz")
        with p.open("xb") as f:
            f.write(gzip.compress((source/name).read_bytes(), 6, mtime=0))
        assert gzip.decompress(p.read_bytes()) == (source/name).read_bytes()
    vendor = REPO/"outputs/arrival-planning/loop-20261027T073615Z/delivery/ui-final/assets"
    export(packed, target, vendor)
    ui = target/"ui-local"
    manifest = read(ui/"asset-manifest.json")
    aliases = {}
    # Small studies fit one self-contained snapshot; retain the established
    # lazy rich-view transport without publishing separate data-only reports.
    (ui/"data").mkdir()
    for directory in read(target/"export-receipt.json")["data_bundles"]:
        for p in (Path(directory)/"data").iterdir():
            shutil.copyfile(p, ui/"data"/p.name)
            aliases["data/"+p.name] = "data/"+p.name
    assert set(aliases) == set(manifest["assets"])
    for p in source.glob("summary-*.svg"):
        shutil.copyfile(p, ui/p.name)
    patch_path = vendor/"sparse-cohort-patch.json"
    patch = read(patch_path)
    checks = []
    for path in [source/"report.html", source/"compare.html", *sorted(source.glob("flight-*.html"))]:
        text = path.read_text()
        view = "study" if path.name == "report.html" else "pair" if path.name == "compare.html" else "rich"
        parts = list(split_html(text)) if view == "rich" else [text]
        for change in patch["patches"]:
            current = REPO/"pd-report/src"/(change["id"].split("-sparse-cohort")[0]+".js")
            assert current.read_text() == change["after"], "retained patch differs from maintained module"
            indices = (0, 2) if view == "rich" else (0,)
            assert sum(parts[i].count(change["before"]) for i in indices) == int(view in change["views"])
        checks.append({"file": path.name, "sha256": sha(path)})
    shutil.copyfile(patch_path, ui/"assets/sparse-cohort-patch.json")
    (ui/"asset-manifest.json").rename(target/"asset-manifest-exported.json")
    write(ui/"asset-manifest.json", {**manifest, "assets": aliases, "source_archive_available": False,
                                  "presentation_patch": "assets/sparse-cohort-patch.json"})
    evidence = ui/"evidence.html"
    original = evidence.read_text()
    before = "a.href=new URL(value.source_evaluation_href,m.source_base);a.textContent='Open full native capture on the lab archive (8000)';"
    assert original.count(before) == 1
    after = "if(m.source_archive_available===false){a.textContent='Full native capture retained locally; saved proof is shown below';a.setAttribute('aria-disabled','true');}else{"+before+"}"
    evidence.rename(target/"evidence-wrapper-exported.html")
    with evidence.open("x") as f:
        f.write(original.replace(before, after))
    result = {"passed": True, "ui": str(ui), "bytes": sum(p.stat().st_size for p in ui.rglob("*") if p.is_file()),
        "rich_details": read(packed/"packing-receipt.json")["rich_details"], "native_transitions": 0,
        "source_sha256": sha(__file__), "patch_sha256": sha(patch_path), "canonical_checks": checks,
        "roundtrip_html_exact": True, "publication_snapshots_required": 1}
    write(target/"portable-receipt.json", result)
    check(root)
    print(json.dumps({k: v for k, v in result.items() if k != "canonical_checks"}))


def publish(root):
    check(root)
    target = root/"delivery"
    assert read(target/"portable-receipt.json")["passed"]
    receipt_path = target/"publication.json"
    assert not receipt_path.exists(), "publication is create-only"
    directory = target/"ui-local"
    result = subprocess.run(["rtk", "proxy", "codex-plus-report", "--json", "publish", "--source", str(directory),
        "--title", "Descending entries · braking-goal decision value", "--project", "powered-descent-lab",
        "--entrypoint", "report.html", "--check-delivery"], capture_output=True, text=True)
    if result.returncode:
        write(target/"publication-fault.json", {"stdout": result.stdout, "stderr": result.stderr, "returncode": result.returncode})
        raise RuntimeError(result.stderr or result.stdout)
    value = json.loads(result.stdout)
    write(receipt_path, value)
    assert value["delivery"]["state"] == "verified"
    assert value["server"]["reused"] and value["server"]["pid"] == read(root/"services-observed.json")["pid"]
    check(root)
    print(json.dumps({k: value[k] for k in ("url", "report_id", "project_url", "byte_count")}))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("prepare", "publish"))
    p.add_argument("root", type=Path)
    args = p.parse_args()
    (prepare if args.command == "prepare" else publish)(args.root.resolve())
