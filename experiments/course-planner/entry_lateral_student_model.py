"""Fit a horizontal velocity request to demonstrated actions in the flat lander game."""

import itertools
from bisect import bisect_left
from collections import defaultdict
from fractions import Fraction
from math import fsum, isfinite

SCHEMA = "entry-lateral-student-model-v1"
FEATURES = ("absolute_pad_offset_m", "targetward_vx_mps", "vy_mps", "foot_clearance_m")
DEPTH = 3
HOST_LIMIT_MPS = 65.0


def finite(value):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError(f"expected a finite measurement, got {value!r}")
    return float(value)


def request_x(value):
    value = finite(value)
    if abs(value) > HOST_LIMIT_MPS:
        raise ValueError("horizontal action exceeds host request bounds")
    return value


def features(observation):
    dx = finite(observation["target_dx_m"])
    direction = (dx > 0) - (dx < 0)
    velocity = observation["velocity_mps"]
    return direction, (
        abs(dx),
        direction * finite(velocity["x"]),
        finite(velocity["y"]),
        finite(observation["touchdown_clearance_m"]),
    )


def samples(examples):
    seen = set()
    for row in examples:
        obs, tick, case_id = row["observation"], row["tick"], row["case_id"]
        if (
            not isinstance(case_id, str)
            or not case_id
            or type(tick) is not int
            or tick < 0
            or tick % 60
            or tick != obs["physics_step"]
            or (case_id, tick) in seen
        ):
            raise ValueError("invalid or duplicate case/tick in teacher examples")
        seen.add((case_id, tick))
        direction, values = features(obs)
        if values[2] >= 0 or values[3] <= 60:
            raise ValueError("training example outside the eligible descending region")
        actor_x, emitted_x = request_x(row["actor_x"]), request_x(row["emitted_x"])
        used_script = row["used_script"]
        if type(used_script) is not bool or (not used_script and actor_x != emitted_x):
            raise ValueError("inconsistent teacher branch or fallback action")
        if used_script and not direction and emitted_x:
            raise ValueError(
                "nonzero demonstrated powered x at zero offset violates reflection"
            )
        yield row, direction, values, actor_x, emitted_x, used_script


def branch_tree(rows, weights, depth=0):
    # Integer class weights give each class the same total weight at the root.
    powered = sum(label for _, label in rows)
    full = ((len(rows) - powered) * weights[False], powered * weights[True])
    default = {"use_curve": full[1] >= full[0]}
    if depth == DEPTH or 0 in full:
        return default

    def impurity(fallback, curve):
        return Fraction(2 * fallback * curve, fallback + curve)

    best_loss = impurity(*full)
    best = None
    for column in range(len(FEATURES)):
        ordered = sorted(rows, key=lambda r: r[0][column])
        left = [0, 0]
        for (values, label), (next_values, _) in itertools.pairwise(ordered):
            left[label] += weights[label]
            lo, hi = values[column], next_values[column]
            if lo == hi:
                continue
            loss = impurity(*left) + impurity(full[0] - left[0], full[1] - left[1])
            if loss < best_loss:
                threshold = lo / 2 + hi / 2
                best_loss = loss
                best = (column, threshold if threshold < hi else lo)
    if best is None:
        return default
    column, threshold = best
    low = [r for r in rows if r[0][column] <= threshold]
    high = [r for r in rows if r[0][column] > threshold]
    return {
        "feature": FEATURES[column],
        "threshold": threshold,
        "low": branch_tree(low, weights, depth + 1),
        "high": branch_tree(high, weights, depth + 1),
    }


def fit(examples):
    branch_rows = []
    knots = defaultdict(list)
    knots[0.0].append(0.0)
    for _, direction, values, _, emitted_x, used_script in samples(examples):
        branch_rows.append((values, used_script))
        if used_script:
            knots[values[0]].append(direction * emitted_x)
    powered = sum(label for _, label in branch_rows)
    fallback = len(branch_rows) - powered
    if not (powered and fallback and len(knots) > 1):
        raise ValueError(
            "both teacher branches and a nonzero powered offset are required"
        )
    offsets = sorted(knots)
    return {
        "schema": SCHEMA,
        "features": list(FEATURES),
        "max_depth": DEPTH,
        "tree": branch_tree(branch_rows, {False: powered, True: fallback}),
        "offsets_m": offsets,
        "targetward_requests_mps": [
            fsum(sorted(knots[x])) / len(knots[x]) for x in offsets
        ],
    }


def decision(model, observation, actor_x):
    if model["schema"] != SCHEMA or model["features"] != list(FEATURES):
        raise ValueError("unexpected horizontal student model")
    actor_x = request_x(actor_x)
    direction, values = features(observation)
    node = model["tree"]
    while "use_curve" not in node:
        feature = FEATURES.index(node["feature"])
        node = node["low"] if values[feature] <= node["threshold"] else node["high"]
    if not node["use_curve"]:
        return False, actor_x
    offset = values[0]
    offsets, targets = model["offsets_m"], model["targetward_requests_mps"]
    i = bisect_left(offsets, offset)
    if i == len(offsets):
        target = targets[-1]
    elif offset == offsets[i] or i == 0:
        target = targets[i]
    else:
        fraction = (offset - offsets[i - 1]) / (offsets[i] - offsets[i - 1])
        target = targets[i - 1] + fraction * (targets[i] - targets[i - 1])
    return True, request_x(direction * target)


def predict(model, observation, actor_x):
    return decision(model, observation, actor_x)[1]


def error_summary(errors):
    return {
        "count": len(errors),
        "mean_absolute_error_mps": fsum(errors) / len(errors) if errors else None,
        "max_absolute_error_mps": max(errors, default=None),
    }


def diagnostics(examples, model):
    groups = defaultdict(list)
    for row, _, _, actor_x, emitted_x, used_script in samples(examples):
        used_curve, prediction = decision(model, row["observation"], actor_x)
        measure = (used_script, used_curve, abs(prediction - emitted_x), row["block"])
        groups["all"].append(measure)
        groups["/".join(row[k] for k in ("family", "distance", "motion"))].append(
            measure
        )

    def summarize(measures):
        by_branch, confusion, blocks = {}, {}, {}
        for branch, name in ((False, "fallback"), (True, "powered")):
            actual = [r for r in measures if r[0] == branch]
            by_branch[name] = error_summary([r[2] for r in actual])
            blocks[name] = len({r[3] for r in actual})
            confusion[name] = {
                k: sum(r[1] == prediction for r in actual)
                for prediction, k in ((False, "actor_x"), (True, "curve"))
            }
        return {
            **error_summary([r[2] for r in measures]),
            "by_teacher_branch": by_branch,
            "backgrounds_by_teacher_branch": blocks,
            "confusion": confusion,
        }

    total = summarize(groups.pop("all", []))
    return {
        "overall": total,
        "by_cell": {k: summarize(v) for k, v in sorted(groups.items())},
    }
