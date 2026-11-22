//! Display-only projection into the maintained mission tree and rich views.
use super::{decode, error, write_new};
use pd_eval::EpisodeEvaluationV1;
use pd_report::{batch, campaign_view, detail_view, paired_review::*};
use pyo3::prelude::*;
use serde::Deserialize;
use std::{
    collections::{BTreeMap, BTreeSet},
    path::Path,
};

#[derive(Deserialize)]
struct Spec {
    title: String,
    summary: String,
    rows: Vec<Row>,
    #[serde(default)]
    grouped: bool,
    #[serde(default)]
    focus_flat: bool,
    max_bytes: Option<u64>,
    overview_html: Option<String>,
    subtitle: Option<String>,
    study: Option<pd_report::study::StudyV1>,
    review_context: Option<pd_report::comparison_review::ComparisonReviewV1>,
    #[serde(default)]
    require_arrival_for_fuel: bool,
}
#[derive(Deserialize)]
struct Row {
    capture: String,
    population: String,
    label: String,
    context_html: Option<String>,
    cohort: Option<String>,
    variant: Option<String>,
    mission_index: Option<u64>,
    #[serde(default)]
    occurrence: usize,
}

#[derive(Clone, Debug, Eq, Ord, PartialEq, PartialOrd)]
enum MissionIdentity {
    Grouped {
        cohort_or_population: String,
        physical_sha256: String,
        occurrence: usize,
    },
    Individual {
        row_index: usize,
    },
}

struct LoadedCapture {
    evaluation: EpisodeEvaluationV1,
    info: serde_json::Value,
    proof: serde_json::Value,
    hash: String,
}

/// Saved execution status is independent of the native physical outcome.
/// In particular, an unstarted burn's coast-to-impact is not a failed burn.
fn landing_execution(info: &serde_json::Value) -> Option<&'static str> {
    let search = info.get("landing_search")?;
    let recovered = search
        .get("no_plan_recovery")
        .is_some_and(|value| !value.is_null());
    if search.get("activation").is_some_and(|v| !v.is_null()) {
        return Some(match (recovered, info["native_success"] == true) {
            (true, true) => "Recovery led to a verified pad landing",
            (true, false) => "Recovery led to a landing burn; landing failed",
            (false, true) => "Landing burn activated",
            (false, false) => "Landing burn activated; landing failed",
        });
    }
    if recovered {
        return Some("Recovery attempted; no landing burn activated");
    }
    if search["no_plan"] == true {
        return Some(if info.get("arrival").is_some_and(|v| !v.is_null()) {
            "Arrival ran; no landing plan"
        } else {
            "No plan / no burn"
        });
    }
    if search
        .get("chosen_coast_ticks")
        .is_some_and(|v| !v.is_null())
    {
        return Some("Landing planned; burn not activated");
    }
    None
}

fn load_capture(row: &Row) -> PyResult<LoadedCapture> {
    let root = Path::new(&row.capture);
    let bytes = std::fs::read(root.join("evaluation.json")).map_err(error)?;
    let seal: serde_json::Value =
        decode(&std::fs::read_to_string(root.join("seal.json")).map_err(error)?)?;
    let proof: serde_json::Value =
        decode(&std::fs::read_to_string(root.join("proof.json")).map_err(error)?)?;
    let hash = pd_missions::sha256(&bytes);
    if seal["evaluation_sha256"] != hash
        || proof["capture_sha256"] != hash
        || proof["physical_replay"] != true
        || proof["controller_reconstruction"] != true
        || proof["planner_reconstruction"] != true
    {
        return Err(error("report requires a bound complete proof"));
    }
    let evaluation: EpisodeEvaluationV1 = serde_json::from_slice(&bytes).map_err(error)?;
    if !evaluation.integrity_passed || !evaluation.replay.complete_episode_verified {
        return Err(error("incomplete capture evidence"));
    }
    let info_bytes = std::fs::read(root.join("decisions.json")).map_err(error)?;
    if pd_missions::sha256(&info_bytes) != proof["decisions_sha256"] {
        return Err(error("decision proof binding differs"));
    }
    let info = serde_json::from_slice(&info_bytes).map_err(error)?;
    Ok(LoadedCapture {
        evaluation,
        info,
        proof,
        hash,
    })
}

fn arrival_goal(info: &serde_json::Value) -> PyResult<Vec<pd_core::Vec2>> {
    info.pointer("/arrival/request/waypoint/position_m")
        .map(|v| serde_json::from_value(v.clone()).map_err(error))
        .transpose()
        .map(|v| v.into_iter().collect())
}

fn population_group_ids(rows: &[Row]) -> BTreeMap<String, String> {
    let mut ids = BTreeMap::new();
    for row in rows {
        if !ids.contains_key(&row.population) {
            ids.insert(row.population.clone(), format!("population-{}", ids.len()));
        }
    }
    ids
}

fn mission_identity(
    grouped: bool,
    row: &Row,
    group: &str,
    physical_sha256: &str,
    row_index: usize,
) -> MissionIdentity {
    if grouped {
        MissionIdentity::Grouped {
            cohort_or_population: row.cohort.clone().unwrap_or_else(|| group.to_owned()),
            physical_sha256: physical_sha256.to_owned(),
            occurrence: row.occurrence,
        }
    } else {
        MissionIdentity::Individual { row_index }
    }
}

fn include_focused_bounds(
    bounds: &mut BTreeMap<MissionIdentity, [pd_core::Vec2; 2]>,
    identity: MissionIdentity,
    positions: impl IntoIterator<Item = pd_core::Vec2>,
) {
    let b = bounds.entry(identity).or_insert([
        pd_core::Vec2::new(f64::INFINITY, f64::INFINITY),
        pd_core::Vec2::new(f64::NEG_INFINITY, f64::NEG_INFINITY),
    ]);
    for p in positions {
        b[0].x = b[0].x.min(p.x);
        b[0].y = b[0].y.min(p.y);
        b[1].x = b[1].x.max(p.x);
        b[1].y = b[1].y.max(p.y);
    }
}

fn include_flight_bounds(
    bounds: &mut BTreeMap<MissionIdentity, [pd_core::Vec2; 2]>,
    identity: MissionIdentity,
    e: &EpisodeEvaluationV1,
    info: &serde_json::Value,
) -> PyResult<()> {
    let pd_core::TerrainDefinition::Heightfield { points_m } = &e.scenario.world.terrain;
    if points_m.iter().any(|p| p.y != points_m[0].y) {
        return Err(error("flight camera is scoped to flat terrain"));
    }
    let ctx = pd_core::RunContext::from_scenario(&e.scenario).map_err(error)?;
    let positions = std::iter::once(e.scenario.initial_state.position_m)
        .chain(
            e.execution
                .episode
                .run
                .samples
                .iter()
                .map(|sample| sample.observation.position_m),
        )
        .chain([
            pd_core::Vec2::new(
                ctx.target_pad.center_x_m - ctx.target_pad.half_width_m(),
                ctx.target_pad.surface_y_m,
            ),
            pd_core::Vec2::new(
                ctx.target_pad.center_x_m + ctx.target_pad.half_width_m(),
                ctx.target_pad.surface_y_m,
            ),
        ])
        .chain(arrival_goal(info)?);
    include_focused_bounds(bounds, identity, positions);
    Ok(())
}

#[pyfunction]
pub fn render_report(spec_json: &str, output: &str) -> PyResult<()> {
    let mut spec: Spec = decode(spec_json)?;
    if let Some(context) = &spec.review_context {
        context
            .validate(
                spec.study
                    .as_ref()
                    .ok_or_else(|| error("comparison context requires study"))?,
            )
            .map_err(error)?;
    }
    if spec.study.is_some() && !spec.grouped {
        return Err(error("study editions require explicit grouped variants"));
    }
    let output = Path::new(output);
    std::fs::create_dir(output).map_err(error)?;
    let mut review = PairedReviewV1 {
        schema_version: 1,
        labels: vec!["Saved policy execution".into()],
        groups: vec![],
        branches: vec![],
        missions: vec![],
        presentation: Some(MissionReviewPresentationV1 {
            schema_version: 1,
            mode: if spec.study.is_some() {
                MissionReviewModeV1::Comparison
            } else {
                MissionReviewModeV1::Single
            },
        }),
    };
    let mut registered_populations = BTreeSet::new();
    let mut mission_ids: BTreeMap<MissionIdentity, usize> = BTreeMap::new();
    if let Some(study) = &spec.study {
        if !study.observations.is_empty() {
            return Err(error("study observations must be bound from captures"));
        }
        review.labels = study.variants.iter().map(|v| v.label.clone()).collect();
    } else if spec.grouped {
        review.labels.clear();
        for row in &spec.rows {
            if !review.labels.contains(&row.label) {
                review.labels.push(row.label.clone());
            }
        }
    }
    let max_bytes = spec.max_bytes.unwrap_or(4 * 1024 * 1024 * 1024);
    let population_groups = population_group_ids(&spec.rows);
    let mut preview_bounds = BTreeMap::new();
    let mut speed_domains: BTreeMap<String, f64> = BTreeMap::new();
    if spec.focus_flat || spec.study.is_some() {
        for (index, row) in spec.rows.iter().enumerate() {
            let capture = load_capture(row)?;
            let e = &capture.evaluation;
            if spec.focus_flat {
                let group = &population_groups[&row.population];
                let identity =
                    mission_identity(spec.grouped, row, group, &e.physical_sha256, index);
                include_flight_bounds(&mut preview_bounds, identity, e, &capture.info)?;
            }
            if spec.study.is_some() {
                let max = e
                    .execution
                    .episode
                    .run
                    .samples
                    .iter()
                    .map(|sample| sample.observation.velocity_mps.length())
                    .fold(1.0_f64, f64::max);
                speed_domains
                    .entry(e.physical_sha256.clone())
                    .and_modify(|v| *v = v.max(max))
                    .or_insert(max);
            }
        }
    }
    let mut written_bytes = 0_u64;
    for (index, row) in spec.rows.iter().enumerate() {
        let root = Path::new(&row.capture);
        let LoadedCapture {
            evaluation: e,
            info,
            proof,
            hash,
        } = load_capture(row)?;
        let group = population_groups[&row.population].clone();
        if registered_populations.insert(row.population.as_str()) {
            review.branches.push(MissionBranchV1 {
                id: group.clone(),
                parent: None,
                label: row.population.clone(),
                depth: 0,
                kind: "family".into(),
            });
            review.groups.push(PairedGroupV1 {
                id: group.clone(),
                label: row.population.clone(),
                branch: group.clone(),
                direction: 0,
                direction_unavailable: false,
            });
        }
        let identity = mission_identity(spec.grouped, row, &group, &e.physical_sha256, index);
        let mission_index = *mission_ids
            .entry(identity.clone())
            .or_insert(review.missions.len());
        let approach = if let Some(study) = &spec.study {
            study
                .variants
                .iter()
                .position(|v| Some(&v.id) == row.variant.as_ref())
                .ok_or_else(|| error("unknown study row variant"))?
        } else if spec.grouped {
            review
                .labels
                .iter()
                .position(|label| label == &row.label)
                .unwrap()
        } else {
            0
        };
        if written_bytes + 32 * 1024 * 1024 > max_bytes {
            return Err(error("report byte reservation exhausted"));
        }
        let name = format!("flight-{index}");
        let manifest = &e.execution.episode.run.manifest;
        let outcome = if e.verified_target_landing {
            "landed"
        } else {
            match manifest.physical_outcome {
                pd_core::PhysicalOutcome::Crashed => "crashed",
                pd_core::PhysicalOutcome::LandedOffTarget => "off-target",
                _ => "stopped",
            }
        };
        let feedback: Option<pd_control::maneuver::ManeuverFeedbackV2> =
            serde_json::from_value(info["feedback"].clone()).map_err(error)?;
        let ctx = pd_core::RunContext::from_scenario(&e.scenario).map_err(error)?;
        let reference = feedback.and_then(|f| f.accepted).map(|a| {
            pd_report::flight_annotations::ReferenceOverlayV1 {
                label: "Saved Poly Landing reference".into(),
                points: (0..=a.reference.physics_ticks)
                    .step_by(2)
                    .map(|tick| a.reference.state_at(&ctx, tick).position_m)
                    .collect(),
            }
        });
        let camera = if spec.focus_flat {
            let pd_core::TerrainDefinition::Heightfield { points_m } = &e.scenario.world.terrain;
            if points_m.iter().any(|p| p.y != points_m[0].y) {
                return Err(error("flight camera is scoped to flat terrain"));
            }
            let mut positions: Vec<_> = e
                .execution
                .episode
                .run
                .samples
                .iter()
                .map(|s| s.observation.position_m)
                .collect();
            positions.push(pd_core::Vec2::new(
                ctx.target_pad.center_x_m - ctx.target_pad.half_width_m(),
                ctx.target_pad.surface_y_m,
            ));
            positions.push(pd_core::Vec2::new(
                ctx.target_pad.center_x_m + ctx.target_pad.half_width_m(),
                ctx.target_pad.surface_y_m,
            ));
            if let Some(reference) = &reference {
                positions.extend(reference.points.iter().copied());
            }
            let min_x = positions.iter().map(|p| p.x).fold(f64::INFINITY, f64::min);
            let max_x = positions
                .iter()
                .map(|p| p.x)
                .fold(f64::NEG_INFINITY, f64::max);
            let min_y = positions.iter().map(|p| p.y).fold(f64::INFINITY, f64::min);
            let max_y = positions
                .iter()
                .map(|p| p.y)
                .fold(f64::NEG_INFINITY, f64::max);
            let mx = (0.08 * (max_x - min_x)).max(10.0);
            let my = (0.08 * (max_y - min_y)).max(10.0);
            Some(([min_x - mx, max_x + mx], [min_y - my, max_y + my]))
        } else {
            None
        };
        let raw = pd_report::render_agent_run_report_with_reference(
            &e.scenario,
            &e.execution,
            pd_report::AgentReportEvidenceV1 {
                integrity_passed: e.integrity_passed,
                physical_prefix_verified: e.replay.physical_prefix_verified,
                complete_episode_verified: e.replay.complete_episode_verified,
                verified_target_landing: e.verified_target_landing,
            },
            pd_report::agent_capture_navigation(),
            reference,
        )
        .map_err(error)?;
        let svg = if let Some(bounds) = preview_bounds.get(&identity) {
            pd_report::build_saved_flight_preview_svg_in_flight_frame(
                &e.scenario,
                Some(manifest),
                &e.execution.episode.run.samples,
                &[],
                bounds,
                &arrival_goal(&info)?,
            )
        } else {
            pd_report::build_saved_flight_preview_svg(
                &e.scenario,
                Some(manifest),
                &e.execution.episode.run.samples,
                &[],
            )
        };
        let metrics = detail_view::metric_fallback(&e.execution.episode.run.samples);
        let rich =
            detail_view::with_static_fallback(&raw, &svg, &metrics, &row.label).map_err(error)?;
        let nav = format!(
            "<nav class=\"review-detail-nav\" aria-label=\"Mission navigation\"><a href=\"report.html#mission-{mission_index}\" data-back-review>Back to mission tree</a><a href=\"#\" data-review-previous hidden>Previous matched mission</a><a href=\"#\" data-review-next hidden>Next matched mission</a></nav>"
        );
        let source_href = format!(
            "../{}/evaluation.json",
            root.strip_prefix(
                output
                    .parent()
                    .ok_or_else(|| error("report needs a parent"))?
            )
            .map_err(error)?
            .to_string_lossy()
        );
        let contact = e.execution.episode.incoming_contact.as_ref().map_or_else(||"No native incoming contact recorded.".into(),|c|format!("Incoming native contact at {:.3} s: COM vx {:.3} m/s, vy {:.3} m/s; attitude {:.4} rad, angular rate {:.4} rad/s; classification {:?}.",c.state.sim_time_s,c.state.velocity_mps.x,c.state.velocity_mps.y,c.state.attitude_rad,c.state.angular_rate_radps,c.classification));
        let mut context = format!(
            "<h1>{}</h1><p>{} · native replay, controller and policy reconstruction passed.</p><p>{}</p><p><a href=\"{name}-evidence.json\">Contact and source evidence</a> · <a href=\"{}\">Complete sealed native capture</a> · <a href=\"{name}-proof.json\">Proof receipt</a></p>",
            batch::escape_html(&e.scenario.id),
            batch::escape_html(&row.label),
            batch::escape_html(&contact),
            batch::escape_html(&source_href)
        );
        if let Some(status) = landing_execution(&info) {
            context.push_str(&format!(
                "<p class=\"landing-execution-status\"><strong>Landing execution:</strong> {}. Physical outcome and replay evidence are recorded separately.</p>",
                batch::escape_html(status)
            ));
        }
        if let Some(extra) = &row.context_html {
            context.push_str(extra);
        }
        let html = detail_view::with_review_context(
            &rich,
            &nav,
            &context,
            "/coast-export/",
            &format!("mission-{mission_index}"),
            approach,
            e.verified_target_landing,
        )
        .map_err(error)?
        .replace("/coast-export/", "./")
        .replace(
            "new URL(body.dataset.reviewRoot,location.origin)",
            "new URL(body.dataset.reviewRoot,location.href)",
        )
        .replace(
            "href=\"evaluation.json\"",
            &format!("href=\"{name}-evidence.json\""),
        )
        .replace("href=\"seal.json\"", &format!("href=\"{name}-proof.json\""))
        .replace("Landing Quality", "Post-contact summary")
        .replace("Impact attitude", "Stored attitude")
        .replace("Impact speed", "Stored speed")
        .replace("Velocity And Thrust", "Velocity And Engine Setting")
        .replace("name: \"thrust\"", "name: \"engine setting\"")
        .replace("Thrust (0..1)", "Engine setting (0..1)");
        let html = if let Some((x, y)) = camera {
            let old = "xaxis: axisStyle({ title: \"\" }),\n          yaxis: axisStyle({ title: \"\", scaleanchor: \"x\", scaleratio: 1 }),";
            if html.matches(old).count() != 1 {
                return Err(error("maintained initial-camera boundary missing"));
            }
            let replacement = format!(
                "xaxis: axisStyle({{ title: \"\", range: {} }}),\n          yaxis: axisStyle({{ title: \"\", scaleanchor: \"x\", scaleratio: 1, range: {} }}),",
                serde_json::to_string(&x).map_err(error)?,
                serde_json::to_string(&y).map_err(error)?
            );
            html.replacen(old, &replacement, 1)
        } else {
            html
        };
        let html = if let Some(max) = speed_domains.get(&e.physical_sha256) {
            html.replacen("</head>", &format!("<script type=\"application/json\" id=\"spatial-color-domains\">{{\"speed\":{{\"min\":0,\"max\":{max}}}}}</script></head>"), 1)
        } else {
            html
        };
        let html = if let Some(context) = &spec.review_context {
            context.decorate(&html).map_err(error)?
        } else {
            html
        };
        write_new(&output.join(format!("{name}.html")), html.as_bytes()).map_err(error)?;
        write_new(&output.join(format!("{name}.svg")), svg.as_bytes()).map_err(error)?;
        if spec
            .review_context
            .as_ref()
            .is_some_and(|c| c.single_preview_suffix.is_some())
        {
            let single = pd_report::build_saved_flight_preview_svg_in_flight_frame(
                &e.scenario,
                Some(manifest),
                &e.execution.episode.run.samples,
                &[],
                &[],
                &arrival_goal(&info)?,
            );
            write_new(
                &output.join(format!("{name}-single.svg")),
                single.as_bytes(),
            )
            .map_err(error)?;
            written_bytes += single.len() as u64;
        }
        let evidence = serde_json::to_vec(&serde_json::json!({"physical_sha256":e.physical_sha256,"descriptor":e.execution.descriptor,"incoming_contact":e.execution.episode.incoming_contact,"final_state":e.execution.episode.final_state,"manifest":manifest,"stop":e.execution.episode.stop,"integrity_passed":e.integrity_passed,"replay":e.replay,"source_evaluation_href":source_href,"source_evaluation_sha256":hash,"policy_decisions":info})).map_err(error)?;
        write_new(&output.join(format!("{name}-evidence.json")), &evidence).map_err(error)?;
        write_new(
            &output.join(format!("{name}-proof.json")),
            &serde_json::to_vec(&proof).map_err(error)?,
        )
        .map_err(error)?;
        written_bytes += (html.len()
            + svg.len()
            + evidence.len()
            + serde_json::to_vec(&proof).map_err(error)?.len()) as u64;
        let dx = e.scenario.initial_state.position_m.x;
        let mut attempt = PairedAttemptV1 {
            approach,
            attempt_index: index as u64,
            outcome: outcome.into(),
            cells: format!(
                "<td>{outcome}</td><td>{:.3} s · {:.1} kg fuel</td><td>Three reconstruction/replay checks passed</td>",
                e.execution.episode.final_state.sim_time_s, e.execution.episode.final_state.fuel_kg
            ),
            href: Some(format!("{name}.html")),
            preview: Some(format!("{name}.svg")),
            caption: row.label.clone(),
            display_values: vec![
                campaign_view::display_value(
                    "flight_time",
                    "Flight time",
                    Some(e.execution.episode.final_state.sim_time_s),
                    "s",
                ),
                campaign_view::display_value(
                    "fuel_remaining",
                    "Fuel remaining",
                    Some(e.execution.episode.final_state.fuel_kg),
                    "kg",
                ),
                campaign_view::display_text(
                    "proof",
                    "Integrity and replay",
                    "Physical, mission, capture and native replay verified",
                ),
            ],
        };
        let arrival_status = info.pointer("/arrival/status").and_then(|v| v.as_str());
        if let Some(status) = landing_execution(&info) {
            attempt.display_values.push(campaign_view::display_text(
                "landing_execution",
                "Landing execution",
                status,
            ));
        }
        if spec.require_arrival_for_fuel {
            attempt.display_values.push(campaign_view::display_text(
                "arrival_status",
                "Arrival instruction",
                arrival_status.unwrap_or("direct; no intermediate instruction"),
            ));
            if let Some(goal) = info.pointer("/arrival/request/waypoint/position_m") {
                attempt.display_values.push(campaign_view::display_text(
                    "requested_position",
                    "Requested arrival position",
                    format!(
                        "({:.3}, {:.3}) m; velocity bounds in source evidence",
                        goal["x"].as_f64().unwrap_or_default(),
                        goal["y"].as_f64().unwrap_or_default()
                    ),
                ));
            }
        }
        if let Some(study) = &mut spec.study {
            let cohort = row
                .cohort
                .clone()
                .ok_or_else(|| error("study row needs a cohort"))?;
            let variant = row
                .variant
                .clone()
                .ok_or_else(|| error("study row needs a variant"))?;
            let mut values = BTreeMap::new();
            values.insert(
                "fuel_used_kg".into(),
                e.scenario.vehicle.initial_fuel_kg - e.execution.episode.final_state.fuel_kg,
            );
            if spec.require_arrival_for_fuel
                && arrival_status.is_some_and(|status| status != "reached")
            {
                values.remove("fuel_used_kg");
            }
            if let Some(contact) = &e.execution.episode.incoming_contact {
                values.insert(
                    "contact_speed_mps".into(),
                    contact.state.velocity_mps.length(),
                );
            }
            for (key, pointer) in [
                ("coast_s", "/landing_search/chosen_coast_ticks"),
                ("duration_s", "/landing_search/chosen_duration_ticks"),
            ] {
                if let Some(value) = info.pointer(pointer).and_then(|v| v.as_f64()) {
                    values.insert(key.into(), value / 120.0);
                }
            }
            values.retain(|key, _| study.metrics.iter().any(|m| m.id == *key));
            let mut attributes = e.scenario.metadata.clone();
            let h = (e.scenario.initial_state.position_m.y / 250.0).floor() * 250.0;
            let v = (e.scenario.initial_state.velocity_mps.x.abs() / 25.0).floor() * 25.0;
            attributes.insert(
                "initial_height_band_m".into(),
                format!("{h:.0}–{:.0} m", h + 250.0),
            );
            attributes.insert(
                "initial_horizontal_speed_band_mps".into(),
                format!("{v:.0}–{:.0} m/s", v + 25.0),
            );
            study.observations.push(pd_report::study::ObservationV1 {
                mission: format!("mission-{mission_index}"),
                cohort,
                variant,
                physical_sha256: e.physical_sha256.clone(),
                occurrence: row.occurrence,
                outcome: outcome.into(),
                verified_landing: e.verified_target_landing,
                values,
                attributes,
                capture_sha256: hash.clone(),
                descriptor_sha256: pd_missions::sha256(
                    &serde_json::to_vec(&e.execution.descriptor).map_err(error)?,
                ),
                evidence_href: format!("{name}-evidence.json"),
            });
        }
        if let Some(mission) = review.missions.get_mut(mission_index) {
            mission.attempts.push(attempt);
        } else {
            review.missions.push(PairedMissionV1 {
                id: format!("mission-{mission_index}"),
                group: group.clone(),
                path: vec![group],
                direction: if dx > 0.0 { -1 } else { 1 },
                direction_unavailable: false,
                label: if spec.grouped {
                    e.scenario.id.clone()
                } else {
                    format!("{} · {}", e.scenario.id, row.label)
                },
                mission_index: row.mission_index.unwrap_or(mission_index as u64),
                physical_sha256: e.physical_sha256,
                occurrence: row.occurrence,
                attempts: vec![attempt],
            });
        }
    }
    let controls = if spec.study.is_some() {
        let original = controls(&review);
        let caption = "Complete procedural transfers → terrain family → terrain stratum → mission. Saved runs remain inside each mission.";
        if original.matches(caption).count() != 1 {
            return Err(error("maintained study browsing caption boundary missing"));
        }
        original.replacen(caption, "Selected study population → input family → original mission. Declared variants sit inside the same physical input.", 1)
    } else {
        controls(&review)
    };
    let tree = batch::render_review_tree_section(
        "",
        &controls,
        &batch::render_table(
            "scenario-table paired-table",
            "data-tree-table=\"paired-missions\"",
            "<th>Mission / occurrence</th><th>Declared run(s)</th>",
            "",
        ),
    );
    let overview = if let Some(study) = &spec.study {
        let mut content = study.render(&review).map_err(error)?;
        if let Some(extra) = spec.overview_html {
            content.push_str(&extra);
        }
        content
    } else {
        spec.overview_html.unwrap_or_else(|| {
            format!(
                "<section><h2>Measured result</h2><p>{}</p></section>",
                batch::escape_html(&spec.summary)
            )
        })
    };
    let html = batch::render_review_first_batch_page(batch::BatchPage {
        title: &spec.title,
        subtitle: spec.subtitle.as_deref().unwrap_or(
            "Supplied ballistic arcs · controller-owned coast · fixed Poly Landing burn",
        ),
        chips_html: &format!(
            "<span class=\"chip\">{} complete rich flight views</span>",
            spec.rows.len()
        ),
        actions_html: "<a href=\"#review-tree-root\">Browse missions</a><a href=\"report-input.json\">Projection data</a>",
        before_hero_html: &format!("<style>{}</style>", campaign_view::STYLE),
        after_hero_html: "",
        overview_html: &overview,
        planner_html: "",
        coverage_html: "",
        context_html: "",
        diagnostics_html: "",
        review_tree_html: &tree,
        comparison_html: "",
        appendix_html: &format!(
            "<script>{}</script>{}",
            campaign_view::SCRIPT,
            data_script(&review).map_err(error)?
        ),
        body_class: "procedural-comparison campaign-view",
        tree: batch::BatchTreeOptions {
            max_depth: 0,
            depth_by_kind: &[],
            leaf_selector: "tr.paired-attempt-row",
            default_expansion: 0,
        },
        coverage_tree_jump: false,
    });
    let html = if let Some(context) = &spec.review_context {
        context.decorate(&html).map_err(error)?
    } else {
        html
    };
    write_new(&output.join("report.html"), html.as_bytes()).map_err(error)?;
    let mut navigation = serde_json::to_value(&review).map_err(error)?;
    if let Some(study) = &spec.study {
        navigation["study"] = serde_json::to_value(study).map_err(error)?;
        write_new(
            &output.join("study.json"),
            &serde_json::to_vec(study).map_err(error)?,
        )
        .map_err(error)?;
    }
    if let Some(context) = &spec.review_context {
        navigation["comparison_review"] = serde_json::to_value(context).map_err(error)?;
        write_new(
            &output.join("comparison-review.json"),
            &serde_json::to_vec(context).map_err(error)?,
        )
        .map_err(error)?;
        write_new(
            &output.join("compare.html"),
            context.pair_page().map_err(error)?.as_bytes(),
        )
        .map_err(error)?;
    }
    write_new(
        &output.join("report-input.json"),
        &serde_json::to_vec(&review).map_err(error)?,
    )
    .map_err(error)?;
    write_new(
        &output.join("navigation.json"),
        &serde_json::to_vec(&navigation).map_err(error)?,
    )
    .map_err(error)?;
    Ok(())
}

#[cfg(test)]
mod execution_tests {
    use super::{
        MissionIdentity, Row, include_focused_bounds, landing_execution, mission_identity,
        population_group_ids,
    };
    use serde_json::json;

    fn row(population: &str, label: &str, cohort: Option<&str>, occurrence: usize) -> Row {
        Row {
            capture: String::new(),
            population: population.into(),
            label: label.into(),
            context_html: None,
            cohort: cohort.map(str::to_owned),
            variant: None,
            mission_index: None,
            occurrence,
        }
    }

    #[test]
    fn distinguishes_rejection_coast_and_activated_failure() {
        let mut info = json!({"landing_search":{"no_plan":true,"activation":null},"arrival":null,"native_success":false});
        assert_eq!(landing_execution(&info), Some("No plan / no burn"));
        info["arrival"] = json!({"status":"reached"});
        assert_eq!(
            landing_execution(&info),
            Some("Arrival ran; no landing plan")
        );
        info["landing_search"] = json!({"no_plan":false,"activation":null,"chosen_coast_ticks":60});
        assert_eq!(
            landing_execution(&info),
            Some("Landing planned; burn not activated")
        );
        info["landing_search"]["activation"] = json!({"physics_step":60});
        assert_eq!(
            landing_execution(&info),
            Some("Landing burn activated; landing failed")
        );
        info["native_success"] = json!(true);
        assert_eq!(landing_execution(&info), Some("Landing burn activated"));
        assert_eq!(landing_execution(&json!({})), None);
    }

    #[test]
    fn grouped_focus_bounds_share_strategies_and_separate_occurrences() {
        let early = row("pilot", "early", Some("arc"), 4);
        let late = row("pilot-late", "late", Some("arc"), 4);
        let next_occurrence = row("pilot", "early", Some("arc"), 5);
        let group = "population-0";
        let early_id = mission_identity(true, &early, group, "same-input", 0);
        let late_id = mission_identity(true, &late, "population-1", "same-input", 1);
        let next_id = mission_identity(true, &next_occurrence, group, "same-input", 2);
        let different_input_id = mission_identity(true, &early, group, "other-input", 3);
        let mut bounds = std::collections::BTreeMap::new();

        include_focused_bounds(
            &mut bounds,
            early_id.clone(),
            [
                pd_core::Vec2::new(-60.0, 80.0),
                pd_core::Vec2::new(10.0, 20.0),
            ],
        );
        include_focused_bounds(&mut bounds, late_id, [pd_core::Vec2::new(-25.0, 120.0)]);
        include_focused_bounds(
            &mut bounds,
            next_id.clone(),
            [pd_core::Vec2::new(900.0, 700.0)],
        );
        include_focused_bounds(
            &mut bounds,
            different_input_id.clone(),
            [pd_core::Vec2::new(-900.0, -700.0)],
        );

        assert_eq!(bounds.len(), 3);
        assert_eq!(
            bounds[&early_id],
            [
                pd_core::Vec2::new(-60.0, 20.0),
                pd_core::Vec2::new(10.0, 120.0)
            ]
        );
        assert_eq!(
            bounds[&next_id],
            [
                pd_core::Vec2::new(900.0, 700.0),
                pd_core::Vec2::new(900.0, 700.0)
            ]
        );
        assert_eq!(
            bounds[&different_input_id],
            [
                pd_core::Vec2::new(-900.0, -700.0),
                pd_core::Vec2::new(-900.0, -700.0)
            ]
        );
    }

    #[test]
    fn ungrouped_focus_bounds_are_individual_and_population_fallback_is_scoped() {
        let first = row("population-a", "first", None, 0);
        let second = row("population-b", "second", None, 0);
        let population_groups = population_group_ids(&[first, second]);
        assert_eq!(population_groups["population-a"], "population-0");
        assert_eq!(population_groups["population-b"], "population-1");

        let first = row("population-a", "first", None, 0);
        let second = row("population-b", "second", None, 0);
        let first_id = mission_identity(false, &first, "population-0", "same-input", 0);
        let second_id = mission_identity(false, &second, "population-1", "same-input", 1);
        assert_ne!(first_id, second_id);
        assert!(matches!(
            first_id,
            MissionIdentity::Individual { row_index: 0 }
        ));

        let first_grouped = mission_identity(true, &first, "population-0", "same-input", 0);
        let second_grouped = mission_identity(true, &second, "population-1", "same-input", 1);
        assert_ne!(first_grouped, second_grouped);
    }
}
