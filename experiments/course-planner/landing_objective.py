"""Absolute physical objective and paired comparison for frozen Poly/PPO runs.

``landed`` is consumed as the native-verified landing flag produced by the
executor. This module validates outcome shape and bounds; it does not establish
native replay or provenance itself.
"""

from collections.abc import Mapping
from math import fsum, isfinite


FUEL_MAX_KG = 6300.0
FLIGHT_TIME_MAX_S = 90.0
TOUCHDOWN_TOLERANCE_M = 0.25
FAILURE_REWARD = -3.0
REWARD_SCALE_KG = 3000.0
MATERIAL_SAVINGS_KG_EQUIVALENT = 10.0

# These are the physical outcome keys required to evaluate the objective.
METRICS = ("fuel_kg", "flight_time_s", "touchdown_error_m")

# Literal protocol values. Mean-delta limits are inclusive.
GATE_MARGINS = {
    "max_lost_baseline_landings": 0,
    "min_shared_landings": 1,
    "max_mean_extra_fuel_fraction": 0.05,
    "max_mean_extra_flight_time_s": 1.0,
    "max_mean_extra_touchdown_error_m": 0.25,
    "material_cost_savings_kg_equivalent": MATERIAL_SAVINGS_KG_EQUIVALENT,
}

REWARD_SPEC = {
    "version": "native-landing-cost-v1",
    "cost_kg": "fuel_kg + 10 * flight_time_s + 20 * max(0, touchdown_error_m - 0.25)",
    "success_reward": "1 - cost_kg / 3000",
    "failure_reward": FAILURE_REWARD,
    "fuel_max_kg": FUEL_MAX_KG,
    "flight_time_max_s": FLIGHT_TIME_MAX_S,
    "touchdown_tolerance_m": TOUCHDOWN_TOLERANCE_M,
    "touchdown_excess_weight_kg_per_m": 20.0,
    "requests_charged": False,
    "search_work_charged": False,
    "reward_clipped": False,
    "direct_relative_scoring": False,
}

_REQUIRED_FIELDS = (
    "landed",
    "fuel_kg",
    "flight_time_s",
    "touchdown_error_m",
    "overshoot_edge_m",
    "reverse_travel_m",
    "work",
    "requests",
    "applied",
)


def _finite_number(value, label):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    return float(value)


def _count(value, label):
    # ``applied`` is a bool in the one-decision executor and a count in the
    # sequential executor; accept both encodings while keeping requests/counts
    # integral and nonnegative.
    if type(value) is bool:
        value = int(value)
    if type(value) is not int or value < 0:
        raise ValueError(f"{label} must be a nonnegative integer or boolean count")
    return value


def _validated(outcome):
    if not isinstance(outcome, Mapping):
        raise ValueError("outcome must be a mapping")
    missing = [field for field in _REQUIRED_FIELDS if field not in outcome]
    if missing:
        raise ValueError(f"outcome is missing required fields: {', '.join(missing)}")

    landed = outcome["landed"]
    if type(landed) is not bool:
        raise ValueError("outcome landed must be a native-verified boolean")

    fuel = _finite_number(outcome["fuel_kg"], "outcome fuel_kg")
    if not 0.0 <= fuel <= FUEL_MAX_KG:
        raise ValueError(f"outcome fuel_kg must be between 0 and {FUEL_MAX_KG:g}")

    flight_time = _finite_number(outcome["flight_time_s"], "outcome flight_time_s")
    if not 0.0 <= flight_time <= FLIGHT_TIME_MAX_S:
        raise ValueError(
            f"outcome flight_time_s must be between 0 and {FLIGHT_TIME_MAX_S:g}"
        )

    touchdown_error = outcome["touchdown_error_m"]
    if landed:
        touchdown_error = _finite_number(touchdown_error, "outcome touchdown_error_m")
        if touchdown_error < 0.0:
            raise ValueError("outcome touchdown_error_m must be an absolute nonnegative distance")
    elif touchdown_error is not None:
        raise ValueError("failed outcomes must have touchdown_error_m=None")

    overshoot = _finite_number(outcome["overshoot_edge_m"], "outcome overshoot_edge_m")
    if overshoot < 0.0:
        raise ValueError("outcome overshoot_edge_m must be nonnegative")
    reverse_travel = _finite_number(outcome["reverse_travel_m"], "outcome reverse_travel_m")
    if reverse_travel < 0.0:
        raise ValueError("outcome reverse_travel_m must be nonnegative")
    work = _finite_number(outcome["work"], "outcome work")
    if work < 0.0:
        raise ValueError("outcome work must be nonnegative")

    requests = _count(outcome["requests"], "outcome requests")
    applied = _count(outcome["applied"], "outcome applied")
    if applied > requests:
        raise ValueError("outcome applied count cannot exceed requests")

    return {
        "landed": landed,
        "fuel_kg": fuel,
        "flight_time_s": flight_time,
        "touchdown_error_m": touchdown_error,
        "work": work,
        "requests": requests,
        "applied": applied,
    }


def _cost(validated):
    if not validated["landed"]:
        return None
    return (
        validated["fuel_kg"]
        + 10.0 * validated["flight_time_s"]
        + 20.0 * max(0.0, validated["touchdown_error_m"] - TOUCHDOWN_TOLERANCE_M)
    )


def cost_kg(outcome):
    """Return absolute physical cost in kg-equivalent, or ``None`` on failure."""
    return _cost(_validated(outcome))


def reward(outcome):
    """Score a native-verified outcome without request, search, or baseline charges."""
    validated = _validated(outcome)
    if not validated["landed"]:
        return FAILURE_REWARD
    return 1.0 - _cost(validated) / REWARD_SCALE_KG


def material_win(candidate, baseline):
    """Whether a same-origin, shared native landing saves at least 10 kg-equivalent.

    The caller supplies the same original exposure for both outcomes. Landing
    rescues are reported by ``comparison`` as regains; they have no comparable
    baseline cost and are not counted as material cost wins here.
    """
    candidate = _validated(candidate)
    baseline = _validated(baseline)
    if not candidate["landed"] or not baseline["landed"]:
        return False
    return _cost(baseline) - _cost(candidate) >= MATERIAL_SAVINGS_KG_EQUIVALENT


def _entry_outcome(entry, label):
    if entry is None:
        return None
    if not isinstance(entry, Mapping):
        raise ValueError(f"{label} strategy entry must be a mapping or missing")
    if "outcome" not in entry:
        raise ValueError(f"{label} strategy entry is missing its outcome")
    if entry["outcome"] is None:
        return None
    return _validated(entry["outcome"])


def _mean_delta(pairs, metric):
    deltas = [candidate[metric] - baseline[metric] for baseline, candidate in pairs]
    return fsum(deltas) / len(deltas) if deltas else None


def comparison(rows, strategy, baseline):
    """Summarize a candidate against its paired baseline outcomes.

    Means in ``mean_deltas`` use only rows where both strategies achieved a
    native-verified landing. ``mean_work_delta_matched`` also describes all
    rows with both outcomes, including failures. Missing outcomes remain
    explicit and prevent a margin pass.
    """
    if not isinstance(strategy, str) or not strategy:
        raise ValueError("strategy must be a nonempty name")
    if not isinstance(baseline, str) or not baseline:
        raise ValueError("baseline must be a nonempty name")
    if strategy == baseline:
        raise ValueError("strategy and baseline must differ")
    if isinstance(rows, (str, bytes, Mapping)):
        raise ValueError("rows must be an iterable of row mappings")
    try:
        rows = tuple(rows)
    except TypeError as exc:
        raise ValueError("rows must be an iterable of row mappings") from exc

    matched = []
    shared = []
    missed = 0
    regained = 0
    missing_candidate = 0
    missing_baseline = 0

    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise ValueError(f"row {index} must be a mapping")
        strategies = row.get("strategies")
        if not isinstance(strategies, Mapping):
            raise ValueError(f"row {index} needs a strategies mapping")
        candidate = _entry_outcome(strategies.get(strategy), f"{strategy!r}")
        base = _entry_outcome(strategies.get(baseline), f"{baseline!r}")
        missing_candidate += candidate is None
        missing_baseline += base is None
        if candidate is None or base is None:
            # A baseline landing with no candidate result is conservatively a
            # missed landing for the gate, while the missing count remains
            # visible so it is not mistaken for a native crash.
            missed += base is not None and base["landed"] and candidate is None
            continue
        matched.append((base, candidate))
        missed += base["landed"] and not candidate["landed"]
        regained += candidate["landed"] and not base["landed"]
        if candidate["landed"] and base["landed"]:
            shared.append((base, candidate))

    mean_deltas = {metric: _mean_delta(shared, metric) for metric in METRICS}
    # Cost is derived from the full paired outcome rather than stored in it.
    cost_deltas = [_cost(candidate) - _cost(base) for base, candidate in shared]
    mean_deltas["cost_kg"] = fsum(cost_deltas) / len(cost_deltas) if cost_deltas else None
    mean_deltas["work"] = _mean_delta(shared, "work")

    baseline_mean_fuel = (
        fsum(base["fuel_kg"] for base, _candidate in shared) / len(shared)
        if shared
        else None
    )
    fuel_limit = (
        GATE_MARGINS["max_mean_extra_fuel_fraction"] * baseline_mean_fuel
        if baseline_mean_fuel is not None
        else None
    )
    within_margins = (
        len(rows) > 0
        and len(matched) == len(rows)
        and len(shared) >= GATE_MARGINS["min_shared_landings"]
        and missed <= GATE_MARGINS["max_lost_baseline_landings"]
        and mean_deltas["fuel_kg"] <= fuel_limit
        and mean_deltas["flight_time_s"] <= GATE_MARGINS["max_mean_extra_flight_time_s"]
        and mean_deltas["touchdown_error_m"]
        <= GATE_MARGINS["max_mean_extra_touchdown_error_m"]
    )

    matched_work_deltas = [candidate["work"] - base["work"] for base, candidate in matched]
    return {
        "strategy": strategy,
        "baseline": baseline,
        "n": len(rows),
        "matched": len(matched),
        "missing": len(rows) - len(matched),
        "missing_candidate": missing_candidate,
        "missing_baseline": missing_baseline,
        "shared": len(shared),
        "missed": int(missed),
        "regained": int(regained),
        "mean_baseline_fuel_kg": baseline_mean_fuel,
        "mean_deltas": mean_deltas,
        "mean_work_delta_matched": (
            fsum(matched_work_deltas) / len(matched_work_deltas)
            if matched_work_deltas
            else None
        ),
        "within_margins": bool(within_margins),
    }
