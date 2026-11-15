# Descending-entry braking goals

The [plan](../../docs/braking_goal_plan.md) and
[execution record](../../docs/braking_goal_execution.md) own this bounded study.
It reuses the retained native timing runtime; importing helpers runs no flight.
The controller and plant remain unchanged. New sources and independent inputs
are frozen before execution. Summary discovery does not qualify landings;
selected comparisons receive complete captured proof before claims or learning.

`study.py prepare|pilot|development|discover ROOT` writes create-only allocations,
inputs, ledgers and captures. Run physical phases from frozen harness source
with `PD_BRAKING_REPO` pointing at the repository and `PD_BRAKING_DEPS` at its
matching frozen dependency tree. The closed November allocation has an absolute
deadline; these commands are not instructions to restart it. A new allocation
requires a new declared schedule and bounds.

`audit.py ROOT NEW_RECEIPT [--pilot]` checks saved proof without new physics.
`render.py ROOT NEW_REPORT` uses an isolated presentation environment and an
explicit presentation library; it imports no study executor. `deliver.py
prepare|publish ROOT` uses existing lossless rich-view transport and an already
running, identity-checked shared report server. It does not start/stop services.

The focused software checks require the retained native timing runtime:

```sh
rtk proxy experiments/coast-ignite/.venv/bin/python -B -m unittest discover -s experiments/braking-goals -p 'test_*.py' -v
```

These opt-in scientific checks are separate from the maintained developer gate;
ordinary repository validation requires no locally retained flight evidence.
