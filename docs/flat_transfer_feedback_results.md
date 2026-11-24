# Flat transfer guidance timing experiment

**Keep the launch commitment for this flat, nominal envelope.** All 156 held-out
flights landed on target. At every held-out distance and for every training
seed, live PPO sent the exact same actuator commands as scheduled PPO. The
best development fixed profile matched the primary live policy on all 12
held-out command tapes. Changing the apex mid-boost can change the trajectory.
The measured advantage of choosing a revision from live state was small in
the separate matched-history test.

## Held-out results

Each table entry averages the same 12 distances. Lower cost is better. Every
arm landed 12/12 with the complete physical, mission, integrity and replay
tuple. There were zero lost or regained landings in every paired comparison.

| Policy | Seed | Mean fuel used | Mean flight time | Mean absolute pad offset | Mean cost, kg-equivalent |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fixed 0.75, selected on development | — | 793.13 kg | 27.00 s | 0.027 m | 1,063.11 |
| Fixed 1.0 | — | 795.61 kg | 27.19 s | 0.021 m | 1,067.47 |
| Fixed 1.25 | — | 796.89 kg | 27.28 s | 0.020 m | 1,069.65 |
| Launch PPO | 419 | 796.89 kg | 27.28 s | 0.020 m | 1,069.65 |
| Scheduled PPO | 419 | 793.13 kg | 27.00 s | 0.027 m | 1,063.11 |
| Live PPO | 419 | 793.13 kg | 27.00 s | 0.027 m | 1,063.11 |
| Intact deterministic transfer | — | 1,816.79 kg | 69.16 s | 0.247 m | 2,510.12 |

The deterministic row records the controller as flown in this experiment.
The later [direct-transfer baseline repair](transfer_suite.md#deterministic-direct-transfer-baseline)
lowered the deterministic mean to 1,569.83 kg and 58.72 s on those same
12 held-out geometries. These are fresh deterministic flights. All policy
measurements in the table belong to the original experiment.

| Seed | Live saving vs launch, all 12 | Interior 8 | Longer 4 | Live saving vs scheduled |
| ---: | ---: | ---: | ---: | ---: |
| 419 | +6.54 | +4.82 | +9.98 | 0.00 |
| 773 | 0.00 | 0.00 | 0.00 | 0.00 |
| 947 | −4.35 | −1.54 | −9.98 | 0.00 |

Savings are paired kg-equivalent per landing. On seed 419, launch chose 1.25.
Scheduled and live chose 0.75 at launch and held it. Each had 323 opportunities
across the panel. Their 60 Hz command tapes matched fixed 0.75 on every route.
Seed 773 converged to 0.75 in all three arms. On seed 947, launch matched
fixed 0.75 and both revising arms matched fixed 1.0. The live policy issued
16 changes, four during takeoff and twelve during coast. They produced zero
actuator differences from the schedule. The primary policy made no post-launch
boost revision eligible for the prespecified one-interval ablation.

For compute context, the primary live arm used 935,667 boost-model integration
steps and 4,619,286 Poly forecast steps across the 12 flights. The primary
launch arm used 870,522 and 4,217,519 respectively. Each PPO fit received
192 on-policy flights. The launch fit used 192 actor decisions. Scheduled used
4,590 and live used 4,578 for the primary seed. Flight reward was calculated
once at the end of each episode.

## Did different flight states call for different revisions?

On each development route, force either 0.75 or 1.25 from launch, then release
the policy at the first common qualifying clock. All three distances qualified
at four seconds. The two preparations were 2.94, 2.40 and 4.88 m apart at 400,
800 and 1,200 m respectively. The primary live policy made the same requests
after release in both histories at every common decision tick (9, 13 and 23).
All 18 prepared policy flights landed.

A separate **exploratory development check** flew all three constant
continuations from each of these six prepared states. Its choices were
declared after the main comparison, before these 18 flights. All landed.
The table compares the best single continuation for both histories at a given
distance with the best choice for each history, weighting both equally.
This is hindsight over a finite menu at four seconds.

| Distance | Best common continuation | Best after low / high preparation | Saving from observing which history occurred |
| ---: | ---: | --- | ---: |
| 400 m | 0.75 | 1.25 / 0.75 | 0.26 kg-equivalent |
| 800 m | 0.75 | 0.75 / 0.75 | 0.00 kg-equivalent |
| 1,200 m | 0.75 | 0.75 / 0.75 | 0.00 kg-equivalent |

At 1,200 m, starting high and switching low at four seconds saved 13.75
kg-equivalent versus staying high and 5.90 versus staying low from launch.
Both histories still favored the same continuation. A schedule could realize
that gain. At 400 m the best continuation genuinely depended on the incoming
state, but its mean value was 0.26 against the common choice. These receipts
identify how a midflight change can matter even when state observation adds
little. [Continuation experiment](../experiments/course-planner/transfer_release_diagnostic.py)

## Flight setup and qualification

One upright, empty reference vehicle starts at rest on a level source pad.
The mission is a safe landing on the designated target. Physics runs at
120 Hz and the deterministic flight controller commands at 60 Hz. PPO selects
a persistent multiplier of 0.75, 1.0 or 1.25 on the distance term in the native
apex target. The first boost observation fixes the distance anchor for the
flight. The same low-level controller tracks the active target in every arm.
The [experiment design](flat_transfer_feedback_design.md) describes the control
interface and the choice of a timing comparison.

Each nominal transfer reached the first terminal boundary on exactly the same
command prefix, clock, pose, velocities and fuel as the intact transfer
controller. The composition discarded its proposed first terminal command,
gave repaired Poly that observation and continued the same routed episode.
Poly used the existing 198-candidate bank and no-plan recovery. The following
are sealed target landings. Time and fuel are measured from liftoff.

| Distance | First terminal tick | Intact fuel / time | Transfer then Poly fuel / time |
| ---: | ---: | ---: | ---: |
| 400 m | 1,034 | 1,488.72 kg / 56.43 s | 533.96 kg / 18.10 s |
| 800 m | 1,294 | 1,827.40 kg / 69.48 s | 709.27 kg / 23.78 s |
| 1,200 m | 1,894 | 1,913.57 kg / 73.09 s | 886.52 kg / 30.78 s |

The 800 m mirrored pair had zero reflected attitude-command, throttle,
handoff, fuel and time differences, with both terminal controllers. Holding
each of the three multipliers produced identical tapes across all three timing
arms at all three anchors (27 checks). A separate native idle-command test
stopped on the source pad at tick one with an off-target physical result and a
failed mission. [Source-pad check](../examples/coast-ignite-policy/tests/transfer_source.rs)

Seven held-out arms reproduced a switch exactly on a policy decision boundary
at 950 m. The final high-level request was at tick 1,440. At tick 1,500
Poly received the observation and issued the command without an extra request.

## Training and confirmation

Launch chooses once. Scheduled can revise every half-second using the original
distance, elapsed time and its own last request. Live gets the same inputs and
can also use current displacement, height, velocity, attitude, angular rate and
fuel. All see identical features at launch. A revision opportunity ends when
terminal guidance takes ownership. A changed high-level request can affect the
powered boost. The same request during coast can have little or no command
effect.

Each arm uses the same two-layer, 48-unit categorical actor and critic, optimizer,
action menu, PPO epochs and flight return. Each of three seeds (419, 773, 947)
gets 12 batches of 16 complete flights per arm. The training distances are
matched across arms for each seed. The policy observes sampled trajectories
from its own actions. A successful return charges consumed fuel, 10 kg-equivalent
per second and 20 kg-equivalent per metre of absolute touchdown offset beyond
0.25 m. A failed flight scores −3. Numbers of calls and model work are measured
separately. The fixed 0.75 profile won the development selection at 400, 800
and 1,200 m.

The protocol reserves two gaps in the training range (575–677 and 950–1,047 m,
four distances each) and four routes beyond it (1,350–1,470 m). The live
promotion rule requires the primary seed to retain both comparison arms'
landings and save at least 10 kg-equivalent per shared landing against each.
The direction must repeat on at least two of three seeds. The archive preserves
the protocol, input geometries, nine policy checkpoints, decision traces and
per-flight replay evidence. [Study driver](../experiments/course-planner/transfer_update_study.py)

## Evidence and scope

The retained run is `outputs/course-planner/transfer-updates.WAyBJboQ` in the
main lab checkout. `summary.json` contains the paired comparisons,
`qualification.json` the prefix and mirror checks, and
`release-diagnostic/result.json` the six prepared states and 18 continuation
flights. The primary study sealed 188 flights (14 qualification, 156 held-out,
18 prepared). The follow-up sealed 18 more. For each sealed flight, the
controller and high-level policy were reconstructed from a fresh start and
checked against the command tape, handoff and decision trace. The native
evaluator verified the complete episode and two additional neutral replays.
All 206 sealed flights reached the target. The 1,728 sampled training outcomes
are recorded separately from the sealed comparisons. A final archive audit
cross-checked all 366,425 applied commands, the transfer-owned prefix hashes,
and the reported fuel and time against native manifests. The retained source
tree binds the exact runtime and policy code used for these flights.

This is a result for one empty vehicle, a flat unobstructed route, deterministic
starts and one three-valued boost target. The 36 live-versus-scheduled pairs
reuse 12 physical geometries. At a fixed distance, the next experiment could
vary signed elevation, fly matched preparations, evaluate all three continuations
at a common clock, and measure the value of choosing by incoming state before training.
Keep the flat 0.75 profile and the intact controller as references. The present
study supplies no performance estimate for uphill or downhill transfer.
