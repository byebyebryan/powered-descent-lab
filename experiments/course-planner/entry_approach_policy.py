"""Score and fit the sealed terminal approach target menu."""

from collections import Counter
from math import isclose
from statistics import mean

MENU = ("identity", "14", "8", "20")
FEATURES = (
    "clearance_m", "abs_offset_m", "targetward_speed_mps", "downward_speed_mps", "mass_kg",
)
FUEL_UNITS = {"apex": 40, "descending": 30, "contact": 20}
TIME_UNIT = 1
ERROR_UNIT = 0.25
MIN_LEAF = 6
ORACLE_MARGIN = 0.1
ORACLE_WINS_PER_ACTION = 3
MIN_SAVING = 0.5
MIN_RESCUES = 2
MIN_FRESH_CONTRIBUTORS = 4
COST_TOLERANCE = 1e-10
MIN_FOOT_CLEARANCE = 60


def features(obs):
    offset = obs["target_dx_m"]
    vx = obs["velocity_mps"]["x"]
    return dict(zip(FEATURES, (
        obs["touchdown_clearance_m"], abs(offset),
        vx if offset > 0 else -vx if offset < 0 else 0.0,
        -obs["velocity_mps"]["y"], obs["mass_kg"],
    ), strict=True))


def choose(policy, initial):
    if "feature" not in policy:
        return policy["action"]
    return policy["below"] if initial[policy["feature"]] <= policy["threshold"] else policy["above"]


def cost(family, run):
    if not run["verified_target_landing"]:
        return None
    return (
        run["fuel_used_kg"] / FUEL_UNITS[family]
        + run["time_s"] / TIME_UNIT
        + run["absolute_center_error_m"] / ERROR_UNIT
    )


def regrets(parent):
    scores = {action: cost(parent["family"], parent["arms"][action]) for action in MENU}
    landed = [score for score in scores.values() if score is not None]
    if not landed:
        return {action: (1, 0.0) for action in MENU}
    best = min(landed)
    failed = max(landed) - best + 1
    return {
        action: (1, failed) if score is None else (0, score - best)
        for action, score in scores.items()
    }


def objective(parents, policy):
    selected = [regrets(row)[choose(policy, row["initial_features"])] for row in parents]
    return sum(miss for miss, _ in selected), mean(regret for _, regret in selected)


def improves(score, incumbent):
    return score[0] < incumbent[0] or (
        score[0] == incumbent[0] and score[1] < incumbent[1]
        and not isclose(score[1], incumbent[1], rel_tol=0, abs_tol=COST_TOLERANCE)
    )


def oracle_opportunity(parents, fixed):
    wins = {action: [] for action in MENU}
    rescued = []
    savings = []
    for row in parents:
        ordered = sorted(
            (score, MENU.index(action), action)
            for action in MENU
            if (score := cost(row["family"], row["arms"][action])) is not None
        )
        if not ordered:
            continue
        best, _, action = ordered[0]
        if len(ordered) == 1 or ordered[1][0] - best >= ORACLE_MARGIN:
            wins[action].append(row["id"])
        fixed_score = cost(row["family"], row["arms"][fixed["action"]])
        if fixed_score is None:
            rescued.append(row["id"])
        else:
            savings.append(fixed_score - best)
    gain = mean(savings) if savings else None
    return {
        "clear_wins": wins, "rescued": rescued, "shared": len(savings),
        "mean_cost_saving": gain,
        "passes": (
            sum(len(ids) >= ORACLE_WINS_PER_ACTION for ids in wins.values()) >= 2
            and (len(rescued) >= MIN_RESCUES or (gain is not None and gain >= MIN_SAVING))
        ),
    }


def fit(parents):
    fixed = {"action": MENU[0]}
    score = objective(parents, fixed)
    for action in MENU[1:]:
        candidate = {"action": action}
        candidate_score = objective(parents, candidate)
        if improves(candidate_score, score):
            fixed, score = candidate, candidate_score
    opportunity = oracle_opportunity(parents, fixed)
    best, best_score = fixed, score
    evaluated = 0
    if opportunity["passes"]:
        by_parent = [(row["initial_features"], regrets(row)) for row in parents]
        for feature in FEATURES:
            values = sorted(initial[feature] for initial, _ in by_parent)
            for index in range(MIN_LEAF, len(values) - MIN_LEAF + 1):
                if values[index - 1] == values[index]:
                    continue
                threshold = (values[index - 1] + values[index]) / 2
                below, above = [], []
                for initial, menu in by_parent:
                    (below if initial[feature] <= threshold else above).append(menu)
                for first in MENU:
                    for second in MENU:
                        if first == second:
                            continue
                        candidate_score = (
                            sum(scores[first][0] for scores in below)
                            + sum(scores[second][0] for scores in above),
                            mean([scores[first][1] for scores in below]
                                 + [scores[second][1] for scores in above]),
                        )
                        evaluated += 1
                        if improves(candidate_score, best_score):
                            best_score = candidate_score
                            best = {"feature": feature, "threshold": threshold,
                                    "below": first, "above": second}
    return {
        "fixed": fixed, "fixed_objective": score, "oracle": opportunity,
        "selector": best if opportunity["passes"] else None,
        "selector_objective": best_score if opportunity["passes"] else None,
        "stumps_evaluated": evaluated,
    }


def split_score(parents, policy):
    if policy is None:
        return None
    return {
        "objective": objective(parents, policy),
        "choices": dict(Counter(choose(policy, row["initial_features"]) for row in parents)),
    }
