"""Fit one tick-zero flight request from paired outcomes for all four actions."""

from functools import lru_cache
from math import fsum, isfinite
from statistics import quantiles


ACTIONS = ("direct", "lateral", "time", "combined")
FEATURES = (
    "abs_vx_mps",
    "sink_mps",
    "height_above_target_m",
    "directional_coast_miss_m",
    "time_to_cross_s",
)
MIN_LEAF_ORIGINS = 12
SCHEMA = "course-request-policy-tree-v1"
TIE_EPSILON = 1e-12


def safe(row, action):
    """Whether the outcome preserved the paired direct-landing requirements."""
    if action not in ACTIONS:
        raise ValueError(f"unknown course request {action!r}")
    baseline = row["outcomes"]["direct"]
    trial = row["outcomes"][action]
    if action == "direct" or not baseline["landed"]:
        return True
    return (
        trial["landed"]
        and trial["fuel_kg"] <= 1.10 * baseline["fuel_kg"] + 1e-8
        and trial["overshoot_edge_m"] <= baseline["overshoot_edge_m"] + 25.0 + 1e-8
        and trial["reverse_travel_m"] <= baseline["reverse_travel_m"] + 25.0 + 1e-8
    )


def material(row, action):
    """Count a physically applied correction with a material paired benefit."""
    if not safe(row, action) or action == "direct":
        return False
    baseline = row["outcomes"]["direct"]
    trial = row["outcomes"][action]
    if not trial["applied"] or not trial["landed"]:
        return False
    if not baseline["landed"]:
        return True
    fuel_saved = baseline["fuel_kg"] - trial["fuel_kg"]
    overshoot_saved = baseline["overshoot_edge_m"] - trial["overshoot_edge_m"]
    return (
        fuel_saved >= max(25.0, 0.05 * baseline["fuel_kg"])
        or overshoot_saved >= max(50.0, 0.15 * baseline["overshoot_edge_m"])
    )


def _clip(value):
    return max(-1.0, min(1.0, value))


def utility(row, action):
    """Paired benefit, bounded per original, minus request and preview costs."""
    admissible = safe(row, action)
    if action == "direct":
        return 0.0
    baseline = row["outcomes"]["direct"]
    trial = row["outcomes"][action]
    count = trial["preview_count"]
    if type(count) is not int or count < 0:
        raise ValueError("preview_count must be a nonnegative integer")
    cost = 0.05 + 0.01 * count
    if not admissible:
        return -3.0 - cost
    if not trial["applied"] or not trial["landed"]:
        return -cost
    if not baseline["landed"]:
        return 2.0 - cost
    fuel = (baseline["fuel_kg"] - trial["fuel_kg"]) / max(0.10 * baseline["fuel_kg"], 25.0)
    overshoot = (baseline["overshoot_edge_m"] - trial["overshoot_edge_m"]) / max(
        0.25 * baseline["overshoot_edge_m"], 100.0
    )
    return 0.6 * _clip(fuel) + 0.4 * _clip(overshoot) - cost


def _features(values):
    if len(values) != len(FEATURES) or not all(
        isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)
        for value in values
    ):
        raise ValueError("course policy requires five finite tick-zero physical features")
    return tuple(values)


def _preferred(means, eligible):
    # Preserve the declared action order when fit scores tie numerically.
    best = max(means[a] for a in eligible)
    return next(a for a in eligible if best - means[a] <= TIE_EPSILON)


def fit(rows, max_depth=2):
    """Maximize total fit utility over trees using global fit quartiles."""
    if type(max_depth) is not int or max_depth not in (0, 1, 2):
        raise ValueError("max_depth must be 0, 1 or 2")
    rows = sorted(rows, key=lambda row: row["origin"])
    if len(rows) < MIN_LEAF_ORIGINS:
        raise ValueError(f"at least {MIN_LEAF_ORIGINS} fit origins are required")
    if len({row["origin"] for row in rows}) != len(rows):
        raise ValueError("fit origins must be unique")
    x = [_features(row["features"]) for row in rows]
    scores = [[utility(row, action) for action in ACTIONS] for row in rows]
    allowed = [[safe(row, action) for action in ACTIONS] for row in rows]
    if not all(isfinite(value) for values in scores for value in values):
        raise ValueError("fit utility must be finite")
    cutpoints = [
        sorted(set(quantiles(column, n=4, method="inclusive"))) for column in zip(*x)
    ]

    @lru_cache(maxsize=None)
    def solve(indices, depth):
        n = len(indices)
        totals = {a: fsum(scores[i][j] for i in indices) for j, a in enumerate(ACTIONS)}
        means = {a: total / n for a, total in totals.items()}
        eligible = [a for j, a in enumerate(ACTIONS) if all(allowed[i][j] for i in indices)]
        chosen = _preferred(means, eligible)
        best = totals[chosen]
        splits = 0
        tree = {"origins": n, "mean_utilities": means, "eligible_actions": eligible}
        if depth == 0 or n < 2 * MIN_LEAF_ORIGINS:
            return best, splits, tree
        for feature, cuts in enumerate(cutpoints):
            for cut in cuts:
                left = tuple(i for i in indices if x[i][feature] <= cut)
                if not MIN_LEAF_ORIGINS <= len(left) <= n - MIN_LEAF_ORIGINS:
                    continue
                right = tuple(i for i in indices if x[i][feature] > cut)
                left_score, left_count, left_tree = solve(left, depth - 1)
                right_score, right_count, right_tree = solve(right, depth - 1)
                score = left_score + right_score
                count = 1 + left_count + right_count
                if score > best + TIE_EPSILON or (
                    abs(score - best) <= TIE_EPSILON and count < splits
                ):
                    best = score
                    splits = count
                    tree = {
                        "origins": n,
                        "feature": feature,
                        "cut": cut,
                        "left": left_tree,
                        "right": right_tree,
                    }
        return best, splits, tree

    _, _, tree = solve(tuple(range(len(rows))), max_depth)
    return {
        "schema": SCHEMA,
        "features": list(FEATURES),
        "actions": list(ACTIONS),
        "min_leaf_origins": MIN_LEAF_ORIGINS,
        "max_depth": max_depth,
        "cutpoints": cutpoints,
        "tree": tree,
    }


def choose(model, features, threshold=0.0):
    """Return a single request using only the five supplied entry measurements."""
    if (
        model["schema"] != SCHEMA
        or tuple(model["features"]) != FEATURES
        or tuple(model["actions"]) != ACTIONS
    ):
        raise ValueError("incompatible course-planner model")
    if not isfinite(threshold) or threshold < 0.0:
        raise ValueError("abstention threshold must be finite and nonnegative")
    x = _features(features)
    node = model["tree"]
    while "feature" in node:
        node = node["left"] if x[node["feature"]] <= node["cut"] else node["right"]
    means = node["mean_utilities"]
    chosen = _preferred(means, node["eligible_actions"])
    if means[chosen] - means["direct"] <= threshold:
        return "direct"
    return chosen
