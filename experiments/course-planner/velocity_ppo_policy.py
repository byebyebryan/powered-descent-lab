"""Shared hybrid PPO policy for launch-to-landing velocity guidance.

The policy sees only the ten native flight observations and scheduled decision
time. Unknown adapter fields (including any disturbance indicator) are ignored.
Its categorical action is ``release`` or ``track``; tracking returns bounded
along/up velocity deltas in metres per second. Every arm shares the same model.

Frozen recommendation for a fit: 32 whole flights per update and 12 updates per
fit. PPO uses four epochs, 64-decision minibatches, a 0.2 clip range, 3e-4 Adam
learning rate, 0.5 value loss weight, 0.005 entropy weight, and gradient norm
limit 1.0. Fixed feature scales and the action range are in ``FEATURE_SCALES``
and ``SETTINGS``; these are code-level experiment choices, not learned
normalizers. ``Policy.save`` creates a new checkpoint and never replaces one.
"""

from collections.abc import Mapping, Sequence
import json
import math
import os
from pathlib import Path
from types import MappingProxyType

import torch
from torch import nn


DECISION_TICKS = (480, 840, 1080, 1320, 1560, 1800, 2040)
TICK_RATE_HZ = 120
SINGLE_REFRESH_TICK = 7 * TICK_RATE_HZ
ARMS = ("launch", "clock", "single", "repeated")
OBSERVATION_KEYS = (
    "distance_m",
    "elevation_m",
    "cargo_kg",
    "remaining_distance_m",
    "height_above_target_m",
    "along_velocity_mps",
    "vertical_velocity_mps",
    "fuel_kg",
    "attitude_rad",
    "angular_rate_radps",
)

# Scales are fixed before training. Angular attitude is represented by sin/cos.
FEATURE_SCALES = MappingProxyType(
    {
        "distance_m": 1200.0,
        "elevation_m": 160.0,
        "cargo_kg": 1000.0,
        "remaining_distance_m": 1200.0,
        "height_above_target_m": 400.0,
        "along_velocity_mps": 80.0,
        "vertical_velocity_mps": 80.0,
        "fuel_kg": 6300.0,
        "angular_rate_radps": 2.0,
        "scheduled_time_s": DECISION_TICKS[-1] / TICK_RATE_HZ,
    }
)
FEATURES = (
    "distance_fraction",
    "elevation_fraction",
    "cargo_fraction",
    "remaining_distance_fraction",
    "height_above_target_fraction",
    "along_velocity_fraction",
    "vertical_velocity_fraction",
    "fuel_fraction",
    "sin_attitude",
    "cos_attitude",
    "angular_rate_fraction",
    "scheduled_time_fraction",
)
ACTION_DELTA_LIMIT_MPS = 6.0
RELEASE = 0
TRACK = 1

SETTINGS = MappingProxyType(
    {
        "version": 1,
        "feature_names": FEATURES,
        "feature_scales": tuple(FEATURE_SCALES.items()),
        "decision_ticks": DECISION_TICKS,
        "tick_rate_hz": TICK_RATE_HZ,
        "single_refresh_tick": SINGLE_REFRESH_TICK,
        "arms": ARMS,
        "action_modes": ("release", "track"),
        "action_delta_limit_mps": ACTION_DELTA_LIMIT_MPS,
        "hidden_width": 64,
        "learning_rate": 0.0003,
        "epochs": 4,
        "minibatch_size": 64,
        "clip_epsilon": 0.2,
        "value_coefficient": 0.5,
        "entropy_coefficient": 0.005,
        "gradient_clip_norm": 1.0,
        "initial_log_std": -0.5,
        "min_log_std": -3.0,
        "max_log_std": 0.5,
        "recommended_flights_per_update": 32,
        "recommended_updates_per_fit": 12,
    }
)

_CHECKPOINT_KIND = "velocity-ppo-policy"
_CHECKPOINT_VERSION = 1
_LOG_2_PI = math.log(2.0 * math.pi)
_LOG_2_PI_E = math.log(2.0 * math.pi * math.e)
_GH_NODES = (-2.0201828704560856, -0.9585724646138185, 0.0, 0.9585724646138185, 2.0201828704560856)
_GH_WEIGHTS = (
    0.01995324205904591,
    0.3936193231522412,
    0.9453087204829419,
    0.3936193231522412,
    0.01995324205904591,
)


def _finite_number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} must be a finite number")
    return result


def _snapshot_observation(observation):
    if not isinstance(observation, Mapping):
        raise ValueError("observation must be a mapping")
    missing = [key for key in OBSERVATION_KEYS if key not in observation]
    if missing:
        raise ValueError(f"observation is missing required fields: {', '.join(missing)}")
    # Copy only the frozen native contract. Extra adapter data cannot influence
    # features or leak into a policy decision.
    return {
        key: _finite_number(observation[key], f"observation {key!r}")
        for key in OBSERVATION_KEYS
    }


def observation_features(observation, scheduled_time_s):
    """Return fixed-scale features for a native observation and decision time."""
    state = _snapshot_observation(observation)
    scheduled_time_s = _finite_number(scheduled_time_s, "scheduled_time_s")
    return [
        state["distance_m"] / FEATURE_SCALES["distance_m"],
        state["elevation_m"] / FEATURE_SCALES["elevation_m"],
        state["cargo_kg"] / FEATURE_SCALES["cargo_kg"],
        state["remaining_distance_m"] / FEATURE_SCALES["remaining_distance_m"],
        state["height_above_target_m"] / FEATURE_SCALES["height_above_target_m"],
        state["along_velocity_mps"] / FEATURE_SCALES["along_velocity_mps"],
        state["vertical_velocity_mps"] / FEATURE_SCALES["vertical_velocity_mps"],
        state["fuel_kg"] / FEATURE_SCALES["fuel_kg"],
        math.sin(state["attitude_rad"]),
        math.cos(state["attitude_rad"]),
        state["angular_rate_radps"] / FEATURE_SCALES["angular_rate_radps"],
        scheduled_time_s / FEATURE_SCALES["scheduled_time_s"],
    ]


def _action_delta(latent):
    return ACTION_DELTA_LIMIT_MPS * torch.tanh(latent)


def _hybrid_log_prob(logits, mean, log_std, mode, latent):
    """Per-decision log probability; released actions have no Gaussian term."""
    categorical_log_prob = torch.log_softmax(logits, dim=-1).gather(
        -1, mode.to(dtype=torch.long).unsqueeze(-1)
    ).squeeze(-1)
    normal = torch.distributions.Normal(mean, log_std.exp())
    normal_log_prob = normal.log_prob(latent)
    squashed = torch.tanh(latent)
    log_jacobian = torch.log(
        ACTION_DELTA_LIMIT_MPS * (1.0 - squashed.square()).clamp_min(1.0e-6)
    )
    gaussian_log_prob = (normal_log_prob - log_jacobian).sum(dim=-1)
    track_mask = (mode == TRACK).to(dtype=gaussian_log_prob.dtype)
    return categorical_log_prob + track_mask * gaussian_log_prob


def _squashed_gaussian_entropy(mean, log_std):
    """Deterministic Gauss-Hermite estimate of the bounded Gaussian entropy."""
    nodes = torch.tensor(_GH_NODES, dtype=mean.dtype, device=mean.device)
    weights = torch.tensor(_GH_WEIGHTS, dtype=mean.dtype, device=mean.device)
    standard_deviation = log_std.exp()
    latent = mean.unsqueeze(-1) + math.sqrt(2.0) * standard_deviation.unsqueeze(-1) * nodes
    squashed = torch.tanh(latent)
    log_jacobian = torch.log(
        ACTION_DELTA_LIMIT_MPS * (1.0 - squashed.square()).clamp_min(1.0e-6)
    )
    expected_log_jacobian = (log_jacobian * weights).sum(dim=-1) / math.sqrt(math.pi)
    normal_entropy = log_std + 0.5 * _LOG_2_PI_E
    return (normal_entropy + expected_log_jacobian).sum(dim=-1)


class _ActorCritic(nn.Module):
    """One shared actor and terminal-reward value critic for every arm."""

    def __init__(self):
        super().__init__()
        width = SETTINGS["hidden_width"]
        self.body = nn.Sequential(
            nn.Linear(len(FEATURES), width),
            nn.Tanh(),
            nn.Linear(width, width),
            nn.Tanh(),
        )
        self.mode_logits = nn.Linear(width, 2)
        self.delta_mean = nn.Linear(width, 2)
        self.value = nn.Linear(width, 1)
        self.log_std = nn.Parameter(
            torch.full((2,), SETTINGS["initial_log_std"], dtype=torch.float32)
        )
        with torch.no_grad():
            self.delta_mean.weight.mul_(0.1)
            self.delta_mean.bias.zero_()

    def forward(self, observations):
        hidden = self.body(observations)
        mean = self.delta_mean(hidden)
        log_std = self.log_std.clamp(
            SETTINGS["min_log_std"], SETTINGS["max_log_std"]
        ).expand_as(mean)
        return self.mode_logits(hidden), mean, log_std, self.value(hidden).squeeze(-1)


class Policy:
    """Seeded shared actor/critic with PPO updates and create-only checkpoints."""

    def __init__(self, seed):
        if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
            raise ValueError("seed must be a nonnegative integer")
        self.seed = seed
        # Isolate initialization from any other Torch user in the host process.
        with torch.random.fork_rng(devices=[]):
            torch.manual_seed(seed)
            self._model = _ActorCritic().cpu()
        self._optimizer = torch.optim.Adam(
            self._model.parameters(), lr=SETTINGS["learning_rate"]
        )
        self._sample_rng = torch.Generator(device="cpu").manual_seed(
            (seed + 0x5EED) % (1 << 63)
        )
        self._shuffle_rng = torch.Generator(device="cpu").manual_seed(
            (seed + 0x51E7) % (1 << 63)
        )
        self.updates = 0

    def _decide(self, features, *, stochastic):
        tensor = torch.tensor(features, dtype=torch.float32).unsqueeze(0)
        with torch.no_grad():
            logits, mean, log_std, value = self._model(tensor)
            logits = logits[0]
            mean = mean[0]
            log_std = log_std[0]
            if stochastic:
                mode = torch.multinomial(
                    torch.softmax(logits, dim=-1),
                    num_samples=1,
                    generator=self._sample_rng,
                ).reshape(())
                noise = torch.randn(
                    mean.shape, dtype=mean.dtype, device=mean.device,
                    generator=self._sample_rng,
                )
                latent = mean + log_std.exp() * noise
            else:
                mode = logits.argmax(dim=-1)
                latent = mean
            log_prob = _hybrid_log_prob(
                logits.unsqueeze(0),
                mean.unsqueeze(0),
                log_std.unsqueeze(0),
                mode.reshape(1),
                latent.unsqueeze(0),
            )[0]
            mode_int = int(mode.item())
            action = None
            if mode_int == TRACK:
                action = [float(value) for value in _action_delta(latent).tolist()]
            record = {
                "features": [float(value) for value in features],
                "mode": mode_int,
                "latent": [float(value) for value in latent.tolist()],
                "logp": float(log_prob.item()),
                "value": float(value[0].item()),
            }
        return action, record

    def update(self, flights):
        """Apply one PPO update from whole-episode rewards and saved decisions.

        Each decision's return is the complete flight reward. Advantages are
        standardized once over the whole submitted flight batch, before the
        shuffled decision minibatches are formed.
        """
        if isinstance(flights, (str, bytes)) or not isinstance(flights, Sequence):
            raise ValueError("flights must be a nonempty sequence")
        if not flights:
            raise ValueError("PPO batch contains no flights")

        rows = []
        for flight_index, flight in enumerate(flights):
            if not isinstance(flight, Mapping):
                raise ValueError(f"flight {flight_index} must be a mapping")
            reward = _finite_number(flight.get("reward"), f"flight {flight_index} reward")
            flight_steps = flight.get("steps")
            if (
                isinstance(flight_steps, (str, bytes))
                or not isinstance(flight_steps, Sequence)
                or not flight_steps
            ):
                raise ValueError(f"flight {flight_index} must have saved decisions")
            for step_index, step in enumerate(flight_steps):
                if not isinstance(step, Mapping):
                    raise ValueError(f"flight {flight_index} step {step_index} must be a mapping")
                features = step.get("features")
                latent = step.get("latent")
                if (
                    isinstance(features, (str, bytes))
                    or not isinstance(features, Sequence)
                    or len(features) != len(FEATURES)
                ):
                    raise ValueError(f"flight {flight_index} step {step_index} has invalid features")
                if (
                    isinstance(latent, (str, bytes))
                    or not isinstance(latent, Sequence)
                    or len(latent) != 2
                ):
                    raise ValueError(f"flight {flight_index} step {step_index} has invalid latent action")
                mode = step.get("mode")
                if isinstance(mode, bool) or mode not in (RELEASE, TRACK):
                    raise ValueError(f"flight {flight_index} step {step_index} has invalid mode")
                row = {
                    "features": [
                        _finite_number(value, f"flight {flight_index} step {step_index} feature")
                        for value in features
                    ],
                    "latent": [
                        _finite_number(value, f"flight {flight_index} step {step_index} latent")
                        for value in latent
                    ],
                    "mode": int(mode),
                    "logp": _finite_number(
                        step.get("logp"), f"flight {flight_index} step {step_index} logp"
                    ),
                    "value": _finite_number(
                        step.get("value"), f"flight {flight_index} step {step_index} value"
                    ),
                    "reward": reward,
                }
                rows.append(row)
        if not rows:
            raise ValueError("PPO batch contains no decisions")

        observations = torch.tensor([row["features"] for row in rows], dtype=torch.float32)
        modes = torch.tensor([row["mode"] for row in rows], dtype=torch.long)
        latents = torch.tensor([row["latent"] for row in rows], dtype=torch.float32)
        old_log_prob = torch.tensor([row["logp"] for row in rows], dtype=torch.float32)
        old_value = torch.tensor([row["value"] for row in rows], dtype=torch.float32)
        returns = torch.tensor([row["reward"] for row in rows], dtype=torch.float32)
        advantages = returns - old_value
        advantages = (advantages - advantages.mean()) / advantages.std(
            unbiased=False
        ).clamp_min(1.0e-8)

        clip = SETTINGS["clip_epsilon"]
        metrics = {
            "loss_actor": [],
            "loss_value": [],
            "entropy": [],
            "approx_kl": [],
            "clip_fraction": [],
        }
        count = len(rows)
        for _ in range(SETTINGS["epochs"]):
            permutation = torch.randperm(count, generator=self._shuffle_rng)
            for start in range(0, count, SETTINGS["minibatch_size"]):
                index = permutation[start : start + SETTINGS["minibatch_size"]]
                logits, mean, log_std, value = self._model(observations[index])
                new_log_prob = _hybrid_log_prob(
                    logits, mean, log_std, modes[index], latents[index]
                )
                log_ratio = new_log_prob - old_log_prob[index]
                ratio = torch.exp(log_ratio.clamp(min=-20.0, max=20.0))
                actor_loss = -torch.minimum(
                    ratio * advantages[index],
                    ratio.clamp(1.0 - clip, 1.0 + clip) * advantages[index],
                ).mean()
                value_loss = 0.5 * (value - returns[index]).square().mean()
                probabilities = torch.softmax(logits, dim=-1)
                categorical_entropy = -(
                    probabilities * torch.log_softmax(logits, dim=-1)
                ).sum(dim=-1)
                continuous_entropy = _squashed_gaussian_entropy(mean, log_std)
                entropy = (
                    categorical_entropy + probabilities[:, TRACK] * continuous_entropy
                ).mean()
                loss = (
                    actor_loss
                    + SETTINGS["value_coefficient"] * value_loss
                    - SETTINGS["entropy_coefficient"] * entropy
                )
                self._optimizer.zero_grad(set_to_none=True)
                loss.backward()
                torch.nn.utils.clip_grad_norm_(
                    self._model.parameters(), SETTINGS["gradient_clip_norm"]
                )
                self._optimizer.step()
                metrics["loss_actor"].append(float(actor_loss.detach().item()))
                metrics["loss_value"].append(float(value_loss.detach().item()))
                metrics["entropy"].append(float(entropy.detach().item()))
                metrics["approx_kl"].append(float((old_log_prob[index] - new_log_prob).mean().detach().item()))
                metrics["clip_fraction"].append(
                    float(((ratio - 1.0).abs() > clip).float().mean().detach().item())
                )

        self.updates += 1
        result = {
            "updates": self.updates,
            "flights": len(flights),
            "decisions": count,
        }
        result.update(
            {
                key: float(sum(values) / len(values))
                for key, values in metrics.items()
            }
        )
        return result

    def save(self, path):
        """Write a new JSON checkpoint without replacing an existing path."""
        path = Path(path)
        state = {
            key: value.detach().cpu().tolist()
            for key, value in self._model.state_dict().items()
        }
        payload = {
            "kind": _CHECKPOINT_KIND,
            "version": _CHECKPOINT_VERSION,
            "seed": self.seed,
            "updates": self.updates,
            "settings": json.loads(json.dumps(dict(SETTINGS), allow_nan=False)),
            "model": state,
            "sample_rng": self._sample_rng.get_state().tolist(),
            "shuffle_rng": self._shuffle_rng.get_state().tolist(),
        }
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                written = 0
                while written < len(encoded):
                    written += stream.write(encoded[written:])
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            raise
        return path

    @classmethod
    def load(cls, path):
        """Restore the saved actor/critic, update count and seeded RNG streams."""
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise ValueError(f"could not read velocity PPO checkpoint: {error}") from error
        if not isinstance(payload, Mapping):
            raise ValueError("velocity PPO checkpoint must be a JSON object")
        if payload.get("kind") != _CHECKPOINT_KIND or payload.get("version") != _CHECKPOINT_VERSION:
            raise ValueError("unsupported velocity PPO checkpoint kind or version")
        expected_settings = json.loads(json.dumps(dict(SETTINGS), allow_nan=False))
        if payload.get("settings") != expected_settings:
            raise ValueError("velocity PPO checkpoint settings do not match this policy")
        seed = payload.get("seed")
        updates = payload.get("updates")
        if (
            isinstance(seed, bool)
            or not isinstance(seed, int)
            or seed < 0
            or isinstance(updates, bool)
            or not isinstance(updates, int)
            or updates < 0
        ):
            raise ValueError("velocity PPO checkpoint seed or update count is invalid")
        policy = cls(seed)
        model_state = payload.get("model")
        if not isinstance(model_state, Mapping) or set(model_state) != set(policy._model.state_dict()):
            raise ValueError("velocity PPO checkpoint model state is incomplete")
        restored_state = {}
        for key, expected in policy._model.state_dict().items():
            try:
                value = torch.tensor(model_state[key], dtype=torch.float32)
            except (TypeError, ValueError, RuntimeError) as error:
                raise ValueError(f"invalid model tensor {key!r} in checkpoint") from error
            if value.shape != expected.shape or not torch.isfinite(value).all():
                raise ValueError(f"invalid model tensor shape or values for {key!r}")
            restored_state[key] = value
        policy._model.load_state_dict(restored_state, strict=True)
        policy.updates = updates
        for field, generator in (
            ("sample_rng", policy._sample_rng),
            ("shuffle_rng", policy._shuffle_rng),
        ):
            state = payload.get(field)
            if not isinstance(state, list) or not state:
                raise ValueError(f"velocity PPO checkpoint {field} is invalid")
            try:
                generator.set_state(torch.tensor(state, dtype=torch.uint8))
            except (TypeError, ValueError, RuntimeError) as error:
                raise ValueError(f"velocity PPO checkpoint {field} is invalid") from error
        return policy


class Session:
    """Apply one timing/observation arm to the shared policy for one flight."""

    def __init__(
        self,
        policy,
        arm,
        launch_state,
        *,
        training=False,
        observations="normal",
    ):
        if not isinstance(policy, Policy):
            raise ValueError("policy must be a velocity PPO Policy")
        if arm not in ARMS:
            raise ValueError(f"arm must be one of {', '.join(ARMS)}")
        if not isinstance(training, bool):
            raise ValueError("training must be a boolean")
        if observations not in ("normal", "stale"):
            raise ValueError("observations must be 'normal' or 'stale'")
        self.policy = policy
        self.arm = arm
        self.training = training
        self.observations = observations
        self.launch_state = _snapshot_observation(launch_state)
        self.steps = []
        self._responses = {}
        self._single_snapshot = None
        self._launch_action = None

        if arm == "launch":
            action, record = self.policy._decide(
                observation_features(self.launch_state, 0.0), stochastic=training
            )
            self._launch_action = self._freeze_action(action)
            if training:
                self.steps.append(self._decorate_step(record, tick=0, time_s=0.0))

    @staticmethod
    def _freeze_action(action):
        if action is None:
            return None
        return tuple(float(value) for value in action)

    @staticmethod
    def _return_action(action):
        if action is None:
            return None
        return [float(value) for value in action]

    def _decorate_step(self, record, *, tick, time_s):
        return {
            **record,
            "arm": self.arm,
            "tick": tick,
            "scheduled_time_s": float(time_s),
        }

    def _decision(self, observation, tick):
        time_s = tick / TICK_RATE_HZ
        features = observation_features(observation, time_s)
        action, record = self.policy._decide(features, stochastic=self.training)
        if self.training:
            self.steps.append(self._decorate_step(record, tick=tick, time_s=time_s))
        return self._freeze_action(action)

    def respond(self, tick, state):
        """Return a track delta at a scheduled slot, or ``None`` for release/no slot."""
        if isinstance(tick, bool) or not isinstance(tick, int) or tick < 0:
            raise ValueError("tick must be a nonnegative integer physics tick")
        if tick not in DECISION_TICKS:
            return None
        if tick in self._responses:
            return self._return_action(self._responses[tick])

        if self.arm == "launch":
            action = self._launch_action
        elif self.arm == "clock":
            action = self._decision(self.launch_state, tick)
        elif self.arm == "single":
            if tick == DECISION_TICKS[0]:
                observation = self.launch_state
            elif tick == SINGLE_REFRESH_TICK:
                self._single_snapshot = _snapshot_observation(state)
                observation = self._single_snapshot
            else:
                # If a caller's eligible schedule skipped 7 s, there is no
                # refreshed observation to cache. Keep the launch snapshot.
                observation = self._single_snapshot or self.launch_state
            action = self._decision(observation, tick)
        elif self.arm == "repeated":
            observation = (
                self.launch_state
                if self.observations == "stale"
                else state
            )
            action = self._decision(observation, tick)
        else:  # Constructor validation makes this unreachable.
            raise AssertionError("unknown arm")

        self._responses[tick] = action
        return self._return_action(action)
