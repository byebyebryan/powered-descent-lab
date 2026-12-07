# Whole-flight guidance in the lander game

The same high-level motion interface flew all ten predeclared development starts to verified target landings with one revised scripted pilot. The starts covered source-pad departures, rising flight, near-apex flight, descending recovery and near-contact approaches. The first version landed four. These are two attempts on the same roster. No learned policy has flown this experiment yet.

[Open the verified report and flight explorer](http://starship:8787/reports/c56b5ed1d873310af7d034f67df4a8db3b4f983feb264e81f637dea5d183d24e/).

## Decision ownership

An independent game agent queries the pilot at the first control tick and every half-second through contact. The pilot supplies an absolute world velocity pair, bounded to ±65 m/s per component, or requests engine-off, upright coast. The 60 Hz tracker holds the request and translates velocity error to acceleration using a 1.25 s response time, gravity compensation and the existing native-pair allocator with a 0.75 rad tilt limit. Mass and fuel update with native 120 Hz physics. No transfer route, phase, apex choice or terminal specialist controls the handoff. The pilot sees native observations including the signed displacement to its destination.

The scorer uses actual pad contact, successful mission, a clean terminal stop, stable evidence, complete command reconstruction and neutral native replay. Each flight retains its input bytes, decisions and actuator tape. Replays verify one flight and add no independent starts.

## What the first flights exposed

Four of the six original misses reached contact descending at 3.10–3.52 m/s, above the 3 m/s game limit. Both grounded departures arrived on the target with acceptable contact speeds and attitude. Their higher foot was still 0.73 m or 0.51 m above the surface at contact, beyond the native 0.15 m allowance.

The revision limits requested downward speed to the larger of 1 m/s and the current foot clearance divided by 6 s. This leaves time to slow down and level the feet. We changed just the scripted high-level request. All ten revised flights landed, including both 474 m departures and the descending overshoot moving away from the pad. The four starts that already landed took 7.85 s longer and used 181.3 kg more fuel on average with that conservative rule. Those four paired successes give an efficiency comparison. The six recovered landings are reported separately.

Two additional episodes used identical initial ship and world conditions with targets 250 m apart. Both reached their designated pad. On the revised light departure, holding coast at the 11 s resumption decision crashed 177.01 m short. In the drifting near-contact case, holding the first velocity request from 0.5 s onward brought the ship to the pad at 4.99 m/s downward and it crashed. The continuously updated pilot landed both. The paired branches reproduced every earlier actuator command and the observed state at the branch.

## Next RL pass

Freeze this interface and take one state-and-goal PPO policy through mixed pad and airborne starts. Keep this scripted pilot as an inspectable control. Preserve the deterministic specialists as additional measured references on their supported starts. Separate verified mission competence from the change due to training and from the incremental benefit of live observations. The fixed-script comparisons here establish examples where revising a request matters. Testing a trained schedule and a frozen actor on withheld flight histories will establish whether the learned planner uses feedback productively.

Generate independent training and evaluation origins. Split by parent route, source trajectory and mirrored siblings. Report each start family separately and score fuel, time and center error on common successes. Reuse the ten development cases as regressions. The obstacle-free development roster with upright, fresh starts cannot establish arbitrary-state reliability, terrain coverage or engine-variation capability.

## Reproduction

The retained study is `outputs/course-planner/whole-flight-motion.x2rUyGGb/` in the main checkout. The first and second pilot sources are in its `source/` directory. The game runner and generator are opt-in. The regular controller is unchanged.

To reproduce a fresh revised-pilot flight from the experiment worktree, use a new output directory and the retained game input.

```sh
rtk proxy cargo build --release --locked -p pd-coast-ignite-example --example whole_motion
study=/home/bryan/code/powered-descent-lab/outputs/course-planner/whole-flight-motion.x2rUyGGb
scenario="$study/scenarios/near-contact-drifting.json"
run_dir="$(rtk proxy mktemp -d)/fresh-flight"
rtk proxy python experiments/course-planner/whole_motion_pilot.py target/release/examples/whole_motion "$scenario" "$run_dir"
rtk proxy python experiments/course-planner/whole_motion_audit.py "$scenario" "$run_dir/capture.json" "$run_dir/decisions.json"
```

- [Native game runner](../examples/coast-ignite-policy/examples/whole_motion.rs)
- [Roster generator](../experiments/course-planner/whole_motion_roster.py)
- [Current scripted pilot](../experiments/course-planner/whole_motion_pilot.py)
- [Capture audit](../experiments/course-planner/whole_motion_audit.py)
- [Preceding boost-only PPO evidence](boost_velocity_ppo_results.md)
