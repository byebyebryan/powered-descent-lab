"""Bounded continuous PPO policy for physical boost-height references."""

from collections.abc import Mapping
import math
from os import PathLike
from pathlib import Path

import torch
from torch import nn


ACTION_MIN_M = 30.0
ACTION_MAX_M = 320.0
ACTION_CENTER_M = (ACTION_MIN_M + ACTION_MAX_M) / 2.0
ACTION_SCALE_M = (ACTION_MAX_M - ACTION_MIN_M) / 2.0

# These scales are fixed by the experiment contract, not estimated from a fit.
FEATURES = (
    "distance_fraction",
    "elevation_fraction",
    "remaining_distance_fraction",
    "height_fraction",
    "along_velocity_fraction",
    "vertical_velocity_fraction",
    "sin_attitude",
    "cos_attitude",
    "angular_rate_fraction",
    "fuel_fraction",
    "elapsed_fraction",
    "previous_target_fraction",
    "has_previous_target",
    "phase_takeoff",
    "phase_boost",
)
PHASES = ("takeoff", "boost")
FEATURE_SCALES = {
    "distance_m": 1200.0,
    "elevation_m": 160.0,
    "remaining_distance_m": 1200.0,
    "height_above_target_m": 400.0,
    "along_velocity_mps": 80.0,
    "vertical_velocity_mps": 80.0,
    "angular_rate_radps": 2.0,
    "fuel_kg": 6300.0,
    "elapsed_s": 90.0,
}

SETTINGS = {
    "version": 1,
    "width": 64,
    "learning_rate": 0.0003,
    "epochs": 4,
    "clip": 0.2,
    "entropy": 0.005,
    "value": 0.5,
    "gradient_limit": 1.0,
    "initial_log_std": -0.5,
    "min_log_std": -3.0,
    "max_log_std": 0.5,
}


def _number(state, key):
    value = state.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"state {key!r} must be a finite number")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"state {key!r} must be a finite number")
    return value


def _phase_name(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("state 'phase' must be a nonempty string")
    phase = value.strip().lower().replace("-", "_").replace(" ", "_")
    if "boost" in phase or "powered" in phase:
        return "boost"
    if "takeoff" in phase or "liftoff" in phase:
        return "takeoff"
    raise ValueError(f"unsupported physical-reference decision phase: {value!r}")


def observation_features(state):
    """Normalize one adapter state with the experiment's fixed physical scales."""
    if not isinstance(state, Mapping):
        raise ValueError("state must be a mapping")

    previous = state.get("previous_target_m")
    if previous is None:
        previous_fraction, has_previous = 0.0, 0.0
    else:
        if isinstance(previous, bool) or not isinstance(previous, (int, float)):
            raise ValueError("state 'previous_target_m' must be finite or None")
        previous = float(previous)
        if not math.isfinite(previous) or not ACTION_MIN_M <= previous <= ACTION_MAX_M:
            raise ValueError(
                f"state 'previous_target_m' must be None or between "
                f"{ACTION_MIN_M:g} and {ACTION_MAX_M:g} m"
            )
        previous_fraction = (previous - ACTION_CENTER_M) / ACTION_SCALE_M
        has_previous = 1.0

    attitude = _number(state, "attitude_rad")
    phase = _phase_name(state.get("phase"))
    phase_features = [float(phase == name) for name in PHASES]
    return [
        _number(state, "distance_m") / FEATURE_SCALES["distance_m"],
        _number(state, "elevation_m") / FEATURE_SCALES["elevation_m"],
        _number(state, "remaining_distance_m")
        / FEATURE_SCALES["remaining_distance_m"],
        _number(state, "height_above_target_m")
        / FEATURE_SCALES["height_above_target_m"],
        _number(state, "along_velocity_mps")
        / FEATURE_SCALES["along_velocity_mps"],
        _number(state, "vertical_velocity_mps")
        / FEATURE_SCALES["vertical_velocity_mps"],
        math.sin(attitude),
        math.cos(attitude),
        _number(state, "angular_rate_radps")
        / FEATURE_SCALES["angular_rate_radps"],
        _number(state, "fuel_kg") / FEATURE_SCALES["fuel_kg"],
        _number(state, "elapsed_s") / FEATURE_SCALES["elapsed_s"],
        previous_fraction,
        has_previous,
        *phase_features,
    ]


def _action_from_latent(latent):
    return ACTION_CENTER_M + ACTION_SCALE_M * torch.tanh(latent)


def _transformed_log_prob(mean, log_std, latent):
    std = log_std.exp()
    normal_log_prob = torch.distributions.Normal(mean, std).log_prob(latent)
    tanh_value = torch.tanh(latent)
    # Include the physical action scale so this is the density in metres.
    log_jacobian = torch.log(
        ACTION_SCALE_M * (1.0 - tanh_value.square()).clamp_min(1.0e-6)
    )
    return normal_log_prob - log_jacobian


class PhysicalReferencePolicy(nn.Module):
    """Tanh-squashed Gaussian actor with a state-value critic."""

    def __init__(self, *, inputs=len(FEATURES)):
        super().__init__()
        width = SETTINGS["width"]
        self.body = nn.Sequential(
            nn.Linear(inputs, width),
            nn.Tanh(),
            nn.Linear(width, width),
            nn.Tanh(),
        )
        self.actor_mean = nn.Linear(width, 1)
        self.critic = nn.Linear(width, 1)
        self.log_std = nn.Parameter(torch.full((1,), SETTINGS["initial_log_std"]))
        with torch.no_grad():
            self.actor_mean.weight.mul_(0.1)
            self.actor_mean.bias.zero_()

    def forward(self, observations):
        hidden = self.body(observations)
        mean = self.actor_mean(hidden).squeeze(-1)
        log_std = self.log_std.clamp(
            SETTINGS["min_log_std"], SETTINGS["max_log_std"]
        ).reshape(())
        value = self.critic(hidden).squeeze(-1)
        return mean, log_std.expand_as(mean), value

    def weights(self):
        return {
            key: value.detach().cpu().tolist()
            for key, value in self.state_dict().items()
        }

    @classmethod
    def restored(cls, weights):
        if not isinstance(weights, Mapping):
            raise ValueError("policy weights must be a mapping")
        model = cls()
        model.load_state_dict(
            {key: torch.tensor(value, dtype=torch.float32) for key, value in weights.items()},
            strict=True,
        )
        return model.eval()

    @torch.no_grad()
    def act(self, state, generator=None):
        features = observation_features(state)
        values = torch.tensor(features, dtype=torch.float32)
        mean, log_std, value = self(values)
        if generator is None:
            latent = mean
        else:
            noise = torch.randn(mean.shape, generator=generator)
            latent = mean + log_std.exp() * noise
        action = _action_from_latent(latent)
        logp = _transformed_log_prob(mean, log_std, latent)
        return float(action.item()), {
            "features": features,
            "latent": float(latent.item()),
            "logp": float(logp.item()),
            "value": float(value.item()),
            "action_m": float(action.item()),
        }


class PhysicalReferencePPO:
    """PPO trainer whose action sampler has checkpointable independent RNG state."""

    def __init__(self, seed, policy_type=PhysicalReferencePolicy):
        torch.manual_seed(seed)
        self.model = policy_type()
        self.optimizer = torch.optim.Adam(
            self.model.parameters(), lr=SETTINGS["learning_rate"]
        )
        self.generator = torch.Generator(device="cpu").manual_seed(seed + 0x5EED)
        self.updates = 0

    def sample(self, state):
        return self.model.act(state, self.generator)

    def deterministic(self, state):
        return self.model.act(state, None)[0]

    def update(self, flights):
        steps = [step for flight in flights for step in flight["steps"]]
        if not steps:
            raise ValueError("PPO batch contains no physical-reference decisions")

        observations = torch.tensor(
            [step["features"] for step in steps], dtype=torch.float32
        )
        latents = torch.tensor([step["latent"] for step in steps], dtype=torch.float32)
        old_logp = torch.tensor([step["logp"] for step in steps], dtype=torch.float32)
        baseline = torch.tensor([step["value"] for step in steps], dtype=torch.float32)
        targets = torch.tensor(
            [flight["reward"] for flight in flights for _ in flight["steps"]],
            dtype=torch.float32,
        )
        if len(targets) != len(steps):
            raise ValueError("PPO rewards are not aligned with the decision batch")
        if not torch.isfinite(observations).all() or not torch.isfinite(targets).all():
            raise ValueError("PPO batch contains nonfinite observations or rewards")

        advantage = targets - baseline
        advantage = (advantage - advantage.mean()) / advantage.std(
            unbiased=False
        ).clamp_min(0.1)
        clip = SETTINGS["clip"]
        final_losses = None
        for _ in range(SETTINGS["epochs"]):
            mean, log_std, value = self.model(observations)
            new_logp = _transformed_log_prob(mean, log_std, latents)
            ratio = (new_logp - old_logp).exp()
            actor_loss = -torch.minimum(
                ratio * advantage,
                ratio.clamp(1.0 - clip, 1.0 + clip) * advantage,
            ).mean()
            value_loss = (value - targets).square().mean()
            entropy = (
                log_std + 0.5 * (1.0 + math.log(2.0 * math.pi))
            ).mean()
            loss = (
                actor_loss
                + SETTINGS["value"] * value_loss
                - SETTINGS["entropy"] * entropy
            )
            if not torch.isfinite(loss):
                raise ValueError("nonfinite physical-reference PPO loss")
            self.optimizer.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(self.model.parameters(), SETTINGS["gradient_limit"])
            self.optimizer.step()
            final_losses = actor_loss, value_loss, entropy, loss

        self.updates += 1
        actor_loss, value_loss, entropy, loss = final_losses
        return {
            "loss": float(loss.item()),
            "actor_loss": float(actor_loss.item()),
            "value_loss": float(value_loss.item()),
            "entropy": float(entropy.item()),
            "decisions": len(steps),
            "flights": len(flights),
        }


def restore_policy(checkpoint):
    """Restore frozen actor weights from a checkpoint mapping or JSON path."""
    if isinstance(checkpoint, (str, bytes, PathLike, Path)):
        import json

        checkpoint = json.loads(Path(checkpoint).read_bytes())
    if not isinstance(checkpoint, Mapping):
        raise ValueError("checkpoint must be a mapping or JSON path")
    weights = checkpoint.get("weights", checkpoint)
    return PhysicalReferencePolicy.restored(weights)


def make_evaluation_callback(checkpoint):
    """Return a fresh deterministic callback for one evaluation flight."""
    policy = restore_policy(checkpoint)

    @torch.no_grad()
    def decide(state):
        return policy.act(state, generator=None)[0]

    return decide


def evaluation_decider(checkpoint_path):
    """Public alias returning a fresh deterministic callback from a checkpoint."""
    return make_evaluation_callback(checkpoint_path)
