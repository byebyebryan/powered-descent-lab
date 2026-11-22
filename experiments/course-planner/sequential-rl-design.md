# Sequential RL planner

This is the implemented flat-airborne session contract. The
[checkpoint](../../docs/airborne_rl_checkpoint.md) records the training
objectives and results by edition.

## Flight authority

RL owns high-level flight decisions. It observes the live flight on a slower
clock than the controls and selects whether to continue, request a maneuver, or
hand over to the next controller. A typical flight can include many
observations and few instructions. A deterministic controller always owns
throttle and attitude commands.

The one-decision PPO pilot tested request selection from the supplied starting
state. It is a baseline for this design. Fixed triggers, heuristic schedules,
and fitted trees are also comparison policies. The experimental planner learns
from its actions and their outcomes in complete simulator episodes. Changes to
that learning approach require agreement before implementation.

## Airborne landing experiment

Start with the existing flat, retrograde airborne setup and recovery-enabled
Poly. Use a 2 Hz planner cadence as the first experiment setting. The same
interface can later support launch and transfer by exposing the maneuvers
available in those phases. Whole-flight qualification is a separate test.

| Planner action | Execution |
| --- | --- |
| Wait | Continue the current deterministic flight mode for one planner interval. This is engine-off coast in the first airborne experiment. The next observation uses the evolved state. |
| Request correction | Choose lateral footprint, more time before the projected coast crossing, or both. The executor owns how to achieve the request and checks that its candidate handoff admits a Poly continuation. |
| Commit to Poly | Transfer control for the rest of the landing. Poly receives the actual state and mission pad. Poly owns any planned coast, burn timing, recovery, and touchdown control. |

The policy gets a decision at every eligible planner tick, including the start.
Through an accepted correction, the executor keeps exclusive command authority
until it returns a completion or failure receipt. The maneuver advances the
simulator between policy calls. At the next eligible tick the planner observes
the actual post-maneuver state and can choose to wait again. The first pass caps **applied corrections** at one per flight.
The planner can still decide when to request that correction and when to commit.
Commit is a terminal handoff of planning authority for this experiment.

Action availability reflects the current owner, the mission phase, and the
executor's supported contract. Candidate rejection reports what the executor
could establish with its finite search and work budget. A rejected request
keeps the current controller and consumes the next planner interval before a
retry. Physical limits, admitted-execution checks and controller recovery stay
with the deterministic layer. Record any forced transition separately from
the policy's decision. Scheduled decisions and correction or landing triggers
based on altitude, energy, elapsed time or coast miss belong in baselines.

## Native session boundary

The original one-decision executor required tick zero and called Poly immediately
after its selected prefix. The sequential session can coast to the next
planner tick, try a correction from the current state, and return control
to the scheduler at the end of the prefix. Starting Poly is its own operation. Check candidate continuations on
forks of the live state. Execute the selected prefix against that same live
state and verify the commanded tape and handoff as in the pilot.

Preserve simulator state, pad identity, fuel, attitude and rotation, the
original episode clock, and evidence across every transition. Use the existing
120 Hz physics and 60 Hz command clocks. Preserve the current executor's
admission checks, continuation margins and the Poly bank for the first pass
so that the comparison isolates the planner's new decision opportunities.
Qualify immediate commit and correction-plus-commit at tick zero against
the retained paths. Also qualify wait-then-act, rejection, and
correction-then-wait on nonzero ticks with capture and replay.

## Learning

Use PPO over sequences of actual planner decisions. Sample eligible requests
during training, advance the simulator, and propagate the resulting landing
outcome and flight costs back through the earlier decisions, including waits.
Train from live target-relative position and velocity, attitude and angular
rate, fuel, maneuver status and outcome, available control authority, and
useful physical estimates such as projected coast crossing. Use simulation
time for the flight contract and evidence. Keep scenario identity and time
since observation began out of the policy input.

The first sequential study rewarded successful touchdown with fuel and flyback
costs and charged work spent on corrections. The subsequent landing-objective
pass used actual fuel, elapsed time and pad-center error for successes and a
fixed terminal penalty for failures. Work and flyback remained diagnostics.
[Measured reward and outcomes](../../docs/airborne_rl_checkpoint.md#what-the-planner-learns)

Freeze the reward and its scales before training. Score
waiting by its effect on the flight and its eventual outcome. Use undiscounted
returns for the bounded first pass so a shorter chain of planner decisions
earns no artificial advantage. Store actual elapsed physics ticks for every
transition, including during a maneuver and between commit and touchdown.

This uses temporally extended actions for deterministic maneuvers and policy
gradients for the choices between them. See
[Sutton, Precup and Singh on options](https://people.cs.umass.edu/~barto/courses/cs687/Sutton-Precup-Singh-AIJ99.pdf)
and [Schulman et al. on PPO](https://arxiv.org/abs/1707.06347).

## Transfer test

- Freeze training, calibration and held-out approach families before learning.
  Group every start offset and mirror of the same underlying arc in one split.
  Preserve its physical state and clock at each offset. Include early and late
  starts on the same arc, and vary approach geometry and energy across unseen
  families.
- Include starts where Poly already lands cleanly and starts where the timing
  or type of a correction can materially change the landing. Establish those
  capabilities on development arcs. Reserve separate origins for confirmation.
- Compare the sequential policy with immediate Poly, the one-decision PPO
  baseline, and fixed correction schedules. Use the same executor and verify
  comparable target landings, fuel, overshoot and reverse travel on held-out
  families. Record correction requests, rejected requests, accepted maneuvers,
  forced transitions, and planner work.
- Measure the physical state and time at the first intervention and at commit.
  Starts that expose the same useful window should allow the policy to find it
  from either offset. Starts that miss that window test the next available
  decision. Count cases where the planner benefits from waiting or adapting its
  choice, alongside cases where skipping correction preserves a clean landing.
- Freeze checkpoints and the primary-seed rule before testing. Report
  variability across training seeds and seal the paired flights. Comparable
  outcomes across a broader range of conditions can demonstrate value.
