# Coast and ignition experiment

An optional categorical PPO approach over a fixed controller. The policy sees
ten scaled physical/context features and chooses wait or ignite at 10 Hz.
Ignition executes the actual native burn to completion inside the same episode.
There is no cached stopping payoff, duration search or physical action from RL.

[Design](../../docs/rl_coast_ignite_plan.md) and
[allocation](../../docs/rl_coast_ignite_execution.md) own the hypothesis, staged
release rules and limits. Installation or tests do not release a campaign.
The retired `experiments/rl` environment stays independent.

The subsequent [stopping study](../../docs/rl_coast_ignite_stopping_plan.md) uses
the existing frozen checkpoints with zero training. Its
[execution record](../../docs/rl_coast_ignite_stopping_execution.md) owns the
allocation and outcome. `run_stopping.py` requires a declared root and uses
create-only outputs; explicit post-validation continuation retains prior work
and is rejected after fresh release. `render_stopping.py` creates separate
established trees for populations with different policy sets, with the primary
comparison first. Neither command changes the original experiment or defaults.

```sh
rtk proxy uv sync --project experiments/coast-ignite --locked
rtk proxy uv run --project experiments/coast-ignite maturin develop --release \
  --manifest-path examples/coast-ignite-policy/Cargo.toml
rtk proxy uv run --project experiments/coast-ignite python -m unittest discover \
  -s experiments/coast-ignite -p 'test_*.py'
```

`run_loop.py` requires an explicitly new output directory and absolute outer
deadline. It runs a create-only cost pilot, timing map and readiness before
conditionally training three seeds and releasing fresh evaluation. Never rerun
it over existing outputs. Frozen captures need the compiled source epoch,
native artifact, exact runtime lock and selected checkpoint for reconstruction.
The report uses the maintained mission tree and complete rich flight template.

The completed allocation's final edition is a display-only projection of its
sealed comparison, retained miss diagnostics and resource-accounting supplement:

```sh
rtk proxy python experiments/coast-ignite/render_result.py \
  --learning outputs/coast-ignite/loop-20261022T173645Z/campaign-c/learning \
  --output outputs/coast-ignite/loop-20261022T173645Z/campaign-c/learning/NEW_EDITION
```

Choose a new destination. This command groups the four retained attempts under
each physical arc and adds result tables/curves without simulating or changing
the shared tree browser. It requires this study's retained inputs and receipts;
the ordinary native/Python tests do not.

The [timing and efficiency characterization](../../docs/rl_coast_ignite_efficiency_plan.md)
maps every legal ignition opportunity with the same controller and fixed
reference end. Its [execution record](../../docs/rl_coast_ignite_efficiency_execution.md)
owns the bounded allocation and measured result. `run_timing_map.py` requires a
sealed allocation and copied source epoch, uses create-only outputs, and runs
zero training updates. `render_timing_map.py` projects the captures into the
maintained trees; `timing_findings.py` adds immutable interpretation indexes
without rewriting rich flights. `audit_timing_map.py` independently checks saved
identities, map selections, full capture proofs and resource counts with zero
native steps.

For a read-only paired reduction of an already-saved stopping study:

```sh
rtk proxy python3 -B experiments/coast-ignite/timing_analysis.py \
  --old-root outputs/coast-ignite-stopping/loop-20261022T204723Z
```

The development maps and outcome-selected diagnostics are exposed inputs, not
fresh reliability confirmation. Best observed grid points are hindsight
comparators and do not become a deployed policy or training labels.

## Deterministic Poly recovery

For flat airborne comparison runs, pass `no_plan_recovery=True` when creating
an `ApproachEpisode` or a landing-only `ArrivalEpisode` with
`timing_selection="explicit_candidate_grid_v3"`. The same option applies
to direct Poly and to approaches that run a policy before handing off to Poly.

The option preserves an accepted initial Poly plan. When the completed search
finds no plan, the controller can brake and retry from the resulting live
state or protect vertical clearance through the episode deadline. Recovery
uses the original plant, explicit landing bank and work limits. A protected
flight at the deadline is still a missed pad landing.

The episode descriptor records the option when enabled. When recovery runs,
`landing_search.no_plan_recovery` records the initial no-plan search and the
recovery decisions. The original handoff and a later retry are separate
observations. Omitting the option reproduces the historical behavior.

### Baseline for learned approach decisions

On the retained flat airborne inputs, enabling recovery raised verified direct
Poly landings from 43/50 to 50/50 on confirmation and from 8/16 to 16/16 on the
harder shift set. All 53 previously accepted command streams matched exactly.
Five confirmation cases landed after vertical arrest and a flyback. The
recovery [flight comparison](http://starship:8787/reports/7a2567426a5d3ed6ae32e528be0aa48039b276a7253e682be2fade01af3d6d63/report.html)
and its closeout are retained under
`outputs/poly-no-plan-recovery/20261119T220921Z-final/`.

Compare immediate handoff with the learned wait/brake/handoff policy on the
same starts. Enable recovery in both arms and hold the candidate bank, original
episode deadline and cumulative work limit fixed. Evaluate verified landing
preservation, then paired overshoot, reverse travel and fuel. Record recovery
activation and the clean approaches that needed no policy intervention.

The prior locked policy chose handoffs that reached `NoPlan` in all three
cases where it lost a direct Poly landing. Its results are historical and
precede the recovery option. Use these exposed starts for diagnosis and keep
fresh starts for qualification. The
[prior policy comparison](http://starship:8787/reports/25f55da3b09bf9fd5cc00c752efe2b1fb363327a19b4a11340a59ebe6c07cad4/report.html)
and lock are retained under `outputs/rl-flyback/20261119T210144Z/`.
