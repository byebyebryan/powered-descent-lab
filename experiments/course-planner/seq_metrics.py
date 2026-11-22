"""Paired outcome and same-arc timing measures for sequential PPO."""
from collections import Counter, defaultdict
from statistics import mean

METRICS = ("fuel_kg", "overshoot_edge_m", "reverse_travel_m")
FUEL_MARGIN = .05
GEOMETRY_MARGIN_M = 25.


def differences(baseline, candidate):
    return {k: candidate[k] - baseline[k] for k in METRICS}


def comparable(pairs):
    shared = [(base, flown) for base, flown in pairs if base["landed"] and flown["landed"]]
    deltas = {k: mean(flown[k] - base[k] for base, flown in shared) if shared else None for k in METRICS}
    fuel = mean(base["fuel_kg"] for base, _ in shared) if shared else None
    lost = sum(base["landed"] and not flown["landed"] for base, flown in pairs)
    gained = sum(flown["landed"] and not base["landed"] for base, flown in pairs)
    return dict(shared=len(shared), lost=lost, gained=gained, deltas=deltas, baseline_fuel_kg=fuel,
                within_margins=bool(shared) and lost == 0 and (
                    deltas["fuel_kg"] <= FUEL_MARGIN * fuel + 1e-8
                    and deltas["overshoot_edge_m"] <= GEOMETRY_MARGIN_M + 1e-8
                    and deltas["reverse_travel_m"] <= GEOMETRY_MARGIN_M + 1e-8
                ))


def material(base, flown):
    if not flown["landed"]:
        return False
    if not base["landed"]:
        return True
    return comparable([(base, flown)])["within_margins"] and (
        base["fuel_kg"] - flown["fuel_kg"] >= max(25., .05 * base["fuel_kg"])
        or base["overshoot_edge_m"] - flown["overshoot_edge_m"] >= max(50., .15 * base["overshoot_edge_m"])
    )


def first_instruction(flight):
    return next((step for step in flight["steps"] if step["action"] != "wait"), None)


def timing(rows, strategy):
    by_arc = defaultdict(list)
    for row in rows:
        by_arc[row["origin"]].append(row)
    paired = []
    for origin, flights in by_arc.items():
        early, late = sorted(flights, key=lambda f: f["offset"])
        first_early, first_late = (first_instruction(f["strategies"][strategy]) for f in (early,late))
        shared_window = first_early is not None and first_early["tick"] >= late["offset"]
        same_action_and_tick = shared_window and first_late is not None and (
            first_early["action"], first_early["tick"]) == (first_late["action"], first_late["tick"])
        paired.append(dict(origin=origin, early=first_early, late=first_late,
                           shared_window=shared_window, same_action_and_tick=same_action_and_tick))
    return dict(
        paired_arcs=len(paired), shared_window=sum(p["shared_window"] for p in paired),
        same_action_and_tick=sum(p["same_action_and_tick"] for p in paired),
        earlier_first_action=sum(p["early"] is not None and not p["shared_window"] for p in paired),
        no_early_instruction=sum(p["early"] is None for p in paired),
        pairs=[dict(p, early=_timing_step(p["early"]), late=_timing_step(p["late"])) for p in paired],
    )


def _timing_step(step):
    return {k: step[k] for k in ("tick", "next_tick", "action", "applied")} if step is not None else None


def summarize(rows, strategies, baselines, seeds):
    groups = {"all": rows}
    for row in rows:
        groups.setdefault(row["family"], []).append(row)
    result = {}
    for name, group in groups.items():
        aggregate, contrasts = {}, {}
        for strategy in strategies:
            flights = [row["strategies"][strategy] for row in group]
            outcomes = [f["outcome"] for f in flights]
            successful = [o for o in outcomes if o["landed"]]
            commit_ticks = [o["handoff"]["physics_step"] if o["handoff"] else None for o in outcomes]
            commits = [tick for tick in commit_ticks if tick is not None]
            first = [s["action"] for f in flights if (s := first_instruction(f)) is not None]
            aggregate[strategy] = dict(
                landed=len(successful), offsets=len(flights), arcs=len({row["origin"] for row in group}),
                first_instructions=dict(Counter(first)),
                waits=sum(step["action"] == "wait" for f in flights for step in f["steps"]),
                active_after_first=sum(len(f["steps"]) > 1 for f in flights),
                delayed_commit=sum(tick is not None and tick > row["offset"]
                                   for row,tick in zip(group,commit_ticks,strict=True)),
                mean_commit_tick=mean(commits) if commits else None,
                correction_requested=sum(o["requests"] > 0 for o in outcomes),
                correction_applied=sum(o["applied"] > 0 for o in outcomes),
                correction_rejected=sum(o["rejected"] for o in outcomes),
                landing_means={k:mean(o[k] for o in successful) if successful else None for k in METRICS},
                mean_native_work=mean(o["work"] for o in outcomes),
            )
            if strategy in seeds:
                contrasts[strategy] = {
                    baseline: comparable([(row["strategies"][baseline]["outcome"], flown)
                                          for row,flown in zip(group,outcomes,strict=True)])
                    for baseline in baselines
                }
        result[name] = dict(strategies=aggregate, paired=contrasts)
    return result
