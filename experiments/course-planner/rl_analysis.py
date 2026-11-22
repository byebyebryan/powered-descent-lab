"""Summarize a frozen PPO pilot against paired baselines and shifted families.

The declared ``primary`` strategy alone drives the transfer verdict. Other
strategies, including other RL seeds, are reported as diagnostics. Outcomes are
consumed as supplied: this module does not establish native replay, integrity,
or any other proof status.
"""

from collections import Counter
from math import fsum, isfinite

from learner import ACTIONS, material, safe, utility


# These literal margins are part of the predeclared transfer protocol.
MARGINS = {
    "min_shared_landings": 1,
    "max_lost_baseline_landings": 0,
    "max_mean_extra_fuel_fraction": 0.05,
    "max_mean_added_overshoot_m": 25.0,
    "max_mean_added_reverse_m": 25.0,
    "material_fuel_reduction_fraction": 0.05,
    "material_overshoot_reduction_m": 50.0,
    "material_max_other_mean_increase": 0.0,
    "material_min_net_landing_gain": 1,
}

_LANDING_METRICS = ("fuel_kg", "overshoot_edge_m", "reverse_travel_m")
_REQUIRED_OUTCOME_FIELDS = (
    "landed",
    "fuel_kg",
    "overshoot_edge_m",
    "reverse_travel_m",
    "applied",
    "preview_count",
    "work",
)


def _finite_number(value, label):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    return float(value)


def _mean(values):
    values = list(values)
    return fsum(values) / len(values) if values else None


def _mean_landing_metrics(outcomes):
    landed = [outcome for outcome in outcomes if outcome["landed"]]
    return {
        "count": len(landed),
        "fuel_kg": _mean(outcome["fuel_kg"] for outcome in landed),
        "overshoot_edge_m": _mean(outcome["overshoot_edge_m"] for outcome in landed),
        "reverse_travel_m": _mean(outcome["reverse_travel_m"] for outcome in landed),
    }


def _validate(rows, primary, baselines, shifted_families):
    if not isinstance(primary, str) or not primary:
        raise ValueError("primary must be a nonempty strategy name")
    if isinstance(baselines, (str, bytes)):
        raise ValueError("baselines must be an ordered iterable of strategy names")
    baselines = list(baselines)
    if any(not isinstance(name, str) or not name for name in baselines):
        raise ValueError("baseline names must be nonempty strings")
    if not baselines:
        raise ValueError("at least one baseline must be declared")
    if len(set(baselines)) != len(baselines):
        raise ValueError("baseline names must be unique")
    if primary in baselines:
        raise ValueError("primary cannot also be a baseline")

    if isinstance(shifted_families, (str, bytes)):
        raise ValueError("shifted_families must be an ordered iterable of family names")
    shifted_families = list(shifted_families)
    if any(not isinstance(name, str) or not name for name in shifted_families):
        raise ValueError("shifted family names must be nonempty strings")
    if len(set(shifted_families)) != len(shifted_families):
        raise ValueError("shifted family names must be unique")
    if "all" in shifted_families:
        raise ValueError("'all' is reserved for the aggregate group")

    strategy_order = None
    seen_origins = set()
    row_families = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"row {index} must be a mapping")
        origin = row.get("origin")
        family = row.get("family")
        if not isinstance(origin, str) or not origin:
            raise ValueError(f"row {index} needs a nonempty origin")
        if origin in seen_origins:
            raise ValueError(f"duplicate origin {origin!r}")
        seen_origins.add(origin)
        if not isinstance(family, str) or not family or family == "all":
            raise ValueError(f"row {origin!r} needs a family other than reserved 'all'")
        if family not in row_families:
            row_families.append(family)

        outcomes = row.get("outcomes")
        selected = row.get("selected")
        if not isinstance(outcomes, dict) or "direct" not in outcomes:
            raise ValueError(f"row {origin!r} needs outcome mappings including 'direct'")
        if not isinstance(selected, dict):
            raise ValueError(f"row {origin!r} needs a selected strategy mapping")
        strategy_names = list(selected)
        if any(not isinstance(name, str) or not name for name in strategy_names):
            raise ValueError(f"row {origin!r} has an invalid strategy name")
        if strategy_order is None:
            strategy_order = strategy_names
        elif set(strategy_names) != set(strategy_order):
            raise ValueError("every row must select the same strategy set")
        if primary not in selected or any(name not in selected for name in baselines):
            raise ValueError(f"row {origin!r} is missing the primary or a declared baseline")

        for action, outcome in outcomes.items():
            if not isinstance(action, str) or not isinstance(outcome, dict):
                raise ValueError(f"row {origin!r} has an invalid outcome mapping")
            missing = [field for field in _REQUIRED_OUTCOME_FIELDS if field not in outcome]
            if missing:
                raise ValueError(f"outcome {action!r} for {origin!r} is missing {missing}")
            if type(outcome["landed"]) is not bool or type(outcome["applied"]) is not bool:
                raise ValueError(f"outcome {action!r} for {origin!r} needs boolean landing/applied flags")
            for field in _LANDING_METRICS:
                number = _finite_number(outcome[field], f"{origin}.{action}.{field}")
                if field == "fuel_kg" and number < 0.0:
                    raise ValueError(f"{origin}.{action}.fuel_kg cannot be negative")
            for field in ("preview_count", "work"):
                value = outcome[field]
                if type(value) is not int or value < 0:
                    raise ValueError(f"{origin}.{action}.{field} must be a nonnegative integer")

        for strategy, action in selected.items():
            if not isinstance(action, str) or action not in outcomes:
                raise ValueError(f"strategy {strategy!r} for {origin!r} selects a missing outcome")
            if action not in ACTIONS:
                raise ValueError(f"strategy {strategy!r} selects unsupported learner action {action!r}")

    for name in (primary, *baselines):
        if strategy_order is not None and name not in strategy_order:
            raise ValueError(f"declared strategy {name!r} is absent from rows")
    if strategy_order is None:
        strategy_order = list(dict.fromkeys((primary, *baselines)))
    return strategy_order, row_families, shifted_families


def _strategy_summary(rows, strategy):
    actions = [row["selected"][strategy] for row in rows]
    outcomes = [row["outcomes"][action] for row, action in zip(rows, actions, strict=True)]
    means = _mean_landing_metrics(outcomes)
    utilities = [utility(row, action) for row, action in zip(rows, actions, strict=True)]
    requested = Counter(actions)
    return {
        "origins": len(rows),
        "landed_count": means["count"],
        "landed_rate": means["count"] / len(rows) if rows else None,
        "applied_count": sum(outcome["applied"] for outcome in outcomes),
        "material_count": sum(
            material(row, action) for row, action in zip(rows, actions, strict=True)
        ),
        "unsafe_count_vs_direct": sum(
            not safe(row, action) for row, action in zip(rows, actions, strict=True)
        ),
        "landing_means": {key: means[key] for key in _LANDING_METRICS},
        "mean_utility": _mean(utilities),
        "requested_actions": {action: requested[action] for action in sorted(requested)},
        "preview_count": {
            "total": sum(outcome["preview_count"] for outcome in outcomes),
            "mean": _mean(outcome["preview_count"] for outcome in outcomes),
        },
        "work": {
            "total": sum(outcome["work"] for outcome in outcomes),
            "mean": _mean(outcome["work"] for outcome in outcomes),
        },
    }


def _contrast(rows, primary, baseline):
    primary_actions = [row["selected"][primary] for row in rows]
    baseline_actions = [row["selected"][baseline] for row in rows]
    primary_outcomes = [
        row["outcomes"][action] for row, action in zip(rows, primary_actions, strict=True)
    ]
    baseline_outcomes = [
        row["outcomes"][action] for row, action in zip(rows, baseline_actions, strict=True)
    ]
    primary_landed = sum(outcome["landed"] for outcome in primary_outcomes)
    baseline_landed = sum(outcome["landed"] for outcome in baseline_outcomes)
    shared = [
        (left, right)
        for left, right in zip(primary_outcomes, baseline_outcomes, strict=True)
        if left["landed"] and right["landed"]
    ]
    primary_shared_means = {
        key: _mean(left[key] for left, _ in shared) for key in _LANDING_METRICS
    }
    baseline_shared_means = {
        key: _mean(right[key] for _, right in shared) for key in _LANDING_METRICS
    }
    mean_deltas = {
        key: _mean(left[key] - right[key] for left, right in shared)
        for key in _LANDING_METRICS
    }
    lost = sum(
        right["landed"] and not left["landed"]
        for left, right in zip(primary_outcomes, baseline_outcomes, strict=True)
    )
    gained = sum(
        left["landed"] and not right["landed"]
        for left, right in zip(primary_outcomes, baseline_outcomes, strict=True)
    )
    fuel_limit = (
        baseline_shared_means["fuel_kg"] * MARGINS["max_mean_extra_fuel_fraction"]
        if shared
        else None
    )
    criteria = {
        "no_baseline_landing_losses": lost <= MARGINS["max_lost_baseline_landings"],
        "shared_landings_exist": len(shared) >= MARGINS["min_shared_landings"],
        "mean_extra_fuel_within_margin": bool(
            shared and mean_deltas["fuel_kg"] <= fuel_limit
        ),
        "mean_added_overshoot_within_margin": bool(
            shared
            and mean_deltas["overshoot_edge_m"]
            <= MARGINS["max_mean_added_overshoot_m"]
        ),
        "mean_added_reverse_within_margin": bool(
            shared
            and mean_deltas["reverse_travel_m"]
            <= MARGINS["max_mean_added_reverse_m"]
        ),
    }
    comparable = all(criteria.values())
    utility_deltas = [
        utility(row, primary_action) - utility(row, baseline_action)
        for row, primary_action, baseline_action in zip(
            rows, primary_actions, baseline_actions, strict=True
        )
    ]
    return {
        "primary": primary,
        "baseline": baseline,
        "origins": len(rows),
        "primary_landed_count": primary_landed,
        "baseline_landed_count": baseline_landed,
        "landed_count_delta": primary_landed - baseline_landed,
        "landed_rate_delta": (
            (primary_landed - baseline_landed) / len(rows) if rows else None
        ),
        "lost_baseline_landings": lost,
        "gained_landings": gained,
        "shared_landings": {
            "count": len(shared),
            "primary_mean": primary_shared_means,
            "baseline_mean": baseline_shared_means,
            "primary_minus_baseline_mean": mean_deltas,
        },
        "mean_utility_delta": _mean(utility_deltas),
        "applied_count_delta": sum(outcome["applied"] for outcome in primary_outcomes)
        - sum(outcome["applied"] for outcome in baseline_outcomes),
        "material_count_delta": sum(
            material(row, action) for row, action in zip(rows, primary_actions, strict=True)
        )
        - sum(
            material(row, action) for row, action in zip(rows, baseline_actions, strict=True)
        ),
        "comparability": {
            "comparable": comparable,
            "criteria": criteria,
            "fuel_limit_kg": fuel_limit,
            "margins": dict(MARGINS),
        },
    }


def _family_material_advantage(contrasts, strongest_baselines):
    if not strongest_baselines:
        return {
            "beats_all_strong_baselines": False,
            "baseline_checks": {},
            "reason": "no_strong_baselines_declared",
        }

    checks = {}
    for baseline in strongest_baselines:
        contrast = contrasts[baseline]
        means = contrast["shared_landings"]
        deltas = means["primary_minus_baseline_mean"]
        base_fuel = means["baseline_mean"]["fuel_kg"]
        fuel_case = bool(
            means["count"] >= MARGINS["min_shared_landings"]
            and base_fuel is not None
            and base_fuel > 0.0
            and deltas["fuel_kg"]
            <= -MARGINS["material_fuel_reduction_fraction"] * base_fuel
            and deltas["overshoot_edge_m"]
            <= MARGINS["material_max_other_mean_increase"]
        )
        overshoot_case = bool(
            means["count"] >= MARGINS["min_shared_landings"]
            and deltas["overshoot_edge_m"]
            <= -MARGINS["material_overshoot_reduction_m"]
            and deltas["fuel_kg"] <= MARGINS["material_max_other_mean_increase"]
        )
        landing_gain_case = bool(
            contrast["landed_count_delta"] >= MARGINS["material_min_net_landing_gain"]
            and means["count"] >= MARGINS["min_shared_landings"]
            and all(delta <= 0.0 for delta in deltas.values())
        )
        checks[baseline] = {
            "fuel_reduction_without_overshoot_increase": fuel_case,
            "overshoot_reduction_without_fuel_increase": overshoot_case,
            "net_landing_gain_without_mean_quality_regression": landing_gain_case,
            "passes": fuel_case or overshoot_case or landing_gain_case,
        }
    return {
        "beats_all_strong_baselines": all(item["passes"] for item in checks.values()),
        "baseline_checks": checks,
        "reason": None,
    }


def analyze(rows, *, primary, baselines, shifted_families):
    """Return finite JSON-compatible summaries and the predeclared shift verdict.

    Comparability uses paired primary-minus-baseline landing metrics over cases
    where both strategies landed. A comparison passes only when it has at least
    one shared landing, loses no baseline landing, and its paired mean extra fuel
    is at most five percent of baseline mean fuel while mean added overshoot and
    reverse travel are each at most 25 m.

    A material family advantage additionally requires comparability across every
    declared shifted-family/baseline pair. In one family, the primary must then
    beat each baseline after ``baselines[0]`` with either at least five percent
    less paired mean fuel and no mean overshoot increase, at least 50 m less mean
    overshoot and no mean fuel increase, or more total landings with no increase
    in paired mean fuel, overshoot, or reverse travel. Utility is reported only
    as a diagnostic and does not enter either verdict.
    """
    rows = list(rows)
    if isinstance(baselines, (str, bytes)):
        raise ValueError("baselines must be an ordered iterable of strategy names")
    if isinstance(shifted_families, (str, bytes)):
        raise ValueError("shifted_families must be an ordered iterable of family names")
    baselines = list(baselines)
    shifted_families = list(shifted_families)
    strategy_order, row_families, shifted_families = _validate(
        rows, primary, baselines, shifted_families
    )
    groups = {"all": rows}
    family_order = list(row_families)
    for family in shifted_families:
        if family not in family_order:
            family_order.append(family)
    for family in family_order:
        groups[family] = [row for row in rows if row["family"] == family]

    grouped = {}
    for group, group_rows in groups.items():
        strategies = {
            strategy: _strategy_summary(group_rows, strategy) for strategy in strategy_order
        }
        contrasts = {
            baseline: _contrast(group_rows, primary, baseline) for baseline in baselines
        }
        grouped[group] = {
            "origins": len(group_rows),
            "strategies": strategies,
            "contrasts": contrasts,
        }

    shifted_comparisons = {
        family: {
            baseline: grouped[family]["contrasts"][baseline]["comparability"]
            for baseline in baselines
        }
        for family in shifted_families
    }
    comparable_all = bool(shifted_families) and all(
        comparison["comparable"]
        for family in shifted_comparisons.values()
        for comparison in family.values()
    )
    strongest_baselines = baselines[1:]
    family_advantages = {
        family: _family_material_advantage(
            grouped[family]["contrasts"], strongest_baselines
        )
        for family in shifted_families
    }
    material_families = [
        family
        for family in shifted_families
        if comparable_all and family_advantages[family]["beats_all_strong_baselines"]
    ]
    if not shifted_families:
        status = "no-shift-families"
    elif not comparable_all:
        status = "not-comparable-across-all-shifts"
    elif material_families:
        status = "material-transfer-advantage"
    else:
        status = "comparable-across-shifts-no-material-advantage"

    return {
        "primary": primary,
        "baselines": baselines,
        "diagnostic_strategies": [
            strategy for strategy in strategy_order if strategy != primary and strategy not in baselines
        ],
        "shifted_families": shifted_families,
        "groups": grouped,
        "verdict": {
            "status": status,
            "comparable_all_shifts": comparable_all,
            "material_transfer_advantage": bool(material_families),
            "material_transfer_families": material_families,
            "shifted_comparisons": shifted_comparisons,
            "family_material_checks": family_advantages,
            "strongest_baselines": strongest_baselines,
        },
        "margins": dict(MARGINS),
        "evidence_scope": {
            "source": "outcome rows supplied to analyze",
            "proof_assessment": "not_assessed",
            "landing_flags": "comparisons consume supplied landed booleans; this function does not verify replay or integrity proof",
        },
    }
