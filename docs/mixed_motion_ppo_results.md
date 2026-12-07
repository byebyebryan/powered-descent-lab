# Mixed-start whole-flight PPO in the lander game

The scripted whole-flight pilot and the native specialist controllers each landed all 40 fresh origins. The primary live actor, initialized from demonstrations and then trained with PPO, landed 0/40 at each of three seeds. One imitation-only policy landed four airborne missions. It lost all four after PPO. The mission objective still supports continuous guidance across the full flight. These checkpoints do not meet its competence or feedback criteria.

[Verified browser report and interactive flight comparison](http://starship:8787/reports/7c776c8b58e74c52b79266a70fc3e088297eb33ddc1b210b4f28eb3b90c8ce5f/).

## Verified target landings on 40 fresh origins

| Observation and training | Seed 419 | Seed 773 | Seed 947 |
| --- | ---: | ---: | ---: |
| Live, untrained | 0 | 0 | 0 |
| Live, demonstrations only | 0 | 4 | 0 |
| Live, PPO from scratch | 0 | 0 | 0 |
| Live, demonstrations followed by PPO | 0 | 0 | 0 |
| Initial state and clock, untrained | 0 | 0 | 0 |
| Initial state and clock, demonstrations only | 0 | 0 | 0 |
| Initial state and clock, PPO from scratch | 0 | 0 | 2 |
| Initial state and clock, demonstrations followed by PPO | 0 | 0 | 0 |

The four imitation-only successes were two rising and two descending starts. Across just those four common successes, the clone used 15.4% more mean fuel, took 4.41 s longer and landed 5.25 m farther from center on average than the scripted pilot. The clock PPO successes were both near-contact starts. The primary live PPO actors had no paired landings for a cost comparison.

All eight primary pad departures crashed on their first physics step at every seed. The teacher requested vertical lift at rest. On a 499 m departure the seed-773 clone instead requested a lateral speed of 12.4 m/s before it cleared the pad. Seeds 419 and 947 timed out on every airborne start. Seed 773 crashed on every airborne start. On an identical descending origin, its clone landed at 31.15 s, then its post-PPO checkpoint crashed with 5.48 m/s downward velocity at 38.82 s. The native transfer controller landed all eight launches with its route declared; the native terminal controller landed all 32 airborne starts on the matching physical conditions. The earlier Poly approach specialist has a different input contract.

## Experiment

Can one goal-conditioned planner land on a designated pad from a grounded or airborne start? A single actor can request a signed world velocity or engine-off coast every 0.5 s until contact. The frozen 60 Hz tracker controls attitude and thrust. Native 120 Hz physics integrates the changing mass and fuel. Pad departure, rising, near-apex, descending and near-contact are sampling and reporting categories. The actor receives no phase or handoff instruction.

For each of three seeds (419, 773, 947), we compared a live-state actor with an actor given the initial measurements and elapsed time. Each started either from random weights or 30 epochs of supervised imitation of the same scripted pilot. We scored the untrained, imitation-only and final PPO policies independently. Each fit received 400 complete flights in 20 balanced updates with the same scenario order. The scripted pilot landed all 400 demonstration flights across 80 parent routes and all ten development starts. Its demonstrations supplied 22,656 decisions, of which 386 requested coast.

The primary comparison uses the same 40 held-out origins, eight from each family. It requires at least seven landings per family at each seed and preservation of the scripted successes. On common landings the per-family allowances are 5% extra mean fuel, one extra second and 0.25 m extra mean absolute center error. Each credited touchdown requires successful target-pad contact, mission completion, evidence integrity, command reconstruction and replay. Repeated model seeds and perturbations reuse the same origins.

Before opening the held-out flights, a mirror-aware check found two nearly identical pad origins with different world coordinates. We retained the original seal and changed the grounded evaluation to eight separated launch origins using four in-range midpoint payloads (562.5, 1687.5, 2812.5 and 3937.5 kg). All 32 airborne panel inputs, 400 training inputs, ten development inputs and model weights are byte-identical across the two seals. All ten historical regression starts were scored separately. The script landed ten, and each final PPO checkpoint landed zero.

None of the 4,800 exploratory PPO flights landed. Each fit saw failure-severity rewards and potential differences. The terminal success reward was never observed in an on-policy flight. In recorded skilled near-pad development observations, the clones’ median vertical request errors were 0.51–0.61 m/s. After PPO those errors were 25.38, 1.32 and 23.21 m/s for seeds 419, 773 and 947 respectively. The two seeds with large upward errors also timed out across the airborne panel.

## Why exploratory flights failed

A follow-up on the ten development starts isolated the scale of the velocity noise. The unmodified scripted pilot had landed all ten. We left its coast/track choices and its deterministic velocity requests intact, then added only Gaussian noise on its tracking requests using the actor’s bounded action transform. Across three random streams on those same ten starts, the game verified 0/30 target landings at the PPO exploration scale, 2/30 at one tenth and 21/30 at one hundredth. These are repeated development flights.

We also sampled the three demonstration-trained live actors 32 times on each of 210 scripted development observations directly over the pad and within 25 m of it. On decisions where both versions tracked, enabling exploration changed the requested vertical velocity by a median of 13.0–13.5 m/s across seeds. The game’s safe normal contact speed is 3 m/s. A requested speed is filtered through the tracker before it affects the ship. The noisy scripted-pilot flights establish that this level of action noise alone can prevent a competent pilot from landing under these settings.

## Live feedback and the next experiment

A one-second forced coast began at 3 or 7.5 s on 20 designated origins. The script landed on 15. At every seed, 16 primary live flights reached the intervention and all 16 changed their first post-intervention request versus replaying their own clean intentions. The live actors, matched tapes and trained clock actors all landed zero. The dropout affected native actuation and the shared prefixes were exact. There were no shared successful flights on which to estimate feedback efficiency.

Keep the single phase-independent planner and tracker. The next experiment should first establish a competent closed-loop imitation checkpoint on fresh development starts. Include teacher labels on learner-visited states, especially the first request at lift-off and the final approach. Then calibrate exploration by flying noisy rollouts and choose a scale that preserves successful training examples. Compare PPO against the retained imitation checkpoint for each seed. Use a new held-out panel and repeat the same-actor feedback comparison once nominal flight competence gives it a meaningful baseline.

## Evidence and reproduction

The retained study is `outputs/course-planner/whole-motion-ppo.PKEhnc5z/` in the main checkout. Its root has the original protocol, inputs, scripted demonstrations, actor checkpoints and training receipts. `panel-amendment*.json` and `roster-v2/inputs/verification.json` record the blind sampling correction. `evaluation/` contains the panel seal, 1,330 scored captures, summary, independently restored decisions, 40 native specialist captures and the browser export. All 132,073 scored high-level requests reconstructed from the saved policies or tapes. The main scorer verified 3,990 neutral native replays, plus 120 separate specialist replays. Training used 398,872 policy decisions and 23,807,206 physics steps.

To regenerate the exact scenario and manifest bytes in a fresh directory from the experiment worktree:

```sh
prior=/home/bryan/code/powered-descent-lab/outputs/course-planner/whole-flight-motion.x2rUyGGb
fresh="$(rtk proxy mktemp -d)"
rtk proxy python experiments/course-planner/mixed_motion_draws.py generate --prior-roster "$prior/scenarios/roster.json" --prior-scenarios "$prior" --study-root "$fresh"
rtk proxy python experiments/course-planner/mixed_motion_draws.py verify --prior-roster "$prior/scenarios/roster.json" --prior-scenarios "$prior" --study-root "$fresh"
```

- [Whole-flight interface qualification](whole_flight_motion_results.md)
- [Policy and observation views](../experiments/course-planner/mixed_motion_policy.py)
- [Training and scoring entry point](../experiments/course-planner/mixed_motion_study.py)
- [Native flight bridge](../experiments/course-planner/mixed_motion_flight.py)
