"""Freeze a fresh, grouped mixed-start whole-motion PPO input roster.

The generator reads an explicitly selected retained whole-motion roster and its
scenario directory. It does not run the simulator, fit a policy, or inspect
flight outcomes. Scenario and manifest writes are create-only.
"""

from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Iterable, Mapping


SCHEMA = "mixed-motion-draws-v1"
SAMPLER = "sha256-counter-uniform-mm-v1"
GENERATOR_RELATIVE = "experiments/course-planner/mixed_motion_draws.py"
SEED = 20261125
FAMILIES = ("pad", "rising", "apex", "descending", "contact")
SPLIT_GROUP_COUNTS = {"train": 80, "dev": 10, "panel": 40}
FAMILY_ROW_COUNTS = {"train": 80, "dev": 2, "panel": 8}
TRAIN_BATCH_SIZE = 20
MOTION_HZ = 60
PHYSICS_HZ = 120
MISSION_LIMIT_S = 90.0
BASE_SCENARIO_ID = "d574-z0-empty"
SOURCE_PAD_ID = "pad_source"
TARGET_PAD_ID = "pad_main"
BASE_DRY_MASS_KG = 7_200.0
MAX_FUEL_KG = 6_300.0
PAD_WIDTH_M = 36.0
PAD_SURFACE_Y_M = 0.0
MIN_GROUP_PAIR_GAP_M = 2.0
MIN_CROSS_SPLIT_ORIGIN_GAP = 0.12
MAX_DRAW_ATTEMPTS = 100_000

# Family ranges surround the retained starts while allowing signed motion and
# modest extension beyond the two examples available for most prior families.
FAMILY_RANGES: dict[str, dict[str, tuple[int, int]]] = {
    "rising": {
        "target_delta_mm": (120_000, 270_000),
        "clearance_mm": (240_000, 350_000),
        "vx_mmps": (1_000, 20_000),
        "vy_mmps": (8_000, 20_000),
        "fuel_kg": (3_150, 6_300),
    },
    "apex": {
        "target_delta_mm": (100_000, 230_000),
        "clearance_mm": (300_000, 420_000),
        "vx_mmps": (1_000, 18_000),
        "vy_mmps": (100, 1_500),
        "fuel_kg": (2_700, 4_500),
    },
    "descending": {
        "target_delta_mm": (-70_000, 70_000),
        "clearance_mm": (90_000, 165_000),
        "vx_mmps": (1_000, 12_000),
        "vy_mmps": (-18_000, -8_000),
        "fuel_kg": (3_150, 4_800),
    },
    "contact": {
        "target_delta_mm": (-30_000, 30_000),
        "clearance_mm": (18_000, 38_000),
        "vx_mmps": (500, 6_000),
        "vy_mmps": (-4_000, -1_500),
        "fuel_kg": (1_800, 2_700),
    },
}
CARGO_CHOICES_KG = (0, 1_125, 2_250, 3_375, 4_500)
PANEL_PAD_CARGO_MIDPOINTS_KG = (562.5, 1_687.5, 2_812.5, 3_937.5)
LEGACY_FAMILY_MAP = {
    "pad-source-rest": "pad",
    "rising-near-same-position": "rising",
    "near-apex-coast": "apex",
    "descending-recovery": "descending",
    "near-contact": "contact",
}
LEGACY_ROW_FAMILY_ORDER = {
    "pad-light-source-rest-474m": "pad",
    "pad-full-cargo-mirrored-rest-474m": "pad",
    "rising-normal-full-fuel": "rising",
    "rising-heavy-slow-partial-fuel": "rising",
    "near-apex-east-fast-coast": "apex",
    "near-apex-west-slower-coast": "apex",
    "descending-undershoot": "descending",
    "descending-beyond-pad-moving-away": "descending",
    "near-contact-nominal": "contact",
    "near-contact-drifting": "contact",
}
MILLIMETERS_PER_METER = 1_000
MILLIMETERS_PER_MPS = 1_000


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


def _randbelow(seed: int, tag: str, upper_exclusive: int) -> int:
    if upper_exclusive <= 0:
        raise ValueError("upper_exclusive must be positive")
    space = 1 << 256
    ceiling = space - space % upper_exclusive
    counter = 0
    while True:
        digest = hashlib.sha256(
            f"{SAMPLER}/{seed}/{tag}/{counter}".encode()
        ).digest()
        value = int.from_bytes(digest, "big")
        if value < ceiling:
            return value % upper_exclusive
        counter += 1


def _uniform_int(seed: int, tag: str, low: int, high: int) -> int:
    if low > high:
        raise ValueError("invalid inclusive integer range")
    return low + _randbelow(seed, tag, high - low + 1)


def _balanced_signs(seed: int, tag: str, count: int) -> list[int]:
    signs = [-1] * (count // 2) + [1] * (count // 2)
    if count % 2:
        signs.append(-1 if _randbelow(seed, f"{tag}/odd-sign", 2) == 0 else 1)
    return [
        sign
        for _index, sign in sorted(
            enumerate(signs),
            key=lambda item: (
                hashlib.sha256(f"{SAMPLER}/{seed}/{tag}/order/{item[0]}".encode()).digest(),
                item[0],
            ),
        )
    ]


def _metres(mm: int) -> float:
    return round(mm / MILLIMETERS_PER_METER, 3)


def _mps(mmps: int) -> float:
    return round(mmps / MILLIMETERS_PER_MPS, 3)


def _mapping(value: object, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} must be a JSON object")
    return value


def _read_regular_json(path: Path) -> tuple[bytes, dict[str, Any]]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular non-symlink JSON file: {path}")
    raw = path.read_bytes()
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path}")
    return raw, value


def _prior_inputs(prior_roster_path: Path, prior_scenarios_root: Path) -> dict[str, Any]:
    prior_roster_path = prior_roster_path.resolve(strict=True)
    prior_scenarios_root = prior_scenarios_root.resolve(strict=True)
    roster_bytes, roster = _read_regular_json(prior_roster_path)
    if roster.get("schema") != "whole-flight-motion-roster-v1":
        raise ValueError("prior roster is not the retained whole-flight-motion roster")
    case_rows = roster.get("cases")
    diagnostic_rows = roster.get("diagnostics")
    if not isinstance(case_rows, list) or len(case_rows) != 10:
        raise ValueError("prior roster must contain exactly ten legacy starts")
    if not isinstance(diagnostic_rows, list) or len(diagnostic_rows) != 2:
        raise ValueError("prior roster must contain exactly two diagnostics")
    counts = Counter(str(row.get("family")) for row in case_rows)
    if len(counts) != 5 or set(counts.values()) != {2}:
        raise ValueError("prior roster must contain two starts in each of five families")

    sources: dict[str, dict[str, Any]] = {}
    all_rows = [*case_rows, *diagnostic_rows]
    for row in all_rows:
        scenario_id = str(row.get("id", ""))
        relative = Path(str(row.get("path", "")))
        if not scenario_id or relative.is_absolute() or not relative.parts:
            raise ValueError("prior roster contains an invalid scenario reference")
        if relative.parts[0] != "scenarios" or ".." in relative.parts:
            raise ValueError(f"prior scenario path must be under scenarios/: {relative}")
        source_path = prior_scenarios_root / relative
        raw, scenario = _read_regular_json(source_path)
        digest = sha256_bytes(raw)
        if digest != row.get("scenario_sha256") or scenario.get("id") != scenario_id:
            raise ValueError(f"prior scenario does not match its frozen roster row: {scenario_id}")
        if scenario_id in sources:
            raise ValueError(f"duplicate prior scenario ID: {scenario_id}")
        sources[scenario_id] = {
            "bytes": raw,
            "scenario": scenario,
            "family": LEGACY_ROW_FAMILY_ORDER.get(scenario_id),
            "diagnostic": row in diagnostic_rows,
            "source_path": str(source_path.resolve(strict=True)),
            "source_relative_path": str(relative),
            "sha256": digest,
            "roster_row": deepcopy(row),
        }
    if any(not sources[str(row["id"])]["family"] for row in case_rows):
        raise ValueError("prior ten-start inventory differs from the registered legacy cases")
    if any(sources[str(row["id"])]["family"] for row in diagnostic_rows):
        raise ValueError("prior diagnostic unexpectedly matches a legacy start")

    template_row = next(
        row for row in case_rows if row.get("family") == "pad-source-rest"
    )
    template = sources[str(template_row["id"])]["scenario"]
    _validate_base(template)
    return {
        "roster_path": str(prior_roster_path),
        "roster_bytes": roster_bytes,
        "roster": roster,
        "roster_sha256": sha256_bytes(roster_bytes),
        "scenario_root": str(prior_scenarios_root),
        "sources": sources,
        "case_rows": case_rows,
        "diagnostic_rows": diagnostic_rows,
        "template": template,
        "template_id": str(template["id"]),
        "template_sha256": sha256_bytes(sources[str(template["id"])]["bytes"]),
    }


def _validate_base(base: Mapping[str, Any]) -> None:
    if base.get("metadata", {}).get("base_scenario_id") != BASE_SCENARIO_ID:
        raise ValueError(f"explicit prior input must derive from {BASE_SCENARIO_ID!r}")
    pads = {pad.get("id"): pad for pad in base.get("world", {}).get("landing_pads", [])}
    if SOURCE_PAD_ID not in pads or TARGET_PAD_ID not in pads:
        raise ValueError("base input must contain the retained source and target pads")
    if not math.isclose(float(pads[SOURCE_PAD_ID]["center_x_m"]), -574.0, abs_tol=1e-9):
        raise ValueError("base source-pad geometry differs from the retained game input")
    if not math.isclose(float(pads[SOURCE_PAD_ID]["surface_y_m"]), PAD_SURFACE_Y_M, abs_tol=1e-9):
        raise ValueError("base source pad is not on the retained flat surface")
    if not math.isclose(float(pads[SOURCE_PAD_ID]["width_m"]), PAD_WIDTH_M, abs_tol=1e-9):
        raise ValueError("base pad width differs from the retained game input")
    vehicle = base.get("vehicle", {})
    if not math.isclose(float(vehicle.get("dry_mass_kg", math.nan)), BASE_DRY_MASS_KG, abs_tol=1e-9):
        raise ValueError("base dry mass differs from the retained empty vehicle")
    if not math.isclose(float(vehicle.get("max_fuel_kg", math.nan)), MAX_FUEL_KG, abs_tol=1e-9):
        raise ValueError("base tank capacity differs from the retained game input")


def _pad(pad_id: str, center_x_mm: int) -> dict[str, Any]:
    return {
        "id": pad_id,
        "center_x_m": _metres(center_x_mm),
        "surface_y_m": PAD_SURFACE_Y_M,
        "width_m": PAD_WIDTH_M,
    }


def _flat_world(template: Mapping[str, Any], pads: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = sorted(pads, key=lambda pad: float(pad["center_x_m"]))
    edge_points = [
        {
            "x": float(pad["center_x_m"]) + side * PAD_WIDTH_M / 2.0,
            "y": PAD_SURFACE_Y_M,
        }
        for pad in ordered
        for side in (-1.0, 1.0)
    ]
    margin = PAD_WIDTH_M * 4.0
    points = [
        {"x": edge_points[0]["x"] - margin, "y": PAD_SURFACE_Y_M},
        *edge_points,
        {"x": edge_points[-1]["x"] + margin, "y": PAD_SURFACE_Y_M},
    ]
    return {
        "gravity_mps2": float(template["world"]["gravity_mps2"]),
        "landing_pads": ordered,
        "terrain": {"kind": "heightfield", "points_m": points},
    }


def _draw_family_values(
    seed: int,
    group_id: str,
    attempt: int,
    family: str,
    horizontal_sign: int,
    pad_target_delta_mm: int,
    cargo_override_kg: float | None = None,
) -> dict[str, Any]:
    tag = f"group/{group_id}/attempt/{attempt}/family/{family}"
    if family == "pad":
        cargo_index = _uniform_int(seed, f"{tag}/cargo-index", 0, len(CARGO_CHOICES_KG) - 1)
        return {
            "target_delta_mm": pad_target_delta_mm,
            "clearance_mm": 0,
            "vx_mmps": 0,
            "vy_mmps": 0,
            "attitude_urad": 0,
            "angular_rate_uradps": 0,
            "cargo_kg": CARGO_CHOICES_KG[cargo_index] if cargo_override_kg is None else cargo_override_kg,
            "fuel_kg": _uniform_int(seed, f"{tag}/fuel", 4_200, 6_300),
        }

    ranges = FAMILY_RANGES[family]
    attitude_limit_urad = 80_000 if family != "contact" else 45_000
    return {
        "target_delta_mm": _uniform_int(
            seed, f"{tag}/target-delta", *ranges["target_delta_mm"]
        ),
        "clearance_mm": _uniform_int(seed, f"{tag}/clearance", *ranges["clearance_mm"]),
        "vx_mmps": horizontal_sign
        * _uniform_int(seed, f"{tag}/vx-magnitude", *ranges["vx_mmps"]),
        "vy_mmps": _uniform_int(seed, f"{tag}/vy", *ranges["vy_mmps"]),
        "attitude_urad": _uniform_int(seed, f"{tag}/attitude", -attitude_limit_urad, attitude_limit_urad),
        "angular_rate_uradps": _uniform_int(seed, f"{tag}/angular-rate", -15_000, 15_000),
        "cargo_kg": CARGO_CHOICES_KG[
            _uniform_int(seed, f"{tag}/cargo-index", 0, len(CARGO_CHOICES_KG) - 1)
        ],
        "fuel_kg": _uniform_int(seed, f"{tag}/fuel", *ranges["fuel_kg"]),
    }


def _scenario(
    template: Mapping[str, Any],
    *,
    seed: int,
    base_sha256: str,
    split: str,
    group_id: str,
    family: str,
    source_x_mm: int,
    target_x_mm: int,
    values: Mapping[str, Any],
) -> dict[str, Any]:
    scenario_id = f"mixed-{split}-{family}-{group_id.rsplit('-', 1)[-1]}"
    scenario = deepcopy(dict(template))
    touchdown_offset = float(template["vehicle"]["geometry"]["touchdown_base_offset_m"])
    cargo = float(values["cargo_kg"])
    fuel = int(values["fuel_kg"])
    target_delta_mm = int(values["target_delta_mm"])
    scenario.update(
        id=scenario_id,
        name=f"Mixed whole-motion draw: {family} {group_id}",
        description=(
            "Outcome-free mixed-start whole-motion PPO input on unobstructed, flat "
            "game terrain. It has explicit source and target pads, no transfer route, "
            "and no selected controller."
        ),
        seed=0,
    )
    scenario["sim"]["max_time_s"] = MISSION_LIMIT_S
    scenario["sim"]["physics_hz"] = PHYSICS_HZ
    scenario["sim"]["controller_hz"] = MOTION_HZ
    scenario["world"] = _flat_world(
        template,
        [_pad(SOURCE_PAD_ID, source_x_mm), _pad(TARGET_PAD_ID, target_x_mm)],
    )
    scenario["initial_state"] = {
        "position_m": {
            "x": _metres(target_x_mm - target_delta_mm),
            "y": PAD_SURFACE_Y_M + touchdown_offset + _metres(int(values["clearance_mm"])),
        },
        "velocity_mps": {
            "x": _mps(int(values["vx_mmps"])),
            "y": _mps(int(values["vy_mmps"])),
        },
        "attitude_rad": round(int(values["attitude_urad"]) / 1_000_000.0, 6),
        "angular_rate_radps": round(int(values["angular_rate_uradps"]) / 1_000_000.0, 6),
    }
    scenario["mission"] = {"goal": {"kind": "landing_on_pad", "target_pad_id": TARGET_PAD_ID}}
    scenario["vehicle"]["dry_mass_kg"] = BASE_DRY_MASS_KG + cargo
    scenario["vehicle"]["initial_fuel_kg"] = float(fuel)
    scenario["metadata"] = {
        "scenario_generation": SCHEMA,
        "base_scenario_id": BASE_SCENARIO_ID,
        "base_input_sha256": base_sha256,
        "roster_family": family,
        "origin_group": group_id,
        "origin_split": split,
        "cargo_kg": f"{cargo:g}",
        "initial_fuel_kg": f"{fuel:g}",
        "source_pad_id": SOURCE_PAD_ID,
        "target_pad_id": TARGET_PAD_ID,
    }
    scenario["tags"] = sorted(
        {"game_development", "whole_flight_motion", "mixed_motion_ppo", family, f"cargo_{cargo:g}"}
    )
    return scenario


def _origin_vector(scenario: Mapping[str, Any]) -> tuple[float, ...]:
    pads = {pad["id"]: pad for pad in scenario["world"]["landing_pads"]}
    target = pads[TARGET_PAD_ID]
    source = pads[SOURCE_PAD_ID]
    state = scenario["initial_state"]
    position = state["position_m"]
    velocity = state["velocity_mps"]
    offset = float(scenario["vehicle"]["geometry"]["touchdown_base_offset_m"])
    clearance = float(position["y"]) - offset - float(target["surface_y_m"])
    return (
        (float(target["center_x_m"]) - float(position["x"])) / 600.0,
        clearance / 450.0,
        float(velocity["x"]) / 20.0,
        float(velocity["y"]) / 20.0,
        float(state["attitude_rad"]) / 0.16,
        float(state["angular_rate_radps"]) / 0.03,
        (float(scenario["vehicle"]["dry_mass_kg"]) - BASE_DRY_MASS_KG) / 4_500.0,
        float(scenario["vehicle"]["initial_fuel_kg"]) / MAX_FUEL_KG,
        (float(target["center_x_m"]) - float(source["center_x_m"])) / 600.0,
    )


def _mirror_vector(vector: Iterable[float]) -> tuple[float, ...]:
    row = tuple(vector)
    return (-row[0], row[1], -row[2], row[3], -row[4], -row[5], row[6], row[7], -row[8])


def _vector_distance(left: Iterable[float], right: Iterable[float]) -> float:
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(left, right)))


def _group_origin_gap(left: Mapping[str, Any], right: Mapping[str, Any]) -> tuple[float, str]:
    distances = []
    for left_family, left_scenario in left["scenarios"].items():
        for right_family, right_scenario in right["scenarios"].items():
            left_vector = _origin_vector(left_scenario)
            right_vector = _origin_vector(right_scenario)
            gap = min(
                _vector_distance(left_vector, right_vector),
                _vector_distance(left_vector, _mirror_vector(right_vector)),
            )
            distances.append((gap, f"{left_family}/{right_family}"))
    if not distances:
        raise ValueError("origin group must retain at least one scenario")
    return min(distances)


def _origin_signature(scenario: Mapping[str, Any], *, mirror: bool = False) -> tuple[Any, ...]:
    pads = {pad["id"]: pad for pad in scenario["world"]["landing_pads"]}
    state = scenario["initial_state"]
    position = state["position_m"]
    velocity = state["velocity_mps"]
    target = pads[TARGET_PAD_ID]
    source = pads[SOURCE_PAD_ID]
    offset = float(scenario["vehicle"]["geometry"]["touchdown_base_offset_m"])
    values: tuple[Any, ...] = (
        round((float(target["center_x_m"]) - float(position["x"])) * 1_000),
        round((float(position["y"]) - offset - float(target["surface_y_m"])) * 1_000),
        round(float(velocity["x"]) * 1_000),
        round(float(velocity["y"]) * 1_000),
        round(float(state["attitude_rad"]) * 1_000_000),
        round(float(state["angular_rate_radps"]) * 1_000_000),
        round((float(scenario["vehicle"]["dry_mass_kg"]) - BASE_DRY_MASS_KG) * 1_000),
        round(float(scenario["vehicle"]["initial_fuel_kg"]) * 1_000),
        round((float(target["center_x_m"]) - float(source["center_x_m"])) * 1_000),
    )
    if not mirror:
        return values
    return (-values[0], values[1], -values[2], values[3], -values[4], -values[5], values[6], values[7], -values[8])


def _new_group(
    template: Mapping[str, Any],
    *,
    seed: int,
    split: str,
    index: int,
    selected_family: str | None,
    cargo_override_kg: float | None,
    direction: int,
    vx_signs: Mapping[str, int],
    attempt: int,
    base_sha256: str,
) -> dict[str, Any]:
    group_id = f"{split}-{index:03d}"
    tag = f"group/{group_id}/attempt/{attempt}"
    target_x_mm = _uniform_int(seed, f"{tag}/target-x", -300_000, 300_000)
    separation_mm = _uniform_int(seed, f"{tag}/pad-separation", 420_000, 540_000)
    target_minus_source_mm = direction * separation_mm
    source_x_mm = target_x_mm - target_minus_source_mm
    group: dict[str, Any] = {}
    values_by_family: dict[str, dict[str, Any]] = {}
    families = FAMILIES if selected_family is None else (selected_family,)
    for family in families:
        if family == "pad":
            horizontal_sign = 0
        else:
            horizontal_sign = int(vx_signs[family])
        values = _draw_family_values(
            seed,
            group_id,
            attempt,
            family,
            horizontal_sign,
            target_minus_source_mm,
            cargo_override_kg=cargo_override_kg if family == "pad" else None,
        )
        values_by_family[family] = values
        group[family] = _scenario(
            template,
            seed=seed,
            base_sha256=base_sha256,
            split=split,
            group_id=group_id,
            family=family,
            source_x_mm=source_x_mm,
            target_x_mm=target_x_mm,
            values=values,
        )
    return {
        "id": group_id,
        "split": split,
        "index": index,
        "selected_family": selected_family,
        "direction": direction,
        "source_x_mm": source_x_mm,
        "target_x_mm": target_x_mm,
        "separation_mm": separation_mm,
        "scenarios": group,
        "values": values_by_family,
    }


def _legacy_origin_key(scenario: Mapping[str, Any]) -> tuple[Any, ...]:
    return _origin_signature(scenario)


def _draw_groups(
    template: Mapping[str, Any], seed: int, base_sha256: str, legacy_scenarios: Iterable[Mapping[str, Any]]
) -> dict[str, list[dict[str, Any]]]:
    counts = SPLIT_GROUP_COUNTS
    family_assignments: dict[str, list[str | None]] = {
        "train": [None] * counts["train"]
    }
    for split in ("dev", "panel"):
        tokens: list[str] = []
        for family in FAMILIES:
            tokens.extend([family] * FAMILY_ROW_COUNTS[split])
        family_assignments[split] = [
            family
            for _index, family in sorted(
                enumerate(tokens),
                key=lambda item: (
                    hashlib.sha256(
                        f"{SAMPLER}/{seed}/{split}/family-order/{item[0]}".encode()
                    ).digest(),
                    item[0],
                ),
            )
        ]
    directions = {
        split: _balanced_signs(seed, f"{split}/pad-direction", count)
        for split, count in counts.items()
    }
    velocity_signs: dict[str, dict[str, dict[int, int]]] = {}
    for split in counts:
        velocity_signs[split] = {}
        for family in FAMILIES:
            if family == "pad":
                continue
            indexes = [
                index
                for index, selected in enumerate(family_assignments[split])
                if selected is None or selected == family
            ]
            signs = _balanced_signs(seed, f"{split}/{family}/vx-direction", len(indexes))
            velocity_signs[split][family] = dict(zip(indexes, signs))
    panel_pad_indexes = [
        index for index, family in enumerate(family_assignments["panel"]) if family == "pad"
    ]
    panel_pad_positions = sorted(
        panel_pad_indexes,
        key=lambda index: (
            hashlib.sha256(
                f"{SAMPLER}/{seed}/panel/pad-cargo-position/{index}".encode()
            ).digest(),
            index,
        ),
    )
    panel_cargo_values = [
        value for value in PANEL_PAD_CARGO_MIDPOINTS_KG for _ in range(2)
    ]
    panel_cargo_values = [
        value
        for _index, value in sorted(
            enumerate(panel_cargo_values),
            key=lambda item: (
                hashlib.sha256(
                    f"{SAMPLER}/{seed}/panel/pad-cargo-value/{item[0]}".encode()
                ).digest(),
                item[0],
            ),
        )
    ]
    panel_pad_cargo = dict(zip(panel_pad_positions, panel_cargo_values))
    prior_keys = {
        family: {
            key
            for scenario in legacy_scenarios
            if LEGACY_ROW_FAMILY_ORDER.get(str(scenario.get("id"))) == family
            for key in (_legacy_origin_key(scenario), _origin_signature(scenario, mirror=True))
        }
        for family in FAMILIES
    }
    all_groups: list[dict[str, Any]] = []
    groups: dict[str, list[dict[str, Any]]] = {split: [] for split in counts}

    # Generate train first, followed by the two geometrically independent
    # splits. Cross-split neighbours and mirror siblings are rejected by group.
    for split in ("train", "dev", "panel"):
        for index in range(counts[split]):
            selected_family = family_assignments[split][index]
            active_families = FAMILIES if selected_family is None else (selected_family,)
            vx_for_group = {
                family: velocity_signs[split][family][index]
                for family in FAMILIES
                if family != "pad" and family in active_families
            }
            accepted = None
            for attempt in range(MAX_DRAW_ATTEMPTS):
                candidate = _new_group(
                    template,
                    seed=seed,
                    split=split,
                    index=index,
                    selected_family=selected_family,
                    cargo_override_kg=(
                        panel_pad_cargo[index]
                        if split == "panel" and selected_family == "pad"
                        else None
                    ),
                    direction=directions[split][index],
                    vx_signs=vx_for_group,
                    attempt=attempt,
                    base_sha256=base_sha256,
                )
                pair = (candidate["source_x_mm"], candidate["target_x_mm"])
                if any(
                    math.dist(pair, (prior["source_x_mm"], prior["target_x_mm"]))
                    < MIN_GROUP_PAIR_GAP_M * MILLIMETERS_PER_METER
                    for prior in all_groups
                ):
                    continue
                if any(
                    _origin_signature(scenario) in prior_keys[family]
                    or _origin_signature(scenario, mirror=True) in prior_keys[family]
                    for family, scenario in candidate["scenarios"].items()
                ):
                    continue
                # Training may contain nearby states because they stay in the
                # training split. Every dev and panel parent must be separated
                # from prior train/dev/panel parents, including siblings inside
                # the same held-out split.
                prior_split_groups = (
                    [row for row in all_groups if row["split"] != "train"]
                    if split == "train"
                    else list(all_groups)
                )
                if any(
                    _group_origin_gap(candidate, prior)[0]
                    < MIN_CROSS_SPLIT_ORIGIN_GAP
                    for prior in prior_split_groups
                ):
                    continue
                accepted = candidate
                break
            if accepted is None:
                raise RuntimeError(f"could not draw separated geometry for {split} group {index}")
            groups[split].append(accepted)
            all_groups.append(accepted)
    return groups


def _validate_vehicle_derivation(base: Mapping[str, Any], scenario: Mapping[str, Any]) -> None:
    expected = deepcopy(base["vehicle"])
    actual = deepcopy(scenario["vehicle"])
    expected["dry_mass_kg"] = actual["dry_mass_kg"]
    expected["initial_fuel_kg"] = actual["initial_fuel_kg"]
    if actual != expected:
        raise ValueError("scenario changed vehicle fields beyond cargo and initial fuel")


def _validate_scenario(
    scenario: Mapping[str, Any],
    base: Mapping[str, Any],
    *,
    expected_id: str,
    expected_family: str,
    expected_split: str,
    expected_group: str,
) -> None:
    if scenario.get("id") != expected_id:
        raise ValueError(f"scenario ID mismatch: expected {expected_id}")
    metadata = scenario.get("metadata", {})
    if metadata.get("scenario_generation") != SCHEMA:
        raise ValueError(f"scenario lacks mixed-motion provenance: {expected_id}")
    if metadata.get("roster_family") != expected_family:
        raise ValueError(f"scenario family mismatch: {expected_id}")
    if metadata.get("origin_split") != expected_split or metadata.get("origin_group") != expected_group:
        raise ValueError(f"scenario group/split mismatch: {expected_id}")
    sim = scenario.get("sim", {})
    if sim.get("max_time_s") != MISSION_LIMIT_S:
        raise ValueError(f"mission horizon differs from the 90-second contract: {expected_id}")
    if sim.get("physics_hz") != PHYSICS_HZ or sim.get("controller_hz") != MOTION_HZ:
        raise ValueError(f"game cadence differs from 120/60 Hz: {expected_id}")
    mission = scenario.get("mission", {})
    if "transfer_route" in mission or mission.get("goal", {}).get("kind") != "landing_on_pad":
        raise ValueError(f"scenario must be a route-free LandingOnPad mission: {expected_id}")
    pads_list = scenario.get("world", {}).get("landing_pads", [])
    pads = {pad.get("id"): pad for pad in pads_list}
    target_id = mission["goal"].get("target_pad_id")
    if len(pads) != 2 or SOURCE_PAD_ID not in pads or target_id != TARGET_PAD_ID:
        raise ValueError(f"scenario must have explicit source and target pads: {expected_id}")
    if target_id not in pads or pads[SOURCE_PAD_ID]["center_x_m"] == pads[target_id]["center_x_m"]:
        raise ValueError(f"source and target pads must have distinct centers: {expected_id}")
    terrain = scenario["world"].get("terrain", {})
    points = terrain.get("points_m", [])
    xs = [float(point["x"]) for point in points]
    if terrain.get("kind") != "heightfield" or len(points) < 6:
        raise ValueError(f"scenario terrain is not a full flat heightfield: {expected_id}")
    if any(float(point["y"]) != PAD_SURFACE_Y_M for point in points):
        raise ValueError(f"scenario terrain is not flat: {expected_id}")
    if xs != sorted(xs) or len(set(xs)) != len(xs):
        raise ValueError(f"scenario terrain points are not strictly ordered: {expected_id}")
    for pad in pads.values():
        if (
            float(pad["surface_y_m"]) != PAD_SURFACE_Y_M
            or float(pad["width_m"]) != PAD_WIDTH_M
            or float(pad["center_x_m"]) - PAD_WIDTH_M / 2.0 not in xs
            or float(pad["center_x_m"]) + PAD_WIDTH_M / 2.0 not in xs
        ):
            raise ValueError(f"flat terrain does not preserve pad edges: {expected_id}")
    if metadata.get("source_pad_id") != SOURCE_PAD_ID or metadata.get("target_pad_id") != TARGET_PAD_ID:
        raise ValueError(f"source and target pad identities must be explicit: {expected_id}")
    state = scenario.get("initial_state", {})
    position = state.get("position_m", {})
    velocity = state.get("velocity_mps", {})
    offset = float(scenario["vehicle"]["geometry"]["touchdown_base_offset_m"])
    clearance = float(position["y"]) - offset - float(pads[TARGET_PAD_ID]["surface_y_m"])
    if not all(
        math.isfinite(float(value))
        for value in (
            position["x"], position["y"], velocity["x"], velocity["y"],
            state["attitude_rad"], state["angular_rate_radps"], clearance,
        )
    ):
        raise ValueError(f"scenario initial state contains a non-finite value: {expected_id}")
    if expected_family == "pad":
        source = pads[SOURCE_PAD_ID]
        if (
            float(position["x"]) != float(source["center_x_m"])
            or float(position["y"]) != float(source["surface_y_m"]) + offset
            or float(velocity["x"]) != 0.0
            or float(velocity["y"]) != 0.0
            or float(state["attitude_rad"]) != 0.0
            or float(state["angular_rate_radps"]) != 0.0
            or clearance != 0.0
        ):
            raise ValueError(f"pad start is not a true upright source-pad rest: {expected_id}")
    elif clearance <= float(scenario["vehicle"]["geometry"]["touchdown_half_span_m"]) * abs(
        math.sin(float(state["attitude_rad"]))
    ):
        raise ValueError(f"airborne start is at or below the initial contact geometry: {expected_id}")
    if abs(float(velocity["x"])) > 65.0 or abs(float(velocity["y"])) > 65.0:
        raise ValueError(f"initial speed is outside the retained game range: {expected_id}")
    fuel = float(scenario["vehicle"]["initial_fuel_kg"])
    if not 0.0 < fuel <= float(scenario["vehicle"]["max_fuel_kg"]):
        raise ValueError(f"initial fuel is outside the retained tank range: {expected_id}")
    _validate_vehicle_derivation(base, scenario)


def _scenario_origin_summary(scenario: Mapping[str, Any]) -> dict[str, Any]:
    pads = {pad["id"]: pad for pad in scenario["world"]["landing_pads"]}
    state = scenario["initial_state"]
    target = pads[TARGET_PAD_ID]
    source = pads[SOURCE_PAD_ID]
    offset = float(scenario["vehicle"]["geometry"]["touchdown_base_offset_m"])
    return {
        "target_delta_x_m": round(float(target["center_x_m"]) - float(state["position_m"]["x"]), 3),
        "foot_clearance_m": round(float(state["position_m"]["y"]) - offset - float(target["surface_y_m"]), 3),
        "velocity_mps": deepcopy(state["velocity_mps"]),
        "attitude_rad": float(state["attitude_rad"]),
        "angular_rate_radps": float(state["angular_rate_radps"]),
        "cargo_kg": float(scenario["vehicle"]["dry_mass_kg"]) - BASE_DRY_MASS_KG,
        "initial_fuel_kg": float(scenario["vehicle"]["initial_fuel_kg"]),
        "source_pad_center_x_m": float(source["center_x_m"]),
        "target_pad_center_x_m": float(target["center_x_m"]),
        "target_minus_source_m": float(target["center_x_m"]) - float(source["center_x_m"]),
    }


def _manifest_row(
    scenario: Mapping[str, Any],
    *,
    path: str,
    group_id: str,
    family: str,
    split: str,
    scenario_sha256: str,
) -> dict[str, Any]:
    pads = {pad["id"]: pad for pad in scenario["world"]["landing_pads"]}
    origin = _scenario_origin_summary(scenario)
    return {
        "id": scenario["id"],
        "family": family,
        "path": path,
        "group": group_id,
        "split": split,
        "scenario_sha256": scenario_sha256,
        "group_geometry": {
            "source_pad_center_x_m": origin["source_pad_center_x_m"],
            "target_pad_center_x_m": origin["target_pad_center_x_m"],
            "target_minus_source_m": origin["target_minus_source_m"],
            "pad_separation_m": abs(origin["target_minus_source_m"]),
            "source_pad_id": SOURCE_PAD_ID,
            "target_pad_id": TARGET_PAD_ID,
        },
        "origin": {
            key: value
            for key, value in origin.items()
            if key not in ("source_pad_center_x_m", "target_pad_center_x_m", "target_minus_source_m")
        },
        "sim": deepcopy(scenario["sim"]),
        "pad_count": len(pads),
    }


def _prior_origin(scenario: Mapping[str, Any]) -> dict[str, float]:
    row = _scenario_origin_summary(scenario)
    return {
        "target_delta_x_m": float(row["target_delta_x_m"]),
        "foot_clearance_m": float(row["foot_clearance_m"]),
        "vx_mps": float(row["velocity_mps"]["x"]),
        "vy_mps": float(row["velocity_mps"]["y"]),
        "cargo_kg": float(row["cargo_kg"]),
        "initial_fuel_kg": float(row["initial_fuel_kg"]),
        "attitude_rad": float(row["attitude_rad"]),
        "angular_rate_radps": float(row["angular_rate_radps"]),
        "pad_separation_m": abs(float(row["target_minus_source_m"])),
    }


def _fresh_origin(scenario: Mapping[str, Any]) -> dict[str, float]:
    return _prior_origin(scenario)


def _range(values: Iterable[float]) -> list[float]:
    data = list(values)
    return [round(min(data), 6), round(max(data), 6)] if data else []


def _range_classification(prior: list[float], fresh: list[float]) -> str:
    if fresh[0] >= prior[0] and fresh[1] <= prior[1]:
        return "within_prior_envelope"
    if fresh[0] <= prior[1] and prior[0] <= fresh[1]:
        if fresh[0] < prior[0] and fresh[1] > prior[1]:
            return "extends_beyond_both_sides_of_prior_envelope"
        if fresh[0] < prior[0]:
            return "extends_below_prior_envelope"
        return "extends_above_prior_envelope"
    return "outside_prior_envelope"


def _neighborhood_report(
    prior_rows: Mapping[str, list[Mapping[str, Any]]],
    fresh_rows: Mapping[str, list[Mapping[str, Any]]],
) -> dict[str, Any]:
    fields = (
        "target_delta_x_m", "foot_clearance_m", "vx_mps", "vy_mps", "cargo_kg",
        "initial_fuel_kg", "attitude_rad", "angular_rate_radps", "pad_separation_m",
    )
    report: dict[str, Any] = {}
    all_prior = [row for rows in prior_rows.values() for row in rows]
    for family in FAMILIES:
        prior = [_prior_origin(row) for row in prior_rows[family]]
        fresh = [_fresh_origin(row) for row in fresh_rows[family]]
        dimensions: dict[str, Any] = {}
        for field in fields:
            prior_span = _range(item[field] for item in prior)
            fresh_span = _range(item[field] for item in fresh)
            all_prior_span = _range(_prior_origin(item)[field] for item in all_prior)
            dimensions[field] = {
                "prior_family_range": prior_span,
                "fresh_range": fresh_span,
                "family_range_relation": _range_classification(prior_span, fresh_span),
                "all_prior_range": all_prior_span,
                "all_prior_relation": _range_classification(all_prior_span, fresh_span),
            }
        report[family] = {"prior_examples": len(prior), "fresh_examples": len(fresh), "dimensions": dimensions}
    return report


def _min_gap_report(groups: Mapping[str, list[dict[str, Any]]]) -> dict[str, Any]:
    report: dict[str, Any] = {}
    splits = tuple(groups)
    for i, left_split in enumerate(splits):
        for right_split in splits[i:]:
            best = (math.inf, None, None, None)
            left_groups = groups[left_split]
            right_groups = groups[right_split]
            for left_index, left in enumerate(left_groups):
                right_start = left_index + 1 if left_split == right_split else 0
                for right in right_groups[right_start:]:
                    gap, family = _group_origin_gap(left, right)
                    if gap < best[0]:
                        best = (gap, left["id"], right["id"], family)
            key = f"{left_split}-{right_split}"
            report[key] = {
                "normalized_origin_euclidean": None if not math.isfinite(best[0]) else round(best[0], 9),
                "group_a": best[1],
                "group_b": best[2],
                "closest_family": best[3],
                "meaning": "minimum over retained scenario origins, allowing a horizontal mirror",
            }
    return report


def _pad_pair_gap_report(groups: Mapping[str, list[dict[str, Any]]]) -> dict[str, Any]:
    report: dict[str, Any] = {}
    splits = tuple(groups)
    for i, left_split in enumerate(splits):
        for right_split in splits[i:]:
            best = (math.inf, None, None)
            left_groups = groups[left_split]
            right_groups = groups[right_split]
            for left_index, left in enumerate(left_groups):
                right_start = left_index + 1 if left_split == right_split else 0
                for right in right_groups[right_start:]:
                    gap_mm = math.dist(
                        (left["source_x_mm"], left["target_x_mm"]),
                        (right["source_x_mm"], right["target_x_mm"]),
                    )
                    if gap_mm < best[0]:
                        best = (gap_mm, left["id"], right["id"])
            report[f"{left_split}-{right_split}"] = {
                "euclidean_pad_center_pair_gap_m": None if not math.isfinite(best[0]) else round(best[0] / 1_000, 6),
                "group_a": best[1],
                "group_b": best[2],
            }
    return report


def _fresh_cross_split_overlap_report(groups: Mapping[str, list[dict[str, Any]]]) -> dict[str, Any]:
    report: dict[str, Any] = {}
    splits = tuple(groups)
    for i, left_split in enumerate(splits):
        for right_split in splits[i + 1 :]:
            exact = 0
            mirrors = 0
            for left in groups[left_split]:
                for right in groups[right_split]:
                    for left_scenario in left["scenarios"].values():
                        for right_scenario in right["scenarios"].values():
                            left_key = _origin_signature(left_scenario)
                            right_key = _origin_signature(right_scenario)
                            exact += left_key == right_key
                            mirrors += left_key == _origin_signature(right_scenario, mirror=True)
            report[f"{left_split}-{right_split}"] = {
                "exact_origin_overlaps": exact,
                "exact_mirror_origin_overlaps": mirrors,
            }
    return report


def _prior_origin_overlap_count(
    groups: Mapping[str, list[dict[str, Any]]], legacy_scenarios: Iterable[Mapping[str, Any]]
) -> int:
    legacy_by_family: dict[str, set[tuple[Any, ...]]] = {family: set() for family in FAMILIES}
    for scenario in legacy_scenarios:
        family = LEGACY_ROW_FAMILY_ORDER.get(str(scenario.get("id")))
        if family:
            legacy_by_family[family].update(
                (_origin_signature(scenario), _origin_signature(scenario, mirror=True))
            )
    return sum(
        _origin_signature(scenario) in legacy_by_family[family]
        or _origin_signature(scenario, mirror=True) in legacy_by_family[family]
        for split in ("train", "dev", "panel")
        for group in groups[split]
        for family, scenario in group["scenarios"].items()
    )


def _cross_split_group_id_overlap_count(groups: Mapping[str, list[dict[str, Any]]]) -> int:
    splits = tuple(groups)
    return sum(
        len({group["id"] for group in groups[left]} & {group["id"] for group in groups[right]})
        for index, left in enumerate(splits)
        for right in splits[index + 1 :]
    )


def _scenario_bytes(scenario: Mapping[str, Any]) -> bytes:
    return json_bytes(scenario)


def _prepare(
    prior_roster_path: Path,
    prior_scenarios_root: Path,
    study_root: Path,
    seed: int = SEED,
) -> tuple[dict[str, bytes], dict[str, Any]]:
    if isinstance(seed, bool) or seed < 0:
        raise ValueError("seed must be a nonnegative integer")
    prior = _prior_inputs(prior_roster_path, prior_scenarios_root)
    study_root = study_root.resolve()
    base = prior["template"]
    base_sha256 = prior["template_sha256"]
    legacy_scenarios = [
        prior["sources"][str(row["id"])]["scenario"] for row in prior["case_rows"]
    ]
    groups = _draw_groups(base, seed, base_sha256, legacy_scenarios)
    generated_files: dict[str, bytes] = {}
    manifests: dict[str, list[dict[str, Any]]] = {"train": [], "dev": [], "panel": [], "legacy": []}
    all_fresh_scenarios: dict[str, Mapping[str, Any]] = {}

    for split in ("train", "dev", "panel"):
        grouped_rows: dict[str, list[dict[str, Any]]] = {}
        for group in groups[split]:
            group_rows = []
            for family, scenario in group["scenarios"].items():
                scenario_id = str(scenario["id"])
                scenario_rel = f"inputs/scenarios/{split}/{scenario_id}.json"
                raw = _scenario_bytes(scenario)
                _validate_scenario(
                    scenario,
                    base,
                    expected_id=scenario_id,
                    expected_family=family,
                    expected_split=split,
                    expected_group=group["id"],
                )
                generated_files[scenario_rel] = raw
                all_fresh_scenarios[scenario_id] = scenario
                group_rows.append(
                    _manifest_row(
                        scenario,
                        path=scenario_rel,
                        group_id=group["id"],
                        family=family,
                        split=split,
                        scenario_sha256=sha256_bytes(raw),
                    )
                )
            grouped_rows[group["id"]] = group_rows
        if split == "train":
            train_rows: list[dict[str, Any]] = []
            for batch_index in range(SPLIT_GROUP_COUNTS["train"] // 4):
                batch_groups = groups["train"][batch_index * 4 : batch_index * 4 + 4]
                batch = [row for group in batch_groups for row in grouped_rows[group["id"]]]
                batch.sort(
                    key=lambda row: (
                        hashlib.sha256(
                            f"{SAMPLER}/{seed}/train-batch/{batch_index}/{row['id']}".encode()
                        ).digest(),
                        row["id"],
                    )
                )
                if len(batch) != TRAIN_BATCH_SIZE or Counter(row["family"] for row in batch) != {
                    family: 4 for family in FAMILIES
                }:
                    raise ValueError(f"training batch {batch_index} is not equally mixed")
                train_rows.extend(batch)
            manifests["train"] = train_rows
        else:
            manifests[split] = [row for group in groups[split] for row in grouped_rows[group["id"]]]

    for row in prior["case_rows"]:
        scenario_id = str(row["id"])
        source = prior["sources"][scenario_id]
        relative = f"inputs/scenarios/legacy/{scenario_id}.json"
        generated_files[relative] = source["bytes"]
        family = LEGACY_ROW_FAMILY_ORDER[scenario_id]
        scenario = source["scenario"]
        manifests["legacy"].append(
            _manifest_row(
                scenario,
                path=relative,
                group_id="legacy-whole-motion",
                family=family,
                split="legacy",
                scenario_sha256=source["sha256"],
            )
        )
    for row in prior["diagnostic_rows"]:
        scenario_id = str(row["id"])
        source = prior["sources"][scenario_id]
        generated_files[f"inputs/scenarios/prior-diagnostics/{scenario_id}.json"] = source["bytes"]

    for split, rows in manifests.items():
        raw = json_bytes(rows)
        generated_files[f"inputs/{split}.json"] = raw

    family_counts = {
        split: dict(sorted(Counter(row["family"] for row in manifests[split]).items()))
        for split in manifests
    }
    if family_counts != {
        "train": {family: 80 for family in FAMILIES},
        "dev": {family: 2 for family in FAMILIES},
        "panel": {family: 8 for family in FAMILIES},
        "legacy": {family: 2 for family in FAMILIES},
    }:
        raise ValueError(f"unexpected fresh/legacy family counts: {family_counts}")

    prior_rows_by_family: dict[str, list[Mapping[str, Any]]] = {family: [] for family in FAMILIES}
    for row in prior["case_rows"]:
        family = LEGACY_ROW_FAMILY_ORDER[str(row["id"])]
        prior_rows_by_family[family].append(prior["sources"][str(row["id"])]["scenario"])

    group_gap_report = _min_gap_report(groups)
    for key in ("train-dev", "train-panel", "dev-panel", "dev-dev", "panel-panel"):
        value = group_gap_report[key]["normalized_origin_euclidean"]
        if value is None or value < MIN_CROSS_SPLIT_ORIGIN_GAP:
            raise ValueError(f"cross-split origin group gap is too small: {key}={value}")
    pad_gap_report = _pad_pair_gap_report(groups)
    for split_pair, value in pad_gap_report.items():
        gap = value["euclidean_pad_center_pair_gap_m"]
        if gap is not None and gap < MIN_GROUP_PAIR_GAP_M:
            raise ValueError(f"pad-center group geometry overlaps: {split_pair}={gap} m")
    prior_overlap_count = _prior_origin_overlap_count(groups, legacy_scenarios)
    if prior_overlap_count:
        raise ValueError(f"fresh origins overlap a retained legacy origin or its mirror: {prior_overlap_count}")
    group_id_overlap_count = _cross_split_group_id_overlap_count(groups)
    if group_id_overlap_count:
        raise ValueError(f"origin group IDs cross fresh splits: {group_id_overlap_count}")

    fresh_rows_by_family = {
        family: [
            scenario
            for split in ("train", "dev", "panel")
            for group in groups[split]
            for case_family, scenario in group["scenarios"].items()
            if case_family == family
        ]
        for family in FAMILIES
    }
    # Verify every generated route/state before writing any byte.
    expected_ids: set[str] = set()
    for split in ("train", "dev", "panel"):
        for group in groups[split]:
            expected_group_size = len(FAMILIES) if split == "train" else 1
            if len(group["scenarios"]) != expected_group_size:
                raise ValueError(f"origin group has an unexpected number of retained rows: {group['id']}")
            for family, scenario in group["scenarios"].items():
                _validate_scenario(
                    scenario,
                    base,
                    expected_id=str(scenario["id"]),
                    expected_family=family,
                    expected_split=split,
                    expected_group=group["id"],
                )
                if scenario["id"] in expected_ids:
                    raise ValueError(f"fresh scenario ID collision: {scenario['id']}")
                expected_ids.add(str(scenario["id"]))
    if len(all_fresh_scenarios) != 450 or len(expected_ids) != 450:
        raise ValueError("fresh mixed-motion inventory must contain exactly 450 scenarios")
    panel_pad_interpolations = [
        {
            "id": scenario["id"],
            "group": group["id"],
            "cargo_kg": float(scenario["vehicle"]["dry_mass_kg"]) - BASE_DRY_MASS_KG,
            "bracketing_training_cargo_kg": [
                max(value for value in CARGO_CHOICES_KG if value < float(scenario["vehicle"]["dry_mass_kg"]) - BASE_DRY_MASS_KG),
                min(value for value in CARGO_CHOICES_KG if value > float(scenario["vehicle"]["dry_mass_kg"]) - BASE_DRY_MASS_KG),
            ],
            "origin": _scenario_origin_summary(scenario),
        }
        for group in groups["panel"]
        for family, scenario in group["scenarios"].items()
        if family == "pad"
    ]
    if len(panel_pad_interpolations) != 8 or any(
        row["cargo_kg"] not in PANEL_PAD_CARGO_MIDPOINTS_KG
        for row in panel_pad_interpolations
    ):
        raise ValueError("panel pad starts must use the eight declared intermediate cargo draws")

    current_script = Path(__file__).resolve(strict=True)
    manifest_records = {
        f"inputs/{name}.json": {
            "sha256": sha256_bytes(generated_files[f"inputs/{name}.json"]),
            "count": len(manifests[name]),
            "family_counts": family_counts[name],
        }
        for name in ("train", "dev", "panel", "legacy")
    }
    all_scenario_records = [
        {"path": path, "sha256": sha256_bytes(data)}
        for path, data in sorted(generated_files.items())
        if path.startswith("inputs/scenarios/")
    ]
    prior_records = [
        {
            "id": str(row["id"]),
            "role": "diagnostic" if row in prior["diagnostic_rows"] else "legacy_start",
            "path": prior["sources"][str(row["id"])]["source_relative_path"],
            "sha256": prior["sources"][str(row["id"])]["sha256"],
            "copy_path": (
                f"inputs/scenarios/prior-diagnostics/{row['id']}.json"
                if row in prior["diagnostic_rows"]
                else f"inputs/scenarios/legacy/{row['id']}.json"
            ),
        }
        for row in [*prior["case_rows"], *prior["diagnostic_rows"]]
    ]
    verification = {
        "schema": "mixed-motion-input-verification-v1",
        "status": "frozen-before-fitting",
        "seed": seed,
        "sampler": SAMPLER,
        "generator": {
            "path": GENERATOR_RELATIVE,
            "sha256": sha256_file(current_script),
        },
        "prior_inputs": {
            "roster_path": prior["roster_path"],
            "roster_sha256": prior["roster_sha256"],
            "scenario_root": prior["scenario_root"],
            "legacy_start_count": 10,
            "diagnostic_count": 2,
            "scenario_sources": prior_records,
            "base_scenario_id": prior["template_id"],
            "base_scenario_sha256": prior["template_sha256"],
        },
        "dimensions": {
            "fresh_scenarios": 450,
            "legacy_regressions": 10,
            "prior_diagnostics_copied": 2,
            "families": list(FAMILIES),
            "train_groups": 80,
            "dev_groups": 10,
            "panel_groups": 40,
            "scenarios_per_group_by_split": {"train": 5, "dev": 1, "panel": 1},
            "independent_dev_origins": 10,
            "independent_panel_origins": 40,
            "train_rows_per_family": 80,
            "dev_rows_per_family": 2,
            "panel_rows_per_family": 8,
            "legacy_rows_per_family": 2,
            "train_batch_rows": TRAIN_BATCH_SIZE,
            "train_batches": 20,
            "train_rows_per_family_per_batch": 4,
            "physics_hz": PHYSICS_HZ,
            "controller_hz": MOTION_HZ,
            "mission_limit_s": MISSION_LIMIT_S,
            "flat_heightfield": True,
            "landing_on_pad_only": True,
            "route_free": True,
        },
        "generation_contract": {
            "origin_group": (
                "Training groups share one source/target pad layout and contain one row from "
                "each family. Each development and panel group contains one retained row only; "
                "there are ten development parents and forty independent panel parents."
            ),
            "coordinates": (
                "Scenario origin coordinates are target-relative state and cargo/fuel values; "
                "world pad centers vary by origin group and are checked separately."
            ),
            "training_order": (
                "Twenty fixed 20-row batches; each batch contains four complete origin groups "
                "and a SHA-256-keyed shuffle with exactly four rows per family."
            ),
            "split_isolation": (
                "No group ID or retained scenario origin is shared across train, dev, and panel. "
                "Training may share a pad-layout parent across its five family rows; dev and "
                "panel rows each have distinct parent routes."
            ),
            "pad_start": (
                "Upright zero-velocity starts place the vehicle touchdown base exactly at the "
                "source pad surface; source_pad_id is explicit in scenario metadata."
            ),
            "airborne_start": (
                "All airborne families have positive target-relative foot clearance; modest "
                "attitude and angular-rate variation is included."
            ),
            "horizontal_motion": (
                "Every airborne family has balanced positive and negative initial horizontal "
                "velocity signs within each split. Pad-to-target direction is also balanced."
            ),
            "create_only": True,
        },
        "family_ranges": FAMILY_RANGES,
        "cargo_choices_kg": list(CARGO_CHOICES_KG),
        "intentional_panel_pad_cargo_interpolation": panel_pad_interpolations,
        "minimum_group_gaps": {
            "origin_state": group_gap_report,
            "pad_center_pair": pad_gap_report,
            "origin_state_scale": {
                "target_delta_x_m": 600.0,
                "foot_clearance_m": 450.0,
                "vx_mps": 20.0,
                "vy_mps": 20.0,
                "attitude_rad": 0.16,
                "angular_rate_radps": 0.03,
                "cargo_kg": 4_500.0,
                "fuel_kg": 6_300.0,
                "signed_pad_separation_m": 600.0,
            },
            "minimum_cross_split_origin_state": MIN_CROSS_SPLIT_ORIGIN_GAP,
            "minimum_pad_center_pair_m": MIN_GROUP_PAIR_GAP_M,
        },
        "overlap_checks": {
            "cross_split_origin_signatures": _fresh_cross_split_overlap_report(groups),
            "cross_split_group_ids": group_id_overlap_count,
            "prior_exact_or_mirror_origin_overlaps": prior_overlap_count,
            "dev_and_panel_nearby_or_mirror_groups_rejected_below_threshold": True,
            "all_fresh_scenario_ids_unique": True,
            "train_batches_balanced": True,
            "train_batches_shuffled": True,
        },
        "prior_neighborhood_comparison": _neighborhood_report(prior_rows_by_family, fresh_rows_by_family),
        "manifests": manifest_records,
        "scenario_files": all_scenario_records,
    }
    generated_files["inputs/verification.json"] = json_bytes(verification)
    return generated_files, verification


def generate(prior_roster_path: Path, prior_scenarios_root: Path, study_root: Path, seed: int = SEED) -> dict[str, Any]:
    study_root = study_root.resolve()
    generated_files, verification = _prepare(prior_roster_path, prior_scenarios_root, study_root, seed)
    collisions = [
        str(study_root / relative)
        for relative in generated_files
        if (study_root / relative).exists() or (study_root / relative).is_symlink()
    ]
    if collisions:
        raise FileExistsError("create-only destination already exists: " + ", ".join(collisions[:8]))
    for relative, data in generated_files.items():
        write_new(study_root / relative, data)
    return verification


def verify(prior_roster_path: Path, prior_scenarios_root: Path, study_root: Path, seed: int | None = None) -> dict[str, Any]:
    study_root = study_root.resolve(strict=True)
    verification_path = study_root / "inputs/verification.json"
    _, stored = _read_regular_json(verification_path)
    if stored.get("schema") != "mixed-motion-input-verification-v1":
        raise ValueError("unsupported mixed-motion input verification schema")
    stored_seed = int(stored.get("seed", -1))
    if seed is not None and seed != stored_seed:
        raise ValueError("explicit seed differs from frozen verification seed")
    generated_files, expected = _prepare(
        prior_roster_path,
        prior_scenarios_root,
        study_root,
        stored_seed if seed is None else seed,
    )
    if json_bytes(stored) != json_bytes(expected):
        raise ValueError("verification metadata differs from regenerated expected input contract")
    for relative, expected_bytes in generated_files.items():
        path = study_root / relative
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"missing or non-regular frozen input: {path}")
        actual = path.read_bytes()
        if actual != expected_bytes:
            raise ValueError(f"frozen input differs from deterministic generation: {relative}")
    return stored


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("generate", "verify"):
        child = sub.add_parser(command)
        child.add_argument("--prior-roster", type=Path, required=True)
        child.add_argument("--prior-scenarios", type=Path, required=True)
        child.add_argument("--study-root", type=Path, required=True)
        child.add_argument("--seed", type=int, default=None if command == "verify" else SEED)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "generate":
        result = generate(args.prior_roster, args.prior_scenarios, args.study_root, args.seed)
    else:
        result = verify(args.prior_roster, args.prior_scenarios, args.study_root, args.seed)
    print(json.dumps({
        "status": result["status"],
        "seed": result["seed"],
        "dimensions": result["dimensions"],
        "generator_sha256": result["generator"]["sha256"],
        "manifest_hashes": {key: row["sha256"] for key, row in result["manifests"].items()},
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
