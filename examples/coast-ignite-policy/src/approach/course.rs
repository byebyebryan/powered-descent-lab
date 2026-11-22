//! Isolated one-request flat airborne course experiment. The virtual crossing
//! is measured at cutoff. Only the existing terminal controller flies the suffix.
use super::*;
use pd_core::{RunContext, SimulationState};
use pd_plan::ballistic::{KinematicStateV2, aim};
use std::cmp::Ordering;
use std::f64::consts::{PI, TAU};

const CAP_TICKS: u64 = 480;
const DATUM_HEIGHT_M: f64 = 5.0;
const MIN_COAST_S: f64 = 2.0;
const MIN_STOP_MARGIN_M: f64 = 2.0;
const PARTIAL_RATIO: f64 = 0.90;

#[derive(Clone, Copy, Debug, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Lateral {
    center_shift_m: f64,
    half_width_m: f64,
}

#[derive(Clone, Copy, Debug, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Request {
    #[serde(deserialize_with = "Deserialize::deserialize")]
    lateral: Option<Lateral>,
    min_time_gain_s: f64,
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
struct Footprint {
    x_m: f64,
    absolute_time_s: f64,
    remaining_time_s: f64,
}

fn footprint(o: &Observation) -> Option<Footprint> {
    let state = KinematicStateV2 {
        position_m: o.position_m,
        velocity_mps: o.velocity_mps,
    };
    let dt = 1.0 / PHYSICS_HZ as f64;
    let n = aim::natural_arrival_steps(
        state,
        o.target_surface_y_m + DATUM_HEIGHT_M,
        o.gravity_mps2,
        dt,
    )?;
    let remaining_time_s = n as f64 * dt;
    let absolute_time_s = o.physics_step.checked_add(n)? as f64 / PHYSICS_HZ as f64;
    let x_m = o.velocity_mps.x * remaining_time_s - o.target_dx_m;
    x_m.is_finite().then_some(Footprint {
        x_m,
        absolute_time_s,
        remaining_time_s,
    })
}

#[derive(Clone, Copy, Debug, Serialize)]
struct Goal {
    x_interval_m: Option<[f64; 2]>,
    min_absolute_time_s: f64,
    x_scale_m: f64,
    t_scale_s: f64,
    time_tolerance_s: f64,
}

impl Goal {
    fn new(request: Request, entry: Footprint) -> PyResult<Self> {
        let min_absolute_time_s = entry.absolute_time_s + request.min_time_gain_s;
        if !min_absolute_time_s.is_finite() {
            return Err(error("course minimum crossing time must be finite"));
        }
        let mut x_interval_m = None;
        let mut x_scale_m = 1.0;
        if let Some(l) = request.lateral {
            let center = entry.x_m + l.center_shift_m;
            let interval = [center - l.half_width_m, center + l.half_width_m];
            if !l.half_width_m.is_finite()
                || l.half_width_m <= 0.0
                || !interval.iter().all(|x| x.is_finite())
            {
                return Err(error("invalid course lateral interval"));
            }
            x_interval_m = Some(interval);
            x_scale_m = l.center_shift_m.abs().max(l.half_width_m).max(1.0);
        }
        Ok(Self {
            x_interval_m,
            min_absolute_time_s,
            x_scale_m,
            t_scale_s: request.min_time_gain_s.abs().max(0.25),
            time_tolerance_s: 1.0 / COMMAND_HZ as f64,
        })
    }

    fn residual(&self, f: Footprint) -> f64 {
        let errors = self.errors(f);
        errors.lateral_m / self.x_scale_m + errors.time_s / self.t_scale_s
    }
}

#[derive(Clone, Copy, Debug, Serialize)]
struct Profile {
    #[serde(skip_serializing_if = "Option::is_none")]
    kind: Option<&'static str>,
    index: usize,
    target_attitude_rad: f64,
    throttle_frac: f64,
    turn_before_power: bool,
}

fn angle_error(from: f64, to: f64) -> f64 {
    (to - from + PI).rem_euclid(TAU) - PI
}

impl Profile {
    fn command(&self, attitude_rad: f64, turn_per_tick: f64) -> Command {
        let turn = self.turn_before_power
            && angle_error(attitude_rad, self.target_attitude_rad).abs() > turn_per_tick;
        Command {
            target_attitude_rad: self.target_attitude_rad,
            throttle_frac: if turn { 0.0 } else { self.throttle_frac },
        }
    }
}

fn profiles(entry: &Observation) -> Vec<Profile> {
    let mut profiles = vec![Profile {
        kind: None,
        index: 0,
        target_attitude_rad: entry.attitude_rad,
        throttle_frac: 0.0,
        turn_before_power: false,
    }];
    for heading in -12..12 {
        for throttle_frac in [0.5, 1.0] {
            for turn_before_power in [false, true] {
                profiles.push(Profile {
                    kind: None,
                    index: profiles.len(),
                    target_attitude_rad: f64::from(heading) * PI / 12.0,
                    throttle_frac,
                    turn_before_power,
                });
            }
        }
    }
    profiles
}

#[derive(Clone, Copy, Debug, Serialize)]
struct Guard {
    clearance_m: f64,
    upright_turn_s: f64,
    stop_margin_m: f64,
    remaining_time_s: f64,
    fuel_kg: f64,
}

// Bound a deliberately specific maneuver: coast to upright (rounded up to a
// whole command pair), then arrest downward speed using full thrust at the
// cutoff mass. Upward initial motion receives no credit. This screen does
// not forecast terminal guidance or establish physical unreachability.
fn guard(o: &Observation, f: Footprint, ctx: &RunContext) -> Guard {
    let dt = ctx.sim.physics_dt_s();
    let turn = angle_error(o.attitude_rad, 0.0).abs() / ctx.vehicle.max_rotation_rate_radps;
    let upright_turn_s = (turn * COMMAND_HZ as f64).ceil() / COMMAND_HZ as f64;
    let down = (-o.velocity_mps.y).max(0.0);
    let g = o.gravity_mps2;
    let fall = down * upright_turn_s + 0.5 * g * upright_turn_s * (upright_turn_s + dt);
    let arrest_speed = down + g * upright_turn_s;
    let full_up = ctx.vehicle.max_thrust_n / o.mass_kg - g;
    let clearance_m = o.touchdown_clearance_m.min(o.min_hull_clearance_m);
    let arrest = arrest_speed * arrest_speed / (2.0 * full_up);
    Guard {
        clearance_m,
        upright_turn_s,
        stop_margin_m: clearance_m - fall - arrest,
        remaining_time_s: f.remaining_time_s,
        fuel_kg: o.fuel_kg,
    }
}

#[derive(Clone, Copy, Debug, Serialize)]
struct Endpoint {
    profile: Profile,
    cutoff_tick: u64,
    footprint: Footprint,
    fuel_used_kg: f64,
    residual: f64,
    guard: Guard,
}

impl Endpoint {
    fn order(&self, other: &Self) -> Ordering {
        self.residual
            .total_cmp(&other.residual)
            .then_with(|| self.fuel_used_kg.total_cmp(&other.fuel_used_kg))
            .then_with(|| self.cutoff_tick.cmp(&other.cutoff_tick))
            .then_with(|| self.profile.index.cmp(&other.profile.index))
    }
}

#[derive(Clone, Default, Debug, Serialize)]
struct Rejections {
    native_end_profiles: usize,
    no_crossing_endpoints: usize,
    low_crossing_time_endpoints: usize,
    stopping_reserve_endpoints: usize,
    nonpositive_clearance_or_fuel_endpoints: usize,
}

#[derive(Clone, Debug, Serialize)]
pub(super) struct Receipt {
    #[serde(flatten, skip_serializing_if = "Option::is_none")]
    v2: Option<SelectionV2>,
    request: Request,
    baseline: Footprint,
    goal: Goal,
    initial_residual: f64,
    status: &'static str,
    reason: &'static str,
    selected_profile: Option<Profile>,
    cutoff_tick: u64,
    predicted_handoff: Observation,
    actual_handoff: Observation,
    achieved: Footprint,
    residual: f64,
    predicted_residual: f64,
    endpoint_guard: Guard,
    forecast_steps: u64,
    profiles_evaluated: usize,
    admissible_endpoints: usize,
    reached_endpoints: usize,
    rejections: Rejections,
    closest_tested: Option<Endpoint>,
    leftmost_tested: Option<Endpoint>,
    rightmost_tested: Option<Endpoint>,
    latest_crossing_tested: Option<Endpoint>,
}

#[derive(Clone, Copy)]
struct CourseIntent {
    baseline: Footprint,
    request: Request,
    goal: Goal,
}

struct Origin<'a> {
    initial: &'a SimulationState,
    ctx: &'a RunContext,
    entry: &'a Observation,
}

fn scan_profiles(
    py: Python<'_>,
    origin: Origin<'_>,
    intent: CourseIntent,
    used: &mut u64,
    limit: u64,
    catalog: &mut Catalog,
) -> PyResult<Receipt> {
    let Origin {
        initial,
        ctx,
        entry,
    } = origin;
    let CourseIntent {
        baseline,
        request,
        goal,
    } = intent;
    let initial_residual = goal.residual(baseline);
    let initial_guard = guard(entry, baseline, ctx);
    let mut r = Receipt {
        v2: None,
        request,
        baseline,
        goal,
        initial_residual,
        status: "no_progress",
        reason: "below_partial_threshold",
        selected_profile: None,
        cutoff_tick: entry.physics_step,
        predicted_handoff: entry.clone(),
        actual_handoff: entry.clone(),
        achieved: baseline,
        residual: initial_residual,
        predicted_residual: initial_residual,
        endpoint_guard: initial_guard,
        forecast_steps: 0,
        profiles_evaluated: 0,
        admissible_endpoints: 0,
        reached_endpoints: 0,
        rejections: Rejections::default(),
        closest_tested: None,
        leftmost_tested: None,
        rightmost_tested: None,
        latest_crossing_tested: None,
    };
    let turn_per_tick = ctx.vehicle.max_rotation_rate_radps * ctx.sim.physics_dt_s();
    let mut bank = profiles(entry);
    for profile in &mut bank {
        profile.kind = Some("constant");
    }
    if catalog.bank_id == AUGMENTED_BANK {
        bank.push(Profile {
            kind: Some("retrograde"),
            index: bank.len(),
            target_attitude_rad: entry.attitude_rad,
            throttle_frac: 1.0,
            turn_before_power: false,
        });
    }
    for profile in bank {
        py.check_signals()?;
        let mut state = initial.clone();
        let mut tape = Sha256::new();
        r.profiles_evaluated += 1;
        while state.physics_step < (entry.physics_step + CAP_TICKS).min(ORIGINAL_HORIZON_TICKS) {
            if *used >= limit {
                return Err(error("cumulative approach work limit exhausted"));
            }
            if state.physics_step.is_multiple_of(COMMAND_TICKS) {
                let command = profile.command_from_state(
                    state.attitude_rad,
                    state.velocity_mps,
                    turn_per_tick,
                );
                hash_command(&mut tape, state.physics_step, command);
                state.set_command(command);
            }
            state.step_with_contact_report(ctx);
            *used += 1;
            if state.is_terminal() {
                r.rejections.native_end_profiles += 1;
                break;
            }
            if !state.physics_step.is_multiple_of(POLICY_TICKS) {
                continue;
            }
            let o = state.build_observation(ctx);
            let Some(f) = footprint(&o) else {
                r.rejections.no_crossing_endpoints += 1;
                break;
            };
            let g = guard(&o, f, ctx);
            if !g.stop_margin_m.is_finite() {
                return Err(error("nonfinite course stopping reserve"));
            }
            if f.remaining_time_s < MIN_COAST_S {
                r.rejections.low_crossing_time_endpoints += 1;
                break;
            }
            if g.clearance_m <= 0.0 || g.fuel_kg <= 0.0 {
                r.rejections.nonpositive_clearance_or_fuel_endpoints += 1;
                break;
            }
            if g.stop_margin_m <= MIN_STOP_MARGIN_M {
                r.rejections.stopping_reserve_endpoints += 1;
                continue;
            }
            let e = Endpoint {
                profile,
                cutoff_tick: o.physics_step,
                footprint: f,
                fuel_used_kg: entry.fuel_kg - o.fuel_kg,
                residual: goal.residual(f),
                guard: g,
            };
            catalog.record(e, &o, &tape)?;
            r.admissible_endpoints += 1;
            if e.residual == 0.0 {
                r.reached_endpoints += 1;
            }
            if r.closest_tested.is_none_or(|old| e.order(&old).is_lt()) {
                r.closest_tested = Some(e);
            }
            if r.leftmost_tested
                .is_none_or(|old| f.x_m < old.footprint.x_m)
            {
                r.leftmost_tested = Some(e);
            }
            if r.rightmost_tested
                .is_none_or(|old| f.x_m > old.footprint.x_m)
            {
                r.rightmost_tested = Some(e);
            }
            if r.latest_crossing_tested
                .is_none_or(|old| f.absolute_time_s > old.footprint.absolute_time_s)
            {
                r.latest_crossing_tested = Some(e);
            }
        }
    }
    r.forecast_steps = *used;
    Ok(r)
}

const FIXED_BANK: &str = "fixed97_v1";
const AUGMENTED_BANK: &str = "fixed97_plus_retro_v1";

fn decode_request(raw: &str, bank: &str) -> PyResult<Request> {
    if bank != FIXED_BANK && bank != AUGMENTED_BANK {
        return Err(error("unknown course bank id"));
    }
    decode(raw)
}

pub(super) fn validate_request(raw: &str, bank: &str) -> PyResult<()> {
    let req = decode_request(raw, bank)?;
    if req.lateral.is_some_and(|l| l.half_width_m <= 0.0) {
        return Err(error("invalid course lateral interval"));
    }
    Ok(())
}

impl Profile {
    fn command_from_state(
        &self,
        attitude: f64,
        velocity: pd_core::Vec2,
        turn_per_tick: f64,
    ) -> Command {
        if self.kind != Some("retrograde") {
            return self.command(attitude, turn_per_tick);
        }
        let target = if velocity.x == 0.0 && velocity.y == 0.0 {
            attitude
        } else {
            (-velocity.x).atan2(-velocity.y)
        };
        Command {
            target_attitude_rad: target,
            throttle_frac: 1.0,
        }
    }
}

pub(super) fn hash_command(hasher: &mut Sha256, physics_step: u64, command: Command) {
    hasher.update(physics_step.to_le_bytes());
    hasher.update(command.throttle_frac.to_le_bytes());
    hasher.update(command.target_attitude_rad.to_le_bytes());
}

fn digest_json(value: &impl Serialize) -> PyResult<String> {
    Ok(format!(
        "{:x}",
        Sha256::digest(serde_json::to_vec(value).map_err(error)?)
    ))
}

#[derive(Clone, Copy, Debug, Serialize)]
struct Errors {
    lateral_m: f64,
    time_s: f64,
}

impl Goal {
    fn errors(&self, footprint: Footprint) -> Errors {
        let lateral_m = self.x_interval_m.map_or(0.0, |[lo, hi]| {
            (lo - footprint.x_m).max(footprint.x_m - hi).max(0.0)
        });
        let time_s =
            (self.min_absolute_time_s - footprint.absolute_time_s - self.time_tolerance_s).max(0.0);
        Errors { lateral_m, time_s }
    }
}

fn local_status(entry: Errors, end: Errors, d0: f64, d: f64) -> &'static str {
    if d == 0.0 {
        return "reached";
    }
    // Epsilons cover floating comparison, in metres and seconds respectively.
    let noncompensating =
        end.lateral_m <= entry.lateral_m + 1e-9 && end.time_s <= entry.time_s + 1e-9;
    let improved = end.lateral_m < entry.lateral_m || end.time_s < entry.time_s;
    if noncompensating && improved && d <= PARTIAL_RATIO * d0 {
        "partial"
    } else {
        "no_progress"
    }
}

#[derive(Clone, Debug, Serialize)]
struct CatalogEndpoint {
    endpoint_id: String,
    command_sha256: String,
    predicted_handoff_sha256: String,
    status: &'static str,
    errors: Errors,
    predicted_handoff: Observation,
    #[serde(flatten)]
    endpoint: Endpoint,
}

#[derive(Debug, Serialize)]
pub(super) struct Catalog {
    schema: &'static str,
    bank_id: String,
    scope_sha256: String,
    request: Request,
    baseline: Footprint,
    goal: Goal,
    initial_errors: Errors,
    initial_residual: f64,
    profiles_evaluated: usize,
    forecast_steps: u64,
    admissible_endpoints: usize,
    reached_endpoints: usize,
    partial_endpoints: usize,
    rejections: Rejections,
    endpoints: Vec<CatalogEndpoint>,
    #[serde(skip)]
    summary: Option<Receipt>,
}

impl Catalog {
    pub(super) fn scope_sha256(&self) -> &str {
        &self.scope_sha256
    }

    fn record(&mut self, e: Endpoint, o: &Observation, tape: &Sha256) -> PyResult<()> {
        let command_sha256 = format!("{:x}", tape.clone().finalize());
        let predicted_handoff_sha256 = digest_json(o)?;
        let endpoint_id = digest_json(&(
            "course-endpoint-v2",
            &self.scope_sha256,
            e.profile.index,
            e.cutoff_tick,
            &command_sha256,
            &predicted_handoff_sha256,
        ))?;
        let errors = self.goal.errors(e.footprint);
        let status = local_status(
            self.initial_errors,
            errors,
            self.initial_residual,
            e.residual,
        );
        if status == "partial" {
            self.partial_endpoints += 1;
        }
        self.endpoints.push(CatalogEndpoint {
            endpoint_id,
            command_sha256,
            predicted_handoff_sha256,
            status,
            errors,
            predicted_handoff: o.clone(),
            endpoint: e,
        });
        Ok(())
    }

    fn check_aliases(&self) -> PyResult<()> {
        let mut seen = std::collections::BTreeMap::new();
        for e in &self.endpoints {
            if let Some(previous) = seen.insert(
                (e.endpoint.cutoff_tick, &e.command_sha256),
                &e.predicted_handoff,
            ) && previous != &e.predicted_handoff
            {
                return Err(error(
                    "identical course prefix commands produced different native endpoints",
                ));
            }
        }
        Ok(())
    }
}

#[derive(Clone, Debug, Serialize)]
struct SelectionV2 {
    bank_id: String,
    selected_endpoint_id: String,
    command_sha256: String,
    predicted_handoff_sha256: String,
    initial_errors: Errors,
    errors: Errors,
}

impl ApproachEpisode {
    pub(super) fn bind_course_catalog(
        &mut self,
        py: Python<'_>,
        request_json: &str,
        bank_id: &str,
        limit: u64,
    ) -> PyResult<()> {
        self.ensure_observable()?;
        if self.sequential.is_some()
            || self.last_observation.physics_step != 0
            || self.live()?.stop().is_some()
            || !self.decisions.is_empty()
            || self.course.is_some()
        {
            return Err(error(
                "endpoint catalog requires a live tick-zero episode without prior maneuver",
            ));
        }
        self.build_course_catalog(py, request_json, bank_id, limit)
    }

    pub(super) fn build_course_catalog(
        &mut self,
        py: Python<'_>,
        request_json: &str,
        bank_id: &str,
        limit: u64,
    ) -> PyResult<()> {
        let request = decode_request(request_json, bank_id)?;
        if let Some(c) = &self.course_catalog {
            if c.bank_id != bank_id
                || digest_json(&c.request)? != digest_json(&request)?
                || self.work_limit != Some(limit)
            {
                return Err(error(
                    "endpoint catalog already bound to another request, bank, or limit",
                ));
            }
            return Ok(());
        }
        if self.sequential.is_none() && self.work_limit.is_some() {
            return Err(error("endpoint catalog requires an untouched work budget"));
        }
        let entry = self.last_observation.clone();
        let baseline = footprint(&entry)
            .ok_or_else(|| error("course entry lacks a descending datum crossing"))?;
        let goal = Goal::new(request, baseline)?;
        let scope_sha256 = digest_json(&(
            "course-catalog-v2",
            &self.scenario,
            request,
            bank_id,
            &self.candidate_grid,
            self.no_plan_recovery,
        ))?;
        let scope_sha256 = if entry.physics_step == 0 {
            scope_sha256
        } else {
            digest_json(&("course-live-origin-v1", scope_sha256, &entry))?
        };
        let (ctx, initial) = self.live()?.forecast_origin();
        let ctx = ctx.clone();
        if initial.build_observation(&ctx) != entry {
            return self.fault(error("catalog origin differs from live entry"));
        }
        let intent = CourseIntent {
            baseline,
            goal,
            request,
        };
        let mut catalog = Catalog {
            schema: "course-endpoint-catalog-v2",
            bank_id: bank_id.to_owned(),
            scope_sha256,
            request,
            baseline,
            goal,
            initial_errors: goal.errors(baseline),
            initial_residual: goal.residual(baseline),
            profiles_evaluated: 0,
            forecast_steps: 0,
            admissible_endpoints: 0,
            reached_endpoints: 0,
            partial_endpoints: 0,
            rejections: Rejections::default(),
            endpoints: Vec::new(),
            summary: None,
        };
        self.work_limit = Some(limit);
        let available = limit.saturating_sub(self.work_used());
        let mut scanned = 0;
        let result = scan_profiles(
            py,
            Origin {
                initial: &initial,
                ctx: &ctx,
                entry: &entry,
            },
            intent,
            &mut scanned,
            available,
            &mut catalog,
        );
        self.course_forecast_steps += scanned;
        let report = match result {
            Ok(report) => report,
            Err(err) => return self.fault(err),
        };
        if let Err(err) = catalog.check_aliases() {
            return self.fault(err);
        }
        catalog.profiles_evaluated = report.profiles_evaluated;
        catalog.forecast_steps = report.forecast_steps;
        catalog.admissible_endpoints = report.admissible_endpoints;
        catalog.reached_endpoints = report.reached_endpoints;
        catalog.rejections = report.rejections.clone();
        catalog.summary = Some(report);
        self.course_catalog = Some(catalog);
        Ok(())
    }

    pub(super) fn execute_bound_endpoint(
        &mut self,
        py: Python<'_>,
        request_json: &str,
        bank_id: &str,
        id: &str,
        limit: u64,
    ) -> PyResult<(Vec<f64>, f64, bool, String)> {
        validate_endpoint_id(id)?;
        self.bind_course_catalog(py, request_json, bank_id, limit)?;
        let prefix = self.course_catalog.as_ref().unwrap().prefix(id, false)?;
        let run = self
            .fly_prefix(py, prefix, limit)
            .and_then(|()| self.commit_and_run(py, limit, self.last_observation.clone()));
        if let Err(err) = run {
            return self.fault(err);
        }
        Ok((
            features(&self.last_observation, self.end, &self.maneuver),
            if self.native_success { 1.0 } else { 0.0 },
            self.last_stop.is_some(),
            json(&self.info()?)?,
        ))
    }

    pub(super) fn fly_prefix(
        &mut self,
        py: Python<'_>,
        prefix: BoundPrefix,
        limit: u64,
    ) -> PyResult<()> {
        let e = prefix.endpoint;
        let mut report = prefix.report;
        let profile = e.endpoint.profile;
        let turn = self.scenario.vehicle.max_rotation_rate_radps * (1.0 / PHYSICS_HZ as f64);
        let mut tape = Sha256::new();
        while self.last_observation.physics_step < e.endpoint.cutoff_tick {
            py.check_signals()?;
            let o = &self.last_observation;
            let command = profile.command_from_state(o.attitude_rad, o.velocity_mps, turn);
            hash_command(&mut tape, o.physics_step, command);
            let mut frame = pd_control::ControllerFrame::command_only(command);
            frame.phase = Some("course_adjustment".into());
            self.apply_live_frame(frame, limit)?;
            if self.last_stop.is_some() {
                return Err(error("forced endpoint prefix ended early"));
            }
        }
        let actual = self.last_observation.clone();
        if actual != e.predicted_handoff || format!("{:x}", tape.finalize()) != e.command_sha256 {
            return Err(error(
                "forced endpoint live command tape or handoff differs from forecast",
            ));
        }
        let achieved =
            footprint(&actual).ok_or_else(|| error("forced endpoint has no crossing"))?;
        if achieved != e.endpoint.footprint || report.goal.residual(achieved) != e.endpoint.residual
        {
            return Err(error("forced endpoint live footprint or residual differs"));
        }
        report.v2 = Some(SelectionV2 {
            bank_id: prefix.bank_id,
            selected_endpoint_id: e.endpoint_id,
            command_sha256: e.command_sha256,
            predicted_handoff_sha256: e.predicted_handoff_sha256,
            initial_errors: prefix.initial_errors,
            errors: e.errors,
        });
        report.status = e.status;
        report.reason = if e.status == "reached" {
            "forced_endpoint_reached"
        } else {
            "forced_endpoint_noncompensating_partial"
        };
        report.selected_profile = Some(profile);
        report.cutoff_tick = e.endpoint.cutoff_tick;
        report.predicted_handoff = e.predicted_handoff;
        report.actual_handoff = actual.clone();
        report.achieved = achieved;
        report.predicted_residual = e.endpoint.residual;
        report.residual = e.endpoint.residual;
        report.endpoint_guard = e.endpoint.guard;
        self.course = Some(report);
        Ok(())
    }
}

fn validate_endpoint_id(id: &str) -> PyResult<()> {
    if id.len() != 64
        || !id
            .bytes()
            .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
    {
        return Err(error("invalid course endpoint id"));
    }
    Ok(())
}

pub(super) struct BoundPrefix {
    endpoint: CatalogEndpoint,
    report: Receipt,
    initial_errors: Errors,
    bank_id: String,
}

impl Catalog {
    pub(super) fn prefix(&self, id: &str, require_reached: bool) -> PyResult<BoundPrefix> {
        validate_endpoint_id(id)?;
        let e = self
            .endpoints
            .iter()
            .find(|e| e.endpoint_id == id)
            .ok_or_else(|| error("unknown endpoint for the bound origin, request, and bank"))?;
        if e.status == "no_progress"
            || (require_reached && (e.status != "reached" || e.endpoint.fuel_used_kg <= 0.0))
        {
            return Err(error("endpoint lacks required progress"));
        }
        Ok(BoundPrefix {
            endpoint: e.clone(),
            report: self
                .summary
                .as_ref()
                .expect("bound catalog summary")
                .clone(),
            initial_errors: self.initial_errors,
            bank_id: self.bank_id.clone(),
        })
    }
}

pub(super) fn has_crossing(o: &Observation) -> bool {
    footprint(o).is_some()
}

pub(super) fn preview_geometry(
    capture: &pd_core::BoundedRunArtifactsV1,
    pad_x: f64,
) -> PyResult<serde_json::Value> {
    let samples = &capture.run.samples;
    let steps = capture.final_state.physics_step;
    if steps.checked_add(1) != Some(samples.len() as u64)
        || samples.iter().enumerate().any(|(i, s)| {
            s.physics_step != i as u64 || s.observation.physics_step != s.physics_step
        })
    {
        return Err(error(
            "course preview requires every original physical sample",
        ));
    }
    let first = &samples
        .first()
        .ok_or_else(|| error("empty course preview"))?
        .observation;
    let sign = if first.velocity_mps.x > 0.0 {
        1.0
    } else {
        -1.0
    };
    let mut prior = sign * (first.position_m.x - pad_x);
    let mut maximum = prior;
    let mut reverse = 0.0;
    for sample in samples.iter().skip(1) {
        let x = sign * (sample.observation.position_m.x - pad_x);
        maximum = maximum.max(x);
        reverse += (prior - x).max(0.0);
        prior = x;
    }
    let mut tape = Sha256::new();
    for action in &capture.run.actions {
        hash_command(&mut tape, action.physics_step, action.command);
    }
    Ok(
        serde_json::json!({"fuel_kg":first.fuel_kg - capture.final_state.fuel_kg,
        "overshoot_edge_m":(maximum-first.target_pad_half_width_m).max(0.0),
        "reverse_travel_m":reverse, "commands_sha256":format!("{:x}", tape.finalize()),
        "physical_steps": steps, "command_count":capture.run.actions.len(), "sample_count":samples.len()}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample() -> (RunContext, SimulationState) {
        let mut scenario: ScenarioSpec = serde_json::from_str(include_str!(
            "../../../../fixtures/scenarios/flat_terminal_descent.json"
        ))
        .unwrap();
        scenario.initial_state.position_m.y = 900.0;
        scenario.initial_state.velocity_mps.x = 5.0;
        let ctx = RunContext::from_scenario(&scenario).unwrap();
        let state = SimulationState::new(&ctx).unwrap();
        (ctx, state)
    }

    #[test]
    fn partial_progress_rejects_compensating_tradeoffs() {
        let entry = Errors {
            lateral_m: 100.0,
            time_s: 1.0,
        };
        assert_eq!(
            local_status(
                entry,
                Errors {
                    lateral_m: 101.0,
                    time_s: 0.0
                },
                2.0,
                1.01
            ),
            "no_progress"
        );
        assert_eq!(
            local_status(
                entry,
                Errors {
                    lateral_m: 50.0,
                    time_s: 1.2
                },
                2.0,
                1.70
            ),
            "no_progress"
        );
        assert_eq!(
            local_status(
                entry,
                Errors {
                    lateral_m: 100.0,
                    time_s: 0.5
                },
                2.0,
                1.50
            ),
            "partial"
        );
        assert_eq!(
            local_status(
                entry,
                Errors {
                    lateral_m: 99.0,
                    time_s: 1.0
                },
                2.0,
                1.99
            ),
            "no_progress"
        );
    }
    #[test]
    fn coast_preserves_footprint_and_epoch_and_request_requires_nullable_lateral() {
        let (ctx, mut s) = sample();
        let before = footprint(&s.build_observation(&ctx)).unwrap();
        for _ in 0..120 {
            s.step_with_contact_report(&ctx);
        }
        let after = footprint(&s.build_observation(&ctx)).unwrap();
        assert_eq!(before.absolute_time_s, after.absolute_time_s);
        assert!((before.x_m - after.x_m).abs() < 1e-9);
        assert!(serde_json::from_str::<Request>(r#"{"min_time_gain_s":0}"#).is_err());
        assert!(serde_json::from_str::<Request>(r#"{"lateral":null,"min_time_gain_s":0}"#).is_ok());
        let invalid = Request {
            lateral: Some(Lateral {
                center_shift_m: 15.0,
                half_width_m: -1.0,
            }),
            min_time_gain_s: 0.0,
        };
        assert!(Goal::new(invalid, before).is_err());
    }

    #[test]
    fn stopping_reserve_accounts_for_upright_rotation() {
        let (ctx, state) = sample();
        let upright = state.build_observation(&ctx);
        let baseline = footprint(&upright).unwrap();
        let mut tilted = upright.clone();
        tilted.attitude_rad = PI / 2.0;
        assert!(
            guard(&tilted, baseline, &ctx).stop_margin_m
                < guard(&upright, baseline, &ctx).stop_margin_m
        );
    }
}
