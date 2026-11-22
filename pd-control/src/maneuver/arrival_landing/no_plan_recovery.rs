use super::*;

#[cfg(test)]
mod tests;

/// A recovery starts only after the complete caller-supplied bank is empty.
/// The initial bank survives independently of the search at the real handoff.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct NoPlanRecoveryFeedback {
    pub initial_no_plan: LandingSearchFeedback,
    pub prefix_attempts: Vec<PrefixAttempt>,
    pub mode: RecoveryMode,
    pub prefix_ticks: Option<u64>,
    pub handoff_observation: Option<Observation>,
    pub retry_outcome: Option<RetryOutcome>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub post_arrest_brake: Option<PostArrestBrakeFeedback>,
    pub vertical_hold: bool,
    pub native_end: Option<NativeEndV1>,
}

/// Brake forecasts made at the arrested state after its direct bank failed.
/// Keep the direct retry and the actual post-brake retry separately observable.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PostArrestBrakeFeedback {
    pub prefix_attempts: Vec<PrefixAttempt>,
    pub prefix_ticks: Option<u64>,
    pub handoff_observation: Option<Observation>,
    pub retry_outcome: Option<RetryOutcome>,
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum RecoveryMode {
    HorizontalBrake,
    VerticalArrest,
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum RetryOutcome {
    VerifiedLanding,
    NoPlan,
    ForecastBudget,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PrefixAttempt {
    pub duration_ticks: u64,
    pub outcome: PrefixOutcome,
    pub forecast_steps: u64,
    pub forecast_handoff: Option<Observation>,
    pub chosen_candidate_index: Option<usize>,
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PrefixOutcome {
    OutsideHorizon,
    BrakingComplete,
    PrefixContact,
    NoArrestReserve,
    NoPlan,
    ForecastBudget,
    VerifiedLanding,
}

#[derive(Clone, Copy, Debug)]
pub(super) enum RecoveryPhase {
    Disabled,
    Armed,
    Brake { sign: f64, handoff_tick: u64 },
    Arrest,
    Hold { altitude_m: f64 },
}

// Protect live rows all the way to the original deadline, including when the
// only available response is to stay upright until native termination.
const BRAKE_TICKS: [u64; 4] = [60, 120, 180, 240];
const MIN_BRAKING_SPEED_MPS: f64 = 1.0;
const ARREST_RESERVE_M: f64 = 2.0;
const ARREST_EXIT_SPEED_MPS: f64 = 0.5;
const ARREST_REENTER_SPEED_MPS: f64 = 2.0;

fn horizontal_brake(o: &Observation, sign: f64) -> Option<Command> {
    (o.velocity_mps.x * sign > MIN_BRAKING_SPEED_MPS && o.fuel_kg > 0.0).then_some(Command {
        throttle_frac: 1.0,
        target_attitude_rad: -sign * std::f64::consts::FRAC_PI_2,
    })
}

fn recovered(o: &Observation) -> bool {
    o.fuel_kg > 0.0
        && o.velocity_mps.y.abs() <= ARREST_EXIT_SPEED_MPS
        && o.attitude_rad.cos() > 1.0 - 1e-10
        && o.angular_rate_radps.abs() < 1e-6
}

fn vertical_command(ctx: &RunContext, o: &Observation, hold_altitude_m: Option<f64>) -> Command {
    let alignment = o.attitude_rad.cos();
    let throttle_frac = if alignment <= 0.0 || o.fuel_kg <= 0.0 {
        0.0
    } else if o.velocity_mps.y
        < -hold_altitude_m.map_or(ARREST_EXIT_SPEED_MPS, |_| ARREST_REENTER_SPEED_MPS)
    {
        1.0
    } else {
        // Arrest upwards drift and trim hover at the captured height. The native
        // engine maps positive commands into [min_throttle, 1].
        let height_error = hold_altitude_m.map_or(0.0, |height| height - o.position_m.y);
        let target_accel = o.gravity_mps2 + height_error.clamp(-2.0, 2.0) - 2.0 * o.velocity_mps.y;
        let applied = target_accel * o.mass_kg / (ctx.vehicle.max_thrust_n * alignment);
        if applied <= 0.0 {
            0.0
        } else {
            ((applied - ctx.vehicle.min_throttle_frac) / (1.0 - ctx.vehicle.min_throttle_frac))
                .clamp(1e-6, 1.0)
        }
    };
    Command {
        throttle_frac,
        target_attitude_rad: 0.0,
    }
}

fn frame_with_phase(command: Command, phase: &str) -> ControllerFrame {
    let mut frame = ControllerFrame::command_only(command);
    frame.phase = Some(phase.into());
    frame
}

fn verified_brake_ticks(attempts: &[PrefixAttempt]) -> Option<u64> {
    attempts
        .last()
        .filter(|attempt| attempt.outcome == PrefixOutcome::VerifiedLanding)
        .map(|attempt| attempt.duration_ticks)
}

impl ArrivalLandingController {
    /// Enable powered recovery of a complete explicit-bank NoPlan on a flat pad
    /// mission. Retained-tick continuations may opt in before their first frame.
    pub fn enable_no_plan_recovery(&mut self) -> Result<(), String> {
        if self.closed
            || self.selection.selection_observation.is_some()
            || self.program.arrival.is_some()
            || !self.program.land
            || self.explicit_candidates.is_none()
            || self.explicit_recovery
        {
            return Err(
                "NoPlan recovery requires a landing-only explicit candidate grid before execution"
                    .into(),
            );
        }
        if self
            .ctx
            .world
            .terrain
            .points()
            .iter()
            .any(|p| p.y != self.ctx.target_pad.surface_y_m)
        {
            return Err("NoPlan recovery requires flat terrain at target-pad height".into());
        }
        self.no_plan_recovery = RecoveryPhase::Armed;
        Ok(())
    }

    // This bank is private until its complete native search succeeds. Charge
    // even a discarded or resource-limited forecast to the one external ledger.
    fn probe_bank(&mut self, o: &Observation, allowance: u64) -> Result<Option<Self>, String> {
        let mut trial = Self::with_explicit_candidates_from_tick(
            &self.scenario,
            self.program.clone(),
            self.explicit_candidates.as_ref().unwrap().clone(),
            o.physics_step,
            false,
        )?;
        let result = trial.select(o, allowance);
        self.selection.forecast_steps += trial.selection.forecast_steps;
        self.selection.actuation_checks += trial.selection.actuation_checks;
        match result {
            Ok(()) => Ok(Some(trial)),
            Err(reason) if reason == "landing forecast resource limit" => Ok(None),
            Err(reason) => Err(reason),
        }
    }

    fn recovery_step(
        &mut self,
        state: &mut SimulationState,
        ceiling: u64,
    ) -> Result<ContactClassification, PrefixOutcome> {
        if self.selection.forecast_steps >= ceiling {
            return Err(PrefixOutcome::ForecastBudget);
        }
        self.selection.forecast_steps += 1;
        Ok(state.step_physics_and_classify_contact(&self.ctx))
    }

    // Check whether the *native* upright turn and arrest can finish above the
    // ground with fuel left. This clone is discarded before the pad-bank probe.
    fn check_arrest_reserve(
        &mut self,
        mut state: SimulationState,
        ceiling: u64,
    ) -> Result<(), PrefixOutcome> {
        while state.physics_step + 2 <= self.deadline {
            let o = state.build_observation(&self.ctx);
            if o.fuel_kg <= 0.0
                || o.touchdown_clearance_m.min(o.min_hull_clearance_m) < ARREST_RESERVE_M
            {
                break;
            }
            if recovered(&o) {
                return Ok(());
            }
            state.set_command(vertical_command(&self.ctx, &o, None));
            for _ in 0..2 {
                if self.recovery_step(&mut state, ceiling)? != ContactClassification::None
                    || state
                        .min_touchdown_clearance_m
                        .min(state.min_hull_clearance_m)
                        < ARREST_RESERVE_M
                {
                    return Err(PrefixOutcome::NoArrestReserve);
                }
            }
        }
        Err(PrefixOutcome::NoArrestReserve)
    }

    fn probe_brake(
        &mut self,
        o: &Observation,
        sign: f64,
        attempt: &mut PrefixAttempt,
        ceiling: u64,
    ) -> Result<PrefixOutcome, String> {
        let end = o.physics_step + attempt.duration_ticks;
        if end >= self.deadline {
            return Ok(PrefixOutcome::OutsideHorizon);
        }
        let mut state = self.state_at(o)?;
        // The scenario may start before a retained airborne handoff. The
        // reserve applies only to this projected prefix and upright arrest.
        state.min_touchdown_clearance_m = o.touchdown_clearance_m;
        state.min_hull_clearance_m = o.min_hull_clearance_m;
        while state.physics_step < end {
            let Some(command) = horizontal_brake(&state.build_observation(&self.ctx), sign) else {
                return Ok(PrefixOutcome::BrakingComplete);
            };
            state.set_command(command);
            for _ in 0..2 {
                match self.recovery_step(&mut state, ceiling) {
                    Ok(ContactClassification::None) => {}
                    Ok(_) => return Ok(PrefixOutcome::PrefixContact),
                    Err(outcome) => return Ok(outcome),
                }
            }
        }
        let handoff = state.build_observation(&self.ctx);
        attempt.forecast_handoff = Some(handoff.clone());
        if let Err(outcome) = self.check_arrest_reserve(state, ceiling) {
            return Ok(outcome);
        }
        // Leave at least the observed cost of a complete identical bank for the
        // actual post-prefix handoff. Live rows were reserved separately.
        let allowance = ceiling.saturating_sub(self.selection.forecast_steps) / 2;
        let Some(trial) = self.probe_bank(&handoff, allowance)? else {
            return Ok(PrefixOutcome::ForecastBudget);
        };
        attempt.chosen_candidate_index = trial.selection.chosen_candidate_index;
        Ok(if trial.selection.no_plan {
            PrefixOutcome::NoPlan
        } else {
            PrefixOutcome::VerifiedLanding
        })
    }

    fn probe_brake_prefixes(
        &mut self,
        o: &Observation,
        ceiling: u64,
    ) -> Result<Vec<PrefixAttempt>, String> {
        let mut attempts = Vec::new();
        let sign = o.velocity_mps.x.signum();
        for duration_ticks in BRAKE_TICKS {
            let before = self.selection.forecast_steps;
            let mut attempt = PrefixAttempt {
                duration_ticks,
                outcome: PrefixOutcome::NoPlan,
                forecast_steps: 0,
                forecast_handoff: None,
                chosen_candidate_index: None,
            };
            let outcome = self.probe_brake(o, sign, &mut attempt, ceiling)?;
            attempt.outcome = outcome;
            attempt.forecast_steps = self.selection.forecast_steps - before;
            attempts.push(attempt);
            if !matches!(
                outcome,
                PrefixOutcome::NoPlan | PrefixOutcome::NoArrestReserve
            ) {
                break;
            }
        }
        Ok(attempts)
    }

    fn begin_recovery(&mut self, o: &Observation, ceiling: u64) -> Result<(), String> {
        let initial_no_plan = self.selection.clone();
        self.no_plan_recovery = RecoveryPhase::Arrest;
        let prefix_attempts = self.probe_brake_prefixes(o, ceiling)?;
        let prefix_ticks = verified_brake_ticks(&prefix_attempts);
        let mode = if let Some(duration_ticks) = prefix_ticks {
            self.no_plan_recovery = RecoveryPhase::Brake {
                sign: o.velocity_mps.x.signum(),
                handoff_tick: o.physics_step + duration_ticks,
            };
            RecoveryMode::HorizontalBrake
        } else {
            RecoveryMode::VerticalArrest
        };
        let feedback = NoPlanRecoveryFeedback {
            initial_no_plan,
            prefix_attempts,
            mode,
            prefix_ticks,
            handoff_observation: None,
            retry_outcome: None,
            post_arrest_brake: None,
            vertical_hold: false,
            native_end: None,
        };
        self.selection.no_plan_recovery = Some(Box::new(feedback));
        Ok(())
    }

    fn retry_live_bank(&mut self, o: &Observation, ceiling: u64) -> Result<RetryOutcome, String> {
        let allowance = ceiling.saturating_sub(self.selection.forecast_steps);
        let trial = self.probe_bank(o, allowance)?;
        let mut feedback = self.selection.no_plan_recovery.take().unwrap();
        let outcome = if let Some(trial) = trial {
            let (steps, checks) = (
                self.selection.forecast_steps,
                self.selection.actuation_checks,
            );
            self.selection = trial.selection;
            self.selection.forecast_steps = steps;
            self.selection.actuation_checks = checks;
            self.burn_start = trial.burn_start;
            self.reference_end = trial.reference_end;
            self.hold_attitude = trial.hold_attitude;
            if self.selection.no_plan {
                RetryOutcome::NoPlan
            } else {
                RetryOutcome::VerifiedLanding
            }
        } else {
            RetryOutcome::ForecastBudget
        };
        if let Some(post_arrest) = &mut feedback.post_arrest_brake {
            post_arrest.handoff_observation = Some(o.clone());
            post_arrest.retry_outcome = Some(outcome);
        } else {
            feedback.handoff_observation = Some(o.clone());
            feedback.retry_outcome = Some(outcome);
        }
        if self.selection.no_plan {
            self.no_plan_recovery = RecoveryPhase::Hold {
                altitude_m: o.position_m.y,
            };
            feedback.vertical_hold = true;
        } else {
            self.no_plan_recovery = RecoveryPhase::Disabled;
        }
        self.selection.no_plan_recovery = Some(feedback);
        Ok(outcome)
    }

    fn brake_after_arrest(
        &mut self,
        o: &Observation,
        ceiling: u64,
    ) -> Result<Option<ControllerFrame>, String> {
        let sign = o.velocity_mps.x.signum();
        let Some(command) = horizontal_brake(o, sign) else {
            return Ok(None);
        };
        let prefix_attempts = self.probe_brake_prefixes(o, ceiling)?;
        let prefix_ticks = verified_brake_ticks(&prefix_attempts);
        let feedback = self.selection.no_plan_recovery.as_mut().unwrap();
        feedback.post_arrest_brake = Some(PostArrestBrakeFeedback {
            prefix_attempts,
            prefix_ticks,
            handoff_observation: None,
            retry_outcome: None,
        });
        let Some(duration_ticks) = prefix_ticks else {
            return Ok(None);
        };
        feedback.vertical_hold = false;
        self.no_plan_recovery = RecoveryPhase::Brake {
            sign,
            handoff_tick: o.physics_step + duration_ticks,
        };
        Ok(Some(frame_with_phase(command, "no_plan_horizontal_brake")))
    }

    pub(super) fn recovery_frame(
        &mut self,
        o: &Observation,
        forecast_ceiling: u64,
    ) -> Result<Option<ControllerFrame>, String> {
        if o.physics_step >= self.deadline {
            return Err("NoPlan recovery reached the original deadline".into());
        }
        let live_reserve = self.deadline - o.physics_step;
        let ceiling = forecast_ceiling.saturating_sub(live_reserve);
        if matches!(self.no_plan_recovery, RecoveryPhase::Armed) {
            self.begin_recovery(o, ceiling)?;
            if matches!(self.no_plan_recovery, RecoveryPhase::Arrest) && recovered(o) {
                // The complete initial bank already failed at exactly this
                // upright, arrested observation. Hold without a duplicate search.
                let feedback = self.selection.no_plan_recovery.as_mut().unwrap();
                self.no_plan_recovery = RecoveryPhase::Hold {
                    altitude_m: o.position_m.y,
                };
                feedback.vertical_hold = true;
            }
        }
        match self.no_plan_recovery {
            RecoveryPhase::Brake { sign, handoff_tick } if o.physics_step < handoff_tick => {
                if let Some(command) = horizontal_brake(o, sign) {
                    return Ok(Some(frame_with_phase(command, "no_plan_horizontal_brake")));
                }
                // A changed live state may have exhausted its horizontal speed.
                // The retry still starts at the observed state.
                self.retry_live_bank(o, ceiling)?;
            }
            RecoveryPhase::Brake { .. } => {
                self.retry_live_bank(o, ceiling)?;
            }
            RecoveryPhase::Arrest if recovered(o) => {
                // A completed NoPlan from the arrested state may admit a brake
                // that was infeasible on entry. Search once at this live state.
                if self.retry_live_bank(o, ceiling)? == RetryOutcome::NoPlan
                    && let Some(frame) = self.brake_after_arrest(o, ceiling)?
                {
                    return Ok(Some(frame));
                }
            }
            RecoveryPhase::Arrest => {
                return Ok(Some(frame_with_phase(
                    vertical_command(&self.ctx, o, None),
                    "no_plan_vertical_arrest",
                )));
            }
            _ => {}
        }
        if let RecoveryPhase::Hold { altitude_m } = self.no_plan_recovery {
            return Ok(Some(frame_with_phase(
                vertical_command(&self.ctx, o, Some(altitude_m)),
                "no_plan_vertical_hold",
            )));
        }
        Ok(None)
    }
}
