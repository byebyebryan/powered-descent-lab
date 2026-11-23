"""Pure outcome summaries for the bounded airborne request-selection pass.

The ``landed`` field is the native-verified flag supplied by the runner. This
module summarizes paired outcomes; it does not inspect archives or establish
proof validity itself.
"""

from collections import defaultdict
from collections.abc import Mapping
from math import ceil, fsum, isfinite
from random import Random

from landing_objective import comparison, cost_kg


IMMEDIATE = ("direct", "time", "lateral", "combined")
DELAYED = tuple(f"{arm}-after-2" for arm in IMMEDIATE)
ALL_REQUESTS = IMMEDIATE + DELAYED
SEEDS = (419, 773, 947)
PPO_ARMS = tuple(f"{mode}-{seed}" for mode in ("sequential", "single") for seed in SEEDS)
PRIMARY = "sequential-419"

LANDING_FLOOR = 0.90
MATERIAL_SAVING_KG_EQUIVALENT = 10.0
ADAPTIVE_VALUE_KG_EQUIVALENT = 5.0
BOOTSTRAP_DRAWS = 5000
BOOTSTRAP_SEED = 419

_LANDING_METRICS = (
    "fuel_kg",
    "flight_time_s",
    "touchdown_error_m",
    "overshoot_edge_m",
    "reverse_travel_m",
)


def _finite_number(value, label):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    return float(value)


def _prepare_rows(rows):
    if isinstance(rows, (str, bytes, Mapping)):
        raise ValueError("rows must be an iterable of row mappings")
    try:
        rows = tuple(rows)
    except TypeError as exc:
        raise ValueError("rows must be an iterable of row mappings") from exc

    seen = set()
    families = {}
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise ValueError(f"row {index} must be a mapping")
        for field in ("origin", "family", "phase", "strategies"):
            if field not in row:
                raise ValueError(f"row {index} is missing {field!r}")
        origin, family, phase = row["origin"], row["family"], row["phase"]
        if not isinstance(origin, str) or not origin:
            raise ValueError(f"row {index} origin must be a nonempty string")
        if not isinstance(family, str) or not family:
            raise ValueError(f"row {index} family must be a nonempty string")
        if phase not in ("early", "late"):
            raise ValueError(f"row {index} phase must be 'early' or 'late'")
        if not isinstance(row["strategies"], Mapping):
            raise ValueError(f"row {index} needs a strategies mapping")
        identity = (origin, phase)
        if identity in seen:
            raise ValueError(f"duplicate exposure for origin {origin!r}, phase {phase!r}")
        seen.add(identity)
        if origin in families and families[origin] != family:
            raise ValueError(f"origin {origin!r} appears in multiple families")
        families[origin] = family
        if "offset" in row:
            _finite_number(row["offset"], f"row {index} offset")

    return rows, families


def _entry_outcome(row, strategy):
    entry = row["strategies"].get(strategy)
    if entry is None:
        return None
    if not isinstance(entry, Mapping):
        raise ValueError(f"strategy {strategy!r} entry must be a mapping or missing")
    if "outcome" not in entry or entry["outcome"] is None:
        return None
    outcome = entry["outcome"]
    # This validates the physical outcome shape and native landing flag.
    cost_kg(outcome)
    return outcome


def _entry_steps(row, strategy):
    entry = row["strategies"].get(strategy)
    if entry is None:
        return ()
    if not isinstance(entry, Mapping):
        raise ValueError(f"strategy {strategy!r} entry must be a mapping or missing")
    steps = entry.get("steps", ())
    if steps is None:
        return ()
    if isinstance(steps, (str, bytes, Mapping)):
        raise ValueError(f"strategy {strategy!r} steps must be an iterable of mappings")
    try:
        steps = tuple(steps)
    except TypeError as exc:
        raise ValueError(f"strategy {strategy!r} steps must be iterable") from exc
    if any(not isinstance(step, Mapping) for step in steps):
        raise ValueError(f"strategy {strategy!r} steps must contain mappings")
    return steps


def _mean(values):
    return fsum(values) / len(values) if values else None


def _describe(rows, strategy):
    outcomes = []
    successful = []
    missing = failures = 0
    wait_steps = waited_exposures = 0
    traced_exposures = 0

    for row in rows:
        outcome = _entry_outcome(row, strategy)
        steps = _entry_steps(row, strategy)
        if row["strategies"].get(strategy) is not None:
            entry = row["strategies"][strategy]
            if "steps" in entry and entry["steps"] is not None:
                traced_exposures += 1
                waits = sum(step.get("action") == "wait" for step in steps)
                wait_steps += waits
                waited_exposures += waits > 0
        if outcome is None:
            missing += 1
            continue
        outcomes.append(outcome)
        if outcome["landed"]:
            successful.append(outcome)
        else:
            failures += 1

    n = len(rows)
    requests = [int(outcome.get("requests", 0)) for outcome in outcomes]
    applications = [int(outcome.get("applied", 0)) for outcome in outcomes]
    rejections = [int(outcome.get("rejected", max(0, outcome.get("requests", 0) - outcome.get("applied", 0))))
                  for outcome in outcomes]
    work = [outcome["work"] for outcome in outcomes if "work" in outcome]
    cost_values = [cost_kg(outcome) for outcome in successful]
    return {
        "exposures": n,
        "arcs": len({row["origin"] for row in rows}),
        "outcomes_present": len(outcomes),
        "missing_outcomes": missing,
        "physical_failures": failures,
        "verified_landings": len(successful),
        "landing_rate": len(successful) / n if n else 0.0,
        "mean_cost_kg": _mean(cost_values),
        "landing_metrics": {metric: _mean([outcome[metric] for outcome in successful])
                            for metric in _LANDING_METRICS},
        "mean_native_work": _mean(work),
        "request_count": sum(requests),
        "mean_requests": _mean(requests),
        "application_count": sum(applications),
        "mean_applications": _mean(applications),
        "rejection_count": sum(rejections),
        "mean_rejections": _mean(rejections),
        "wait_steps": wait_steps,
        "waited_exposures": waited_exposures,
        "mean_wait_steps_per_traced_exposure": wait_steps / traced_exposures if traced_exposures else None,
        "traced_exposures": traced_exposures,
    }


def _best_arm(row, arms):
    candidates = []
    for priority, arm in enumerate(arms):
        outcome = _entry_outcome(row, arm)
        landed = outcome is not None and outcome["landed"]
        cost = cost_kg(outcome) if landed else None
        candidates.append((arm, outcome, landed, cost, priority))
    return min(candidates, key=lambda item: (-int(item[2]), item[3] if item[3] is not None else float("inf"), item[4]))


def _materially_better(candidate, baseline):
    if candidate is None or baseline is None:
        return False
    if candidate["landed"] and not baseline["landed"]:
        return True
    if not candidate["landed"] or not baseline["landed"]:
        return False
    return cost_kg(baseline) - cost_kg(candidate) >= MATERIAL_SAVING_KG_EQUIVALENT


def _commands_hash(row, arm):
    entry = row["strategies"].get(arm)
    if not isinstance(entry, Mapping):
        return None
    outcome = entry.get("outcome")
    if isinstance(outcome, Mapping) and outcome.get("commands_sha256"):
        return outcome["commands_sha256"]
    proof = entry.get("proof")
    if isinstance(proof, Mapping):
        return proof.get("commands_sha256")
    return None


def _same_command(row, first, second):
    first_hash, second_hash = _commands_hash(row, first), _commands_hash(row, second)
    return first_hash is not None and second_hash is not None and first_hash == second_hash


def _arm_summary(rows, arms):
    return {arm: _describe(rows, arm) for arm in arms}


def development(rows):
    """Select a fixed immediate arm and summarize development evidence."""
    rows, family_by_origin = _prepare_rows(rows)
    summaries = _arm_summary(rows, ALL_REQUESTS)

    ranking = []
    for priority, arm in enumerate(IMMEDIATE):
        summary = summaries[arm]
        mean_cost = summary["mean_cost_kg"]
        ranking.append((
            arm,
            -summary["verified_landings"],
            mean_cost if mean_cost is not None else float("inf"),
            priority,
        ))
    ranking.sort(key=lambda item: (item[1], item[2], item[3]))
    fixed = ranking[0][0]

    improving_exposures = set()
    rescued_exposures = set()
    joint_savings = []
    for index, row in enumerate(rows):
        best_arm, best_outcome, _landed, _cost, _priority = _best_arm(row, IMMEDIATE)
        fixed_outcome = _entry_outcome(row, fixed)
        if (best_outcome is not None and fixed_outcome is not None and best_outcome["landed"]
                and fixed_outcome["landed"]):
            joint_savings.append(cost_kg(fixed_outcome) - cost_kg(best_outcome))
        if _materially_better(best_outcome, fixed_outcome):
            improving_exposures.add(index)
            if best_outcome["landed"] and not fixed_outcome["landed"]:
                rescued_exposures.add(index)

    material_challengers = set()
    alias_pairs = set()
    for row in rows:
        fixed_outcome = _entry_outcome(row, fixed)
        for arm in IMMEDIATE:
            if arm == fixed:
                continue
            if _same_command(row, arm, fixed):
                alias_pairs.add((arm, fixed))
                continue
            if _materially_better(_entry_outcome(row, arm), fixed_outcome):
                material_challengers.add(arm)

    opposing_exposures = set()
    for index, row in enumerate(rows):
        fixed_outcome = _entry_outcome(row, fixed)
        for arm in sorted(material_challengers, key=IMMEDIATE.index):
            if _same_command(row, arm, fixed):
                continue
            if _materially_better(fixed_outcome, _entry_outcome(row, arm)):
                opposing_exposures.add(index)
                break

    def aggregate(indices):
        origins = {rows[index]["origin"] for index in indices}
        return {
            "exposures": len(indices),
            "arcs": len(origins),
            "families": sorted({family_by_origin[origin] for origin in origins}),
        }

    improvements = aggregate(improving_exposures)
    rescues = aggregate(rescued_exposures)
    opposing = aggregate(opposing_exposures)
    mean_joint_saving = _mean(joint_savings)
    release_checks = {
        "improvements_at_least_four_arcs": improvements["arcs"] >= 4,
        "improvements_across_two_families": len(improvements["families"]) >= 2,
        "opposing_choices_at_least_four_arcs": opposing["arcs"] >= 4,
        "opposing_choices_across_two_families": len(opposing["families"]) >= 2,
        "joint_mean_saving_at_least_five_kg_equivalent": (
            mean_joint_saving is not None and mean_joint_saving >= ADAPTIVE_VALUE_KG_EQUIVALENT
        ),
        "at_least_two_rescued_arcs": rescues["arcs"] >= 2,
    }
    release = all(release_checks[key] for key in (
        "improvements_at_least_four_arcs",
        "improvements_across_two_families",
        "opposing_choices_at_least_four_arcs",
        "opposing_choices_across_two_families",
    )) and (release_checks["joint_mean_saving_at_least_five_kg_equivalent"]
            or release_checks["at_least_two_rescued_arcs"])

    timing_benefit_exposures = set()
    timing_rescued_exposures = set()
    timing_harm_exposures = set()
    timing_joint_savings = []
    for index, row in enumerate(rows):
        immediate = _best_arm(row, IMMEDIATE)[1]
        delayed = _best_arm(row, DELAYED)[1]
        if immediate is not None and delayed is not None and immediate["landed"] and delayed["landed"]:
            timing_joint_savings.append(cost_kg(immediate) - cost_kg(delayed))
        if _materially_better(delayed, immediate):
            timing_benefit_exposures.add(index)
            if delayed["landed"] and not immediate["landed"]:
                timing_rescued_exposures.add(index)
        if _materially_better(immediate, delayed):
            timing_harm_exposures.add(index)

    timing_benefits = aggregate(timing_benefit_exposures)
    timing_rescues = aggregate(timing_rescued_exposures)
    timing_harms = aggregate(timing_harm_exposures)
    timing_supported = timing_benefits["arcs"] >= 4 and len(timing_benefits["families"]) >= 2

    return {
        "starts": len(rows),
        "arcs": len(family_by_origin),
        "families": sorted(set(family_by_origin.values())),
        "strategies": summaries,
        "fixed": fixed,
        "fixed_summary": summaries[fixed],
        "ranking": [
            {"arm": arm, "verified_landings": summaries[arm]["verified_landings"],
             "mean_cost_kg": summaries[arm]["mean_cost_kg"], "tie_order": priority}
            for arm, _negative_landings, _cost, priority in ranking
        ],
        "immediate_vs_fixed": {
            "improving": improvements,
            "rescued_failures": rescues,
            "opposing_choices": opposing,
            "material_challenger_arms": [arm for arm in IMMEDIATE if arm in material_challengers],
            "excluded_alias_pairs": [list(pair) for pair in sorted(alias_pairs)],
            "joint_success_exposures": len(joint_savings),
            "mean_joint_saving_kg_equivalent": mean_joint_saving,
        },
        "release_checks": release_checks,
        "release": bool(release),
        "timing": {
            "comparison": "best delayed arm versus best immediate arm within each exposure row",
            "benefiting": timing_benefits,
            "rescued_failures": timing_rescues,
            "materially_worse": timing_harms,
            "joint_success_exposures": len(timing_joint_savings),
            "mean_delayed_saving_kg_equivalent": _mean(timing_joint_savings),
        },
        "timing_supported": bool(timing_supported),
    }


def _resolve_arm(rows, preferred, fallbacks, label):
    present = {arm for row in rows for arm in row["strategies"]}
    candidates = (preferred, *fallbacks)
    for arm in candidates:
        if isinstance(arm, str) and arm and arm in present:
            return arm
    raise ValueError(f"no outcome strategy is available for {label}")


def _physical_gate(rows, strategy, baselines, summaries, comparisons):
    arm_summary = summaries[strategy]
    landing_floor = bool(arm_summary["exposures"] and arm_summary["landing_rate"] >= LANDING_FLOOR)
    paired = comparisons[strategy]
    zero_lost_direct = paired["direct"]["missed"] == 0
    diagnostics = {label: paired[label]["within_margins"] for label, _baseline in baselines
                   if label != "direct"}
    direct_pass = paired["direct"]["within_margins"]
    return {
        "landing_floor": landing_floor,
        "landing_rate": arm_summary["landing_rate"],
        "zero_lost_direct_landings": zero_lost_direct,
        "lost_direct_landings": paired["direct"]["missed"],
        "direct_within_margins": direct_pass,
        "other_baseline_margins_diagnostic": diagnostics,
        "passed": landing_floor and direct_pass,
    }


def _bootstrap_shared_saving(rows, strategy, baseline):
    clusters = {}
    shared_exposures = 0
    all_savings = []
    for row in rows:
        identity = (row["family"], row["origin"])
        clusters.setdefault(identity, {"saving_sum": 0.0, "shared_count": 0})
        candidate = _entry_outcome(row, strategy)
        base = _entry_outcome(row, baseline)
        if candidate is None or base is None or not candidate["landed"] or not base["landed"]:
            continue
        saving = cost_kg(base) - cost_kg(candidate)
        clusters[identity]["saving_sum"] += saving
        clusters[identity]["shared_count"] += 1
        all_savings.append(saving)
        shared_exposures += 1

    if not all_savings:
        return {
            "shared_landing_exposures": 0,
            "origin_clusters": len(clusters),
            "shared_origin_clusters": 0,
            "mean_saving_kg_equivalent": None,
            "draws": BOOTSTRAP_DRAWS,
            "valid_draws": 0,
            "seed": BOOTSTRAP_SEED,
            "lower_one_sided_95_kg_equivalent": None,
            "method": (
                "family-stratified paired origin-cluster percentile bootstrap; all origins are retained as "
                "zero-shared (0, 0) clusters; no shared landings, so no interval is available; descriptive "
                "design approximation for stratified Latin-hypercube origins, not an IID reliability guarantee"
            ),
        }

    by_family = defaultdict(list)
    for (family, _origin), cluster in sorted(clusters.items()):
        by_family[family].append(cluster)
    rng = Random(BOOTSTRAP_SEED)
    estimates = []
    for _ in range(BOOTSTRAP_DRAWS):
        saving_sum = 0.0
        shared_count = 0
        for family in sorted(by_family):
            origins = by_family[family]
            for _sample in range(len(origins)):
                cluster = rng.choice(origins)
                saving_sum += cluster["saving_sum"]
                shared_count += cluster["shared_count"]
        if shared_count:
            estimates.append(saving_sum / shared_count)
    if not estimates:
        lower = None
    else:
        estimates.sort()
        lower_index = max(0, ceil(0.05 * len(estimates)) - 1)
        lower = estimates[lower_index]
    return {
        "shared_landing_exposures": shared_exposures,
        "origin_clusters": len(clusters),
        "shared_origin_clusters": sum(cluster["shared_count"] > 0 for cluster in clusters.values()),
        "mean_saving_kg_equivalent": _mean(all_savings),
        "draws": BOOTSTRAP_DRAWS,
        "valid_draws": len(estimates),
        "seed": BOOTSTRAP_SEED,
        "lower_one_sided_95_kg_equivalent": lower,
        "method": (
            "family-stratified paired origin-cluster percentile bootstrap; all origins are sampled within "
            "family, including zero-shared (0, 0) clusters; each cluster retains all available phases; "
            "conditional on shared landings; descriptive design approximation for stratified Latin-hypercube "
            "origins, not an IID reliability guarantee"
        ),
    }


def evaluation(rows, fixed):
    """Summarize frozen evaluation arms and predeclared physical/value gates."""
    rows, family_by_origin = _prepare_rows(rows)
    if isinstance(fixed, Mapping):
        fixed_preferred = fixed.get("arm", fixed.get("fixed"))
    else:
        fixed_preferred = fixed
    fixed_arm = _resolve_arm(rows, fixed_preferred, ("fixed",), "fixed baseline")
    time_arm = _resolve_arm(rows, "time", ("historical-time",), "historical time baseline")
    baseline_labels = (("direct", "direct"), ("historical_time", time_arm), ("fixed", fixed_arm))
    labels = {label: arm for label, arm in baseline_labels}
    display_arms = tuple(dict.fromkeys((*labels.values(), *PPO_ARMS)))
    groups = {"all": rows}
    for family in sorted(set(family_by_origin.values())):
        groups[family] = [row for row in rows if row["family"] == family]

    summaries = {
        group_name: _arm_summary(group, display_arms)
        for group_name, group in groups.items()
    }
    paired = {}
    physical_gates = {}
    for group_name, group in groups.items():
        paired[group_name] = {}
        for strategy in PPO_ARMS:
            paired[group_name][strategy] = {
                label: comparison(group, strategy, baseline)
                for label, baseline in baseline_labels
            }
        physical_gates[group_name] = {
            strategy: _physical_gate(group, strategy, baseline_labels, summaries[group_name], paired[group_name])
            for strategy in PPO_ARMS
        }

    family_names = [family for family in groups if family != "all"]
    sequential_passes = [
        f"sequential-{seed}" for seed in SEEDS
        if all(physical_gates[family][f"sequential-{seed}"]["passed"] for family in family_names)
    ]
    seed_consistency = {
        "passing_sequential_seeds": sequential_passes,
        "required_passing_seeds": 2,
        "primary": PRIMARY,
        "primary_passes": PRIMARY in sequential_passes,
        "passed": len(sequential_passes) >= 2 and PRIMARY in sequential_passes,
        "basis": "physical gates by family; adaptive value is evaluated separately",
    }

    primary_family_gate = {
        family: physical_gates[family][PRIMARY]["passed"] for family in family_names
    }
    fixed_comparison = comparison(rows, PRIMARY, fixed_arm)
    bootstrap = _bootstrap_shared_saving(rows, PRIMARY, fixed_arm)
    shared_saving = bootstrap["mean_saving_kg_equivalent"]
    lower = bootstrap["lower_one_sided_95_kg_equivalent"]
    primary_physical_all_families = bool(family_names) and all(primary_family_gate.values())
    zero_lost_fixed = fixed_comparison["missed"] == 0
    adaptive_value_supported = (
        primary_physical_all_families
        and shared_saving is not None
        and shared_saving >= ADAPTIVE_VALUE_KG_EQUIVALENT
        and lower is not None
        and lower > 0.0
        and zero_lost_fixed
    )
    adaptive_value = {
        "primary": PRIMARY,
        "fixed_arm": fixed_arm,
        "primary_physical_gate_by_family": primary_family_gate,
        "primary_passes_each_family": primary_physical_all_families,
        "mean_shared_cost_saving_kg_equivalent": shared_saving,
        "shared_landing_exposures": bootstrap["shared_landing_exposures"],
        "lost_fixed_landings": fixed_comparison["missed"],
        "zero_lost_fixed_landings": zero_lost_fixed,
        "bootstrap": bootstrap,
        "supported": bool(adaptive_value_supported),
    }

    return {
        "starts": len(rows),
        "arcs": len(family_by_origin),
        "families": family_names,
        "fixed": fixed_arm,
        "historical_time": time_arm,
        "strategies": summaries,
        "paired_comparisons": paired,
        "physical_gates": physical_gates,
        "seed_consistency": seed_consistency,
        "adaptive_value": adaptive_value,
        "adaptive_value_supported": bool(adaptive_value_supported),
        "timing_causal_claim": False,
        "timing_note": "Held-out results do not support a timing claim without paired timing counterfactuals.",
    }
