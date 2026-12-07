"""Score the sealed flat-game entry crossover on already flown, proof-checked tapes."""

from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256
from itertools import product
import json
from math import comb, isfinite, lcm, sqrt
from pathlib import Path

from entry_approach_policy import FUEL_UNITS, choose

ACTIONS = ("14", "20")
REFERENCES = ("common_stock", "ordinary")
POLICIES = (*ACTIONS, "frozen_stump", "family_schedule")
FAMILIES = ("apex", "descending")
CELLS = tuple(product(("near", "far"), ("toward", "away")))
FROZEN = {"feature": "abs_offset_m", "threshold": 140.52100000000002,
          "below": "20", "above": "14"}
METRICS = ("fuel_used_kg", "time_s", "absolute_center_error_m")
FUEL_FRACTION, TIME_BAND, CENTER_BAND = Fraction(1, 20), 1, Fraction(1, 4)
SOFT_MARGIN, PRACTICAL_MARGIN = Fraction(1, 10), Fraction(1, 2)


def require(test, message):
    if not test:
        raise ValueError(message)


def exact(number):
    require(type(number) in (int, float) and isfinite(number), f"invalid measurement {number!r}")
    return Fraction(str(number))


def landed(row, action):
    return row["arms"][action]["verified_target_landing"]


def metrics(row, action):
    run = row["arms"][action]
    return tuple(exact(run[key]) for key in METRICS)


def validate(rows, selector):
    require(selector == FROZEN, "prior selector differs from the frozen offset stump")
    require(len(rows) == 64 and len({r["id"] for r in rows}) == 64, "expected 64 unique starts")
    groups = defaultdict(list)
    for r in rows:
        require(r["family"] in FAMILIES and r["half"] in ("A", "B"), f"bad family/half on {r['id']}")
        require(set(r["arms"]) == set(ACTIONS + REFERENCES), f"bad arm matrix on {r['id']}")
        groups[r["family"], r["block"]].append(r)
        for action, run in r["arms"].items():
            flag = run["verified_target_landing"]
            physical_landing = (run["physical"], run["mission"], run["end_reason"]) == (
                "landed_on_target", "success", "touchdown_on_target")
            require(type(flag) is bool and flag == physical_landing,
                    f"inconsistent landing tuple on {r['id']}/{action}")
            if flag:
                require(run["center_error_basis"] == "touchdown_center_offset_m",
                        f"missing touchdown placement on {r['id']}/{action}")
                fuel, time, error = metrics(r, action)
                require(fuel > 0 and time >= 0 and error >= 0, f"bad landed metrics on {r['id']}/{action}")
        initial = r["initial_features"]
        offset, speed = exact(initial["abs_offset_m"]), exact(initial["targetward_speed_mps"])
        bounds = {"apex": {"near": (110, 125), "far": (145, 158)},
                  "descending": {"near": (15, 30), "far": (50, 65)}}
        lo, hi = bounds[r["family"]][r["distance"]]
        require(lo - 1e-9 <= float(offset) <= hi + 1e-9, f"offset outside bin on {r['id']}")
        lo, hi = {"low": (4, 6), "high": (8, 10)}[r["speed_band"]]
        require(lo <= abs(speed) <= hi and (speed > 0) == (r["motion"] == "toward"),
                f"velocity inconsistent with cell on {r['id']}")
    require(len(groups) == 16, "expected sixteen distinct family/background pairs")
    balance = Counter()
    for (family, block), members in groups.items():
        require(len(members) == 4 and {(r["distance"], r["motion"]) for r in members} == set(CELLS),
                f"incomplete quartet on {family}/{block}")
        labels = {(r["half"], r["side"], r["speed_band"]) for r in members}
        require(len(labels) == 1, f"changing background labels on {family}/{block}")
        half, side, speed_band = labels.pop()
        balance[family, half, side, speed_band] += 1
    expected = product(FAMILIES, ("A", "B"), ("east", "west"), ("low", "high"))
    require(balance == Counter(expected), "unbalanced background allocation")


def paired_records(rows, candidates, references):
    records = []
    for row in rows:
        ident = row["id"]
        candidate, ref = candidates[ident], references[ident]
        cl, rl = landed(row, candidate), landed(row, ref)
        if cl and rl:
            ca, st = metrics(row, candidate), metrics(row, ref)
            values = (ca[0] - st[0], st[0], ca[1] - st[1], ca[2] - st[2])
        else:
            values = None
        records.append((ident, row["block"], cl, rl, values))
    return records


def paired_summary(records):
    shared = [p for *_, p in records if p is not None]
    wins = [i for i, _, ca, st, _ in records if ca and not st]
    losses = [i for i, _, ca, st, _ in records if st and not ca]
    out = {
        "n": len(records), "backgrounds": len({r[1] for r in records}),
        "candidate_landings": sum(r[2] for r in records), "reference_landings": sum(r[3] for r in records),
        "shared": len(shared), "wins": len(wins), "losses": len(losses), "win_ids": wins, "loss_ids": losses,
        "fuel_pct": None, "fuel_kg": None, "time_s": None, "center_m": None, "within": None,
    }
    if shared:
        dfuel, ref_fuel, dtime, dcenter = map(sum, zip(*shared))
        n = len(shared)
        out.update(fuel_pct=float(100 * dfuel / ref_fuel), fuel_kg=float(dfuel / n),
                   time_s=float(dtime / n), center_m=float(dcenter / n),
                   within={"fuel": dfuel <= FUEL_FRACTION * ref_fuel,
                           "time": dtime <= TIME_BAND * n, "center": dcenter <= CENTER_BAND * n})
    bands = bool(shared) and all(out["within"].values())
    return {**out, "passes": not losses and bands, "passes_net_count": len(wins) >= len(losses) and bands}


def block_sensitivity(records):
    blocks = sorted({r[1] for r in records})
    omit = {b: paired_summary([r for r in records if r[1] != b]) for b in blocks}
    bounds = {}
    for metric in ("fuel_pct", "time_s", "center_m"):
        observed = [v[metric] for v in omit.values() if v[metric] is not None]
        bounds[metric] = [min(observed), max(observed)] if observed else None
    exposed = {r[1] for r in records if r[3]}
    affected = {r[1] for r in records if r[3] and not r[2]}
    interval = None
    if exposed:
        n, z = len(exposed), 1.959963984540054
        p = len(affected) / n
        den = 1 + z**2 / n
        mid = (p + z**2 / (2 * n)) / den
        half = z * sqrt(p * (1 - p) / n + z**2 / (4 * n**2)) / den
        interval = [max(0.0, mid - half), min(1.0, mid + half)]
    return {"leave_one_background_out_range": bounds,
            "backgrounds_losing_a_reference_landing": len(affected),
            "backgrounds_with_reference_landing": len(exposed),
            "background_loss_fraction_wilson95": interval,
            "omissions_passing": [b for b, v in omit.items() if v["passes"]]}


def action_signs(records):
    """Two-sided exact sign summaries, counting each independent background once."""
    by_block = defaultdict(list)
    for _, b, _, _, values in records:
        if values is not None:
            by_block[b].append(values)
    stats = {}
    for idx, name in ((0, "fuel_kg"), (2, "time_s"), (3, "center_m")):
        deltas = [sum(v[idx] for v in group) for group in by_block.values()]
        up, down = sum(d > 0 for d in deltas), sum(d < 0 for d in deltas)
        n = up + down
        p = min(1, 2 * sum(comb(n, k) for k in range(min(up, down) + 1)) / 2 ** n) if n else None
        stats[name] = {"above_zero": up, "below_zero": down, "tie": len(deltas) - n,
                       "no_shared": len({r[1] for r in records}) - len(deltas), "two_sided_p": p}
    return stats


def constant(rows, arm):
    return {r["id"]: arm for r in rows}


def comparisons(rows, policies):
    by_ref = {}
    for ref in REFERENCES:
        by_ref[ref] = {}
        for name in POLICIES:
            records = paired_records(rows, policies[name], constant(rows, ref))
            by_ref[ref][name] = {**paired_summary(records), **block_sensitivity(records)}
    contrasts = {}
    for first, second in (("20", "14"), ("frozen_stump", "family_schedule"), ("common_stock", "ordinary")):
        records = paired_records(rows, policies[first], policies[second])
        contrasts[f"{first}_vs_{second}"] = {**paired_summary(records), **block_sensitivity(records)}
        if (first, second) == ("20", "14"):
            contrasts["20_vs_14"]["background_signs"] = action_signs(records)
    return {"comparisons": by_ref, "contrasts": contrasts}


def crossed_contrasts(rows):
    """Differences of within-start 20-minus-14 effects, matched on one background."""
    blocks = defaultdict(dict)
    for r in rows:
        blocks[r["block"]][r["distance"], r["motion"]] = r
    factors = {}
    for d in ("near", "far"):
        factors[f"away_minus_toward_at_{d}"] = [(1, (d, "away")), (-1, (d, "toward"))]
    for m in ("toward", "away"):
        factors[f"far_minus_near_when_{m}"] = [(1, ("far", m)), (-1, ("near", m))]
    factors["far_minus_near_in_away_minus_toward"] = [
        (1, ("far", "away")), (-1, ("far", "toward")), (-1, ("near", "away")), (1, ("near", "toward"))]
    result = {}
    for name, terms in factors.items():
        outcomes = []
        deltas = {}
        for block, cells in blocks.items():
            outcomes.append(sum(w * (int(landed(cells[c], "20")) - int(landed(cells[c], "14"))) for w, c in terms))
            if all(landed(cells[c], a) for _, c in terms for a in ACTIONS):
                total = [Fraction(0)] * 3
                for w, c in terms:
                    slow, fast = metrics(cells[c], "14"), metrics(cells[c], "20")
                    for j in range(3):
                        total[j] += w * (fast[j] - slow[j])
                deltas[block] = total
        result[name] = {"mean_verified_landing_contrast": sum(outcomes) / len(outcomes),
                        "backgrounds_for_landing_contrast": len(outcomes),
                        "complete_landing_backgrounds": sorted(deltas),
                        "mean_paired_differences": {
                            m: float(sum(v[j] for v in deltas.values()) / len(deltas)) if deltas else None
                            for j, m in enumerate(("fuel_kg", "time_s", "center_m"))}}
    return result


def residuals(row, action, ref):
    """Nonpositive sums across all retained reference landers meet all three bands."""
    fuel, time, center = metrics(row, action)
    old_fuel, old_time, old_center = metrics(row, ref)
    return fuel - (1 + FUEL_FRACTION) * old_fuel, time - old_time - TIME_BAND, center - old_center - CENTER_BAND


def soft_cost(row, action):
    fuel, time, center = metrics(row, action)
    return fuel / FUEL_UNITS[row["family"]] + time + center / CENTER_BAND


def event(row):
    return {"id": row["id"], "block": row["block"], "half": row["half"],
            "distance": row["distance"], "motion": row["motion"]}


def opportunity(rows, ref):
    witnesses = {a: [] for a in ACTIONS}
    secondary = {a: [] for a in ACTIONS}
    savings = {a: [] for a in ACTIONS}
    for row in rows:
        landers = [a for a in ACTIONS if landed(row, a)]
        if landed(row, ref):
            within = [a for a in landers if all(x <= 0 for x in residuals(row, a, ref))]
            if len(within) == 1:
                witnesses[within[0]].append({**event(row), "kind": "sole_within_all_bands"})
            if len(within) == 2:
                diff = soft_cost(row, "20") - soft_cost(row, "14")
                a = "14" if diff >= 0 else "20"
                if abs(diff) >= SOFT_MARGIN:
                    secondary[a].append({**event(row), "saving": float(abs(diff))})
                    if abs(diff) >= PRACTICAL_MARGIN:
                        savings[a].append(row["id"])
        elif len(landers) == 1:
            witnesses[landers[0]].append({**event(row), "kind": "sole_rescue_of_reference_miss"})
    actions = {}
    for a in ACTIONS:
        blocks = sorted({w["block"] for w in witnesses[a]})
        halves = sorted({w["half"] for w in witnesses[a]})
        actions[a] = {"witnesses": witnesses[a], "background_ids": blocks, "halves": halves,
                      "qualifies": len(blocks) >= 3 and halves == ["A", "B"],
                      "both_competent_soft_wins": secondary[a], "soft_wins_at_least_0_5": savings[a]}
    return {"actions": actions, "both_actions_replicated": all(v["qualifies"] for v in actions.values())}


def half_sums(differences):
    sums = [(0, 0, 0, 0)]
    for i, (x, y, z) in enumerate(differences):
        sums += [(a + x, b + y, c + z, mask | (1 << i)) for a, b, c, mask in sums]
    return sums


def feasible_mask(base, differences):
    """Exact three-dimensional dominance search over binary subset sums."""
    middle = len(differences) // 2
    left, right = half_sums(differences[:middle]), sorted(half_sums(differences[middle:]))
    limits = sorted((-base[0] - x, -base[1] - y, -base[2] - z, mask) for x, y, z, mask in left)
    # Sweep fuel. A Fenwick prefix minimum answers "any eligible right point
    # with time <= limit and center <= limit?" and preserves a witness mask.
    times = sorted({r[1] for r in right})
    tree = [None] * (len(times) + 1)
    pos = 0
    for x_limit, y_limit, z_limit, left_mask in limits:
        while pos < len(right) and right[pos][0] <= x_limit:
            _, y, z, mask = right[pos]
            i = bisect_left(times, y) + 1
            candidate = (z, mask)
            while i < len(tree):
                if tree[i] is None or candidate < tree[i]:
                    tree[i] = candidate
                i += i & -i
            pos += 1
        i = bisect_right(times, y_limit)
        while i:
            if tree[i] is not None and tree[i][0] <= z_limit:
                return left_mask | (tree[i][1] << middle)
            i -= i & -i
    return None


def exact_assignment(options):
    """Return a joint witness or an exact certificate of exhaustion for <=32 choices."""
    require(len(options) <= 32, "joint search exceeds the sealed per-family capacity")
    scales = [lcm(*(v[j].denominator for choices in options for _, v in choices)) for j in range(3)]
    base = [0, 0, 0]
    variable, diffs, actions = [], [], []
    for i, choices in enumerate(options):
        action, first = choices[0]
        actions.append(action)
        first = tuple(int(n * s) for n, s in zip(first, scales))
        for j, n in enumerate(first):
            base[j] += n
        if len(choices) == 2:
            second = choices[1][1]
            diff = tuple(int(n * s) - old for n, s, old in zip(second, scales, first))
            if any(diff):
                variable.append(i)
                diffs.append(diff)
    mask = feasible_mask(base, diffs)
    if mask is None:
        return None
    for bit, i in enumerate(variable):
        if mask & (1 << bit):
            actions[i] = options[i][1][0]
    return actions


def oracle(rows, ref):
    stock = [r for r in rows if landed(r, ref)]
    blocked = [r["id"] for r in stock if not any(landed(r, a) for a in ACTIONS)]
    result = {"reference_landings": len(stock), "uncoverable_ids": blocked,
              "zero_reference_loss_possible": not blocked, "minimum_placement": None,
              "independent_minima": None, "failed_independent_bounds": None,
              "joint_status": "unassessable", "joint_method": None, "assignment": None}
    if blocked:
        return {**result, "joint_status": "infeasible", "joint_method": "uncoverable_reference_landing"}
    if not stock:
        return {**result, "joint_method": "empty_reference_denominator"}
    opts = [[(a, residuals(r, a, ref)) for a in ACTIONS if landed(r, a)] for r in stock]
    # A deterministic completion on reference misses maximizes verified landings.
    completion = {r["id"]: next((a for a in ACTIONS if landed(r, a)), "14") for r in rows}
    min_center = [min(o, key=lambda item: item[1][2])[0] for o in opts]
    def witness(choices):
        assignment = {**completion, **{r["id"]: a for r, a in zip(stock, choices, strict=True)}}
        paired = paired_summary(paired_records(rows, assignment, constant(rows, ref)))
        return {"choices": assignment, "comparison": paired}
    placement = witness(min_center)
    result["minimum_placement"] = placement
    lower = [sum(min(v[j] for _, v in o) for o in opts) for j in range(3)]
    ref_fuel = sum(metrics(r, ref)[0] for r in stock)
    result["independent_minima"] = {
        "fuel_pct": float(100 * (lower[0] / ref_fuel + FUEL_FRACTION)),
        "time_s": float(lower[1] / len(stock) + TIME_BAND),
        "center_m": float(lower[2] / len(stock) + CENTER_BAND)}
    result["failed_independent_bounds"] = [name for name, v in zip(("fuel", "time", "center"), lower) if v > 0]
    if placement["comparison"]["passes"]:
        return {**result, "joint_status": "feasible", "joint_method": "minimum_placement_witness",
                "assignment": placement}
    if result["failed_independent_bounds"]:
        return {**result, "joint_status": "infeasible", "joint_method": "independent_lower_bound"}
    choices = exact_assignment(opts)
    if choices is None:
        return {**result, "joint_status": "infeasible", "joint_method": "exhaustive_binary_dominance"}
    joint = witness(choices)
    require(joint["comparison"]["passes"], "joint witness failed exact paired readback")
    return {**result, "joint_status": "feasible", "joint_method": "exact_binary_dominance_witness",
            "assignment": joint}


def analyze(results, frozen_selector):
    rows = sorted(results, key=lambda r: (r["family"], r["block"], r["distance"], r["motion"], r["id"]))
    validate(rows, frozen_selector)
    policies = {arm: constant(rows, arm) for arm in ACTIONS + REFERENCES}
    policies["frozen_stump"] = {r["id"]: choose(frozen_selector, r["initial_features"]) for r in rows}
    policies["family_schedule"] = {r["id"]: "14" if r["family"] == "apex" else "20" for r in rows}
    families = {}
    for family in FAMILIES:
        group = [r for r in rows if r["family"] == family]
        stats = comparisons(group, policies)
        stats["crossed_20_minus_14_contrasts"] = crossed_contrasts(group)
        stats["cells"] = {}
        for distance, motion in CELLS:
            cell = [r for r in group if (r["distance"], r["motion"]) == (distance, motion)]
            stats["cells"][f"{distance}_{motion}"] = comparisons(cell, policies)
        stats["oracle"] = {ref: oracle(group, ref) for ref in REFERENCES}
        stats["opportunity"] = {ref: opportunity(group, ref) for ref in REFERENCES}
        stats["simple_competence"] = {}
        for ref in REFERENCES:
            actions = [a for a in ACTIONS if stats["comparisons"][ref][a]["passes"]]
            stats["simple_competence"][ref] = {"competent_constants": actions,
                        "family_schedule_passes": stats["comparisons"][ref]["family_schedule"]["passes"]}
            opp = stats["opportunity"][ref]
            opp["screen_passes"] = stats["oracle"][ref]["joint_status"] == "feasible" and opp["both_actions_replicated"]
        families[family] = stats
    return {
        "schema": "entry-crossed-analysis-v1",
        "design": {
            "primary_reference": "common_stock", "secondary_reference": "ordinary",
            "frozen_selector": frozen_selector, "fuel_pct_band": 5, "time_s_band": TIME_BAND,
            "center_m_band": float(CENTER_BAND), "min_witness_backgrounds_per_action": 3,
            "witness_coverage": "both A and B for each action within each family",
            "selection_fit": False, "decimal_arithmetic": "exact ratios of JSON measurements as parsed by Python",
            "uncertainty": "Eight independent backgrounds per family, four crossed variants each. "
                "Omission ranges describe sample sensitivity. The 95% Wilson interval for the fraction "
                "of reference-landing backgrounds with any loss is descriptive under a hypothetical "
                "common background risk. Exact two-sided sign diagnostics assume "
                "independent equiprobable signs under the null, exclude ties, and have no multiplicity "
                "adjustment. No fleet reliability or generalization interval is estimated.",
            "proof_basis": "Runner validated each saved capture. Analysis reads its physical, mission, "
                "end reason, verified landing and touchdown placement fields.",
        },
        "roster": {"starts": len(rows), "backgrounds": 16, "flown_arms_per_start": 4},
        "selections": {name: policies[name] for name in ("frozen_stump", "family_schedule")},
        "families": families,
    }


def read_input(path):
    data = path.read_bytes()
    return json.loads(data), {"path": str(path.resolve()), "sha256": sha256(data).hexdigest()}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("flights", type=Path)
    parser.add_argument("prior_decision", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    flights, flights_receipt = read_input(args.flights)
    prior, prior_receipt = read_input(args.prior_decision)
    result = analyze(flights["results"], prior["selector"])
    result["inputs"] = {"flights": flights_receipt, "prior_decision": prior_receipt}
    payload = json.dumps(result, indent=2, allow_nan=False) + "\n"
    with args.output.open("x", encoding="utf-8") as handle:
        handle.write(payload)


if __name__ == "__main__":
    main()
