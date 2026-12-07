"""Freeze outcome-free route draws and development inputs for physical-reference RL.

The route manifests are created before fitting and contain absolute scenario paths.
The sampler uses a versioned SHA-256 stream so a seed and manifest can be reproduced
without depending on a Python random-number-generator version.  This script never
loads policy outcomes or runs the simulator.
"""

import argparse
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import tempfile
import tarfile
from typing import Iterable, Mapping


SCHEMA = "physical-reference-draws-v1"
SAMPLER = "sha256-independent-mm-uniform-v1"
SEEDS = (419, 773, 947)
BRANCHES = ("A", "B", "C")
FLIGHTS_PER_STAGE = 384
DISTANCE_MM = (400_000, 1_200_000)
SIGNED_ELEVATION_MM = (40_000, 160_000)
B_ALLOCATION = {"flat": 192, "uphill": 96, "downhill": 96}
REFERENCE_HEIGHTS_M = (30.0, 175.0, 320.0)
DEVELOPMENT_FLAT_DISTANCES_M = (400, 800, 1200)
SIGNED_PROBES = (
    ("uphill_15deg", 214.35935394489815),
    ("downhill_15deg", -214.35935394489815),
)
CANONICAL_800_SHA256 = "1bdfdc16dace337629ed2ce423bae23e4108af9435de07b6eb764b7815b733fa"
PANEL_SHA256 = "43c7a0b43fe688302d93e4da6361476f91920b151bbdb7b2702d100fd97ed660"
OUTPUT_PREFIX = "physical-draws."
MILLIMETERS_PER_METER = 1_000
MICROMETERS_PER_METER = 1_000_000


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MAIN_CHECKOUT = REPO_ROOT.parent / "powered-descent-lab"


@dataclass(frozen=True)
class Geometry:
    """A route geometry represented exactly on the one-millimetre draw grid."""

    distance_mm: int
    elevation_mm: int

    @property
    def distance_m(self) -> float:
        return self.distance_mm / MILLIMETERS_PER_METER

    @property
    def elevation_m(self) -> float:
        return self.elevation_mm / MILLIMETERS_PER_METER

    @property
    def route_id(self) -> str:
        raw = f"{SCHEMA}/route/{self.distance_mm}/{self.elevation_mm}".encode()
        return "route-" + hashlib.sha256(raw).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular non-symlink file: {path}")
    return sha256_bytes(path.read_bytes())


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, allow_nan=False, indent=2, sort_keys=True) + "\n").encode()


def write_new(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)


def write_json_new(path: Path, value: object) -> None:
    write_new(path, json_bytes(value))


def _micro(value: object, label: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label} must be a finite number") from error
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    return int(round(number * MICROMETERS_PER_METER))


def geometry_key(distance_m: object, elevation_m: object) -> tuple[int, int]:
    """Return the geometry key with left-right reflections canonicalized."""
    return abs(_micro(distance_m, "distance_m")), _micro(elevation_m, "elevation_m")


def is_withheld_cell(distance_m: object, elevation_m: object) -> bool:
    """Whether a route is in either whole withheld distance/sign cell."""
    distance = abs(float(distance_m))
    elevation = float(elevation_m)
    if not math.isfinite(distance) or not math.isfinite(elevation):
        raise ValueError("withheld-cell geometry must be finite")
    return (400.0 <= distance < 650.0 and elevation > 0.0) or (
        950.0 <= distance <= 1200.0 and elevation < 0.0
    )


def _geometry_key_from_mm(geometry: Geometry) -> tuple[int, int]:
    return geometry.distance_mm * (MICROMETERS_PER_METER // MILLIMETERS_PER_METER), \
        geometry.elevation_mm * (MICROMETERS_PER_METER // MILLIMETERS_PER_METER)


def _historical_keys(exposure: Mapping[str, object]) -> set[tuple[int, int]]:
    if exposure.get("schema") != "retained-transfer-geometry-exposure-v1":
        raise ValueError("unsupported historical exposure ledger")
    rows = exposure.get("historical_geometries")
    if not isinstance(rows, list):
        raise ValueError("exposure ledger has no historical geometry rows")
    keys = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("historical geometry row must be an object")
        keys.add(geometry_key(row.get("distance_m"), row.get("elevation_m")))
    return keys


def _panel_rows(panel: Mapping[str, object]) -> list[dict]:
    if panel.get("schema") != "matched-transfer-evaluation-panel-v1":
        raise ValueError("unsupported transfer evaluation panel")
    rows = panel.get("rows")
    if not isinstance(rows, list) or len(rows) != 72:
        raise ValueError("registered transfer panel must contain exactly 72 routes")
    if sum(bool(row.get("withhold_cell_from_fit")) for row in rows) != 16:
        raise ValueError("registered panel must retain both eight-route withheld cells")
    keys = [geometry_key(row.get("distance_m"), row.get("elevation_m")) for row in rows]
    if len(set(keys)) != len(keys):
        raise ValueError("registered transfer panel contains duplicate reflected geometry")
    return rows


def _randbelow(seed_material: str, upper_exclusive: int) -> int:
    """Uniformly map a deterministic SHA-256 stream into [0, upper_exclusive)."""
    if upper_exclusive <= 0:
        raise ValueError("upper_exclusive must be positive")
    space = 1 << 256
    ceiling = space - (space % upper_exclusive)
    counter = 0
    while True:
        digest = hashlib.sha256(f"{seed_material}/{counter}".encode()).digest()
        value = int.from_bytes(digest, "big")
        if value < ceiling:
            return value % upper_exclusive
        counter += 1


def _uniform_int(seed_material: str, low: int, high: int) -> int:
    return low + _randbelow(seed_material, high - low + 1)


def _draw_candidate(seed: int, scope: str, index: int, attempt: int,
                    category: str) -> Geometry:
    base = f"{SAMPLER}/{seed}/{scope}/{index}/{attempt}"
    distance = _uniform_int(f"{base}/distance-mm", *DISTANCE_MM)
    if category == "flat":
        elevation = 0
    else:
        magnitude = _uniform_int(f"{base}/elevation-mm", *SIGNED_ELEVATION_MM)
        elevation = magnitude if category == "uphill" else -magnitude
    return Geometry(distance, elevation)


def _category_order(seed: int) -> list[str]:
    tokens = ["flat"] * B_ALLOCATION["flat"]
    tokens += ["uphill"] * B_ALLOCATION["uphill"]
    tokens += ["downhill"] * B_ALLOCATION["downhill"]
    ordered = sorted(
        enumerate(tokens),
        key=lambda item: (
            hashlib.sha256(f"{SAMPLER}/{seed}/B-category-order/{item[0]}".encode()).digest(),
            item[0],
        ),
    )
    return [token for _index, token in ordered]


def _sample_geometry(seed: int, scope: str, index: int, category: str,
                     forbidden: set[tuple[int, int]],
                     used: set[tuple[int, int]], *, require_flat_control: bool = False
                     ) -> tuple[Geometry, Geometry | None]:
    for attempt in range(1_000_000):
        candidate = _draw_candidate(seed, scope, index, attempt, category)
        candidate_key = _geometry_key_from_mm(candidate)
        control = Geometry(candidate.distance_mm, 0) if require_flat_control else None
        keys = [candidate_key]
        if control is not None:
            keys.append(_geometry_key_from_mm(control))
        if (
            any(key in forbidden or key in used for key in keys)
            or is_withheld_cell(candidate.distance_m, candidate.elevation_m)
            or (control is not None and is_withheld_cell(control.distance_m, control.elevation_m))
        ):
            continue
        if len(set(keys)) != len(keys) and candidate.elevation_mm != 0:
            raise ValueError("non-flat route unexpectedly duplicates its flat control")
        used.update(keys)
        return candidate, control
    raise RuntimeError("deterministic route sampler exhausted its bounded search")


def build_training_geometry(
    historical_keys: set[tuple[int, int]],
    reserved_keys: set[tuple[int, int]],
    development_keys: set[tuple[int, int]],
) -> dict[str, list[dict[str, object]]]:
    """Create the nine ordered 384-flight route lists, without scenario paths."""
    forbidden = set(historical_keys) | set(reserved_keys) | set(development_keys)
    used: set[tuple[int, int]] = set()
    manifests: dict[str, list[dict[str, object]]] = {}

    for seed in SEEDS:
        a_rows = []
        for index in range(FLIGHTS_PER_STAGE):
            route, _ = _sample_geometry(
                seed, "A-flat", index, "flat", forbidden, used
            )
            a_rows.append(route)
        manifests[f"A-{seed}"] = [
            {"distance_m": row.distance_m, "elevation_m": row.elevation_m, "geometry": row}
            for row in a_rows
        ]

        b_categories = _category_order(seed)
        b_routes: list[Geometry | None] = [None] * FLIGHTS_PER_STAGE
        c_routes: list[Geometry | None] = [None] * FLIGHTS_PER_STAGE
        category_indices = {"flat": 0, "uphill": 0, "downhill": 0}
        for draw_index, category in enumerate(b_categories):
            category_index = category_indices[category]
            category_indices[category] += 1
            route, flat_control = _sample_geometry(
                seed,
                "BC-matched",
                category_index,
                category,
                forbidden,
                used,
                require_flat_control=(category != "flat"),
            )
            b_routes[draw_index] = route
            c_routes[draw_index] = route if category == "flat" else flat_control

        if category_indices != B_ALLOCATION:
            raise AssertionError("mixed stage does not match preregistered allocations")
        if any(route is None for route in b_routes + c_routes):
            raise AssertionError("mixed-stage ordered route list has an unfilled slot")
        manifests[f"B-{seed}"] = [
            {
                "distance_m": route.distance_m,
                "elevation_m": route.elevation_m,
                "geometry": route,
            }
            for route in b_routes
        ]
        manifests[f"C-{seed}"] = [
            {
                "distance_m": route.distance_m,
                "elevation_m": route.elevation_m,
                "geometry": route,
            }
            for route in c_routes
        ]

    validate_training_geometry(manifests, historical_keys, reserved_keys, development_keys)
    return manifests


def validate_training_geometry(
    manifests: Mapping[str, list[dict[str, object]]],
    historical_keys: set[tuple[int, int]],
    reserved_keys: set[tuple[int, int]],
    development_keys: set[tuple[int, int]],
) -> None:
    forbidden = historical_keys | reserved_keys | development_keys
    known: dict[tuple[int, int], tuple[str, int, int]] = {}
    for seed in SEEDS:
        for branch in BRANCHES:
            name = f"{branch}-{seed}"
            rows = manifests.get(name)
            if not isinstance(rows, list) or len(rows) != FLIGHTS_PER_STAGE:
                raise ValueError(f"{name} must contain exactly {FLIGHTS_PER_STAGE} draws")
            categories = {"flat": 0, "uphill": 0, "downhill": 0}
            for slot, row in enumerate(rows):
                route = row.get("geometry")
                if not isinstance(route, Geometry):
                    raise ValueError(f"{name} row is missing its exact route geometry")
                if row.get("distance_m") != route.distance_m or row.get("elevation_m") != route.elevation_m:
                    raise ValueError(f"{name} row values do not match its geometry")
                if not DISTANCE_MM[0] <= route.distance_mm <= DISTANCE_MM[1]:
                    raise ValueError(f"{name} route distance is outside registered bounds")
                if route.elevation_mm == 0:
                    categories["flat"] += 1
                elif route.elevation_mm > 0:
                    categories["uphill"] += 1
                    if not SIGNED_ELEVATION_MM[0] <= route.elevation_mm <= SIGNED_ELEVATION_MM[1]:
                        raise ValueError(f"{name} uphill route is outside the registered range")
                else:
                    categories["downhill"] += 1
                    if not SIGNED_ELEVATION_MM[0] <= -route.elevation_mm <= SIGNED_ELEVATION_MM[1]:
                        raise ValueError(f"{name} downhill route is outside the registered range")
                key = _geometry_key_from_mm(route)
                if key in forbidden:
                    raise ValueError(f"{name} includes historically exposed or reserved geometry")
                if is_withheld_cell(route.distance_m, route.elevation_m):
                    raise ValueError(f"{name} includes a route from a whole withheld distance/sign cell")
                # Cross-arm repeats are permitted only for the matched B/C route.
                if key in known:
                    prior = known[key]
                    if not (
                        branch == "C"
                        and prior[0] == "B"
                        and prior[1] == seed
                        and prior[2] == slot
                    ):
                        raise ValueError("training geometry is reused outside its paired B/C slot")
                else:
                    known[key] = (branch, seed, slot)
            if branch == "A" and categories != {"flat": 384, "uphill": 0, "downhill": 0}:
                raise ValueError(f"{name} must be flat-only")
            if branch == "B" and categories != B_ALLOCATION:
                raise ValueError(f"{name} does not match the preregistered mixed allocation")
            if branch == "C" and categories != {"flat": 384, "uphill": 0, "downhill": 0}:
                raise ValueError(f"{name} must be flat-only")
        b_rows = manifests[f"B-{seed}"]
        c_rows = manifests[f"C-{seed}"]
        for index, (b_row, c_row) in enumerate(zip(b_rows, c_rows)):
            if b_row["distance_m"] != c_row["distance_m"]:
                raise ValueError(f"B-{seed} and C-{seed} distance differs at slot {index}")
            if b_row["elevation_m"] != 0 and c_row["elevation_m"] != 0:
                raise ValueError(f"C-{seed} signed-control row is not flat at slot {index}")


def scenario_for(template: Mapping[str, object], geometry: Geometry) -> dict:
    """Construct a standalone ScenarioSpec patterned after the corrected probe."""
    scenario = deepcopy(dict(template))
    pads = scenario.get("world", {}).get("landing_pads", [])
    target_id = scenario.get("mission", {}).get("goal", {}).get("target_pad_id")
    target_template = next((pad for pad in pads if pad.get("id") == target_id), None)
    if target_template is None:
        raise ValueError("scenario template has no target pad")
    width = float(target_template["width_m"])
    half_width = width / 2.0
    horizontal = geometry.distance_m
    elevation = geometry.elevation_m
    source_x, target_x = -horizontal, 0.0
    source_y, target_y = -elevation, 0.0
    dx = target_x - source_x
    dy = target_y - source_y
    route_angle = math.degrees(math.atan2(dy, dx))
    route_radius = math.hypot(dx, dy)
    margin = max(horizontal * 0.15, 160.0)

    source_pad = {
        "id": "pad_source",
        "center_x_m": source_x,
        "surface_y_m": source_y,
        "width_m": width,
    }
    target_pad = {
        "id": target_id,
        "center_x_m": target_x,
        "surface_y_m": target_y,
        "width_m": width,
    }
    scenario.update(
        id=f"physical_reference_{geometry.route_id}",
        name=f"Physical-reference transfer {horizontal:.3f} m {elevation:+.3f} m",
        description=(
            "Outcome-free physical-reference training route for the empty reference "
            "vehicle, with upright rest at the source and unobstructed linear terrain "
            f"between pads ({horizontal:.3f} m horizontal, {elevation:+.3f} m signed elevation)."
        ),
        seed=0,
    )
    scenario["sim"]["max_time_s"] = 90.0
    scenario["sim"]["physics_hz"] = 120
    scenario["sim"]["controller_hz"] = 60
    scenario["world"]["gravity_mps2"] = 9.81
    scenario["world"]["landing_pads"] = [source_pad, target_pad]
    scenario["world"]["terrain"] = {
        "kind": "heightfield",
        "points_m": [
            {"x": source_x - margin, "y": source_y},
            {"x": source_x - half_width, "y": source_y},
            {"x": source_x + half_width, "y": source_y},
            {"x": target_x - half_width, "y": target_y},
            {"x": target_x + half_width, "y": target_y},
            {"x": target_x + margin, "y": target_y},
        ],
    }
    touchdown_offset = float(scenario["vehicle"]["geometry"]["touchdown_base_offset_m"])
    scenario["initial_state"] = {
        "position_m": {"x": source_x, "y": source_y + touchdown_offset},
        "velocity_mps": {"x": 0.0, "y": 0.0},
        "attitude_rad": 0.0,
        "angular_rate_radps": 0.0,
    }
    scenario["mission"] = {
        "transfer_route": {
            "source_pad_id": "pad_source",
            "target_pad_id": target_id,
            "route_angle_deg": route_angle,
            "route_radius_m": route_radius,
            "waypoints": [],
        },
        "goal": {"kind": "landing_on_pad", "target_pad_id": target_id},
    }
    scenario["tags"] = list(
        dict.fromkeys(
            [*scenario.get("tags", []), "transfer_guidance", "clean", "empty", "physical_reference"]
        )
    )
    scenario.setdefault("metadata", {}).update(
        {
            "family": "physical_reference_transfer_train_v1",
            "arrival_family": "signed_route_arc_transfer_v1",
            "route_family": "signed_route_arc_transfer_v1",
            "route_mode": "direct",
            "waypoint_profile": "direct",
            "vehicle_variant": "empty",
            "expectation_tier": "reference",
            "horizontal_separation_m": f"{horizontal:.6f}",
            "signed_target_minus_source_elevation_m": f"{elevation:.6f}",
            "route_angle_deg": f"{route_angle:.12f}",
            "route_radius_m": f"{route_radius:.12f}",
            "source_pad_id": "pad_source",
            "target_pad_id": target_id,
            "terrain_grade_between_pad_edges": f"{elevation / (horizontal - width):.12f}",
            "scenario_generation": SCHEMA,
            "route_identity_sha256": geometry.route_id.removeprefix("route-"),
        }
    )
    return scenario


def scenario_geometry(scenario: Mapping[str, object]) -> tuple[float, float]:
    """Read horizontal separation and signed elevation from actual pad positions."""
    route = scenario.get("mission", {}).get("transfer_route")
    if not isinstance(route, dict):
        raise ValueError("scenario has no direct transfer route")
    pads = {pad.get("id"): pad for pad in scenario.get("world", {}).get("landing_pads", [])}
    try:
        source, target = pads[route["source_pad_id"]], pads[route["target_pad_id"]]
        dx = float(target["center_x_m"]) - float(source["center_x_m"])
        dy = float(target["surface_y_m"]) - float(source["surface_y_m"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("scenario pad positions do not identify route geometry") from error
    if not math.isfinite(dx) or not math.isfinite(dy) or dx == 0:
        raise ValueError("scenario pad geometry is invalid")
    return abs(dx), dy


def validate_scenario_record(row: Mapping[str, object], scenario_path: Path) -> str:
    if scenario_path.is_symlink() or not scenario_path.is_file():
        raise ValueError(f"scenario path is missing or unsafe: {scenario_path}")
    scenario = json.loads(scenario_path.read_text(encoding="utf-8"))
    actual_distance, actual_elevation = scenario_geometry(scenario)
    distance = float(row["distance_m"])
    elevation = float(row["elevation_m"])
    if not math.isclose(actual_distance, distance, rel_tol=0.0, abs_tol=1e-9):
        raise ValueError(f"scenario pad distance differs from manifest row: {scenario_path}")
    if not math.isclose(actual_elevation, elevation, rel_tol=0.0, abs_tol=1e-9):
        raise ValueError(f"scenario pad elevation differs from manifest row: {scenario_path}")
    return sha256_file(scenario_path)


def _read_json(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"required input is missing or unsafe: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path}")
    return value


def _archive_scenario(archive_path: Path) -> dict:
    if archive_path.is_symlink() or not archive_path.is_file():
        raise ValueError(f"retained reference archive is missing or unsafe: {archive_path}")
    with tarfile.open(archive_path, "r:gz") as archive:
        try:
            member = archive.getmember("scenario.json")
        except KeyError as error:
            raise ValueError(f"retained archive has no scenario.json: {archive_path}") from error
        if not member.isfile():
            raise ValueError(f"retained archive scenario.json is not a regular file: {archive_path}")
        stream = archive.extractfile(member)
        if stream is None:
            raise ValueError(f"retained archive scenario cannot be read: {archive_path}")
        value = json.load(stream)
    if not isinstance(value, dict):
        raise ValueError(f"retained archive scenario is not an object: {archive_path}")
    return value


def _default_paths(main_checkout: Path) -> dict[str, Path]:
    outputs = main_checkout / "outputs" / "course-planner"
    return {
        "output_parent": outputs,
        "exposure": outputs / "transfer-exposure.PrbXPDN9" / "exposure.json",
        "panel": REPO_ROOT / "docs" / "transfer_generalization_panel.json",
        "flat_study": outputs / "native-transfer-rl.3ipVD1vb",
        "signed_study": outputs / "signed-elevation-20261124-corrected",
        "template": REPO_ROOT / "fixtures" / "scenarios" / "flat_terminal_descent.json",
        "plan": REPO_ROOT / "docs" / "transfer_guidance_generalization_plan.md",
    }


def _verify_registered_inputs(paths: Mapping[str, Path]) -> dict[str, object]:
    exposure_path = paths["exposure"]
    panel_path = paths["panel"]
    exposure = _read_json(exposure_path)
    panel = _read_json(panel_path)
    exposure_bytes = exposure_path.read_bytes()
    panel_bytes = panel_path.read_bytes()
    rows = _panel_rows(panel)
    exposure_sha = sha256_bytes(exposure_bytes)
    panel_sha = sha256_bytes(panel_bytes)
    if panel_sha != PANEL_SHA256:
        raise ValueError("outcome-free evaluation panel differs from its registered SHA-256")
    if panel.get("exposure_sha256") != exposure_sha:
        raise ValueError("panel was not derived from the supplied retained exposure ledger")

    template = _read_json(paths["template"])
    flat_study = paths["flat_study"]
    flat_scenarios = {}
    for distance in DEVELOPMENT_FLAT_DISTANCES_M:
        scenario_path = flat_study / "scenarios" / f"{distance}.json"
        archive_path = flat_study / "evidence" / f"qual-fixed-1.0-{distance}.tar.gz"
        scenario = _read_json(scenario_path)
        archive_scenario = _archive_scenario(archive_path)
        if scenario != archive_scenario:
            raise ValueError(f"retained archive scenario differs from {distance} m source file")
        actual_distance, actual_elevation = scenario_geometry(scenario)
        if actual_distance != float(distance) or actual_elevation != 0.0:
            raise ValueError(f"retained {distance} m development scenario has unexpected pad geometry")
        flat_scenarios[distance] = {
            "path": scenario_path.resolve(strict=True),
            "scenario": scenario,
            "sha256": sha256_file(scenario_path),
            "archive_path": archive_path.resolve(strict=True),
            "archive_sha256": sha256_file(archive_path),
        }
    if flat_scenarios[800]["sha256"] != CANONICAL_800_SHA256:
        raise ValueError("retained 800 m flat scenario does not match the registered fixture SHA-256")

    signed_study = paths["signed_study"]
    input_manifest_path = signed_study / "input_manifest.json"
    input_manifest = _read_json(input_manifest_path)
    declared = {row["name"]: row for row in input_manifest.get("scenario_inputs", [])}
    signed_scenarios = {}
    for name, _elevation in SIGNED_PROBES:
        scenario_path = signed_study / "inputs" / f"{name}.json"
        declared_row = declared.get(name)
        if not isinstance(declared_row, dict) or declared_row.get("path") != str(scenario_path):
            raise ValueError(f"corrected signed probe manifest does not bind {name}")
        scenario = _read_json(scenario_path)
        if declared_row.get("sha256") != sha256_file(scenario_path):
            raise ValueError(f"corrected signed probe hash differs from its input manifest: {name}")
        actual_distance, actual_elevation = scenario_geometry(scenario)
        if not math.isclose(actual_distance, 800.0, rel_tol=0.0, abs_tol=1e-9):
            raise ValueError(f"corrected signed probe does not use 800 m horizontal separation: {name}")
        if not math.isclose(actual_elevation, _elevation, rel_tol=0.0, abs_tol=1e-9):
            raise ValueError(f"corrected signed probe has unexpected signed elevation: {name}")
        ordinary_evaluation = signed_study / "runs" / name / "ordinary" / "evaluation.json"
        evaluation = _read_json(ordinary_evaluation)
        if evaluation.get("scenario") != scenario:
            raise ValueError(f"corrected signed ordinary evidence is not bound to {name}")
        signed_scenarios[name] = {
            "path": scenario_path.resolve(strict=True),
            "scenario": scenario,
            "sha256": sha256_file(scenario_path),
            "protocol_path": (signed_study / "protocol.json").resolve(strict=True),
            "protocol_sha256": sha256_file(signed_study / "protocol.json"),
            "input_manifest_path": input_manifest_path.resolve(strict=True),
            "input_manifest_sha256": sha256_file(input_manifest_path),
            "ordinary_evaluation_path": ordinary_evaluation.resolve(strict=True),
            "ordinary_evaluation_sha256": sha256_file(ordinary_evaluation),
        }

    historical = _historical_keys(exposure)
    reserved = {geometry_key(row["distance_m"], row["elevation_m"]) for row in rows}
    development = {
        geometry_key(distance, 0.0) for distance in DEVELOPMENT_FLAT_DISTANCES_M
    }
    development.update(geometry_key(800.0, elevation) for _name, elevation in SIGNED_PROBES)
    collisions = development & reserved
    if collisions:
        raise ValueError("a preregistered development case collides with the reserved panel")

    return {
        "exposure": exposure,
        "panel": panel,
        "template": template,
        "flat_scenarios": flat_scenarios,
        "signed_scenarios": signed_scenarios,
        "historical_keys": historical,
        "reserved_keys": reserved,
        "development_keys": development,
        "input_hashes": {
            "plan_sha256": sha256_file(paths["plan"]),
            "exposure_sha256": exposure_sha,
            "panel_sha256": panel_sha,
            "template_sha256": sha256_file(paths["template"]),
            "flat_scenarios": {
                str(distance): {
                    "path": str(value["path"]),
                    "sha256": value["sha256"],
                    "archive_path": str(value["archive_path"]),
                    "archive_sha256": value["archive_sha256"],
                }
                for distance, value in flat_scenarios.items()
            },
            "signed_scenarios": {
                name: {
                    "path": str(value["path"]),
                    "sha256": value["sha256"],
                    "protocol_path": str(value["protocol_path"]),
                    "protocol_sha256": value["protocol_sha256"],
                    "input_manifest_path": str(value["input_manifest_path"]),
                    "input_manifest_sha256": value["input_manifest_sha256"],
                    "ordinary_evaluation_path": str(value["ordinary_evaluation_path"]),
                    "ordinary_evaluation_sha256": value["ordinary_evaluation_sha256"],
                }
                for name, value in signed_scenarios.items()
            },
        },
    }


def _copy_scenario(source: Path, dest: Path) -> str:
    data = source.read_bytes()
    write_new(dest, data)
    return sha256_bytes(data)


def _output_row(geometry: Geometry, scenario_path: Path) -> dict[str, object]:
    return {
        "distance_m": geometry.distance_m,
        "elevation_m": geometry.elevation_m,
        "scenario": str(scenario_path.resolve()),
    }


def _selection_records(scenarios: Mapping[int, tuple[Path, str]]) -> dict:
    rows = []
    candidates = [
        {"label": "low", "height_m": REFERENCE_HEIGHTS_M[0]},
        {"label": "middle", "height_m": REFERENCE_HEIGHTS_M[1]},
        {"label": "high", "height_m": REFERENCE_HEIGHTS_M[2]},
    ]
    for candidate in candidates:
        for distance in DEVELOPMENT_FLAT_DISTANCES_M:
            path, digest = scenarios[distance]
            rows.append(
                {
                    "candidate": candidate["label"],
                    "reference_height_m_above_higher_pad": candidate["height_m"],
                    "distance_m": float(distance),
                    "elevation_m": 0.0,
                    "scenario": str(path.resolve()),
                    "scenario_sha256": digest,
                }
            )
    return {
        "schema": "physical-reference-fixed-control-selection-v1",
        "status": "prepared_not_flown",
        "purpose": "Select one constant absolute physical apex reference on flat development routes.",
        "qualification_prerequisite": "Ordinary-target adapter parity on all five development cases must pass first.",
        "candidate_order": candidates,
        "case_order_distance_m": list(DEVELOPMENT_FLAT_DISTANCES_M),
        "records": rows,
        "selection_rule": {
            "first": "maximize verified target landings across the three flat cases",
            "second": "minimize mean existing full-flight cost over verified target landings",
            "cost_kg_equivalent": "fuel_kg + 10 * flight_time_s + 20 * max(0, abs_center_m - 0.25)",
            "final_tie_break": "candidate declaration order: low 30 m, middle 175 m, high 320 m",
            "failure_handling": "a verified failure counts against landing count and contributes no landed-flight cost",
        },
        "freeze_scope": "Use the selected value unchanged as the constant-control arm through both learning stages and matched development comparisons.",
        "outcomes": None,
    }


def _qualification_manifest(
    scenarios: Mapping[str, tuple[Path, str, dict[str, object]]],
) -> dict:
    rows = []
    for case_id, (path, digest, source) in scenarios.items():
        row = {
            "id": case_id,
            "distance_m": source["distance_m"],
            "elevation_m": source["elevation_m"],
            "scenario": str(path.resolve()),
            "scenario_sha256": digest,
            "purpose": "ordinary-target adapter parity at the same initial state, command clock, and native executor",
        }
        if "ordinary_archive_path" in source:
            row["registered_ordinary_reference"] = {
                "path": source["ordinary_archive_path"],
                "sha256": source["ordinary_archive_sha256"],
                "kind": "retained native flat-transfer archive",
            }
        elif "ordinary_evaluation_path" in source:
            row["registered_ordinary_reference"] = {
                "path": source["ordinary_evaluation_path"],
                "sha256": source["ordinary_evaluation_sha256"],
                "kind": "retained corrected signed-probe ordinary evaluation",
            }
        rows.append(row)
    return {
        "schema": "physical-reference-ordinary-adapter-qualification-v1",
        "status": "prepared_not_flown",
        "cases": rows,
        "required_checks": [
            "reproduce the ordinary controller's actual physical apex reference through the absolute-target adapter",
            "compare command, frame, and observation prefix, including a coincident policy-tick handoff",
            "compare handoff tick, fuel, physical outcome, mission outcome, and complete-flight cost",
            "retain integrity, controller reconstruction, and neutral replay evidence for any later capture",
            "do not fit policies or open held-out evaluation outcomes during this development gate",
        ],
        "outcomes": None,
    }


def _write_training_outputs(
    root: Path,
    template: Mapping[str, object],
    manifests: Mapping[str, list[dict[str, object]]],
) -> tuple[dict[str, list[dict[str, object]]], list[dict[str, object]]]:
    scenario_cache: dict[tuple[int, int], tuple[Path, str]] = {}
    output_manifests: dict[str, list[dict[str, object]]] = {}
    draw_index: list[dict[str, object]] = []
    for name in (f"{branch}-{seed}" for seed in SEEDS for branch in BRANCHES):
        rows = []
        for draw_index_zero, item in enumerate(manifests[name]):
            geometry = item["geometry"]
            if not isinstance(geometry, Geometry):
                raise ValueError(f"{name} contains an invalid geometry")
            key = _geometry_key_from_mm(geometry)
            cached = scenario_cache.get(key)
            if cached is None:
                scenario = scenario_for(template, geometry)
                scenario_path = root / "scenarios" / "training" / f"{geometry.route_id}.json"
                data = json_bytes(scenario)
                write_new(scenario_path, data)
                scenario_hash = sha256_bytes(data)
                validate_scenario_record(
                    {"distance_m": geometry.distance_m, "elevation_m": geometry.elevation_m},
                    scenario_path,
                )
                cached = (scenario_path.resolve(), scenario_hash)
                scenario_cache[key] = cached
            scenario_path, scenario_hash = cached
            row = _output_row(geometry, scenario_path)
            rows.append(row)
            category = "flat" if geometry.elevation_mm == 0 else (
                "uphill" if geometry.elevation_mm > 0 else "downhill"
            )
            draw_index.append(
                {
                    "manifest": f"{name}.json",
                    "slot": draw_index_zero,
                    "route_id": geometry.route_id,
                    "category": category,
                    "distance_m": geometry.distance_m,
                    "elevation_m": geometry.elevation_m,
                    "scenario": str(scenario_path),
                    "scenario_sha256": scenario_hash,
                }
            )
        output_manifests[name] = rows

    for name, rows in output_manifests.items():
        if len(rows) != FLIGHTS_PER_STAGE or any(set(row) != {"distance_m", "elevation_m", "scenario"} for row in rows):
            raise ValueError(f"{name} output must be a 384-row array with the three registered fields")
        for row in rows:
            validate_scenario_record(row, Path(row["scenario"]))
        write_json_new(root / f"{name}.json", rows)
    return output_manifests, draw_index


def _logical_identity(
    manifests: Mapping[str, list[dict[str, object]]],
    draw_index: Iterable[Mapping[str, object]],
    source_hashes: Mapping[str, object],
) -> str:
    logical_manifests = {
        name: [
            {
                "distance_m": row["distance_m"],
                "elevation_m": row["elevation_m"],
                "scenario_sha256": row["scenario_sha256"],
            }
            for row in rows
        ]
        for name, rows in sorted(manifests.items())
    }
    dev_identity = [
        {key: row[key] for key in ("manifest", "slot", "route_id", "category", "distance_m", "elevation_m", "scenario_sha256")}
        for row in draw_index
    ]
    logical = {
        "schema": SCHEMA,
        "sampler": SAMPLER,
        "source_hashes": source_hashes,
        "training_manifests": logical_manifests,
        "training_draw_index": dev_identity,
    }
    return sha256_bytes(json_bytes(logical))


def _file_index(root: Path) -> dict:
    excluded = {"files.sha256.json", "protocol.json", "protocol.sha256"}
    rows = []
    for path in sorted(p for p in root.rglob("*") if p.is_file() and p.name not in excluded):
        rows.append(
            {
                "path": path.relative_to(root).as_posix(),
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
        )
    return {"schema": "physical-reference-file-index-v1", "files": rows}


def verify_file_index(root: Path) -> None:
    index = _read_json(root / "files.sha256.json")
    if index.get("schema") != "physical-reference-file-index-v1":
        raise ValueError("physical-reference file index has an unsupported schema")
    listed = set()
    for row in index.get("files", []):
        path = root / row["path"]
        if path.is_symlink() or not path.is_file() or sha256_file(path) != row["sha256"]:
            raise ValueError(f"physical-reference artifact differs from its frozen hash: {path}")
        if path.stat().st_size != row["bytes"]:
            raise ValueError(f"physical-reference artifact size differs from its index: {path}")
        listed.add(path.relative_to(root).as_posix())
    excluded = {"files.sha256.json", "protocol.json", "protocol.sha256"}
    actual = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path.name not in excluded
    }
    if actual != listed:
        raise ValueError("physical-reference directory contains missing or unindexed artifacts")
    protocol_path = root / "protocol.json"
    protocol_hash = root / "protocol.sha256"
    sidecar = protocol_hash.read_text(encoding="ascii").strip().split()
    if len(sidecar) != 2 or sidecar[1] != "protocol.json" or sidecar[0] != sha256_file(protocol_path):
        raise ValueError("physical-reference protocol differs from its sidecar SHA-256")


def create_bundle(
    *,
    output_parent: Path,
    paths: Mapping[str, Path],
) -> Path:
    """Create one complete, outcome-free `physical-draws.*` directory."""
    for key in ("exposure", "panel", "flat_study", "signed_study", "template", "plan"):
        path = paths[key]
        if not path.exists():
            raise FileNotFoundError(path)
    if output_parent.is_symlink() or not output_parent.is_dir():
        raise ValueError(f"output parent must be an existing regular directory: {output_parent}")

    verified = _verify_registered_inputs(paths)
    source_hashes = verified["input_hashes"]
    geometry_manifests = build_training_geometry(
        verified["historical_keys"],
        verified["reserved_keys"],
        verified["development_keys"],
    )
    root = Path(tempfile.mkdtemp(prefix=OUTPUT_PREFIX, dir=output_parent)).resolve()
    (root / "scenarios" / "training").mkdir(parents=True)
    (root / "scenarios" / "development").mkdir(parents=True)
    (root / "development").mkdir()

    development: dict[str, tuple[Path, str, dict[str, object]]] = {}
    flat_dev: dict[int, tuple[Path, str]] = {}
    for distance, value in verified["flat_scenarios"].items():
        dest = root / "scenarios" / "development" / f"flat-{distance}.json"
        digest = _copy_scenario(value["path"], dest)
        if digest != value["sha256"]:
            raise ValueError(f"copied flat development scenario changed: {distance} m")
        flat_dev[distance] = (dest.resolve(), digest)
        development[f"flat-{distance}"] = (
            dest.resolve(),
            digest,
            {
                "distance_m": float(distance),
                "elevation_m": 0.0,
                "ordinary_archive_path": str(value["archive_path"]),
                "ordinary_archive_sha256": value["archive_sha256"],
            },
        )
    signed_dev: dict[str, tuple[Path, str]] = {}
    for name, elevation in SIGNED_PROBES:
        value = verified["signed_scenarios"][name]
        dest = root / "scenarios" / "development" / f"signed-{name}.json"
        digest = _copy_scenario(value["path"], dest)
        if digest != value["sha256"]:
            raise ValueError(f"copied corrected signed scenario changed: {name}")
        signed_dev[name] = (dest.resolve(), digest)
        development[f"signed-{name}"] = (
            dest.resolve(),
            digest,
            {
                "distance_m": 800.0,
                "elevation_m": elevation,
                "ordinary_evaluation_path": str(value["ordinary_evaluation_path"]),
                "ordinary_evaluation_sha256": value["ordinary_evaluation_sha256"],
            },
        )

    for case_id, (path, digest, shape) in development.items():
        scenario = json.loads(path.read_text(encoding="utf-8"))
        validate_scenario_record(
            {"distance_m": shape["distance_m"], "elevation_m": shape["elevation_m"]}, path
        )
        if sha256_file(path) != digest:
            raise ValueError(f"development scenario hash changed after copy: {case_id}")
        actual_distance, actual_elevation = scenario_geometry(scenario)
        if geometry_key(actual_distance, actual_elevation) in verified["reserved_keys"]:
            raise ValueError(f"development scenario leaks a reserved geometry: {case_id}")
        if is_withheld_cell(actual_distance, actual_elevation):
            raise ValueError(f"development scenario falls in a whole withheld cell: {case_id}")

    output_manifests, draw_index = _write_training_outputs(
        root, verified["template"], geometry_manifests
    )
    write_json_new(root / "training-draw-index.json", draw_index)
    qualification = _qualification_manifest(development)
    write_json_new(root / "development" / "qualification-manifest.json", qualification)
    selection = _selection_records(flat_dev)
    write_json_new(root / "development" / "fixed-control-selection-manifest.json", selection)
    dev_manifest = {
        "schema": "physical-reference-development-manifest-v1",
        "status": "prepared_not_flown",
        "qualification": str((root / "development" / "qualification-manifest.json").resolve()),
        "selection": str((root / "development" / "fixed-control-selection-manifest.json").resolve()),
        "cases": [
            {
                "id": case_id,
                "distance_m": shape["distance_m"],
                "elevation_m": shape["elevation_m"],
                "scenario": str(path.resolve()),
                "scenario_sha256": digest,
            }
            for case_id, (path, digest, shape) in development.items()
        ],
    }
    write_json_new(root / "development" / "manifest.json", dev_manifest)

    readback = {}
    for name, rows in output_manifests.items():
        path = root / f"{name}.json"
        readback[name] = []
        parsed = _read_json_array(path)
        if len(parsed) != FLIGHTS_PER_STAGE:
            raise ValueError(f"{name} route manifest changed after writing")
        for slot, row in enumerate(parsed):
            scenario_path = Path(row["scenario"])
            digest = validate_scenario_record(row, scenario_path)
            geometry = geometry_manifests[name][slot]["geometry"]
            readback[name].append(
                {
                    "distance_m": row["distance_m"],
                    "elevation_m": row["elevation_m"],
                    "scenario_sha256": digest,
                }
            )
            if (row["distance_m"], row["elevation_m"]) != (geometry.distance_m, geometry.elevation_m):
                raise ValueError(f"{name} route row changed during readback")
    identity = _logical_identity(readback, draw_index, source_hashes)
    readme = _bundle_readme(root, identity)
    write_new(root / "README.md", readme.encode())
    index = _file_index(root)
    write_json_new(root / "files.sha256.json", index)
    protocol = {
        "schema": SCHEMA,
        "status": "frozen_outcome_free_route_draws",
        "identity_sha256": identity,
        "sampler": SAMPLER,
        "sampler_contract": {
            "distance_m": "uniform SHA-256-derived integers on a 1 mm grid, inclusive 400.000 through 1200.000 m",
            "signed_elevation_m": "independent uniform SHA-256-derived magnitudes on a 1 mm grid, inclusive 40.000 through 160.000 m; flat is 0 m",
            "route_order": "ordered JSON array slot; B category slots are SHA-256 shuffled with exact registered counts",
            "collision_policy": "reject all historical, panel, reflected-panel, and named development geometries; also reject every short/uphill and long/downhill route in the entire withheld cells",
            "matched_control": "for each seed, C uses the identical ordered horizontal distances as B and is flat at every slot",
            "cross-stage_policy": "new training geometries are unique across all seeds and stages; matched B/C control pairs are the only intentional cross-arm repeats",
        },
        "route_budget": {
            "seeds": list(SEEDS),
            "branches": list(BRANCHES),
            "flights_per_branch_seed": FLIGHTS_PER_STAGE,
            "total_flight_slots": FLIGHTS_PER_STAGE * len(SEEDS) * len(BRANCHES),
            "A": {"flat": 384, "uphill": 0, "downhill": 0},
            "B": dict(B_ALLOCATION),
            "C": {"flat": 384, "uphill": 0, "downhill": 0},
        },
        "exclusion_audit": {
            "historical_geometry_count": len(verified["historical_keys"]),
            "reserved_panel_geometry_count": len(verified["reserved_keys"]),
            "withheld_panel_geometry_count": 16,
            "whole_withheld_cells_excluded": ["short/uphill: 400 <= distance_m < 650 and elevation_m > 0", "long/downhill: 950 <= distance_m <= 1200 and elevation_m < 0"],
            "development_geometry_count": len(verified["development_keys"]),
            "generated_training_geometry_count": len(
                {
                    _geometry_key_from_mm(row["geometry"])
                    for rows in geometry_manifests.values()
                    for row in rows
                }
            ),
            "matched_bc_controls_checked_independently": True,
            "all_rows_validated_against_actual_scenario_pad_positions": True,
        },
        "development": {
            "manifest": str((root / "development" / "manifest.json").resolve()),
            "qualification_manifest": str((root / "development" / "qualification-manifest.json").resolve()),
            "fixed_control_selection_manifest": str((root / "development" / "fixed-control-selection-manifest.json").resolve()),
            "signed_probe_elevations_m": {name: elevation for name, elevation in SIGNED_PROBES},
            "fixed_reference_candidates_m_above_higher_pad": list(REFERENCE_HEIGHTS_M),
            "selection_order": "verified target landing count, then existing full-flight cost, then declared height order",
            "outcomes_collected": False,
        },
        "registered_inputs": source_hashes,
        "generator": {
            "path": str(Path(__file__).resolve()),
            "sha256": sha256_file(Path(__file__).resolve()),
        },
        "artifact_files_sha256": {
            row["path"]: row["sha256"] for row in index["files"]
        },
        "file_index_sha256": sha256_bytes(json_bytes(index)),
    }
    write_json_new(root / "protocol.json", protocol)
    write_new(root / "protocol.sha256", f"{sha256_file(root / 'protocol.json')}  protocol.json\n".encode())
    verify_file_index(root)
    return root


def _read_json_array(path: Path) -> list:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular JSON array file: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, list):
        raise ValueError(f"expected a JSON array: {path}")
    return value


def _bundle_readme(root: Path, identity: str) -> str:
    return f"""# Physical-reference route manifests

Status: frozen, outcome-free route draws and development preparations. No new
simulator flights or held-out outcomes are included.

Content identity: `{identity}`

The nine top-level `A-419.json` through `C-947.json` files are ordered arrays of
384 rows with exactly the `distance_m`, `elevation_m`, and absolute `scenario`
fields. Each `scenario`
is an absolute path to a standalone ScenarioSpec in this directory. The B and C
arrays for a seed share the same horizontal distance in every slot; C is flat at
all slots. B has 192 flat, 96 uphill, and 96 downhill draws.

The route stream uses 1 mm horizontal and elevation grids, independent uniform
draws, and a SHA-256 sampler bound to the registered exposure ledger. It rejects
the 956 historical geometries, all 72 reserved panel geometries including
reflections, and the named development anchors/probes. It also excludes the
entire short/uphill cell (400 <= distance < 650 m with positive elevation) and
long/downhill cell (950 <= distance <= 1,200 m with negative elevation) from all
training and development manifests. Every route row is checked against the
source and target pad positions in its scenario JSON.

`development/manifest.json` binds the three flat regression/selection anchors
and the two corrected 800 m signed probes. The qualification manifest and
fixed-control selection manifest are declarations only. The fixed candidates
are 30 m, 175 m, and 320 m above the higher pad; selection ranks verified
landings first, existing full-flight cost second, and candidate declaration
order last.

`files.sha256.json` seals all other prepared artifacts. `protocol.json` records
input and artifact hashes, while `protocol.sha256` seals the protocol itself.
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main-checkout", type=Path, default=DEFAULT_MAIN_CHECKOUT)
    parser.add_argument("--output-parent", type=Path)
    parser.add_argument("--exposure", type=Path)
    parser.add_argument("--panel", type=Path)
    parser.add_argument("--flat-study", type=Path)
    parser.add_argument("--signed-study", type=Path)
    parser.add_argument("--template", type=Path)
    parser.add_argument("--plan", type=Path)
    args = parser.parse_args()
    defaults = _default_paths(args.main_checkout.resolve())
    paths = {
        key: getattr(args, key) if getattr(args, key) is not None else defaults[key]
        for key in ("output_parent", "exposure", "panel", "flat_study", "signed_study", "template", "plan")
    }
    output = create_bundle(output_parent=paths.pop("output_parent"), paths=paths)
    print(output)
    print(f"A-419: {output / 'A-419.json'}")
    print(f"protocol SHA-256: {sha256_file(output / 'protocol.json')}")


if __name__ == "__main__":
    main()
