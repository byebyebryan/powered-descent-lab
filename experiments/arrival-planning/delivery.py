"""Explicit bounded publication over existing lossless common-report transport."""
import argparse
import gzip
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO/"experiments/report-study"))
from pack_edition import build as pack, split_html
from prepare_portable import build as export


def read(path):
    return json.loads(Path(path).read_text())


def write(path, value):
    with Path(path).open("x") as stream:
        stream.write(json.dumps(value, indent=2)+"\n")


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def prepare(root, source, packed, target, vendor):
    pack(source, packed)
    extra = {}
    for name in ["analysis-expanded.json", "evidence-audit.json", "confirmation-stop.json",
                 "construction-release-sequence-fault.json", "report-source-manifest.json"]:
        blob = (source/name).read_bytes()
        path = packed/"data"/(name+".gz")
        path.open("xb").write(gzip.compress(blob, 6, mtime=0))
        assert gzip.decompress(path.read_bytes()) == blob
        extra[name] = {"source_sha256": sha(source/name), "packed_sha256": sha(path)}
    write(packed/"packing-supplement.json", {"base_receipt_sha256": sha(packed/"packing-receipt.json"),
                                          "extra_json": extra, "native_transitions": 0})
    export(packed, target, vendor)
    ui = target/"ui-local"
    shutil.copy2(source/"capability.svg", ui/"capability.svg")
    manifest = read(ui/"asset-manifest.json")
    # This new, unsealed export has a versioned replacement manifest; retain the
    # original exporter output as its own source receipt rather than overwrite it.
    (ui/"asset-manifest.json").rename(target/"asset-manifest-exported.json")
    write(ui/"asset-manifest.json", {**manifest, "source_archive_available": False,
          "source_service_observation_sha256": sha(root/"services-observed.json")})
    evidence = ui/"evidence.html"
    original = evidence.read_text()
    before = "a.href=new URL(value.source_evaluation_href,m.source_base);a.textContent='Open full native capture on the lab archive (8000)';"
    assert original.count(before) == 1
    after = "if(m.source_archive_available===false){a.textContent='Full native capture retained locally; raw archive is offline';a.setAttribute('aria-disabled','true');}else{"+before+"}"
    evidence.rename(target/"evidence-wrapper-exported.html")
    evidence.open("x").write(original.replace(before, after))
    receipt = read(target/"export-receipt.json")
    data_size = sum(p.stat().st_size for name in receipt["data_bundles"] for p in Path(name).rglob("*") if p.is_file())
    ui_size = sum(p.stat().st_size for p in ui.rglob("*") if p.is_file())
    assert len(receipt["data_bundles"])+1 <= 4
    assert data_size+ui_size <= 256*1024**2
    write(target/"arrival-export.json", {"passed": True, "source": str(source),
        "ui": str(ui), "data_bundles": receipt["data_bundles"], "bytes": data_size+ui_size,
        "publications": len(receipt["data_bundles"])+1, "archive_available": False,
        "native_transitions": 0, "capability_svg_sha256": sha(ui/"capability.svg"),
        "packing_supplement_sha256": sha(packed/"packing-supplement.json")})
    print(json.dumps(read(target/"arrival-export.json")))


def publish(root, target):
    service = read(root/"services-observed.json")
    pid = service["shared_server_pid"]
    assert (Path("/proc")/str(pid)/"stat").read_text().split()[21] == service["shared_server_start_ticks"]
    export = read(target/"arrival-export.json")
    manifest = read(Path(export["ui"])/"asset-manifest.json")
    publications, aliases = [], {}

    def one(directory, title, receipt_path, entrypoint):
        if receipt_path.exists():
            return read(receipt_path)
        result = subprocess.run(["rtk", "proxy", "codex-plus-report", "--json", "publish", "--source", str(directory),
            "--title", title, "--project", "powered-descent-lab", "--entrypoint", entrypoint,
            "--check-delivery"], text=True, capture_output=True)
        if result.returncode:
            raise RuntimeError(result.stderr or result.stdout)
        value = json.loads(result.stdout)
        assert value["delivery"]["state"] == "verified"
        assert value["server"]["reused"] and value["server"]["pid"] == pid
        write(receipt_path, value)
        return value

    for index, name in enumerate(export["data_bundles"]):
        directory = Path(name)
        value = one(directory, f"Arrival planning · complete saved flight data {index+1}",
                    target/f"publication-data-{index:03}.json", "index.html")
        publications.append(value)
        for path in (directory/"data").iterdir():
            aliases["data/"+path.name] = urlparse(value["url"]).path.rstrip("/")+"/data/"+path.name
    assert aliases.keys() == manifest["assets"].keys()
    ui = target/"ui-publish"
    if not ui.exists():
        shutil.copytree(Path(export["ui"]), ui, ignore=shutil.ignore_patterns("asset-manifest.json"))
        write(ui/"asset-manifest.json", {**manifest, "assets": aliases})
    value = one(ui, "Arrival planning · goal tracking and landing compatibility", target/"publication-ui.json", "report.html")
    publications.append(value)
    result = {"passed": True, "url": value["url"], "project_url": value["project_url"],
              "publications": len(publications), "bytes": sum(p["byte_count"] for p in publications),
              "report_ids": [p["report_id"] for p in publications], "server_pid": pid}
    assert result["publications"] <= 4 and result["bytes"] <= 256*1024**2
    write(target/"publication.json", result)
    print(json.dumps(result))


def refine(root, target, source):
    previous = read(target/"arrival-export.json")
    original = Path(previous["source"])
    flight_files = list(original.glob("flight-*"))
    assert len(list(original.glob("flight-*.html"))) == 292
    for path in flight_files:
        assert sha(path) == sha(source/path.name), ("changed native rich evidence", path.name)
    assert (source/"report.html").read_text().count("Selected study population → input family → original mission.") == 1
    ui = target/"ui-refined"
    shutil.copytree(target/"ui-publish", ui, ignore=shutil.ignore_patterns("asset-manifest.json"))
    manifest = read(target/"ui-publish/asset-manifest.json")
    aliases = dict(manifest["assets"])
    (ui/"data").mkdir()
    overlays = {}
    for name, filename in [("report.html", "arrival-report.html.gz"),
                           ("source-bindings.json", "arrival-bindings.json.gz"),
                           ("source-declarations.json", "arrival-declarations.json.gz")]:
        blob = (source/name).read_bytes()
        output = ui/"data"/filename
        output.open("xb").write(gzip.compress(blob, 6, mtime=0))
        assert gzip.decompress(output.read_bytes()) == blob
        aliases["data/"+name+".gz"] = "data/"+filename
        overlays[name] = {"source_sha256": sha(source/name), "packed_sha256": sha(output)}
    for name in ["capability-overall.svg", "capability-arrival.svg", "capability-composition.svg"]:
        shutil.copy2(source/name, ui/name)
    write(ui/"asset-manifest.json", {**manifest, "assets": aliases})
    result = {"passed": True, "source": str(source), "original_source": str(original),
              "ui": str(ui), "unchanged_rich_files": len(flight_files), "overlays": overlays,
              "reused_data_publications": read(target/"publication.json")["report_ids"][:-1],
              "native_transitions": 0, "bytes": sum(p.stat().st_size for p in ui.rglob("*") if p.is_file())}
    write(target/"refinement.json", result)
    assert result["bytes"]+read(target/"publication.json")["bytes"] <= 256*1024**2
    print(json.dumps(result))


def publish_refined(root, target):
    service = read(root/"services-observed.json")
    pid = service["shared_server_pid"]
    assert (Path("/proc")/str(pid)/"stat").read_text().split()[21] == service["shared_server_start_ticks"]
    assert read(target/"publication.json")["publications"]+1 <= 4
    result = subprocess.run(["rtk", "proxy", "codex-plus-report", "--json", "publish", "--source", str(target/"ui-refined"),
        "--title", "Arrival planning · complete mission comparison and readable capability charts", "--project",
        "powered-descent-lab", "--entrypoint", "report.html", "--check-delivery"], text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    value = json.loads(result.stdout)
    write(target/"publication-ui-refined.json", value)
    assert value["delivery"]["state"] == "verified" and value["server"]["reused"] and value["server"]["pid"] == pid
    old = read(target/"publication.json")
    total = {"passed": True, "url": value["url"], "project_url": value["project_url"],
             "publications": old["publications"]+1, "bytes": old["bytes"]+value["byte_count"],
             "report_ids": old["report_ids"]+[value["report_id"]], "server_pid": pid}
    assert total["bytes"] <= 256*1024**2
    write(target/"publication-refined.json", total)
    print(json.dumps(total))


def patch_sparse(root, target):
    """Bind the sparse-cohort display fix without rewriting captured payloads."""
    previous = read(target/"refinement.json")
    source = Path(previous["source"])
    patches = []
    for name, views in [("study_model", ["study", "pair", "rich"]),
                        ("study_review", ["study"])]:
        before = subprocess.check_output(["rtk", "proxy", "git", "show",
                    "d976e95:pd-report/src/"+name+".js"], cwd=REPO, text=True)
        after = (REPO/"pd-report/src"/(name+".js")).read_text()
        assert before != after
        patches.append({"id": name+"-sparse-cohort", "views": views,
                        "before": before, "after": after})
    checks = []
    for path in [source/"report.html", source/"compare.html", *sorted(source.glob("flight-*.html"))]:
        text = path.read_text()
        view = "study" if path.name == "report.html" else "pair" if path.name == "compare.html" else "rich"
        parts = list(split_html(text)) if view == "rich" else [text]
        payload = parts[1] if view == "rich" else None
        for patch in patches:
            indices = [0, 2] if view == "rich" else [0]
            count = sum(parts[i].count(patch["before"]) for i in indices)
            assert count == int(view in patch["views"]), (path, patch["id"], count)
            for i in indices:
                parts[i] = parts[i].replace(patch["before"], patch["after"])
        assert payload is None or parts[1] == payload
        checks.append({"file": path.name, "source_sha256": sha(path), "view": view,
                       "native_payload_sha256": hashlib.sha256(payload.encode()).hexdigest() if payload else None})
    ui = target/"ui-final"
    shutil.copytree(target/"ui-refined", ui, ignore=shutil.ignore_patterns("asset-manifest.json"))
    write(ui/"assets/sparse-cohort-patch.json", {"version": 2, "patches": patches})
    manifest = read(target/"ui-refined/asset-manifest.json")
    write(ui/"asset-manifest.json", {**manifest, "presentation_patch": "assets/sparse-cohort-patch.json"})
    write(target/"sparse-cohort-patch.json", {"passed": True, "native_transitions": 0,
          "source_head": subprocess.check_output(["rtk", "proxy", "git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip(),
          "modules": [{"id": p["id"], "before_sha256": hashlib.sha256(p["before"].encode()).hexdigest(),
                       "after_sha256": hashlib.sha256(p["after"].encode()).hexdigest()} for p in patches],
          "patch_sha256": sha(ui/"assets/sparse-cohort-patch.json"), "checks": checks})
    print(json.dumps({"passed": True, "checked_views": len(checks), "native_transitions": 0}))


def publish_final(root, target):
    service = read(root/"services-observed.json")
    pid = service["shared_server_pid"]
    assert (Path("/proc")/str(pid)/"stat").read_text().split()[21] == service["shared_server_start_ticks"]
    old = read(target/"publication-refined.json")
    size = sum(p.stat().st_size for p in (target/"ui-final").rglob("*") if p.is_file())
    assert read(target/"sparse-cohort-patch.json")["passed"]
    assert old["publications"]+1 <= 4 and old["bytes"]+size <= 256*1024**2
    result = subprocess.run(["rtk", "proxy", "codex-plus-report", "--json", "publish", "--source", str(target/"ui-final"),
        "--title", "Arrival planning · complete capability and decision-value results", "--project",
        "powered-descent-lab", "--entrypoint", "report.html", "--check-delivery"], text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    value = json.loads(result.stdout)
    write(target/"publication-ui-final.json", value)
    assert value["delivery"]["state"] == "verified" and value["server"]["reused"] and value["server"]["pid"] == pid
    total = {"passed": True, "url": value["url"], "project_url": value["project_url"],
             "publications": old["publications"]+1, "bytes": old["bytes"]+value["byte_count"],
             "report_ids": old["report_ids"]+[value["report_id"]], "server_pid": pid}
    write(target/"publication-final.json", total)
    print(json.dumps(total))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare")
    for name in ["root", "source", "packed", "target", "vendor"]:
        p.add_argument(name, type=Path)
    p = sub.add_parser("publish")
    p.add_argument("root", type=Path)
    p.add_argument("target", type=Path)
    p = sub.add_parser("refine")
    for name in ["root", "target", "source"]:
        p.add_argument(name, type=Path)
    p = sub.add_parser("publish-refined")
    p.add_argument("root", type=Path)
    p.add_argument("target", type=Path)
    for command in ["patch-sparse", "publish-final"]:
        p = sub.add_parser(command)
        p.add_argument("root", type=Path)
        p.add_argument("target", type=Path)
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(*[getattr(args, name).resolve() for name in ["root", "source", "packed", "target", "vendor"]])
    elif args.command == "publish":
        publish(args.root.resolve(), args.target.resolve())
    elif args.command == "refine":
        refine(args.root.resolve(), args.target.resolve(), args.source.resolve())
    elif args.command == "publish-refined":
        publish_refined(args.root.resolve(), args.target.resolve())
    elif args.command == "patch-sparse":
        patch_sparse(args.root.resolve(), args.target.resolve())
    else:
        publish_final(args.root.resolve(), args.target.resolve())
