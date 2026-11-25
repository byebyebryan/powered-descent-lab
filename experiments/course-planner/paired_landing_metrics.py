"""Score paired, already-recorded transfer outcomes without running flights.

``score_pairs`` trusts each row's ``verified_landing`` flag; it does not
establish mission success, integrity, replay, provenance, or native verification.
The candidate and baseline must contain exactly one entry for each expected
route. Physical means and per-route deltas use only routes where both entries
are verified landings.

The returned dictionary has three top-level outcome fields:

* ``candidate`` and ``baseline``: verified/failed counts, paired gains and
  losses, both-failed count, shared denominator, and all-routes reliability.
* ``comparison``: paired means, inclusive margin flags, route deltas, and the
  worst per-route delta for each metric. Fuel's worst kg and relative-percent
  deltas are reported separately. A missing full comparison is marked with
  ``available=False`` and cannot pass.
* ``passed``: true only when the candidate lands every expected route and the
  full paired metric comparison meets all three margins.

``route_deltas`` follows ``expected_routes`` order. Tied worst routes are
listed lexically, with ``route`` naming the first lexical route for a stable
single-route summary.
"""

from collections.abc import Sequence
from decimal import Decimal
from math import fsum, isfinite

from landing_objective import FUEL_MAX_KG, FLIGHT_TIME_MAX_S, GATE_MARGINS


_METRICS = ("fuel_kg", "time_s", "abs_center_m")
_METRIC_LIMITS = {
    "fuel_kg": FUEL_MAX_KG,
    "time_s": FLIGHT_TIME_MAX_S,
}


def _routes(expected_routes):
    if isinstance(expected_routes, (str, bytes, bytearray)) or not isinstance(
        expected_routes, Sequence
    ):
        raise ValueError("expected_routes must be a sequence of unique route strings")

    routes = tuple(expected_routes)
    if not routes:
        raise ValueError("expected_routes must contain at least one route")
    if any(not isinstance(route, str) or not route for route in routes):
        raise ValueError("each expected route must be a nonempty string")
    if len(set(routes)) != len(routes):
        raise ValueError("expected_routes must not contain duplicate routes")
    return routes


def _outcomes(value, label, routes):
    if type(value) is not dict:
        raise ValueError(f"{label} must be a plain dict keyed by expected routes")
    if any(not isinstance(route, str) or not route for route in value):
        raise ValueError(f"{label} keys must be nonempty route strings")

    expected = set(routes)
    actual = set(value)
    missing = [route for route in routes if route not in actual]
    unexpected = sorted(actual - expected)
    if missing or unexpected:
        details = []
        if missing:
            details.append(f"missing routes: {missing!r}")
        if unexpected:
            details.append(f"unexpected routes: {unexpected!r}")
        raise ValueError(f"{label} must cover the exact expected route set ({'; '.join(details)})")

    validated = {}
    for route in routes:
        entry = value[route]
        if type(entry) is not dict:
            raise ValueError(f"{label}[{route!r}] must be a plain dict")
        if "verified_landing" not in entry or type(entry["verified_landing"]) is not bool:
            raise ValueError(f"{label}[{route!r}].verified_landing must be a bool")

        verified = entry["verified_landing"]
        metrics = None
        if verified:
            metrics = {}
            for metric in _METRICS:
                if metric not in entry:
                    raise ValueError(f"{label}[{route!r}] is missing {metric!r}")
                raw = entry[metric]
                if not isinstance(raw, (int, float)) or isinstance(raw, bool):
                    raise ValueError(f"{label}[{route!r}].{metric} must be a finite number")
                try:
                    metric_value = float(raw)
                except OverflowError as exc:
                    raise ValueError(
                        f"{label}[{route!r}].{metric} must be a finite number"
                    ) from exc
                if not isfinite(metric_value) or metric_value < 0.0:
                    raise ValueError(
                        f"{label}[{route!r}].{metric} must be finite and nonnegative"
                    )
                limit = _METRIC_LIMITS.get(metric)
                if limit is not None and metric_value > limit:
                    raise ValueError(
                        f"{label}[{route!r}].{metric} must not exceed {limit:g}"
                    )
                metrics[metric] = metric_value
        validated[route] = {"verified_landing": verified, "metrics": metrics}
    return validated


def _mean(values):
    if not values:
        return None
    # Divide before summing to keep the mean within the input values' range.
    return fsum(value / len(values) for value in values)


def _percent_delta(candidate, reference):
    if reference <= 0.0:
        return None
    exact = (
        (Decimal(str(candidate)) - Decimal(str(reference)))
        / Decimal(str(reference))
        * Decimal(100)
    )
    result = float(exact)
    return result if isfinite(result) else None


def _worst_delta(route_deltas, metric, delta_name, result_name):
    eligible = [
        item for item in route_deltas if item[metric][delta_name] is not None
    ]
    if not eligible:
        return None
    worst = max(item[metric][delta_name] for item in eligible)
    tied = sorted(
        item["route"] for item in eligible if item[metric][delta_name] == worst
    )
    return {result_name: worst, "route": tied[0], "tied_routes": tied}


def score_pairs(expected_routes, candidate, baseline):
    """Return reliability counts and paired physical metrics for two arms.

    ``expected_routes`` is a nonempty sequence of unique, nonempty route
    strings. ``candidate`` and ``baseline`` are plain dictionaries keyed by
    exactly those routes. Each value must be a plain dict with a boolean
    ``verified_landing`` field. Verified rows must also provide finite,
    nonnegative ``fuel_kg``, ``time_s``, and ``abs_center_m``. Fuel and time
    are bounded by the objective's 6,300 kg and 90 s flight limits. Metrics on
    failed rows are not consumed and may be omitted.

    ``gains`` and ``losses`` are relative to the opposing arm: for candidate,
    a gain is a candidate landing where baseline failed, and a loss is the
    inverse. ``shared_denominator`` is the number of paired verified landings.

    The margin comparison is inclusive: mean fuel change must be at most +5%,
    mean time delta at most +1 s, and mean absolute center-error delta at most
    +0.25 m. Fuel change is the percentage change in paired mean fuel against
    baseline mean fuel. If there are no paired verified landings or the
    baseline paired mean fuel is zero, or its percent change cannot be
    represented as a finite float, the full metric comparison is marked
    unavailable and both comparison and overall pass flags are false.
    """
    routes = _routes(expected_routes)
    candidate_rows = _outcomes(candidate, "candidate", routes)
    baseline_rows = _outcomes(baseline, "baseline", routes)

    candidate_only = []
    baseline_only = []
    both_failed = []
    shared = []
    for route in routes:
        candidate_row = candidate_rows[route]
        baseline_row = baseline_rows[route]
        candidate_verified = candidate_row["verified_landing"]
        baseline_verified = baseline_row["verified_landing"]
        if candidate_verified and baseline_verified:
            shared.append(route)
        elif candidate_verified:
            candidate_only.append(route)
        elif baseline_verified:
            baseline_only.append(route)
        else:
            both_failed.append(route)

    expected_count = len(routes)
    shared_count = len(shared)

    def arm_counts(*, candidate_arm):
        verified_count = len(shared) + (len(candidate_only) if candidate_arm else len(baseline_only))
        gains = len(candidate_only) if candidate_arm else len(baseline_only)
        losses = len(baseline_only) if candidate_arm else len(candidate_only)
        return {
            "expected_count": expected_count,
            "verified_count": verified_count,
            "failed_count": expected_count - verified_count,
            "gains": gains,
            "losses": losses,
            "both_failed": len(both_failed),
            "shared_denominator": shared_count,
            "reliability_pass": verified_count == expected_count,
        }

    route_deltas = []
    for route in shared:
        candidate_metrics = candidate_rows[route]["metrics"]
        baseline_metrics = baseline_rows[route]["metrics"]
        fuel_delta = candidate_metrics["fuel_kg"] - baseline_metrics["fuel_kg"]
        base_fuel = baseline_metrics["fuel_kg"]
        route_deltas.append(
            {
                "route": route,
                "fuel_kg": {
                    "candidate": candidate_metrics["fuel_kg"],
                    "baseline": base_fuel,
                    "delta_kg": fuel_delta,
                    "change_percent": _percent_delta(
                        candidate_metrics["fuel_kg"], base_fuel
                    ),
                },
                "time_s": {
                    "candidate": candidate_metrics["time_s"],
                    "baseline": baseline_metrics["time_s"],
                    "delta": candidate_metrics["time_s"] - baseline_metrics["time_s"],
                },
                "abs_center_m": {
                    "candidate": candidate_metrics["abs_center_m"],
                    "baseline": baseline_metrics["abs_center_m"],
                    "delta": candidate_metrics["abs_center_m"] - baseline_metrics["abs_center_m"],
                },
            }
        )

    paired_means = {
        metric: {
            arm: _mean(
                [rows[route]["metrics"][metric] for route in shared]
            )
            for arm, rows in (
                ("candidate", candidate_rows),
                ("baseline", baseline_rows),
            )
        }
        for metric in _METRICS
    }
    fuel_candidate_mean = paired_means["fuel_kg"]["candidate"]
    fuel_baseline_mean = paired_means["fuel_kg"]["baseline"]
    time_candidate_mean = paired_means["time_s"]["candidate"]
    time_baseline_mean = paired_means["time_s"]["baseline"]
    center_candidate_mean = paired_means["abs_center_m"]["candidate"]
    center_baseline_mean = paired_means["abs_center_m"]["baseline"]

    has_shared = shared_count > 0
    positive_reference_fuel = has_shared and fuel_baseline_mean > 0.0
    fuel_change_percent = (
        _percent_delta(fuel_candidate_mean, fuel_baseline_mean)
        if positive_reference_fuel
        else None
    )
    available = bool(positive_reference_fuel and fuel_change_percent is not None)
    if not has_shared:
        status = "no_shared_verified_routes"
        time_delta_s = None
        center_delta_m = None
        fuel_margin_pass = None
        time_margin_pass = None
        center_margin_pass = None
    else:
        status = "available" if positive_reference_fuel else "zero_reference_fuel"
        if positive_reference_fuel and fuel_change_percent is None:
            status = "unrepresentable_fuel_change"
        time_delta_s = time_candidate_mean - time_baseline_mean
        center_delta_m = center_candidate_mean - center_baseline_mean
        fuel_margin_pass = (
            fuel_change_percent <= GATE_MARGINS["max_mean_extra_fuel_fraction"] * 100.0
            if fuel_change_percent is not None
            else None
        )
        time_margin_pass = (
            time_delta_s <= GATE_MARGINS["max_mean_extra_flight_time_s"]
        )
        center_margin_pass = (
            center_delta_m <= GATE_MARGINS["max_mean_extra_touchdown_error_m"]
        )

    comparison_pass = bool(
        available and fuel_margin_pass and time_margin_pass and center_margin_pass
    )
    comparison = {
        "status": status,
        "available": available,
        "shared_denominator": shared_count,
        "mean_candidate_fuel_kg": fuel_candidate_mean,
        "mean_baseline_fuel_kg": fuel_baseline_mean,
        "mean_fuel_change_percent": fuel_change_percent,
        "mean_candidate_time_s": time_candidate_mean,
        "mean_baseline_time_s": time_baseline_mean,
        "mean_time_delta_s": time_delta_s,
        "mean_candidate_abs_center_m": center_candidate_mean,
        "mean_baseline_abs_center_m": center_baseline_mean,
        "mean_abs_center_delta_m": center_delta_m,
        "fuel_margin_pass": fuel_margin_pass,
        "time_margin_pass": time_margin_pass,
        "abs_center_margin_pass": center_margin_pass,
        "route_deltas": route_deltas,
        "worst_regressions": {
            "fuel_kg": _worst_delta(
                route_deltas, "fuel_kg", "delta_kg", "delta_kg"
            ),
            "fuel_percent": _worst_delta(
                route_deltas, "fuel_kg", "change_percent", "delta_percent"
            ),
            "time_s": _worst_delta(route_deltas, "time_s", "delta", "delta_s"),
            "abs_center_m": _worst_delta(
                route_deltas, "abs_center_m", "delta", "delta_m"
            ),
        },
        "passed": comparison_pass,
    }

    candidate_counts = arm_counts(candidate_arm=True)
    baseline_counts = arm_counts(candidate_arm=False)
    reliability_pass = candidate_counts["reliability_pass"]
    return {
        "expected_count": expected_count,
        "candidate": candidate_counts,
        "baseline": baseline_counts,
        "paired_counts": {
            "shared_verified": shared_count,
            "shared_verified_routes": shared,
            "candidate_only_verified": len(candidate_only),
            "candidate_only_routes": candidate_only,
            "baseline_only_verified": len(baseline_only),
            "baseline_only_routes": baseline_only,
            "both_failed": len(both_failed),
            "both_failed_routes": both_failed,
        },
        "comparison": comparison,
        "reliability_pass": reliability_pass,
        "comparison_pass": comparison_pass,
        "passed": bool(reliability_pass and comparison_pass),
    }
