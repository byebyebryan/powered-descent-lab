"""Summarize the frozen transfer experiment using its retained per-flight receipts."""

import argparse
from collections import Counter
from pathlib import Path
from statistics import mean

from executor import read, write
from landing_objective import comparison
from transfer_update_study import ANCHORS, MODES, SEEDS, verified_receipt


def average(xs):
    xs = list(xs)
    return mean(xs) if xs else None


def revisions(row):
    trace = row["trace"]
    return sum(old["applied"] != new["applied"] for old, new in zip(trace, trace[1:]))


def describe(rows):
    successes = [r for r in rows if r["outcome"]["landed"]]
    return dict(
        n=len(rows),
        landed=len(successes),
        outcomes=dict(
            Counter(
                r["outcome"]["physical"] + "/" + r["outcome"]["mission"] for r in rows
            )
        ),
        mean_cost=average(r["cost"] for r in successes),
        mean_fuel=average(r["outcome"]["fuel_kg"] for r in successes),
        mean_time=average(r["outcome"]["flight_time_s"] for r in successes),
        mean_error=average(r["outcome"]["touchdown_error_m"] for r in successes),
        decisions=sum(
            len(r["trace"]) if not r["arm"].startswith("launch-") else 1 for r in rows
        ),
        revisions=sum(map(revisions, rows)),
        flights_with_revisions=sum(revisions(r) > 0 for r in rows),
        boost_projections=sum(r["outcome"]["boost_projection_steps"] for r in rows),
        poly_work=sum(r["outcome"]["poly_work"] for r in rows),
    )


def index_heldout(held, declaration, protocol, use_intact):
    distances = [*protocol["interior"], *protocol["outer"]]
    arms = [f"fixed-{m}" for m in protocol["menu"]]
    arms.extend(
        f"{mode}-{seed}" for seed in protocol["seeds"] for mode in protocol["modes"]
    )
    if not use_intact:
        arms.append("intact")

    expected = {(d, arm) for d in distances for arm in arms}
    receipts = {(r["distance"], r["arm"]): r["archive"] for r in held}
    declared = {(d, arm): archive for d, arm, archive in declaration["rows"]}
    if (
        set(receipts) != expected
        or receipts != declared
        or len(held) != len(expected)
        or len(declaration["rows"]) != len(expected)
    ):
        raise ValueError(
            "held-out receipts and archives must match the entire declared panel"
        )

    indexed = {d: {"strategies": {}} for d in distances}
    for r in held:
        indexed[r["distance"]]["strategies"][r["arm"]] = r
    return indexed, sorted(arms)


def analyze_panel(held, declaration, protocol, qualification):
    indexed, arms = index_heldout(
        held, declaration, protocol, qualification["use_intact"]
    )
    bands = {
        "all": list(indexed),
        "interior": protocol["interior"],
        "outer": protocol["outer"],
    }
    costs = {}
    comparisons = {}
    for band, distances in bands.items():
        costs[band] = {
            arm: describe([indexed[d]["strategies"][arm] for d in distances])
            for arm in arms
        }
        pairs = [indexed[d] for d in distances]
        comps = {}
        for seed in SEEDS:
            names = [f"{m}-{seed}" for m in MODES]
            fixed = f"fixed-{qualification['fixed_baseline']}"
            for candidate, base in (
                (names[2], names[1]),
                (names[2], names[0]),
                (names[1], names[0]),
                *((n, fixed) for n in names),
                *((n, "fixed-1.0") for n in names if fixed != "fixed-1.0"),
            ):
                c = comparison(pairs, candidate, base)
                c["identical_commands"] = sum(
                    p["strategies"][candidate]["outcome"]["commands_sha256"]
                    == p["strategies"][base]["outcome"]["commands_sha256"]
                    for p in pairs
                )
                comps[f"{candidate}/{base}"] = c
        comparisons[band] = comps

    def vs(seed, mode):
        return comparisons["all"][f"live-{seed}/{mode}-{seed}"]

    def saves(seed, margin):
        trials = [vs(seed, m) for m in ("launch", "scheduled")]
        return all(
            c["missed"] == 0 and c["shared"] and c["mean_deltas"]["cost_kg"] <= -margin
            for c in trials
        )

    positive_seeds = [s for s in SEEDS if saves(s, 1e-9)]
    gate = saves(SEEDS[0], 10) and len(positive_seeds) >= 2
    selected = f"fixed-{qualification['fixed_baseline']}"

    def fixed_savings(seed, margin):
        pair = comparisons["all"][f"live-{seed}/{selected}"]
        return (
            pair["missed"] == 0
            and pair["shared"] > 0
            and pair["mean_deltas"]["cost_kg"] <= -margin
        )

    return dict(
        arm_costs=costs,
        comparisons=comparisons,
        positive_seeds=positive_seeds,
        live_promotion=gate,
        heldout_flights=len(held),
        live_beats_fixed=fixed_savings(SEEDS[0], 10)
        and sum(fixed_savings(seed, 1e-9) for seed in SEEDS) >= 2,
    ), indexed


def analyze(root):
    protocol = read(root / "protocol.json")
    qualification = read(root / "qualification.json")
    declaration = read(root / "heldout.json")
    diagnostics = read(root / "diagnostic.json")
    records = [
        verified_receipt(root, p) for p in sorted((root / "receipts").glob("*.json"))
    ]
    held = [r for r in records if r["stage"] == "heldout"]
    summary, indexed = analyze_panel(held, declaration, protocol, qualification)
    confirmation = None
    if protocol.get("terminal_backend") == "native":
        for r in records:
            out = r["outcome"]
            if (
                not r["intact"]
                or out["poly_work"]
                or out["first_poly_command"] is not None
                or (
                    out["handoff"] is not None
                    and not out["first_terminal_transfer_command_applied"]
                )
            ):
                raise ValueError(f"non-native control in {r['archive']}")
        extra = [r for r in records if r["stage"] == "confirmation"]
        confirmation, _ = analyze_panel(
            extra,
            read(root / "confirmation.json"),
            dict(protocol, **protocol["confirmation"]),
            qualification,
        )
    prep = [r for r in records if r["stage"].startswith("prep-")]
    probes = []
    for d in ANCHORS:
        release = qualification["preparations"][str(d)]["tick"]
        if release is None:
            continue
        for m in MODES:
            rs = sorted(
                [
                    r
                    for r in prep
                    if r["arm"] == f"{m}-{SEEDS[0]}" and r["distance"] == d
                ],
                key=lambda r: r["prepare"],
            )
            a, b = rs

            def post(r):
                return {
                    s["tick"]: s["request"] for s in r["trace"] if s["tick"] >= release
                }

            x, y = post(a), post(b)
            common = sorted(x.keys() & y.keys())
            probes.append(
                dict(
                    distance=d,
                    mode=m,
                    common_ticks=len(common),
                    different_requests=sum(x[t] != y[t] for t in common),
                    low_outcome=a["outcome"]["physical"],
                    high_outcome=b["outcome"]["physical"],
                    low_cost=a["cost"],
                    high_cost=b["cost"],
                )
            )
    effects = []
    for r in records:
        if r["stage"] == "hold-once":
            normal = indexed[r["distance"]]["strategies"][r["arm"]]
            effects.append(
                dict(
                    distance=r["distance"],
                    both_landed=all(x["outcome"]["landed"] for x in (r, normal)),
                    normal=normal["cost"],
                    hold=r["cost"],
                    normal_physical=normal["outcome"]["physical"],
                    hold_physical=r["outcome"]["physical"],
                    identical_commands=r["outcome"]["commands_sha256"]
                    == normal["outcome"]["commands_sha256"],
                )
            )
    return dict(
        qualification=qualification,
        protocol_version=protocol["version"],
        **summary,
        confirmation=confirmation,
        prep_probes=probes,
        hold_effects=effects,
        proof_archives=len(records),
        verified_neutral_replays=sum(
            r["proof"]["neutral_replay_passes"] for r in records
        ),
        training_flights=protocol["batch_size"]
        * protocol["batches"]
        * len(MODES)
        * len(SEEDS),
        diagnostics=diagnostics,
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    root = ap.parse_args().root.resolve()
    write(root / "summary.json", analyze(root))
