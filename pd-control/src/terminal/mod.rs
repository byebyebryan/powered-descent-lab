use std::collections::BTreeMap;

use crate::guidance::{StateTargetRequest, allocate_accel_command, required_control_accel};
use crate::kit::{ControllerFrameBuilder, ControllerView, metric, phase, standard_marker};
use crate::{Controller, ControllerFrame, TelemetryValue};
use pd_core::{Command, Observation, RunContext};
use serde::Serialize;

mod config;
mod planning;
mod state;
mod terrain;

pub use config::{TerminalPdgControllerConfig, TerminalPdgResolvedConfigV1};
use planning::*;
use state::*;
pub(crate) use state::{
    TerminalEntryAssessment, TerminalEntryMode, TerminalEntryRequest, TerminalEntryTerrainPolicy,
};

use terrain::{TerrainClearanceRequest, estimate_candidate_terrain_clearance};

const TERMINAL_GATE_LONG_CAPTURE_BURN_TIME_MAX_S: f64 = 30.0;
const TERMINAL_GATE_CANDIDATE_TIME_EPS_S: f64 = 1e-6;
const TERMINAL_GUIDANCE_TIME_FLOOR_S: f64 = 0.5;
// Local hover-avoidance horizon for centered terminal settle; intentionally
// independent of the scenario's simulation stop time.
const SETTLED_DESCENT_TIME_HORIZON_S: f64 = 3.0;
const SETTLED_CENTERING_END_CLEARANCE_M: f64 = 8.0;
const TERRAIN_CLEARANCE_MIN_SAMPLE_COUNT: usize = 16;
const TERRAIN_CLEARANCE_MAX_SAMPLE_COUNT: usize = 96;
const TERRAIN_CLEARANCE_MAX_TIME_STEP_S: f64 = 0.35;
const TERRAIN_CLEARANCE_MAX_HORIZONTAL_STEP_M: f64 = 8.0;
const TERRAIN_CLEARANCE_MARGIN_M: f64 = 10.0;
const TERRAIN_OBSTACLE_RELIEF_FLOOR_M: f64 = TERRAIN_CLEARANCE_MARGIN_M;
const TERRAIN_CLEARANCE_UNCONSTRAINED_M: f64 = 1.0e6;

#[derive(Clone, Copy, Debug, Default, PartialEq)]
struct TouchdownRescueLateralTarget {
    sign: f64,
    weight: f64,
}

fn touchdown_rescue_lateral_target(
    dx_m: f64,
    vx_mps: f64,
    inside_pad: bool,
    outside_closing_target_mps: f64,
    inside_pad_safe_vx_mps: f64,
    full_tilt_vx_mps: f64,
    zero_vx_mps: f64,
) -> TouchdownRescueLateralTarget {
    if inside_pad {
        if vx_mps.abs() <= zero_vx_mps {
            return TouchdownRescueLateralTarget::default();
        }
        let vx_excess_mps = (vx_mps.abs() - inside_pad_safe_vx_mps).max(0.0);
        let full_tilt_excess_mps = (full_tilt_vx_mps - inside_pad_safe_vx_mps).max(1e-3);
        return TouchdownRescueLateralTarget {
            sign: -vx_mps.signum(),
            weight: (vx_excess_mps / full_tilt_excess_mps).clamp(0.0, 1.0),
        };
    }

    if dx_m.abs() <= 1e-3 {
        return TouchdownRescueLateralTarget::default();
    }
    let target_vx_mps = dx_m.signum() * outside_closing_target_mps.max(0.0);
    let vx_error_mps = target_vx_mps - vx_mps;
    if vx_error_mps.abs() <= 1e-3 {
        return TouchdownRescueLateralTarget::default();
    }
    TouchdownRescueLateralTarget {
        sign: vx_error_mps.signum(),
        weight: (vx_error_mps.abs() / full_tilt_vx_mps.max(1e-3)).clamp(0.0, 1.0),
    }
}

fn direct_transfer_terminal_command(
    request: StateTargetRequest,
    max_thrust_accel_mps2: f64,
    max_tilt_rad: f64,
    min_throttle_frac: f64,
) -> Command {
    let mut accel = required_control_accel(request);
    // Direct transfer resolves a fresh time-to-go each tick. Keep the PDG
    // position gain and critically damp horizontal motion toward the pad.
    let position_gain = 6.0 / request.time_to_go_s.max(1e-3).powi(2);
    let lateral = position_gain * request.position_error_m.x
        - 2.0 * position_gain.sqrt() * request.velocity_mps.x;
    let lift = accel.y.clamp(0.0, max_thrust_accel_mps2);
    let lateral_limit = (max_thrust_accel_mps2.powi(2) - lift.powi(2))
        .max(0.0)
        .sqrt();
    accel.x = lateral.clamp(-lateral_limit, lateral_limit);

    let mut command = allocate_accel_command(accel, max_thrust_accel_mps2, max_tilt_rad);
    // The allocator returns the desired fraction of maximum thrust. Positive
    // engine commands span the interval from minimum thrust to full thrust.
    command.throttle_frac =
        command_throttle_for_applied_throttle(command.throttle_frac, min_throttle_frac);
    command
}

fn required_braking_accel_mps2(
    current_down_speed_mps: f64,
    target_down_speed_mps: f64,
    braking_distance_m: f64,
) -> f64 {
    let speed_delta_sq_m2ps2 = ((current_down_speed_mps * current_down_speed_mps)
        - (target_down_speed_mps * target_down_speed_mps))
        .max(0.0);
    speed_delta_sq_m2ps2 / (2.0 * braking_distance_m.max(1e-6))
}

fn vertical_authority_tilt_limit_rad(
    required_upward_accel_mps2: f64,
    max_thrust_accel_mps2: f64,
    configured_tilt_limit_rad: f64,
) -> f64 {
    let required_thrust_ratio =
        (required_upward_accel_mps2.max(0.0) / max_thrust_accel_mps2.max(1e-6)).clamp(0.0, 1.0);
    required_thrust_ratio
        .acos()
        .min(configured_tilt_limit_rad.max(0.0))
}

/// Research readback of the coordinated braking command when it wins dispatch.
#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
pub struct CoordinatedBrakingSample {
    pub tick: u64,
    pub nominal_ax_mps2: f64,
    pub requested_ax_mps2: f64,
    pub requested_ay_mps2: f64,
    pub suppressed: bool,
}

#[derive(Default)]
struct CoordinatedBrakingProbe {
    suppress_centerward: bool,
    sample: Option<CoordinatedBrakingSample>,
    center_during_settle: bool,
    centering_sample: Option<SettledCenteringSample>,
}

/// Readback of an opt-in centering command during ordinary settled descent.
#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
pub struct SettledCenteringSample {
    pub tick: u64,
    pub time_budget_s: f64,
    pub reference_inward_speed_mps: f64,
    pub requested_ax_mps2: f64,
    pub requested_ay_mps2: f64,
}

#[derive(Clone, Debug)]
pub struct TerminalPdgController {
    config: TerminalPdgControllerConfig,
    last_phase: Option<String>,
    last_mode: Option<GuidanceMode>,
    nominal_ready_ticks: u32,
    latest_safe_release_ticks: u32,
    touchdown_settle_active: bool,
    guidance_plan_retention_enabled: bool,
    guidance_plan_admitted: bool,
    guidance_plan_completed: bool,
    guidance_plan: Option<TerminalGuidancePlan>,
    guidance_replan_count: u32,
    ballistic_landing_duration_fallback_enabled: bool,
    ballistic_landing_countdown_enabled: bool,
    ballistic_landing_braking_guard_enabled: bool,
    ballistic_landing_body_centering_enabled: bool,
    ballistic_terminal_coordination_enabled: bool,
}

impl Default for TerminalPdgController {
    fn default() -> Self {
        Self::new(TerminalPdgControllerConfig::default())
    }
}

impl TerminalPdgController {
    pub fn resolved_configuration(&self) -> TerminalPdgResolvedConfigV1 {
        TerminalPdgResolvedConfigV1 {
            schema_version: 1,
            tuning: self.config.clone(),
            guidance_plan_retention_enabled: self.guidance_plan_retention_enabled,
            ballistic_landing_duration_fallback_enabled: self
                .ballistic_landing_duration_fallback_enabled,
            ballistic_landing_countdown_enabled: self.ballistic_landing_countdown_enabled,
            ballistic_landing_braking_guard_enabled: self.ballistic_landing_braking_guard_enabled,
            ballistic_landing_body_centering_enabled: self.ballistic_landing_body_centering_enabled,
            ballistic_terminal_coordination_enabled: self.ballistic_terminal_coordination_enabled,
        }
    }

    /// Construct a fresh controller from the complete effective configuration.
    /// Runtime plan state is deliberately excluded and is never restored here.
    pub fn from_resolved_configuration(
        config: &TerminalPdgResolvedConfigV1,
    ) -> Result<Self, String> {
        config.validate()?;
        let mut controller = Self::new(config.tuning.clone());
        controller.guidance_plan_retention_enabled = config.guidance_plan_retention_enabled;
        controller.ballistic_landing_duration_fallback_enabled =
            config.ballistic_landing_duration_fallback_enabled;
        controller.ballistic_landing_countdown_enabled = config.ballistic_landing_countdown_enabled;
        controller.ballistic_landing_braking_guard_enabled =
            config.ballistic_landing_braking_guard_enabled;
        controller.ballistic_landing_body_centering_enabled =
            config.ballistic_landing_body_centering_enabled;
        controller.ballistic_terminal_coordination_enabled =
            config.ballistic_terminal_coordination_enabled;
        Ok(controller)
    }

    /// Keep nominal lateral acceleration when adding early vertical braking,
    /// and remove inherited trim for body-contained low-energy touchdown.
    /// Explicit experimental adapter only; ordinary defaults remain unchanged.
    pub fn with_ballistic_terminal_coordination(mut self) -> Self {
        self.ballistic_terminal_coordination_enabled = true;
        self.ballistic_landing_braking_guard_enabled = true;
        self.ballistic_landing_body_centering_enabled = true;
        self
    }

    /// Opt-in rescue centering uses the full rotated hull/feet pad footprint.
    /// It does not change nominal guidance, braking authority or entry policy.
    pub fn with_ballistic_landing_body_centering(mut self) -> Self {
        self.ballistic_landing_body_centering_enabled = true;
        self
    }

    /// Experimental ballistic fallback descent only. Reuse touchdown rescue
    /// before its final-height trigger when the nominal command spends the
    /// existing braking envelope. Ordinary terminal/transfer defaults stay off.
    pub fn with_ballistic_landing_braking_guard(mut self) -> Self {
        self.ballistic_landing_braking_guard_enabled = true;
        self
    }

    /// Explicitly reuse the maintained final-waypoint plan lifecycle. This
    /// enables retention only; callers still own entry timing and terrain proof.
    pub fn with_waypoint_guidance_plan_retention(mut self) -> Self {
        self.set_guidance_plan_retention_enabled(true);
        self
    }

    /// Opt-in countdown for the first selected ballistic duration fallback.
    /// Revalidate its remaining fit every update; release once on expiry or
    /// infeasibility. Ordinary and authored-waypoint retention stay unchanged.
    pub fn with_ballistic_landing_countdown(mut self) -> Self {
        self.ballistic_landing_duration_fallback_enabled = true;
        self.ballistic_landing_countdown_enabled = true;
        self
    }

    /// Experimental ballistic adapter and live descent share one failure-only
    /// state-derived horizon. Ordinary constructors leave this disabled.
    pub fn with_ballistic_landing_duration_fallback(mut self) -> Self {
        self.ballistic_landing_duration_fallback_enabled = true;
        self
    }

    /// Opt-in planner adapter. The caller must already establish a target-directed
    /// ballistic approach; this assessment does not certify a transfer or terrain.
    /// Controller defaults and the existing transfer entry policy are unchanged.
    pub fn ballistic_entry_ready(
        &self,
        ctx: &RunContext,
        observation: &Observation,
        projected_lateral_miss_m: f64,
        ready_ticks: &mut u32,
    ) -> bool {
        if observation.velocity_mps.y >= 0.0
            || observation.height_above_target_m <= ctx.vehicle.geometry.touchdown_base_offset_m
            || !projected_lateral_miss_m.is_finite()
        {
            *ready_ticks = 0;
            return false;
        }
        let gate = self.assess_terminal_entry(
            ctx,
            observation,
            TerminalEntryRequest {
                lateral_dx_m: projected_lateral_miss_m,
                ready_ticks: *ready_ticks,
                terrain_policy: TerminalEntryTerrainPolicy::Ignore,
            },
        );
        *ready_ticks = gate.ready_ticks;
        gate.is_ready() && gate.required_accel_ratio.is_finite() && gate.required_accel_ratio <= 1.0
    }

    pub fn new(config: TerminalPdgControllerConfig) -> Self {
        Self {
            config,
            last_phase: None,
            last_mode: None,
            nominal_ready_ticks: 0,
            latest_safe_release_ticks: 0,
            touchdown_settle_active: false,
            guidance_plan_retention_enabled: false,
            guidance_plan_admitted: false,
            guidance_plan_completed: false,
            guidance_plan: None,
            guidance_replan_count: 0,
            ballistic_landing_duration_fallback_enabled: false,
            ballistic_landing_countdown_enabled: false,
            ballistic_landing_braking_guard_enabled: false,
            ballistic_landing_body_centering_enabled: false,
            ballistic_terminal_coordination_enabled: false,
        }
    }

    pub(crate) fn assess_terminal_entry(
        &self,
        ctx: &RunContext,
        observation: &Observation,
        request: TerminalEntryRequest,
    ) -> TerminalEntryAssessment {
        if request.terrain_policy == TerminalEntryTerrainPolicy::Ignore
            && self.config.terrain_clearance_enabled
        {
            let mut dynamics_config = self.config.clone();
            dynamics_config.terrain_clearance_enabled = false;
            let mut dynamics = Self::new(dynamics_config);
            dynamics.ballistic_landing_duration_fallback_enabled =
                self.ballistic_landing_duration_fallback_enabled;
            return dynamics.assess_terminal_entry(ctx, observation, request);
        }

        let view = ControllerView::new(ctx, observation);
        let dx_m = view.target_dx_m();
        let height_above_target_m = view.height_above_target_m().max(0.0);
        let touchdown_clearance_m = view.touchdown_clearance_m();
        let dy_m = -height_above_target_m;
        let vx_mps = view.observation.velocity_mps.x;
        let vy_up_mps = view.observation.velocity_mps.y;
        let max_thrust_accel_mps2 =
            view.ctx.vehicle.max_thrust_n / view.observation.mass_kg.max(1.0);
        let nominal_thrust_accel_mps2 =
            max_thrust_accel_mps2 * self.config.terminal_gate_nominal_ratio;
        let gravity_mps2 = view.observation.gravity_mps2;
        let touchdown_center_limit_m = (view.observation.target_pad_half_width_m
            - view.ctx.vehicle.geometry.touchdown_half_span_m)
            .max(0.0);

        let latest_safe = self.latest_safe_candidate(
            &view,
            dx_m,
            dy_m,
            touchdown_clearance_m,
            request.lateral_dx_m,
            vx_mps,
            vy_up_mps,
            max_thrust_accel_mps2,
            gravity_mps2,
            view.observation.target_pad_half_width_m,
            touchdown_center_limit_m,
        );
        let nominal = self.best_nominal_candidate(
            &view,
            dx_m,
            dy_m,
            touchdown_clearance_m,
            request.lateral_dx_m,
            vx_mps,
            vy_up_mps,
            max_thrust_accel_mps2,
            nominal_thrust_accel_mps2,
            gravity_mps2,
            view.observation.target_pad_half_width_m,
            touchdown_center_limit_m,
        );

        let nominal_ready_ticks = if nominal.ready {
            request.ready_ticks.saturating_add(1)
        } else {
            0
        };
        let (mode, ready_ticks, selected) = if latest_safe.latest_safe_margin_s <= 0.0 {
            (TerminalEntryMode::LatestSafe, 0, latest_safe.best_candidate)
        } else if nominal.ready && nominal_ready_ticks >= self.config.terminal_gate_hysteresis_ticks
        {
            (
                TerminalEntryMode::NominalReady,
                nominal_ready_ticks,
                nominal.best_candidate,
            )
        } else {
            (
                TerminalEntryMode::Pending,
                nominal_ready_ticks,
                nominal.best_candidate,
            )
        };

        TerminalEntryAssessment {
            mode,
            ready_ticks,
            burn_time_s: selected.burn_time_s,
            latest_safe_margin_s: latest_safe.latest_safe_margin_s,
            required_accel_ratio: selected.required_accel_ratio,
            terrain_min_clearance_m: selected.terrain_min_clearance_m,
            terrain_clearance_safe: selected.terrain_clearance_safe,
            deferred: false,
        }
    }

    pub(crate) fn set_guidance_plan_retention_enabled(&mut self, enabled: bool) {
        self.guidance_plan_retention_enabled = enabled;
        if !enabled {
            self.guidance_plan_admitted = false;
            self.guidance_plan_completed = false;
            self.guidance_plan = None;
            self.guidance_replan_count = 0;
        }
    }

    #[cfg(test)]
    pub(crate) fn guidance_plan_retention_enabled(&self) -> bool {
        self.guidance_plan_retention_enabled
    }

    fn phase_for_height(&self, height_above_target_m: f64) -> &'static str {
        if height_above_target_m > self.config.vy_low_alt_cap_alt_m {
            phase::DESCENT
        } else if height_above_target_m > self.config.vy_touch_cap_alt_m {
            phase::FLARE
        } else {
            phase::TOUCHDOWN
        }
    }

    fn compute_command_state(
        &mut self,
        view: &ControllerView<'_>,
        routed_direct_transfer: bool,
    ) -> TerminalCommandState {
        let dx_m = view.target_dx_m();
        let height_above_target_m = view.height_above_target_m().max(0.0);
        let touchdown_clearance_m = view.touchdown_clearance_m();
        let dy_m = -height_above_target_m;
        let vx_mps = view.observation.velocity_mps.x;
        let vy_up_mps = view.observation.velocity_mps.y;
        let max_thrust_accel_mps2 =
            view.ctx.vehicle.max_thrust_n / view.observation.mass_kg.max(1.0);
        let nominal_thrust_accel_mps2 =
            max_thrust_accel_mps2 * self.config.terminal_gate_nominal_ratio;
        let gravity_mps2 = view.observation.gravity_mps2;
        let projection = estimate_target_y_projection(
            dx_m,
            dy_m,
            vx_mps,
            vy_up_mps,
            view.observation.position_m.y,
            gravity_mps2,
        );
        let lateral_dx_m = projection.projected_dx_m;
        let touchdown_center_limit_m = (view.observation.target_pad_half_width_m
            - view.ctx.vehicle.geometry.touchdown_half_span_m)
            .max(0.0);

        let latest_safe = self.latest_safe_candidate(
            view,
            dx_m,
            dy_m,
            touchdown_clearance_m,
            lateral_dx_m,
            vx_mps,
            vy_up_mps,
            max_thrust_accel_mps2,
            gravity_mps2,
            view.observation.target_pad_half_width_m,
            touchdown_center_limit_m,
        );
        let nominal = self.best_nominal_candidate(
            view,
            dx_m,
            dy_m,
            touchdown_clearance_m,
            lateral_dx_m,
            vx_mps,
            vy_up_mps,
            max_thrust_accel_mps2,
            nominal_thrust_accel_mps2,
            gravity_mps2,
            view.observation.target_pad_half_width_m,
            touchdown_center_limit_m,
        );

        if nominal.ready {
            self.nominal_ready_ticks = self.nominal_ready_ticks.saturating_add(1);
        } else {
            self.nominal_ready_ticks = 0;
        }

        let nominal_ready =
            nominal.ready && self.nominal_ready_ticks >= self.config.terminal_gate_hysteresis_ticks;
        let guidance_mode =
            self.select_guidance_mode(latest_safe.latest_safe_margin_s, nominal_ready);

        let selected_candidate = match guidance_mode {
            GuidanceMode::LatestSafe => latest_safe.best_candidate,
            GuidanceMode::NominalReady | GuidanceMode::NominalPending => nominal.best_candidate,
        };

        let max_tilt_rad = self.resolve_max_tilt(
            touchdown_clearance_m,
            dx_m,
            vx_mps,
            dy_m,
            vy_up_mps,
            max_thrust_accel_mps2,
            lateral_dx_m,
            gravity_mps2,
            view.observation.target_pad_half_width_m,
        );
        let desired_vertical_speed_mps = self.desired_terminal_vertical_speed(
            touchdown_clearance_m,
            lateral_dx_m,
            touchdown_center_limit_m,
            max_thrust_accel_mps2,
            max_tilt_rad,
            vx_mps,
            vy_up_mps,
            gravity_mps2,
        );
        let candidate_burn_time_s = selected_candidate.burn_time_s;
        self.update_guidance_plan_admission(candidate_burn_time_s, vy_up_mps);
        let vertical_braking_margin_m = self.vertical_braking_margin_m(
            touchdown_clearance_m,
            vy_up_mps,
            view.observation.attitude_rad,
            max_thrust_accel_mps2,
            gravity_mps2,
        );
        let mut plan_release_reason = if self.guidance_plan_retention_enabled
            && self.guidance_plan_admitted
            && !self.guidance_plan_completed
        {
            self.guidance_plan_release_reason(
                vy_up_mps,
                lateral_dx_m,
                touchdown_center_limit_m,
                vx_mps,
                latest_safe.latest_safe_margin_s,
                vertical_braking_margin_m,
            )
        } else {
            None
        };
        if plan_release_reason.is_some() {
            self.guidance_plan_completed = true;
            self.guidance_plan = None;
        }
        let guidance_plan_active = self.guidance_plan_retention_enabled
            && self.guidance_plan_admitted
            && !self.guidance_plan_completed;
        let (mut active_candidate, mut plan_arrival_time_s) = if guidance_plan_active {
            let replacement_candidate = self.evaluate_candidate(
                view,
                dx_m,
                dy_m,
                true,
                vx_mps,
                vy_up_mps,
                candidate_burn_time_s,
                desired_vertical_speed_mps,
                max_tilt_rad,
                max_thrust_accel_mps2,
                1.0,
                0.0,
                gravity_mps2,
            );
            let retained_candidate = self.guidance_plan.map(|plan| {
                self.evaluate_candidate(
                    view,
                    dx_m,
                    dy_m,
                    true,
                    vx_mps,
                    vy_up_mps,
                    (plan.arrival_time_s - view.observation.sim_time_s)
                        .max(TERMINAL_GUIDANCE_TIME_FLOOR_S),
                    desired_vertical_speed_mps,
                    max_tilt_rad,
                    max_thrust_accel_mps2,
                    1.0,
                    0.0,
                    gravity_mps2,
                )
            });
            let plan = self.maintain_guidance_plan(
                view.observation.sim_time_s,
                candidate_burn_time_s,
                retained_candidate.is_none_or(|candidate| candidate.ready),
                replacement_candidate.ready,
            );
            let plan_horizon_s = (plan.arrival_time_s - view.observation.sim_time_s)
                .max(TERMINAL_GUIDANCE_TIME_FLOOR_S);
            let active_candidate = if (plan_horizon_s - candidate_burn_time_s).abs()
                <= TERMINAL_GATE_CANDIDATE_TIME_EPS_S
            {
                replacement_candidate
            } else {
                self.evaluate_candidate(
                    view,
                    dx_m,
                    dy_m,
                    true,
                    vx_mps,
                    vy_up_mps,
                    plan_horizon_s,
                    desired_vertical_speed_mps,
                    max_tilt_rad,
                    max_thrust_accel_mps2,
                    1.0,
                    0.0,
                    gravity_mps2,
                )
            };
            (active_candidate, Some(plan.arrival_time_s))
        } else {
            (selected_candidate, None)
        };

        if self.ballistic_landing_countdown_enabled && !self.guidance_plan_retention_enabled {
            if !self.guidance_plan_admitted
                && !self.guidance_plan_completed
                && guidance_mode == GuidanceMode::LatestSafe
                && latest_safe.ballistic_duration_fallback
            {
                self.guidance_plan_admitted = true;
                self.maintain_guidance_plan(
                    view.observation.sim_time_s,
                    candidate_burn_time_s,
                    true,
                    false,
                );
            }
            if let Some(plan) = self.guidance_plan {
                let remaining_s = plan.arrival_time_s - view.observation.sim_time_s;
                let retained = self.evaluate_candidate(
                    view,
                    dx_m,
                    dy_m,
                    false,
                    vx_mps,
                    vy_up_mps,
                    remaining_s.max(TERMINAL_GUIDANCE_TIME_FLOOR_S),
                    desired_vertical_speed_mps,
                    max_tilt_rad,
                    max_thrust_accel_mps2,
                    1.0,
                    0.0,
                    gravity_mps2,
                );
                let release = if remaining_s <= 0.0 {
                    Some(GuidancePlanReleaseReason::BallisticCountdownExpired)
                } else if !retained.ready {
                    Some(GuidancePlanReleaseReason::BallisticCountdownInfeasible)
                } else {
                    None
                };
                if let Some(reason) = release {
                    self.guidance_plan_completed = true;
                    self.guidance_plan = None;
                    plan_release_reason = Some(reason);
                } else {
                    active_candidate = retained;
                    plan_arrival_time_s = Some(plan.arrival_time_s);
                }
            }
        }
        let guidance_dy_m = if guidance_plan_active {
            dy_m + view.ctx.vehicle.geometry.touchdown_base_offset_m
        } else {
            dy_m
        };
        let request = StateTargetRequest {
            position_error_m: pd_core::Vec2::new(dx_m, guidance_dy_m),
            velocity_mps: pd_core::Vec2::new(vx_mps, vy_up_mps),
            target_velocity_mps: pd_core::Vec2::new(0.0, desired_vertical_speed_mps),
            time_to_go_s: active_candidate.burn_time_s,
            gravity_mps2: view.observation.gravity_mps2,
        };
        let command = if routed_direct_transfer {
            direct_transfer_terminal_command(
                request,
                max_thrust_accel_mps2,
                max_tilt_rad,
                view.ctx.vehicle.min_throttle_frac,
            )
        } else {
            let mut command = allocate_accel_command(
                required_control_accel(request),
                max_thrust_accel_mps2,
                max_tilt_rad,
            );
            // The allocator returns applied thrust. The engine interprets
            // positive commands over its range from minimum to full thrust.
            command.throttle_frac = command_throttle_for_applied_throttle(
                command.throttle_frac,
                view.ctx.vehicle.min_throttle_frac,
            );
            command
        };

        TerminalCommandState {
            mode: guidance_mode,
            candidate: active_candidate,
            projected_dx_m: projection.projected_dx_m,
            projected_time_s: projection.time_to_cross_s,
            has_target_y_solution: projection.has_target_y_solution,
            desired_vertical_speed_mps,
            target_attitude_rad: command.target_attitude_rad,
            throttle_frac: command.throttle_frac,
            max_tilt_rad,
            latest_safe_margin_s: latest_safe.latest_safe_margin_s,
            candidate_burn_time_s,
            plan_arrival_time_s,
            plan_replan_count: self.guidance_replan_count,
            plan_release_reason,
            vertical_braking_margin_m,
        }
    }

    fn maintain_guidance_plan(
        &mut self,
        sim_time_s: f64,
        candidate_burn_time_s: f64,
        retained_plan_feasible: bool,
        replacement_candidate_feasible: bool,
    ) -> TerminalGuidancePlan {
        let expired = self
            .guidance_plan
            .is_some_and(|plan| plan.arrival_time_s <= sim_time_s);
        let dynamically_infeasible = self.guidance_plan.is_some()
            && !retained_plan_feasible
            && replacement_candidate_feasible;
        let should_replace = self.guidance_plan.is_none() || expired || dynamically_infeasible;
        if should_replace {
            if self.guidance_plan.is_some() {
                self.guidance_replan_count = self.guidance_replan_count.saturating_add(1);
            }
            self.guidance_plan = Some(TerminalGuidancePlan {
                arrival_time_s: sim_time_s
                    + candidate_burn_time_s.max(TERMINAL_GUIDANCE_TIME_FLOOR_S),
            });
        }
        self.guidance_plan
            .expect("terminal guidance plan should exist after maintenance")
    }

    fn update_guidance_plan_admission(&mut self, candidate_burn_time_s: f64, vy_up_mps: f64) {
        if !self.guidance_plan_retention_enabled
            || self.guidance_plan_admitted
            || self.guidance_plan_completed
        {
            return;
        }
        if candidate_burn_time_s
            >= self.config.terminal_gate_burn_time_max_s - TERMINAL_GATE_CANDIDATE_TIME_EPS_S
        {
            self.guidance_plan_admitted = true;
        } else if vy_up_mps <= 0.0 {
            self.guidance_plan_completed = true;
        }
    }

    fn captured_guidance_plan_release_ready(
        &self,
        vy_up_mps: f64,
        lateral_dx_m: f64,
        touchdown_center_limit_m: f64,
        vx_mps: f64,
        latest_safe_margin_s: f64,
    ) -> bool {
        vy_up_mps <= 0.0
            && lateral_dx_m.abs() <= touchdown_center_limit_m
            && vx_mps.abs() <= self.config.terminal_overshoot_tilt_vx_min_mps
            && latest_safe_margin_s <= 0.0
    }

    fn guidance_plan_release_reason(
        &self,
        vy_up_mps: f64,
        lateral_dx_m: f64,
        touchdown_center_limit_m: f64,
        vx_mps: f64,
        latest_safe_margin_s: f64,
        vertical_braking_margin_m: f64,
    ) -> Option<GuidancePlanReleaseReason> {
        if self.captured_guidance_plan_release_ready(
            vy_up_mps,
            lateral_dx_m,
            touchdown_center_limit_m,
            vx_mps,
            latest_safe_margin_s,
        ) {
            Some(GuidancePlanReleaseReason::CapturedBrakingBoundary)
        } else if vy_up_mps < 0.0 && vertical_braking_margin_m <= 0.0 {
            Some(GuidancePlanReleaseReason::VerticalBrakingMargin)
        } else {
            None
        }
    }

    fn vertical_braking_margin_m(
        &self,
        touchdown_clearance_m: f64,
        vy_up_mps: f64,
        attitude_rad: f64,
        max_thrust_accel_mps2: f64,
        gravity_mps2: f64,
    ) -> f64 {
        let available_height_m =
            (touchdown_clearance_m - self.config.braking_alt_margin_m).max(0.0);
        let down_speed_mps = (-vy_up_mps).max(0.0);
        let excess_speed_sq_m2ps2 = ((down_speed_mps * down_speed_mps)
            - (self.config.vy_touch_cap_mps * self.config.vy_touch_cap_mps))
            .max(0.0);
        let net_braking_accel_mps2 = (self.config.braking_accel_safety
            * ((max_thrust_accel_mps2 * attitude_rad.cos()) - gravity_mps2))
            .max(0.7);
        let required_height_m = excess_speed_sq_m2ps2 / (2.0 * net_braking_accel_mps2);

        available_height_m - required_height_m
    }

    fn select_guidance_mode(
        &mut self,
        latest_safe_margin_s: f64,
        nominal_ready: bool,
    ) -> GuidanceMode {
        if latest_safe_margin_s <= 0.0 {
            self.latest_safe_release_ticks = 0;
            return GuidanceMode::LatestSafe;
        }

        if self.last_mode == Some(GuidanceMode::LatestSafe) {
            if !nominal_ready {
                self.latest_safe_release_ticks = 0;
                return GuidanceMode::LatestSafe;
            }

            let release_buffer_s = self
                .config
                .terminal_gate_latest_safe_release_buffer_s
                .max(0.0);
            if latest_safe_margin_s > release_buffer_s {
                self.latest_safe_release_ticks = self.latest_safe_release_ticks.saturating_add(1);
            } else {
                self.latest_safe_release_ticks = 0;
            }

            if self.latest_safe_release_ticks >= self.config.terminal_gate_hysteresis_ticks {
                self.latest_safe_release_ticks = 0;
                return GuidanceMode::NominalReady;
            }

            return GuidanceMode::LatestSafe;
        }

        if nominal_ready {
            self.latest_safe_release_ticks = 0;
            return GuidanceMode::NominalReady;
        }

        self.latest_safe_release_ticks = 0;
        GuidanceMode::NominalPending
    }

    fn reset_state(&mut self) {
        self.last_phase = None;
        self.last_mode = None;
        self.nominal_ready_ticks = 0;
        self.latest_safe_release_ticks = 0;
        self.touchdown_settle_active = false;
        self.guidance_plan_admitted = false;
        self.guidance_plan_completed = false;
        self.guidance_plan = None;
        self.guidance_replan_count = 0;
    }

    fn braking_speed_limit(
        &self,
        altitude_m: f64,
        max_thrust_accel_mps2: f64,
        max_tilt_rad: f64,
        gravity_mps2: f64,
    ) -> f64 {
        let alt_eff = (altitude_m - self.config.braking_alt_margin_m).max(0.0);
        let tilt_eff = self.config.braking_tilt_scale * max_tilt_rad;
        let vertical_brake = (self.config.braking_accel_safety
            * ((max_thrust_accel_mps2 * tilt_eff.cos()) - gravity_mps2))
            .max(0.7);
        let speed = ((self.config.vy_touch_cap_mps * self.config.vy_touch_cap_mps)
            + (2.0 * vertical_brake * alt_eff))
            .max(0.0)
            .sqrt();
        speed.clamp(
            self.config.braking_min_speed_mps,
            self.config.braking_max_speed_mps,
        )
    }

    // These scalar inputs mirror the terminal guidance equation and remain
    // named to keep its physical terms reviewable at each call site.
    #[allow(clippy::too_many_arguments)]
    fn desired_terminal_vertical_speed(
        &self,
        altitude_m: f64,
        lateral_dx_m: f64,
        touchdown_center_limit_m: f64,
        max_thrust_accel_mps2: f64,
        max_tilt_rad: f64,
        vx_mps: f64,
        vy_up_mps: f64,
        gravity_mps2: f64,
    ) -> f64 {
        let mut vy_mag = self.config.braking_target_ratio
            * self.braking_speed_limit(
                altitude_m,
                max_thrust_accel_mps2,
                max_tilt_rad,
                gravity_mps2,
            );
        if altitude_m <= self.config.vy_low_alt_cap_alt_m {
            vy_mag = vy_mag.min(self.config.vy_low_alt_cap_mps);
        }
        if altitude_m <= self.config.vy_touch_cap_alt_m {
            vy_mag = vy_mag.min(self.config.vy_touch_cap_mps);
        }
        let lateral_position_unsafe = lateral_dx_m.abs() > touchdown_center_limit_m.max(0.0);
        let lateral_speed_unsafe = vx_mps.abs() >= self.config.lateral_hold_vx_min_mps;
        if altitude_m <= self.config.lateral_hold_alt_m
            && (lateral_position_unsafe || lateral_speed_unsafe)
        {
            let lateral_accel = (max_thrust_accel_mps2 * max_tilt_rad.sin()).max(0.5);
            let lateral_correction_time_s =
                self.terminal_lateral_correction_time(lateral_dx_m, vx_mps, lateral_accel);
            let time_to_impact_s =
                estimate_ground_time_to_impact(altitude_m.max(0.0), vy_up_mps, gravity_mps2);
            let cleanup_ratio = lateral_correction_time_s / time_to_impact_s.max(0.25);
            let hold_weight = ((cleanup_ratio - self.config.lateral_hold_time_ratio_start)
                / (self.config.lateral_hold_time_ratio_full
                    - self.config.lateral_hold_time_ratio_start)
                    .max(1e-3))
            .clamp(0.0, 1.0);
            if hold_weight > 0.0 {
                let hold_floor_mps = if lateral_position_unsafe {
                    self.config
                        .touchdown_zero_vy_mps
                        .max(self.config.braking_min_speed_mps)
                } else {
                    self.config.vy_touch_cap_mps
                };
                let eased_vy_mag =
                    hold_floor_mps + ((1.0 - hold_weight) * (vy_mag - hold_floor_mps).max(0.0));
                vy_mag = vy_mag.min(eased_vy_mag.min(self.config.lateral_hold_vy_cap_mps));
            }
        }
        -vy_mag.max(self.config.braking_min_speed_mps)
    }

    fn terminal_lateral_correction_time(
        &self,
        dx_m: f64,
        vx_mps: f64,
        lateral_accel_mps2: f64,
    ) -> f64 {
        let accel = lateral_accel_mps2.max(1e-3);
        if dx_m.abs() <= 1e-6 && vx_mps.abs() <= 1e-6 {
            return 0.0;
        }
        let t_stop = vx_mps.abs() / accel;
        let x_stop = 0.5 * vx_mps * t_stop;
        let residual_dx = dx_m - x_stop;
        let t_translate = if residual_dx.abs() <= 1e-6 {
            0.0
        } else {
            2.0 * (residual_dx.abs() / accel).sqrt()
        };
        t_stop + t_translate
    }

    fn resolve_static_max_tilt(&self, altitude_m: f64, dx_m: f64, vx_mps: f64) -> f64 {
        if altitude_m < self.config.low_alt_tilt_alt_m {
            if dx_m.abs() <= self.config.low_alt_tilt_dx_m
                && vx_mps.abs() <= self.config.low_alt_tilt_vx_mps
            {
                self.config.max_tilt_low_alt_rad
            } else {
                self.config.max_tilt_low_alt_far_rad
            }
        } else {
            self.config.max_tilt_rad
        }
    }

    // Keep the recoverability state explicit rather than hiding units in a
    // generic parameter bag during this behavior-preserving cleanup.
    #[allow(clippy::too_many_arguments)]
    fn terminal_tilt_is_recoverable(
        &self,
        tilt_rad: f64,
        height_to_target_m: f64,
        lateral_dx_m: f64,
        vx_mps: f64,
        vy_up_mps: f64,
        max_thrust_accel_mps2: f64,
        gravity_mps2: f64,
    ) -> bool {
        if height_to_target_m <= 0.0 {
            return false;
        }
        let lateral_accel = (max_thrust_accel_mps2 * tilt_rad.sin()).max(0.5);
        let side_burn_time =
            self.terminal_lateral_correction_time(lateral_dx_m, vx_mps, lateral_accel);
        let upward_accel = max_thrust_accel_mps2 * tilt_rad.cos();
        let net_vertical_accel = upward_accel - gravity_mps2;
        let height_after = height_to_target_m
            + (vy_up_mps * side_burn_time)
            + (0.5 * net_vertical_accel * side_burn_time * side_burn_time);
        if !height_after.is_finite() || height_after <= 0.0 {
            return false;
        }
        let vy_after = vy_up_mps + (net_vertical_accel * side_burn_time);
        let down_speed_after = (-vy_after).max(0.0);
        let recover_tilt = self.resolve_static_max_tilt(height_after, 0.0, 0.0);
        let recover_limit = self.braking_speed_limit(
            height_after,
            max_thrust_accel_mps2,
            recover_tilt,
            gravity_mps2,
        );
        down_speed_after <= recover_limit
    }

    fn terminal_overshoot_tilt_cap(
        &self,
        altitude_m: f64,
        dx_m: f64,
        lateral_dx_m: f64,
        vx_mps: f64,
        target_half_width_m: f64,
    ) -> Option<f64> {
        if altitude_m < self.config.terminal_overshoot_tilt_altitude_min_m {
            return None;
        }
        if dx_m.abs() <= 1e-3 || vx_mps.abs() < self.config.terminal_overshoot_tilt_vx_min_mps {
            return None;
        }
        if dx_m * vx_mps <= 0.0 {
            return None;
        }
        if dx_m * lateral_dx_m >= 0.0 {
            return None;
        }

        let projected_dx_threshold = self
            .config
            .terminal_overshoot_tilt_projected_dx_abs_m
            .max(self.config.terminal_overshoot_tilt_projected_dx_ratio * target_half_width_m);
        let projected_dx_abs = lateral_dx_m.abs();
        if projected_dx_abs <= projected_dx_threshold {
            return None;
        }

        let base_cap = self.config.terminal_dynamic_tilt_max_rad.max(0.0);
        let overshoot_cap = base_cap.max(self.config.terminal_overshoot_tilt_max_rad);
        if overshoot_cap <= base_cap + 1e-6 {
            return None;
        }
        let severity = ((projected_dx_abs - projected_dx_threshold)
            / projected_dx_threshold.max(1e-3))
        .clamp(0.0, 1.0);
        Some(base_cap + (severity * (overshoot_cap - base_cap)))
    }

    // This composes static, overshoot, and recoverability inputs; named scalar
    // arguments make the boundary conditions visible to reviewers.
    #[allow(clippy::too_many_arguments)]
    fn resolve_max_tilt(
        &self,
        altitude_m: f64,
        dx_m: f64,
        vx_mps: f64,
        dy_m: f64,
        vy_up_mps: f64,
        max_thrust_accel_mps2: f64,
        lateral_dx_m: f64,
        gravity_mps2: f64,
        target_half_width_m: f64,
    ) -> f64 {
        let base_tilt = self.resolve_static_max_tilt(altitude_m, dx_m, vx_mps);
        let mut dynamic_cap = base_tilt.max(self.config.terminal_dynamic_tilt_max_rad);
        if let Some(overshoot_cap) = self.terminal_overshoot_tilt_cap(
            altitude_m,
            dx_m,
            lateral_dx_m,
            vx_mps,
            target_half_width_m,
        ) {
            dynamic_cap = dynamic_cap.max(overshoot_cap);
        }
        if dynamic_cap <= base_tilt + 1e-6 {
            return base_tilt;
        }

        let height_to_target_m = (-dy_m).max(0.0);
        if !self.terminal_tilt_is_recoverable(
            base_tilt,
            height_to_target_m,
            lateral_dx_m,
            vx_mps,
            vy_up_mps,
            max_thrust_accel_mps2,
            gravity_mps2,
        ) {
            return base_tilt;
        }
        let mut lo = base_tilt;
        let mut hi = dynamic_cap;
        if self.terminal_tilt_is_recoverable(
            hi,
            height_to_target_m,
            lateral_dx_m,
            vx_mps,
            vy_up_mps,
            max_thrust_accel_mps2,
            gravity_mps2,
        ) {
            return hi;
        }
        for _ in 0..8 {
            let mid = 0.5 * (lo + hi);
            if self.terminal_tilt_is_recoverable(
                mid,
                height_to_target_m,
                lateral_dx_m,
                vx_mps,
                vy_up_mps,
                max_thrust_accel_mps2,
                gravity_mps2,
            ) {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        lo
    }

    // Candidate generation is the terminal solve boundary. Preserve explicit
    // state and constraint inputs until it is redesigned as a typed solver.
    #[allow(clippy::too_many_arguments)]
    fn candidate_times(
        &self,
        dx_m: f64,
        dy_m: f64,
        altitude_m: f64,
        vx_mps: f64,
        vy_up_mps: f64,
        thrust_accel_mps2: f64,
        max_thrust_accel_mps2: f64,
        lateral_dx_m: f64,
        gravity_mps2: f64,
        target_half_width_m: f64,
        touchdown_center_limit_m: f64,
        include_max_time: bool,
    ) -> (Vec<f64>, f64, f64) {
        let max_tilt = self.resolve_max_tilt(
            altitude_m,
            dx_m,
            vx_mps,
            dy_m,
            vy_up_mps,
            max_thrust_accel_mps2,
            lateral_dx_m,
            gravity_mps2,
            target_half_width_m,
        );
        let target_vy_up = self.desired_terminal_vertical_speed(
            altitude_m,
            lateral_dx_m,
            touchdown_center_limit_m,
            thrust_accel_mps2,
            max_tilt,
            vx_mps,
            vy_up_mps,
            gravity_mps2,
        );
        let down_speed = (-vy_up_mps).max(0.0);
        let target_down_speed = (-target_vy_up).max(0.0);
        let vertical_up_accel = ((thrust_accel_mps2 * max_tilt.cos()) - gravity_mps2).max(0.1);
        let lateral_accel = (thrust_accel_mps2 * max_tilt.sin()).max(0.5);
        let t_v_nom = (down_speed - target_down_speed).max(0.0) / vertical_up_accel;
        let t_x_nom = vx_mps.abs() / lateral_accel;
        let burn_time_nom = (t_v_nom.max(t_x_nom) + self.config.terminal_gate_nominal_buffer_s)
            .clamp(
                self.config.terminal_gate_burn_time_min_s,
                self.config.terminal_gate_burn_time_max_s,
            );
        let mut candidate_times = Vec::new();
        for raw in [
            burn_time_nom - self.config.terminal_gate_burn_time_offset_short_s,
            burn_time_nom,
            burn_time_nom + self.config.terminal_gate_burn_time_offset_long_s,
        ] {
            let t = raw.clamp(
                self.config.terminal_gate_burn_time_min_s,
                self.config.terminal_gate_burn_time_max_s,
            );
            if !candidate_times
                .iter()
                .any(|existing| (existing - t).abs() <= TERMINAL_GATE_CANDIDATE_TIME_EPS_S)
            {
                candidate_times.push(t);
            }
        }
        if include_max_time {
            let max_time = self.config.terminal_gate_burn_time_max_s;
            if !candidate_times
                .iter()
                .any(|existing| (existing - max_time).abs() <= TERMINAL_GATE_CANDIDATE_TIME_EPS_S)
            {
                candidate_times.push(max_time);
            }
        }
        candidate_times.sort_by(|lhs, rhs| lhs.partial_cmp(rhs).unwrap());
        (candidate_times, max_tilt, target_vy_up)
    }

    #[allow(clippy::too_many_arguments)]
    fn evaluate_candidate(
        &self,
        view: &ControllerView<'_>,
        dx_m: f64,
        dy_m: f64,
        target_touchdown_center: bool,
        vx_mps: f64,
        vy_up_mps: f64,
        burn_time_s: f64,
        target_vy_up_mps: f64,
        max_tilt_rad: f64,
        thrust_accel_mps2: f64,
        ratio_limit: f64,
        min_upward_accel_mps2: f64,
        gravity_mps2: f64,
    ) -> TerminalGateCandidate {
        let guidance_dy_m = if target_touchdown_center {
            dy_m + view.ctx.vehicle.geometry.touchdown_base_offset_m
        } else {
            dy_m
        };
        let requested_accel_mps2 = required_control_accel(StateTargetRequest {
            position_error_m: pd_core::Vec2::new(dx_m, guidance_dy_m),
            velocity_mps: pd_core::Vec2::new(vx_mps, vy_up_mps),
            target_velocity_mps: pd_core::Vec2::new(0.0, target_vy_up_mps),
            time_to_go_s: burn_time_s,
            gravity_mps2,
        });
        let ax_req = requested_accel_mps2.x;
        let ay_req = requested_accel_mps2.y;
        let required_norm = requested_accel_mps2.length();
        let required_ratio = required_norm / thrust_accel_mps2.max(1e-6);
        let tilt_tan = max_tilt_rad.max(0.02).tan();
        let tilt_feasible = ay_req > 0.0 && ax_req.abs() <= (tilt_tan * ay_req);
        let dynamics_ready =
            ay_req >= min_upward_accel_mps2 && tilt_feasible && required_ratio <= ratio_limit;
        let target_attitude_rad = ax_req
            .atan2(ay_req.max(0.2))
            .clamp(-max_tilt_rad, max_tilt_rad);
        let terrain_clearance = if self.config.terrain_clearance_enabled {
            estimate_candidate_terrain_clearance(
                view,
                TerrainClearanceRequest {
                    position_error_m: pd_core::Vec2::new(dx_m, dy_m),
                    velocity_mps: pd_core::Vec2::new(vx_mps, vy_up_mps),
                    burn_time_s,
                    target_vertical_speed_mps: target_vy_up_mps,
                    target_attitude_rad,
                    gravity_mps2,
                },
            )
        } else {
            TerrainClearanceEstimate {
                min_clearance_m: TERRAIN_CLEARANCE_UNCONSTRAINED_M,
                first_violation_time_s: None,
                safe: true,
            }
        };
        TerminalGateCandidate {
            burn_time_s,
            required_accel_ratio: required_ratio,
            upward_accel_mps2: ay_req,
            tilt_feasible,
            ready: dynamics_ready && terrain_clearance.safe,
            terrain_min_clearance_m: terrain_clearance.min_clearance_m,
            terrain_first_violation_time_s: terrain_clearance.first_violation_time_s,
            terrain_clearance_safe: terrain_clearance.safe,
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn latest_safe_candidate(
        &self,
        view: &ControllerView<'_>,
        dx_m: f64,
        dy_m: f64,
        altitude_m: f64,
        lateral_dx_m: f64,
        vx_mps: f64,
        vy_up_mps: f64,
        max_thrust_accel_mps2: f64,
        gravity_mps2: f64,
        target_half_width_m: f64,
        touchdown_center_limit_m: f64,
    ) -> LatestSafeState {
        let height_to_target_m = (-dy_m).max(0.0);
        let down_speed = (-vy_up_mps).max(0.0);
        let max_tilt = self.resolve_max_tilt(
            altitude_m,
            dx_m,
            vx_mps,
            dy_m,
            vy_up_mps,
            max_thrust_accel_mps2,
            lateral_dx_m,
            gravity_mps2,
            target_half_width_m,
        );
        let vertical_up_accel = ((max_thrust_accel_mps2 * max_tilt.cos()) - gravity_mps2).max(0.1);
        let lateral_accel = (max_thrust_accel_mps2 * max_tilt.sin()).max(0.5);
        let time_to_impact =
            estimate_ground_time_to_impact(height_to_target_m, vy_up_mps, gravity_mps2);
        let (candidate_times, max_tilt, target_vy_up) = self.candidate_times(
            dx_m,
            dy_m,
            altitude_m,
            vx_mps,
            vy_up_mps,
            max_thrust_accel_mps2,
            max_thrust_accel_mps2,
            lateral_dx_m,
            gravity_mps2,
            target_half_width_m,
            touchdown_center_limit_m,
            true,
        );
        let t_brake_v = down_speed / vertical_up_accel;
        let t_brake_x = self.terminal_lateral_correction_time(lateral_dx_m, vx_mps, lateral_accel);

        let mut candidates: Vec<TerminalGateCandidate> = candidate_times
            .into_iter()
            .map(|burn_time_s| {
                self.evaluate_candidate(
                    view,
                    dx_m,
                    dy_m,
                    false,
                    vx_mps,
                    vy_up_mps,
                    burn_time_s,
                    target_vy_up,
                    max_tilt,
                    max_thrust_accel_mps2,
                    1.0,
                    0.0,
                    gravity_mps2,
                )
            })
            .collect();
        let base_candidate =
            self.select_latest_safe_candidate(&mut candidates, lateral_dx_m, target_half_width_m);
        let mut best_candidate = if self.latest_safe_long_capture_needed(
            base_candidate,
            altitude_m,
            dx_m,
            lateral_dx_m,
            target_half_width_m,
        ) {
            self.add_latest_safe_long_capture_candidates(
                &mut candidates,
                view,
                dx_m,
                dy_m,
                vx_mps,
                vy_up_mps,
                target_vy_up,
                max_tilt,
                max_thrust_accel_mps2,
                gravity_mps2,
            );
            self.select_latest_safe_long_capture_candidate(&mut candidates)
                .unwrap_or(base_candidate)
        } else {
            base_candidate
        };

        // Preserve every existing successful choice, including long capture.
        // This is one additional query, not a wider duration search or a
        // relaxation of thrust, tilt, upward-direction or terrain constraints.
        let mut ballistic_duration_fallback = false;
        if self.ballistic_landing_duration_fallback_enabled
            && !candidates.iter().any(|candidate| candidate.ready)
            && let Some(burn_time_s) =
                self.ballistic_landing_duration_s(dy_m, vy_up_mps, target_vy_up)
        {
            let fallback = self.evaluate_candidate(
                view,
                dx_m,
                dy_m,
                false,
                vx_mps,
                vy_up_mps,
                burn_time_s,
                target_vy_up,
                max_tilt,
                max_thrust_accel_mps2,
                1.0,
                0.0,
                gravity_mps2,
            );
            if fallback.ready {
                best_candidate = fallback;
                ballistic_duration_fallback = true;
            }
        }

        LatestSafeState {
            latest_safe_margin_s: time_to_impact
                - (t_brake_v.max(t_brake_x) + self.config.terminal_gate_latest_safe_buffer_s),
            best_candidate,
            ballistic_duration_fallback,
        }
    }

    fn ballistic_landing_duration_s(
        &self,
        dy_m: f64,
        vy_up_mps: f64,
        target_vy_up_mps: f64,
    ) -> Option<f64> {
        if ![dy_m, vy_up_mps, target_vy_up_mps]
            .iter()
            .all(|value| value.is_finite())
        {
            return None;
        }
        // Existing coupled PDG: ay = 6*dy/T^2 - (4*vy+2*target_vy)/T + g.
        // Solve ay=g (zero initial net vertical acceleration, not hover).
        let duration_s = 6.0 * dy_m / (4.0 * vy_up_mps + 2.0 * target_vy_up_mps);
        (duration_s.is_finite()
            && duration_s > 0.0
            && duration_s >= self.config.terminal_gate_burn_time_min_s
            && duration_s <= self.config.terminal_gate_burn_time_max_s)
            .then_some(duration_s)
    }

    #[allow(clippy::too_many_arguments)]
    fn best_nominal_candidate(
        &self,
        view: &ControllerView<'_>,
        dx_m: f64,
        dy_m: f64,
        altitude_m: f64,
        lateral_dx_m: f64,
        vx_mps: f64,
        vy_up_mps: f64,
        max_thrust_accel_mps2: f64,
        nominal_thrust_accel_mps2: f64,
        gravity_mps2: f64,
        target_half_width_m: f64,
        touchdown_center_limit_m: f64,
    ) -> NominalState {
        let (candidate_times, max_tilt, target_vy_up) = self.candidate_times(
            dx_m,
            dy_m,
            altitude_m,
            vx_mps,
            vy_up_mps,
            nominal_thrust_accel_mps2,
            max_thrust_accel_mps2,
            lateral_dx_m,
            gravity_mps2,
            target_half_width_m,
            touchdown_center_limit_m,
            false,
        );
        let mut candidates: Vec<TerminalGateCandidate> = candidate_times
            .into_iter()
            .map(|burn_time_s| {
                self.evaluate_candidate(
                    view,
                    dx_m,
                    dy_m,
                    false,
                    vx_mps,
                    vy_up_mps,
                    burn_time_s,
                    target_vy_up,
                    max_tilt,
                    nominal_thrust_accel_mps2,
                    self.config.terminal_gate_nominal_ratio,
                    self.config.terminal_gate_nominal_min_up_accel_mps2,
                    gravity_mps2,
                )
            })
            .collect();
        candidates.sort_by(candidate_preference_order);
        let best_candidate = candidates
            .iter()
            .copied()
            .find(|candidate| candidate.ready)
            .unwrap_or_else(|| candidates[0]);
        NominalState {
            best_candidate,
            ready: candidates.iter().any(|candidate| candidate.ready),
        }
    }

    fn settled_descent_command(
        &self,
        view: &ControllerView<'_>,
        current_state: &TerminalCommandState,
        routed_direct_transfer: bool,
    ) -> Option<SettledDescentCommand> {
        let touchdown_clearance_m = view.touchdown_clearance_m();
        let settle_handoff_clearance_m = self.config.touchdown_rescue_clearance_m.min(1.0);
        if touchdown_clearance_m <= settle_handoff_clearance_m {
            return None;
        }

        let dx_m = view.target_dx_m();
        let vx_mps = view.observation.velocity_mps.x;
        let inside_pad = dx_m.abs() <= view.observation.target_pad_half_width_m;
        let safe_vx_mps = view
            .ctx
            .vehicle
            .safe_touchdown_tangential_speed_mps
            .max(0.0);
        if !inside_pad || vx_mps.abs() > safe_vx_mps {
            return None;
        }
        let touchdown_center_limit_m = (view.observation.target_pad_half_width_m
            - view.ctx.vehicle.geometry.touchdown_half_span_m)
            .max(0.0);
        let centered_for_settle_schedule = dx_m.abs() <= (0.25 * touchdown_center_limit_m);
        // Above the low-altitude lateral guard, finish moving toward the
        // center before settled descent starts braking lateral motion.
        if !routed_direct_transfer
            && touchdown_clearance_m > self.config.lateral_hold_alt_m
            && !centered_for_settle_schedule
            && vx_mps.abs() > self.config.touchdown_zero_vx_mps
        {
            return None;
        }
        let inside_touchdown_footprint = dx_m.abs() <= touchdown_center_limit_m;
        let near_touchdown_edge = dx_m.abs() > (0.5 * touchdown_center_limit_m);
        let meaningful_lateral_speed = vx_mps.abs() > self.config.touchdown_zero_vx_mps;
        let meaningful_lateral_error = near_touchdown_edge || meaningful_lateral_speed;
        let settle_schedule_active = current_state.mode == GuidanceMode::LatestSafe
            && (centered_for_settle_schedule || inside_touchdown_footprint)
            && !meaningful_lateral_speed;
        if !meaningful_lateral_error && !settle_schedule_active {
            return None;
        }

        let max_thrust_accel_mps2 =
            view.ctx.vehicle.max_thrust_n / view.observation.mass_kg.max(1.0);
        let target_down_speed_mps =
            self.settled_descent_down_speed(view, current_state, settle_schedule_active);
        if !meaningful_lateral_error
            && target_down_speed_mps <= (-current_state.desired_vertical_speed_mps).max(0.0)
        {
            return None;
        }
        let target_vy_up_mps = -target_down_speed_mps;
        let vy_error_mps = target_vy_up_mps - view.observation.velocity_mps.y;
        let target_up_accel_mps2 = view.observation.gravity_mps2 + (0.75 * vy_error_mps);
        // Settled descent should not consume the last vertical authority margin.
        // Saturated cases stay on nominal/latest-safe guidance.
        if target_up_accel_mps2 > max_thrust_accel_mps2 * self.config.terminal_gate_nominal_ratio
            || (target_up_accel_mps2 <= 0.0 && !settle_schedule_active)
        {
            return None;
        }
        let applied_throttle_frac =
            (target_up_accel_mps2 / max_thrust_accel_mps2.max(1e-6)).clamp(0.0, 1.0);
        let current_down_speed_mps = (-view.observation.velocity_mps.y).max(0.0);
        let needs_more_down_speed = current_down_speed_mps + 0.05 < target_down_speed_mps;
        let min_throttle_frac = view.ctx.vehicle.min_throttle_frac.clamp(0.0, 1.0);
        let throttle_frac = if settle_schedule_active
            && needs_more_down_speed
            && applied_throttle_frac <= min_throttle_frac
        {
            0.0
        } else {
            command_throttle_for_applied_throttle(applied_throttle_frac, min_throttle_frac)
        };
        let attitude_limit = current_state
            .max_tilt_rad
            .min(self.config.touchdown_rescue_tilt_rad)
            .max(0.0);
        let recenter_attitude_rad = if settle_schedule_active {
            0.012 * dx_m
        } else {
            0.0
        };
        let target_attitude_rad =
            (recenter_attitude_rad - (0.08 * vx_mps)).clamp(-attitude_limit, attitude_limit);
        let lateral_brake_accel_mps2 =
            max_thrust_accel_mps2 * applied_throttle_frac * target_attitude_rad.sin().abs();
        let current_down_speed_mps = (-view.observation.velocity_mps.y).max(0.0);
        let descent_speed_mps = current_down_speed_mps.max(target_down_speed_mps).max(1e-3);
        let time_to_touchdown_s = touchdown_clearance_m / descent_speed_mps;
        let projected_touchdown_dx_m = projected_target_dx_after_lateral_brake(
            dx_m,
            vx_mps,
            lateral_brake_accel_mps2,
            time_to_touchdown_s,
        );
        // Use a touchdown-footprint center limit, not an arc/seed-specific pad
        // fraction, so near-edge arrivals are allowed only when they can stop
        // with the vehicle still fully on the pad.
        if projected_touchdown_dx_m.abs() > touchdown_center_limit_m {
            return None;
        }

        Some(SettledDescentCommand {
            command: Command {
                throttle_frac,
                target_attitude_rad,
            },
            target_down_speed_mps,
        })
    }

    fn settled_descent_down_speed(
        &self,
        view: &ControllerView<'_>,
        current_state: &TerminalCommandState,
        settle_schedule_active: bool,
    ) -> f64 {
        let max_thrust_accel_mps2 =
            view.ctx.vehicle.max_thrust_n / view.observation.mass_kg.max(1.0);
        let brake_limit_mps = self.braking_speed_limit(
            view.touchdown_clearance_m(),
            max_thrust_accel_mps2,
            current_state.max_tilt_rad,
            view.observation.gravity_mps2,
        );
        let guidance_down_speed_mps = (-current_state.desired_vertical_speed_mps)
            .max(self.config.vy_touch_cap_mps)
            .max(self.config.touchdown_zero_vy_mps);
        let scheduled_down_speed_mps = if settle_schedule_active {
            view.touchdown_clearance_m() / SETTLED_DESCENT_TIME_HORIZON_S
        } else {
            guidance_down_speed_mps
        };
        guidance_down_speed_mps
            .max(scheduled_down_speed_mps)
            .min(brake_limit_mps)
            .max(self.config.touchdown_zero_vy_mps)
    }

    fn center_during_settled_descent(
        &self,
        view: &ControllerView<'_>,
        current_state: &TerminalCommandState,
        settled: SettledDescentCommand,
    ) -> Option<(Command, SettledCenteringSample)> {
        let observation = view.observation;
        let clearance = view.touchdown_clearance_m();
        let down_speed = -observation.velocity_mps.y;
        let vehicle = &view.ctx.vehicle;
        let dx = view.target_dx_m();
        let footprint =
            observation.target_pad_half_width_m - vehicle.geometry.touchdown_half_span_m;
        let distance = dx.abs();
        let inward_speed = dx.signum() * observation.velocity_mps.x;
        let safe_speed = vehicle.safe_touchdown_tangential_speed_mps;
        let tilt_limit = current_state
            .max_tilt_rad
            .min(vehicle.safe_touchdown_attitude_error_rad);
        if clearance <= SETTLED_CENTERING_END_CLEARANCE_M
            || clearance > self.config.lateral_hold_alt_m
            || down_speed <= 0.0
            || settled.command.throttle_frac <= 0.0
            || distance <= 0.25 * footprint
            || distance > footprint
            || !(0.0..=safe_speed).contains(&inward_speed)
            || observation.attitude_rad.abs() > tilt_limit
        {
            return None;
        }
        let max_accel = vehicle.max_thrust_n / observation.mass_kg.max(1.0);
        let min_throttle = vehicle.min_throttle_frac;
        let applied = min_throttle + (1.0 - min_throttle) * settled.command.throttle_frac;
        let ay = max_accel * applied * settled.command.target_attitude_rad.cos();
        let ax_limit =
            (ay * tilt_limit.tan()).min((max_accel.powi(2) - ay.powi(2)).max(0.0).sqrt());
        let braking_accel = self.config.braking_accel_safety * ax_limit;
        let descent_speed = down_speed
            .max(settled.target_down_speed_mps)
            .max(self.config.vy_touch_cap_mps);
        // Reserve clearance for rescue, a bounded attitude reversal and
        // leveling, and two controller updates before relying on the trim.
        let slew_s =
            (observation.attitude_rad.abs() + 3.0 * tilt_limit) / vehicle.max_rotation_rate_radps;
        let time_budget_s = (clearance - self.config.touchdown_rescue_clearance_m) / descent_speed
            - slew_s
            - 2.0 / f64::from(view.ctx.sim.controller_hz);
        let settled_speed = self.config.touchdown_zero_vx_mps;
        let cruise_speed = safe_speed - settled_speed;
        if time_budget_s <= 0.0 || braking_accel <= 0.0 || cruise_speed <= 0.0 {
            return None;
        }
        let braking_span = distance - 0.25 * footprint;
        let reference_speed = cruise_speed
            .min(settled_speed + braking_accel * time_budget_s)
            .min((settled_speed.powi(2) + 2.0 * braking_accel * braking_span).sqrt());
        let ax = (0.08 * observation.gravity_mps2 * dx.signum() * (reference_speed - inward_speed))
            .clamp(-ax_limit, ax_limit);
        let command = Command {
            throttle_frac: command_throttle_for_applied_throttle(
                ax.hypot(ay) / max_accel,
                min_throttle,
            ),
            target_attitude_rad: ax.atan2(ay),
        };
        let issued_applied = min_throttle + (1.0 - min_throttle) * command.throttle_frac;
        let issued_ay = max_accel * issued_applied * command.target_attitude_rad.cos();
        if command == settled.command || (issued_ay - ay).abs() > 1e-9 {
            return None;
        }
        Some((
            command,
            SettledCenteringSample {
                tick: observation.physics_step,
                time_budget_s,
                reference_inward_speed_mps: reference_speed,
                requested_ax_mps2: ax,
                requested_ay_mps2: ay,
            },
        ))
    }

    fn braking_guard_active(
        &self,
        view: &ControllerView<'_>,
        current_state: &TerminalCommandState,
        routed_direct_transfer: bool,
    ) -> bool {
        let height = view.touchdown_clearance_m();
        if (routed_direct_transfer && !self.ballistic_landing_braking_guard_enabled)
            || height <= self.config.touchdown_rescue_clearance_m
        {
            return false;
        }
        let down_speed = (-view.observation.velocity_mps.y).max(0.0);
        let max_accel = view.ctx.vehicle.max_thrust_n / view.observation.mass_kg.max(0.5);
        let speed_limit = self.braking_speed_limit(
            height,
            max_accel,
            current_state.max_tilt_rad,
            view.observation.gravity_mps2,
        );
        if down_speed <= speed_limit {
            return false;
        }
        let required_ay = view.observation.gravity_mps2
            + required_braking_accel_mps2(
                down_speed,
                self.config.vy_touch_cap_mps,
                (height - self.config.touchdown_idle_clearance_m)
                    .max(self.config.touchdown_rescue_alt_floor_m),
            );
        let raw = current_state.throttle_frac.clamp(0.0, 1.0);
        let applied = if raw == 0.0 {
            0.0
        } else {
            let minimum = view.ctx.vehicle.min_throttle_frac.clamp(0.0, 1.0);
            minimum + raw * (1.0 - minimum)
        };
        let nominal_ay = max_accel * applied * current_state.target_attitude_rad.cos();
        // Ordinary arrivals need earlier recovery when their tilted thrust
        // cannot arrest descent at all. The opt-in guard also intervenes
        // when the craft is braking but cannot meet its contact speed.
        nominal_ay < required_ay
            && (self.ballistic_landing_braking_guard_enabled
                || nominal_ay <= view.observation.gravity_mps2)
    }

    fn rescue_inside_pad(&self, view: &ControllerView<'_>) -> bool {
        let half_width = view.observation.target_pad_half_width_m;
        if !self.ballistic_landing_body_centering_enabled {
            return view.target_dx_m().abs() <= half_width;
        }
        let geometry = &view.ctx.vehicle.geometry;
        let half_w = geometry.hull_width_m * 0.5;
        let half_h = geometry.hull_height_m * 0.5;
        let extent = [
            pd_core::Vec2::new(-half_w, -half_h),
            pd_core::Vec2::new(half_w, -half_h),
            pd_core::Vec2::new(half_w, half_h),
            pd_core::Vec2::new(-half_w, half_h),
            pd_core::Vec2::new(
                -geometry.touchdown_half_span_m,
                -geometry.touchdown_base_offset_m,
            ),
            pd_core::Vec2::new(
                geometry.touchdown_half_span_m,
                -geometry.touchdown_base_offset_m,
            ),
        ]
        .into_iter()
        .map(|point| point.rotated(view.observation.attitude_rad).x.abs())
        .fold(0.0_f64, f64::max);
        view.target_dx_m().abs() + extent <= half_width
    }

    fn coordinated_braking_command(
        &self,
        view: &ControllerView<'_>,
        current_state: &TerminalCommandState,
        probe: Option<&mut CoordinatedBrakingProbe>,
    ) -> Command {
        let max_accel = view.ctx.vehicle.max_thrust_n / view.observation.mass_kg.max(0.5);
        let raw = current_state.throttle_frac.clamp(0.0, 1.0);
        let applied = if raw == 0.0 {
            0.0
        } else {
            let minimum = view.ctx.vehicle.min_throttle_frac.clamp(0.0, 1.0);
            minimum + raw * (1.0 - minimum)
        };
        let nominal_ax = max_accel * applied * current_state.target_attitude_rad.sin();
        let required_ay = view.observation.gravity_mps2
            + required_braking_accel_mps2(
                (-view.vertical_speed_mps()).max(0.0),
                self.config.vy_touch_cap_mps,
                (view.touchdown_clearance_m() - self.config.touchdown_idle_clearance_m)
                    .max(self.config.touchdown_rescue_alt_floor_m),
            );
        let ay = required_ay.min(max_accel);
        let available_ax = (max_accel * max_accel - ay * ay).max(0.0).sqrt();
        let tilt_ax = ay * current_state.max_tilt_rad.max(0.0).tan();
        let ax_limit = available_ax.min(tilt_ax.max(0.0));
        let mut ax = nominal_ax.clamp(-ax_limit, ax_limit);
        if let Some(probe) = probe {
            let suppressed = probe.suppress_centerward && ax * view.target_dx_m() > 0.0;
            if suppressed {
                ax = 0.0;
            }
            probe.sample = Some(CoordinatedBrakingSample {
                tick: view.observation.physics_step,
                nominal_ax_mps2: nominal_ax,
                requested_ax_mps2: ax,
                requested_ay_mps2: ay,
                suppressed,
            });
        }
        Command {
            throttle_frac: command_throttle_for_applied_throttle(
                ax.hypot(ay) / max_accel.max(1e-6),
                view.ctx.vehicle.min_throttle_frac,
            ),
            target_attitude_rad: ax.atan2(ay),
        }
    }

    fn touchdown_cut_command(
        &mut self,
        view: &ControllerView<'_>,
        current_state: &TerminalCommandState,
        routed_direct_transfer: bool,
        probe: Option<&mut CoordinatedBrakingProbe>,
    ) -> Option<Command> {
        let touchdown_clearance_m = view.touchdown_clearance_m();
        let dx_m = view.target_dx_m();
        let vx_mps = view.observation.velocity_mps.x;
        let vy_up_mps = view.observation.velocity_mps.y;
        let down_speed = (-vy_up_mps).max(0.0);
        let on_pad = self.rescue_inside_pad(view);
        let safe_touchdown_vx_mps = view
            .ctx
            .vehicle
            .safe_touchdown_tangential_speed_mps
            .max(0.0);
        let attitude_safe = view.observation.attitude_rad.abs()
            <= view.ctx.vehicle.safe_touchdown_attitude_error_rad;
        let angular_rate_safe = view.observation.angular_rate_radps.abs()
            <= view.ctx.vehicle.safe_touchdown_angular_rate_radps;
        let attitude_settle_region = touchdown_clearance_m
            <= self.config.touchdown_rescue_clearance_m
            && on_pad
            && vx_mps.abs() <= safe_touchdown_vx_mps
            && down_speed <= self.config.vy_touch_cap_mps;
        if self.ballistic_terminal_coordination_enabled
            && attitude_settle_region
            && vx_mps.abs() <= self.config.touchdown_zero_vx_mps
        {
            // Safe attitude alone does not ensure two-foot contact. Start the
            // existing upright settle before an inherited small trim reaches
            // the ground; do not relax the simulator's contact geometry.
            self.touchdown_settle_active = true;
            return Some(self.touchdown_settle_command(view));
        }
        if self.touchdown_settle_active {
            if attitude_settle_region {
                return Some(self.touchdown_settle_command(view));
            }
            self.touchdown_settle_active = false;
        }
        let settle_cut = touchdown_clearance_m <= self.config.touchdown_rescue_clearance_m.min(1.0)
            && on_pad
            && vx_mps.abs() <= safe_touchdown_vx_mps
            && down_speed <= self.config.touchdown_zero_vy_mps
            && attitude_safe
            && angular_rate_safe;
        if settle_cut {
            self.touchdown_settle_active = true;
            return Some(self.touchdown_settle_command(view));
        }
        if attitude_settle_region && !(attitude_safe && angular_rate_safe) {
            self.touchdown_settle_active = true;
            return Some(self.touchdown_settle_command(view));
        }
        let next_step_clearance_m =
            touchdown_clearance_m - down_speed * view.ctx.sim.physics_dt_s();
        let final_safe_vx_glide = next_step_clearance_m <= self.config.touchdown_idle_clearance_m
            && vx_mps.abs() <= safe_touchdown_vx_mps;
        let glide_vx_in_range = final_safe_vx_glide
            || vx_mps.abs() <= self.config.touchdown_zero_vx_mps
            || (vx_mps.abs() > safe_touchdown_vx_mps
                && vx_mps.abs()
                    <= safe_touchdown_vx_mps + self.config.touchdown_rescue_vx_margin_mps);
        let glide_direction_ok = (dx_m * vx_mps) > 0.0 || final_safe_vx_glide;
        let low_clearance_glide = touchdown_clearance_m
            <= self.config.touchdown_low_clearance_trigger_m
            && on_pad
            && glide_direction_ok
            && glide_vx_in_range
            && down_speed <= self.config.vy_touch_cap_mps;
        if low_clearance_glide {
            let attitude_trim = if vx_mps.abs() > safe_touchdown_vx_mps {
                -vx_mps.signum() * 0.015
            } else {
                0.0
            };
            return Some(self.touchdown_upright_speed_command(
                view,
                0.5 * self.config.touchdown_zero_vy_mps,
                attitude_trim,
            ));
        }
        let low_clearance = touchdown_clearance_m <= self.config.touchdown_low_clearance_trigger_m;
        let max_thrust_accel_mps2 =
            view.ctx.vehicle.max_thrust_n / view.observation.mass_kg.max(1.0);
        let rescue_limit = self.braking_speed_limit(
            touchdown_clearance_m,
            max_thrust_accel_mps2,
            current_state.max_tilt_rad,
            view.observation.gravity_mps2,
        );
        let low_clearance_trigger = low_clearance && down_speed > self.config.touchdown_zero_vy_mps;
        let lateral_touchdown_unsafe = self.lateral_touchdown_unsafe(
            view,
            max_thrust_accel_mps2,
            current_state
                .max_tilt_rad
                .min(self.config.touchdown_rescue_tilt_rad),
        );
        let lateral_closing_speed_limit_mps = self.lateral_closing_speed_limit_for_touchdown(view);
        let moving_toward_target = (dx_m * vx_mps) > 0.0;
        let lateral_closing_too_fast = moving_toward_target
            && vx_mps.abs()
                > lateral_closing_speed_limit_mps + self.config.touchdown_rescue_vx_margin_mps;
        let touchdown_center_limit_m = (view.observation.target_pad_half_width_m
            - view.ctx.vehicle.geometry.touchdown_half_span_m)
            .max(0.0);
        let body_centering_needed = self.ballistic_landing_body_centering_enabled && !on_pad;
        let outside_touchdown_center =
            body_centering_needed || dx_m.abs() > touchdown_center_limit_m;
        let early_lateral_rescue = touchdown_clearance_m <= self.config.lateral_hold_alt_m
            && (lateral_touchdown_unsafe || body_centering_needed)
            && (outside_touchdown_center
                || lateral_closing_too_fast
                || vx_mps.abs() > safe_touchdown_vx_mps);
        let vertical_rescue = touchdown_clearance_m <= self.config.touchdown_rescue_clearance_m
            && (down_speed > (self.config.touchdown_rescue_vy_ratio * rescue_limit)
                || low_clearance_trigger);
        let braking_guard = self.braking_guard_active(view, current_state, routed_direct_transfer);
        if (self.ballistic_terminal_coordination_enabled || !routed_direct_transfer)
            && !vertical_rescue
            && !early_lateral_rescue
            && braking_guard
        {
            return Some(self.coordinated_braking_command(view, current_state, probe));
        }
        if vertical_rescue || early_lateral_rescue || braking_guard {
            let inside_pad_safe_vx_mps =
                (safe_touchdown_vx_mps - self.config.touchdown_rescue_vx_margin_mps).max(0.0);
            let early_rescue_tilt_rad =
                (1.5 * self.config.touchdown_rescue_tilt_rad).min(self.config.max_tilt_rad);
            let rescue_tilt_cap_rad = if early_lateral_rescue
                && touchdown_clearance_m > self.config.touchdown_rescue_clearance_m
            {
                early_rescue_tilt_rad
            } else {
                self.config.touchdown_rescue_tilt_rad
            };
            let rescue_tilt_limit = current_state.max_tilt_rad.min(rescue_tilt_cap_rad).max(0.0);
            let outside_closing_target_mps = (lateral_closing_speed_limit_mps
                - self.config.touchdown_rescue_vx_margin_mps)
                .max(0.0);
            let lateral_target = touchdown_rescue_lateral_target(
                dx_m,
                vx_mps,
                on_pad,
                outside_closing_target_mps,
                inside_pad_safe_vx_mps,
                self.config.touchdown_rescue_vx_full_tilt_mps,
                self.config.touchdown_zero_vx_mps,
            );
            let requested_rescue_angle = if lateral_target.sign == 0.0 {
                let keep_tilt_limit = rescue_tilt_limit.min(0.06);
                current_state
                    .target_attitude_rad
                    .clamp(-keep_tilt_limit, keep_tilt_limit)
            } else {
                lateral_target.sign * rescue_tilt_limit * lateral_target.weight
            };
            let mass = view.observation.mass_kg.max(0.5);
            let alt_eff = if early_lateral_rescue {
                (touchdown_clearance_m - self.config.touchdown_rescue_clearance_m)
                    .max(self.config.touchdown_rescue_alt_floor_m)
            } else if low_clearance {
                touchdown_clearance_m.max(self.config.touchdown_rescue_alt_floor_m)
            } else {
                (touchdown_clearance_m - self.config.touchdown_idle_clearance_m)
                    .max(self.config.touchdown_rescue_alt_floor_m)
            };
            let target_down_speed = if early_lateral_rescue {
                0.0
            } else if low_clearance {
                self.config.touchdown_zero_vy_mps
            } else {
                self.config.vy_touch_cap_mps
            };
            let required_net_brake =
                required_braking_accel_mps2(down_speed, target_down_speed, alt_eff);
            let required_ay = view.observation.gravity_mps2 + required_net_brake;
            let max_thrust_accel_mps2 = view.ctx.vehicle.max_thrust_n / mass;
            let authority_tilt_limit = vertical_authority_tilt_limit_rad(
                required_ay,
                max_thrust_accel_mps2,
                rescue_tilt_limit,
            );
            let rescue_angle_target =
                requested_rescue_angle.clamp(-authority_tilt_limit, authority_tilt_limit);
            let required_accel = required_ay / rescue_angle_target.cos().max(0.2);
            let applied_throttle_frac =
                (required_accel / max_thrust_accel_mps2.max(1e-6)).clamp(0.0, 1.0);
            let throttle_frac = command_throttle_for_applied_throttle(
                applied_throttle_frac,
                view.ctx.vehicle.min_throttle_frac,
            );
            return Some(Command {
                throttle_frac,
                target_attitude_rad: rescue_angle_target,
            });
        }
        None
    }

    fn lateral_touchdown_unsafe(
        &self,
        view: &ControllerView<'_>,
        max_thrust_accel_mps2: f64,
        tilt_limit_rad: f64,
    ) -> bool {
        let touchdown_clearance_m = view.touchdown_clearance_m();
        let vx_mps = view.observation.velocity_mps.x;
        let down_speed_mps = (-view.observation.velocity_mps.y)
            .max(self.config.vy_touch_cap_mps)
            .max(0.25);
        let time_to_touchdown_s = touchdown_clearance_m / down_speed_mps;
        let lateral_accel_mps2 = (max_thrust_accel_mps2 * tilt_limit_rad.sin()).max(0.5);
        let projected_touchdown_dx_m = projected_target_dx_after_lateral_brake(
            view.target_dx_m(),
            vx_mps,
            lateral_accel_mps2,
            time_to_touchdown_s,
        );
        let touchdown_center_limit_m = (view.observation.target_pad_half_width_m
            - view.ctx.vehicle.geometry.touchdown_half_span_m)
            .max(0.0);
        let unsafe_center = projected_touchdown_dx_m.abs() > touchdown_center_limit_m;
        let unsafe_speed = (vx_mps.abs() / lateral_accel_mps2.max(1e-6)) > time_to_touchdown_s
            && vx_mps.abs() > view.ctx.vehicle.safe_touchdown_tangential_speed_mps;
        unsafe_center || unsafe_speed
    }

    fn lateral_closing_speed_limit_for_touchdown(&self, view: &ControllerView<'_>) -> f64 {
        let touchdown_clearance_m = view.touchdown_clearance_m();
        let dx_m = view.target_dx_m();
        let down_speed_mps = (-view.observation.velocity_mps.y)
            .max(self.config.vy_touch_cap_mps)
            .max(0.25);
        let time_to_touchdown_s = touchdown_clearance_m / down_speed_mps;
        let touchdown_center_limit_m = (view.observation.target_pad_half_width_m
            - view.ctx.vehicle.geometry.touchdown_half_span_m)
            .max(0.0);
        (0.75 * ((dx_m.abs() - touchdown_center_limit_m).max(0.0) / time_to_touchdown_s.max(0.25)))
            .max(view.ctx.vehicle.safe_touchdown_tangential_speed_mps)
    }

    fn touchdown_settle_command(&self, view: &ControllerView<'_>) -> Command {
        let touchdown_clearance_m = view.touchdown_clearance_m();
        let down_speed = (-view.observation.velocity_mps.y).max(0.0);
        let target_down_speed = self.config.touchdown_zero_vy_mps;
        if down_speed <= target_down_speed {
            return Command {
                throttle_frac: 0.0,
                target_attitude_rad: 0.0,
            };
        }

        let mass = view.observation.mass_kg.max(0.5);
        let alt_eff = touchdown_clearance_m.max(self.config.touchdown_rescue_alt_floor_m);
        let required_net_brake =
            required_braking_accel_mps2(down_speed, target_down_speed, alt_eff);
        let required_ay = view.observation.gravity_mps2 + required_net_brake;
        let applied_throttle_frac =
            (required_ay / (view.ctx.vehicle.max_thrust_n / mass).max(1e-6)).clamp(0.0, 1.0);
        let throttle_frac = command_throttle_for_applied_throttle(
            applied_throttle_frac,
            view.ctx.vehicle.min_throttle_frac,
        );

        Command {
            throttle_frac,
            target_attitude_rad: 0.0,
        }
    }

    fn touchdown_upright_speed_command(
        &self,
        view: &ControllerView<'_>,
        target_down_speed: f64,
        target_attitude_rad: f64,
    ) -> Command {
        let touchdown_clearance_m = view.touchdown_clearance_m();
        let down_speed = (-view.observation.velocity_mps.y).max(0.0);
        let target_down_speed = target_down_speed.max(0.0);
        let alt_eff = touchdown_clearance_m.max(self.config.touchdown_rescue_alt_floor_m);
        let required_net_brake =
            required_braking_accel_mps2(down_speed, target_down_speed, alt_eff);
        let target_up_accel_mps2 = view.observation.gravity_mps2 + required_net_brake;
        let applied_throttle_frac = (target_up_accel_mps2
            / (view.ctx.vehicle.max_thrust_n / view.observation.mass_kg.max(0.5)).max(1e-6))
        .clamp(0.0, 1.0);
        let throttle_frac = command_throttle_for_applied_throttle(
            applied_throttle_frac,
            view.ctx.vehicle.min_throttle_frac,
        );

        Command {
            throttle_frac,
            target_attitude_rad,
        }
    }

    fn select_latest_safe_candidate(
        &self,
        candidates: &mut [TerminalGateCandidate],
        lateral_dx_m: f64,
        target_half_width_m: f64,
    ) -> TerminalGateCandidate {
        let urgent_lateral_recovery =
            self.latest_safe_urgent_lateral_recovery(lateral_dx_m, target_half_width_m);
        if urgent_lateral_recovery {
            candidates.sort_by(aggressive_latest_safe_preference_order);
            candidates
                .iter()
                .copied()
                .find(|candidate| candidate.tilt_feasible)
                .unwrap_or_else(|| candidates[0])
        } else {
            candidates.sort_by(latest_safe_preference_order);
            candidates
                .iter()
                .copied()
                .find(|candidate| candidate.tilt_feasible && candidate.required_accel_ratio <= 1.0)
                .unwrap_or_else(|| candidates[0])
        }
    }

    fn latest_safe_urgent_lateral_recovery(
        &self,
        lateral_dx_m: f64,
        target_half_width_m: f64,
    ) -> bool {
        let aggressive_dx_threshold = self
            .config
            .terminal_gate_latest_safe_aggressive_dx_abs_m
            .max(self.config.terminal_gate_latest_safe_aggressive_dx_ratio * target_half_width_m);
        lateral_dx_m.abs() > aggressive_dx_threshold
    }

    fn latest_safe_long_capture_needed(
        &self,
        base_candidate: TerminalGateCandidate,
        altitude_m: f64,
        dx_m: f64,
        lateral_dx_m: f64,
        target_half_width_m: f64,
    ) -> bool {
        altitude_m > self.config.vy_low_alt_cap_alt_m
            && base_candidate.tilt_feasible
            && base_candidate.required_accel_ratio > 1.0
            && dx_m * lateral_dx_m < 0.0
            && self.latest_safe_urgent_lateral_recovery(lateral_dx_m, target_half_width_m)
    }

    #[allow(clippy::too_many_arguments)]
    fn add_latest_safe_long_capture_candidates(
        &self,
        candidates: &mut Vec<TerminalGateCandidate>,
        view: &ControllerView<'_>,
        dx_m: f64,
        dy_m: f64,
        vx_mps: f64,
        vy_up_mps: f64,
        target_vy_up_mps: f64,
        max_tilt_rad: f64,
        max_thrust_accel_mps2: f64,
        gravity_mps2: f64,
    ) {
        let capped_time = self.config.terminal_gate_burn_time_max_s;
        let long_time = TERMINAL_GATE_LONG_CAPTURE_BURN_TIME_MAX_S.max(capped_time);
        if long_time <= capped_time + TERMINAL_GATE_CANDIDATE_TIME_EPS_S {
            return;
        }

        for burn_time_s in [0.5 * (capped_time + long_time), long_time] {
            if candidates.iter().any(|candidate| {
                (candidate.burn_time_s - burn_time_s).abs() <= TERMINAL_GATE_CANDIDATE_TIME_EPS_S
            }) {
                continue;
            }
            candidates.push(self.evaluate_candidate(
                view,
                dx_m,
                dy_m,
                false,
                vx_mps,
                vy_up_mps,
                burn_time_s,
                target_vy_up_mps,
                max_tilt_rad,
                max_thrust_accel_mps2,
                1.0,
                0.0,
                gravity_mps2,
            ));
        }
    }

    fn select_latest_safe_long_capture_candidate(
        &self,
        candidates: &mut [TerminalGateCandidate],
    ) -> Option<TerminalGateCandidate> {
        candidates.sort_by(candidate_preference_order);
        candidates.iter().copied().find(|candidate| {
            candidate.burn_time_s
                > self.config.terminal_gate_burn_time_max_s + TERMINAL_GATE_CANDIDATE_TIME_EPS_S
                && candidate.tilt_feasible
        })
    }
}

impl Controller for TerminalPdgController {
    fn id(&self) -> &str {
        "terminal_pdg_v1"
    }

    fn reset(&mut self, _ctx: &RunContext) {
        self.reset_state();
    }

    fn update(&mut self, ctx: &RunContext, observation: &Observation) -> ControllerFrame {
        self.update_frame(ctx, observation, false)
    }
}

impl TerminalPdgController {
    /// Run the same standalone update on the current controller and expose the
    /// winning coordinated brake. Opt-in suppression changes only its centerward
    /// horizontal request, leaving the allocated upward request intact.
    pub fn update_standalone_braking_experiment(
        &mut self,
        ctx: &RunContext,
        observation: &Observation,
        suppress_centerward: bool,
    ) -> (ControllerFrame, Option<CoordinatedBrakingSample>) {
        let mut probe = CoordinatedBrakingProbe {
            suppress_centerward,
            ..Default::default()
        };
        let frame = self.update_frame_with_probe(ctx, observation, false, Some(&mut probe));
        (frame, probe.sample)
    }

    /// Opt-in standalone centering experiment on the running controller.
    pub fn update_standalone_centering_experiment(
        &mut self,
        ctx: &RunContext,
        observation: &Observation,
        suppress_centerward: bool,
    ) -> (
        ControllerFrame,
        Option<CoordinatedBrakingSample>,
        Option<SettledCenteringSample>,
    ) {
        let mut probe = CoordinatedBrakingProbe {
            suppress_centerward,
            center_during_settle: !suppress_centerward,
            ..Default::default()
        };
        let frame = self.update_frame_with_probe(ctx, observation, false, Some(&mut probe));
        (frame, probe.sample, probe.centering_sample)
    }

    pub(crate) fn update_frame(
        &mut self,
        ctx: &RunContext,
        observation: &Observation,
        routed_direct_transfer: bool,
    ) -> ControllerFrame {
        self.update_frame_with_probe(ctx, observation, routed_direct_transfer, None)
    }

    fn update_frame_with_probe(
        &mut self,
        ctx: &RunContext,
        observation: &Observation,
        routed_direct_transfer: bool,
        mut probe: Option<&mut CoordinatedBrakingProbe>,
    ) -> ControllerFrame {
        let view = ControllerView::new(ctx, observation);
        let planning_height_m = view.height_above_target_m().max(0.0);
        let phase = self.phase_for_height(planning_height_m).to_owned();
        let command_state = self.compute_command_state(&view, routed_direct_transfer);
        let guidance_status = match command_state.mode {
            GuidanceMode::NominalReady => "terminal pdg nominal",
            GuidanceMode::NominalPending => "terminal pdg trimming into envelope",
            GuidanceMode::LatestSafe => "terminal pdg latest safe brake",
        };

        let touchdown_command = self.touchdown_cut_command(
            &view,
            &command_state,
            routed_direct_transfer,
            probe.as_deref_mut(),
        );
        let settled_descent = if touchdown_command.is_none() {
            self.settled_descent_command(&view, &command_state, routed_direct_transfer)
        } else {
            None
        };
        let (command, status, desired_vertical_speed_mps, desired_attitude_rad) =
            if let Some(command) = touchdown_command {
                (
                    command,
                    guidance_status,
                    command_state.desired_vertical_speed_mps,
                    command_state.target_attitude_rad,
                )
            } else if let Some(mut settled_descent) = settled_descent {
                if let Some(probe) = probe.filter(|probe| probe.center_during_settle)
                    && let Some((command, sample)) =
                        self.center_during_settled_descent(&view, &command_state, settled_descent)
                {
                    settled_descent.command = command;
                    probe.centering_sample = Some(sample);
                }
                (
                    settled_descent.command,
                    "terminal pdg settled descent",
                    -settled_descent.target_down_speed_mps,
                    settled_descent.command.target_attitude_rad,
                )
            } else {
                (
                    Command {
                        throttle_frac: command_state.throttle_frac,
                        target_attitude_rad: command_state.target_attitude_rad,
                    },
                    guidance_status,
                    command_state.desired_vertical_speed_mps,
                    command_state.target_attitude_rad,
                )
            };
        let mut builder = ControllerFrameBuilder::new(command)
            .status(status)
            .phase(phase.clone())
            .standard_kinematics(&view)
            .phase_transition_marker(self.last_phase.as_deref(), &phase, &view)
            .metric(metric::GUIDANCE_ACTIVE, true)
            .metric(
                metric::DESIRED_VERTICAL_SPEED_MPS,
                desired_vertical_speed_mps,
            )
            .metric(metric::DESIRED_ATTITUDE_RAD, desired_attitude_rad)
            .metric(metric::PROJECTED_DX_M, command_state.projected_dx_m)
            .metric(metric::PROJECTED_TIME_S, command_state.projected_time_s)
            .metric(metric::GUIDANCE_MODE, command_state.mode.label())
            .metric(
                metric::GUIDANCE_BURN_TIME_S,
                command_state.candidate.burn_time_s,
            )
            .metric(
                metric::GUIDANCE_CANDIDATE_BURN_TIME_S,
                command_state.candidate_burn_time_s,
            )
            .metric(
                metric::GUIDANCE_PLAN_ACTIVE,
                command_state.plan_arrival_time_s.is_some(),
            )
            .metric(
                metric::GUIDANCE_PLAN_ARRIVAL_TIME_S,
                command_state.plan_arrival_time_s.unwrap_or(-1.0),
            )
            .metric(
                metric::GUIDANCE_PLAN_REPLAN_COUNT,
                i64::from(command_state.plan_replan_count),
            )
            .metric(
                metric::GUIDANCE_PLAN_RELEASE_REASON,
                command_state
                    .plan_release_reason
                    .map(GuidancePlanReleaseReason::label)
                    .unwrap_or("none"),
            )
            .metric(
                metric::GUIDANCE_VERTICAL_BRAKING_MARGIN_M,
                command_state.vertical_braking_margin_m,
            )
            .metric(
                metric::GUIDANCE_REQUIRED_ACCEL_RATIO,
                command_state.candidate.required_accel_ratio,
            )
            .metric(metric::GUIDANCE_MAX_TILT_RAD, command_state.max_tilt_rad)
            .metric(
                metric::GUIDANCE_LATEST_SAFE_MARGIN_S,
                command_state.latest_safe_margin_s,
            )
            .metric(
                metric::GUIDANCE_TERRAIN_MIN_CLEARANCE_M,
                command_state.candidate.terrain_min_clearance_m,
            )
            .metric(
                metric::GUIDANCE_TERRAIN_FIRST_VIOLATION_TIME_S,
                command_state
                    .candidate
                    .terrain_first_violation_time_s
                    .unwrap_or(-1.0),
            )
            .metric(
                metric::GUIDANCE_TERRAIN_CLEARANCE_SAFE,
                command_state.candidate.terrain_clearance_safe,
            )
            .metric(
                metric::VERTICAL_ERROR_MPS,
                desired_vertical_speed_mps - view.vertical_speed_mps(),
            )
            .metric(metric::LATERAL_ERROR_MPS, -view.observation.velocity_mps.x)
            .metric(metric::HOVER_THROTTLE, view.hover_throttle_frac());

        if self.ballistic_landing_braking_guard_enabled {
            builder = builder.metric(
                "guidance.ballistic_braking_guard_active",
                self.braking_guard_active(&view, &command_state, routed_direct_transfer),
            );
        }

        if self.last_mode != Some(command_state.mode) {
            builder = builder.marker(standard_marker(
                crate::kit::marker::TERMINAL_GATE,
                &format!("terminal gate: {}", command_state.mode.label()),
                &view,
                BTreeMap::from([
                    ("kind".to_owned(), TelemetryValue::from("gate")),
                    (
                        "guidance_mode".to_owned(),
                        TelemetryValue::from(command_state.mode.label()),
                    ),
                    (
                        metric::PROJECTED_DX_M.to_owned(),
                        TelemetryValue::from(command_state.projected_dx_m),
                    ),
                    (
                        metric::GUIDANCE_REQUIRED_ACCEL_RATIO.to_owned(),
                        TelemetryValue::from(command_state.candidate.required_accel_ratio),
                    ),
                    (
                        metric::GUIDANCE_TERRAIN_MIN_CLEARANCE_M.to_owned(),
                        TelemetryValue::from(command_state.candidate.terrain_min_clearance_m),
                    ),
                ]),
            ));
        }

        if let Some(reason) = command_state.plan_release_reason {
            builder = builder.marker(standard_marker(
                crate::kit::marker::GUIDANCE_PLAN_RELEASE,
                &format!("terminal plan release: {}", reason.label()),
                &view,
                BTreeMap::from([
                    (
                        "kind".to_owned(),
                        TelemetryValue::from("guidance_plan_release"),
                    ),
                    (
                        metric::GUIDANCE_PLAN_RELEASE_REASON.to_owned(),
                        TelemetryValue::from(reason.label()),
                    ),
                    (
                        metric::GUIDANCE_VERTICAL_BRAKING_MARGIN_M.to_owned(),
                        TelemetryValue::from(command_state.vertical_braking_margin_m),
                    ),
                    (
                        metric::VERTICAL_SPEED_MPS.to_owned(),
                        TelemetryValue::from(view.vertical_speed_mps()),
                    ),
                ]),
            ));
        }

        self.last_phase = Some(phase);
        self.last_mode = Some(command_state.mode);
        builder.build()
    }
}

#[cfg(test)]
// Focused controller tests intentionally start from defaults and mutate only
// the state relevant to the behavior under test.
#[allow(clippy::field_reassign_with_default)]
mod tests;
