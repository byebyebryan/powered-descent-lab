//! Accepted finite polynomial reference arithmetic, independent of planners.
use pd_core::{RunContext, Vec2};
use serde::{Deserialize, Serialize};

#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LandingKinematicsV1 {
    pub position_m: Vec2,
    pub velocity_mps: Vec2,
}

/// Numeric reference only. Historical callers retain their own serialized DTOs
/// and identities; this type does not reinterpret those records.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PolynomialReferenceV1 {
    pub start: LandingKinematicsV1,
    pub end: LandingKinematicsV1,
    pub physics_ticks: u64,
    pub horizontal_coefficients_mps2: [f64; 3],
    pub initial_vertical_acceleration_mps2: f64,
    pub vertical_acceleration_delta_mps2: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub vertical_shape_coefficients_mps2: Option<[f64; 3]>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub horizontal_braking_coefficients_mps2: Option<[f64; 4]>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub horizontal_braking_bias_beta: Option<f64>,
}

fn solve_three(mut a: [[f64; 4]; 3]) -> Result<[f64; 3], String> {
    for column in 0..3 {
        let pivot = (column..3)
            .max_by(|left, right| a[*left][column].abs().total_cmp(&a[*right][column].abs()))
            .ok_or("quadratic constraint pivot missing")?;
        a.swap(column, pivot);
        let scale = a[column][column];
        if !scale.is_finite() || scale.abs() <= 1.0e-12 {
            return Err("singular quadratic terminal constraints".into());
        }
        for value in &mut a[column][column..] {
            *value /= scale;
        }
        let pivot_values = a[column];
        for (row, values) in a.iter_mut().enumerate() {
            if row == column {
                continue;
            }
            let factor = values[column];
            for (value, pivot_value) in values[column..].iter_mut().zip(&pivot_values[column..]) {
                *value -= factor * pivot_value;
            }
        }
    }
    let result = [a[0][3], a[1][3], a[2][3]];
    if result.iter().any(|value| !value.is_finite()) {
        return Err("non-finite quadratic terminal coefficients".into());
    }
    Ok(result)
}

fn solve_four(mut a: [[f64; 5]; 4]) -> Result<[f64; 4], String> {
    for column in 0..4 {
        let pivot = (column..4)
            .max_by(|left, right| a[*left][column].abs().total_cmp(&a[*right][column].abs()))
            .ok_or("cubic braking constraint pivot missing")?;
        a.swap(column, pivot);
        let scale = a[column][column];
        if !scale.is_finite() || scale.abs() <= 1.0e-12 {
            return Err("singular cubic braking constraints".into());
        }
        for value in &mut a[column][column..] {
            *value /= scale;
        }
        let pivot_values = a[column];
        for (row, values) in a.iter_mut().enumerate() {
            if row == column {
                continue;
            }
            let factor = values[column];
            for (value, pivot_value) in values[column..].iter_mut().zip(&pivot_values[column..]) {
                *value -= factor * pivot_value;
            }
        }
    }
    let result = [a[0][4], a[1][4], a[2][4], a[3][4]];
    if result.iter().any(|value| !value.is_finite()) {
        return Err("non-finite cubic braking coefficients".into());
    }
    Ok(result)
}

/// Construct the established exact-discrete reference. No native transition,
/// duration selection, terrain search or command emission occurs here.
pub fn build_reference(
    context: &RunContext,
    start: LandingKinematicsV1,
    end: LandingKinematicsV1,
    steps: u64,
) -> Result<PolynomialReferenceV1, String> {
    if steps < 2 || !steps.is_multiple_of(2) {
        return Err("terminal reference requires a positive complete two-tick duration".into());
    }
    let dt = context.sim.physics_dt_s();
    let n = steps as f64;
    let sj = n * (n - 1.0) / 2.0;
    let sj2 = n * (n - 1.0) * (2.0 * n - 1.0) / 6.0;
    let sj3 = sj * sj;
    let horizontal = solve_three([
        [
            dt * n,
            dt * sj / (n - 1.0),
            dt * sj2 / (n - 1.0).powi(2),
            end.velocity_mps.x - start.velocity_mps.x,
        ],
        [
            dt * dt * n * (n + 1.0) / 2.0,
            dt * dt * (n * sj - sj2) / (n - 1.0),
            dt * dt * (n * sj2 - sj3) / (n - 1.0).powi(2),
            end.position_m.x - start.position_m.x - start.velocity_mps.x * n * dt,
        ],
        [1.0, 1.0, 1.0, 0.0],
    ])?;
    let d = (end.velocity_mps.y - start.velocity_mps.y) / dt;
    let s = (end.position_m.y - start.position_m.y - start.velocity_mps.y * n * dt) / (dt * dt);
    let reference = PolynomialReferenceV1 {
        start,
        end,
        physics_ticks: steps,
        horizontal_coefficients_mps2: horizontal,
        initial_vertical_acceleration_mps2: 6.0 * s / (n * (n + 1.0)) - 2.0 * d / n,
        vertical_acceleration_delta_mps2: 6.0 * d / (n * (n - 1.0))
            - 12.0 * s / (n * (n + 1.0) * (n - 1.0)),
        vertical_shape_coefficients_mps2: None,
        horizontal_braking_coefficients_mps2: None,
        horizontal_braking_bias_beta: None,
    };
    Ok(reference)
}

/// Optional vertical curvature with zero discrete endpoint position/velocity
/// contribution. The accepted affine reference remains the zero-shape path.
pub fn build_shaped_reference(
    context: &RunContext,
    start: LandingKinematicsV1,
    end: LandingKinematicsV1,
    steps: u64,
    initial_shape_mps2: f64,
) -> Result<PolynomialReferenceV1, String> {
    if !initial_shape_mps2.is_finite() || initial_shape_mps2 <= 0.0 || steps < 4 {
        return Err(
            "vertical shape requires positive finite acceleration and at least four ticks".into(),
        );
    }
    let mut reference = build_reference(context, start, end, steps)?;
    let n = steps as f64;
    let sj = n * (n - 1.0) / 2.0;
    let sj2 = n * (n - 1.0) * (2.0 * n - 1.0) / 6.0;
    let sj3 = sj * sj;
    reference.vertical_shape_coefficients_mps2 = Some(solve_three([
        [n, sj / (n - 1.0), sj2 / (n - 1.0).powi(2), 0.0],
        [
            n * (n + 1.0) / 2.0,
            (n * sj - sj2) / (n - 1.0),
            (n * sj2 - sj3) / (n - 1.0).powi(2),
            0.0,
        ],
        [1.0, 0.0, 0.0, initial_shape_mps2],
    ])?);
    Ok(reference)
}

/// Add a bounded dimensionless horizontal braking bias while preserving the
/// exact discrete terminal x, vx, and ax constraints. Zero bias dispatches to
/// the established builders so its arithmetic and wire shape remain unchanged.
pub fn build_horizontal_braking_reference(
    context: &RunContext,
    start: LandingKinematicsV1,
    end: LandingKinematicsV1,
    steps: u64,
    vertical_shape_mps2: Option<f64>,
    horizontal_braking_bias: f64,
) -> Result<PolynomialReferenceV1, String> {
    if !horizontal_braking_bias.is_finite() || !(0.0..=2.0).contains(&horizontal_braking_bias) {
        return Err("horizontal braking bias must be finite and in [0, 2]".into());
    }
    if horizontal_braking_bias == 0.0 {
        return match vertical_shape_mps2 {
            Some(shape) => build_shaped_reference(context, start, end, steps, shape),
            None => build_reference(context, start, end, steps),
        };
    }
    if !(4..=72_000).contains(&steps) || !steps.is_multiple_of(2) {
        return Err("horizontal braking reference requires 4 to 72000 complete ticks".into());
    }
    if vertical_shape_mps2.is_some_and(|shape| !shape.is_finite() || shape <= 0.0 || shape > 4.0) {
        return Err("vertical shape must be finite and in (0, 4]".into());
    }
    let finite_kinematics = [
        start.position_m.x,
        start.position_m.y,
        start.velocity_mps.x,
        start.velocity_mps.y,
        end.position_m.x,
        end.position_m.y,
        end.velocity_mps.x,
        end.velocity_mps.y,
    ];
    if finite_kinematics.iter().any(|value| !value.is_finite()) {
        return Err("horizontal braking reference requires finite endpoint kinematics".into());
    }
    let dt = context.sim.physics_dt_s();
    if !dt.is_finite() || dt <= 0.0 {
        return Err("horizontal braking reference requires a positive finite physics step".into());
    }
    let mut reference = match vertical_shape_mps2 {
        Some(shape) => build_shaped_reference(context, start, end, steps, shape)?,
        None => build_reference(context, start, end, steps)?,
    };

    // The last two rows are normalized discrete moments. sum(q)=0 and
    // sum(u*q)=0 imply both terminal velocity and position are unchanged,
    // while the endpoint rows impose q(0)=-1 and q(N-1)=0.
    let last_index = (steps - 1) as f64;
    let power_sums = discrete_power_sums(steps);
    let moments: [f64; 5] = std::array::from_fn(|power| {
        power_sums[power] / (steps as f64 * last_index.powi(power as i32))
    });
    let normalized_cubic = solve_four([
        [1.0, 0.0, 0.0, 0.0, -1.0],
        [1.0, 1.0, 1.0, 1.0, 0.0],
        [moments[0], moments[1], moments[2], moments[3], 0.0],
        [moments[1], moments[2], moments[3], moments[4], 0.0],
    ])?;
    let scale = horizontal_braking_bias * start.velocity_mps.x / (steps as f64 * dt);
    if !scale.is_finite() {
        return Err("horizontal braking acceleration scale is non-finite".into());
    }
    let coefficients = normalized_cubic.map(|coefficient| coefficient * scale);
    if coefficients.iter().any(|value| !value.is_finite()) {
        return Err("horizontal braking acceleration is non-finite".into());
    }
    reference.horizontal_braking_coefficients_mps2 = Some(coefficients);
    reference.horizontal_braking_bias_beta = Some(horizontal_braking_bias);
    Ok(reference)
}

fn discrete_power_sums(steps: u64) -> [f64; 5] {
    let k = steps as f64;
    let s1 = k * (k - 1.0) / 2.0;
    let s2 = k * (k - 1.0) * (2.0 * k - 1.0) / 6.0;
    let s3 = s1 * s1;
    let s4 = (k - 1.0) * k * (2.0 * k - 1.0) * (3.0 * k * k - 3.0 * k - 1.0) / 30.0;
    [k, s1, s2, s3, s4]
}

fn cubic_sums(coefficients: [f64; 4], steps: u64, reference_ticks: u64) -> (f64, f64) {
    let sums = discrete_power_sums(steps);
    let denominator = (reference_ticks - 1) as f64;
    let mut velocity_sum = 0.0;
    let mut position_sum = 0.0;
    for (power, coefficient) in coefficients.into_iter().enumerate() {
        let normalization = denominator.powi(power as i32);
        velocity_sum += coefficient * sums[power] / normalization;
        position_sum +=
            coefficient * (steps as f64 * sums[power] - sums[power + 1]) / normalization;
    }
    (velocity_sum, position_sum)
}

impl PolynomialReferenceV1 {
    fn net_acceleration(&self, tick: u64) -> Vec2 {
        if let Some(c) = self.vertical_shape_coefficients_mps2 {
            let k = tick.min(self.physics_ticks - 1);
            let u = k as f64 / (self.physics_ticks - 1) as f64;
            let h = self.horizontal_coefficients_mps2;
            let horizontal = if tick >= self.physics_ticks {
                0.0
            } else {
                let base = h[0] + h[1] * u + h[2] * u * u;
                self.horizontal_braking_coefficients_mps2
                    .map_or(base, |c| base + c[0] + u * (c[1] + u * (c[2] + u * c[3])))
            };
            return Vec2::new(
                horizontal,
                self.initial_vertical_acceleration_mps2
                    + self.vertical_acceleration_delta_mps2 * k as f64
                    + c[0]
                    + c[1] * u
                    + c[2] * u * u,
            );
        }
        if tick >= self.physics_ticks {
            return Vec2::new(
                0.0,
                self.initial_vertical_acceleration_mps2
                    + self.vertical_acceleration_delta_mps2 * (self.physics_ticks - 1) as f64,
            );
        }
        let u = tick as f64 / (self.physics_ticks - 1) as f64;
        let c = self.horizontal_coefficients_mps2;
        let base_horizontal = c[0] + c[1] * u + c[2] * u * u;
        Vec2::new(
            self.horizontal_braking_coefficients_mps2
                .map_or(base_horizontal, |c| {
                    base_horizontal + c[0] + u * (c[1] + u * (c[2] + u * c[3]))
                }),
            self.initial_vertical_acceleration_mps2
                + self.vertical_acceleration_delta_mps2 * tick as f64,
        )
    }

    pub fn thrust(&self, context: &RunContext, tick: u64) -> Vec2 {
        self.net_acceleration(tick) + Vec2::new(0.0, context.world.gravity_mps2)
    }

    pub fn state_at(&self, context: &RunContext, steps: u64) -> LandingKinematicsV1 {
        let dt = context.sim.physics_dt_s();
        if steps > self.physics_ticks {
            let end = self.state_at(context, self.physics_ticks);
            let k = (steps - self.physics_ticks) as f64;
            let a = self.net_acceleration(self.physics_ticks);
            return LandingKinematicsV1 {
                position_m: end.position_m
                    + end.velocity_mps * (k * dt)
                    + a * (dt * dt * k * (k + 1.0) / 2.0),
                velocity_mps: end.velocity_mps + a * (k * dt),
            };
        }
        let k = steps as f64;
        let sj = k * (k - 1.0) / 2.0;
        let sj2 = k * (k - 1.0) * (2.0 * k - 1.0) / 6.0;
        let sj3 = sj * sj;
        let n1 = (self.physics_ticks - 1) as f64;
        let c = self.horizontal_coefficients_mps2;
        let vx =
            self.start.velocity_mps.x + dt * (c[0] * k + c[1] * sj / n1 + c[2] * sj2 / (n1 * n1));
        let x = self.start.position_m.x
            + self.start.velocity_mps.x * k * dt
            + dt * dt
                * (c[0] * k * (k + 1.0) / 2.0
                    + c[1] * (k * sj - sj2) / n1
                    + c[2] * (k * sj2 - sj3) / (n1 * n1));
        let ay = self.initial_vertical_acceleration_mps2;
        let day = self.vertical_acceleration_delta_mps2;
        let mut state = LandingKinematicsV1 {
            position_m: Vec2::new(
                x,
                self.start.position_m.y
                    + self.start.velocity_mps.y * k * dt
                    + dt * dt * (ay * k * (k + 1.0) / 2.0 + day * k * (k + 1.0) * (k - 1.0) / 6.0),
            ),
            velocity_mps: Vec2::new(
                vx,
                self.start.velocity_mps.y + dt * (ay * k + day * k * (k - 1.0) / 2.0),
            ),
        };
        if let Some(c) = self.vertical_shape_coefficients_mps2 {
            state.velocity_mps.y += dt * (c[0] * k + c[1] * sj / n1 + c[2] * sj2 / (n1 * n1));
            state.position_m.y += dt
                * dt
                * (c[0] * k * (k + 1.0) / 2.0
                    + c[1] * (k * sj - sj2) / n1
                    + c[2] * (k * sj2 - sj3) / (n1 * n1));
        }
        if let Some(c) = self.horizontal_braking_coefficients_mps2 {
            let (velocity, position) = cubic_sums(c, steps, self.physics_ticks);
            state.velocity_mps.x += dt * velocity;
            state.position_m.x += dt * dt * position;
        }
        state
    }
}

pub fn paired_mean(reference: &PolynomialReferenceV1, context: &RunContext, tick: u64) -> Vec2 {
    (reference.thrust(context, tick) + reference.thrust(context, tick + 1)) * 0.5
}
