"""Seeded PPO actor-critic for the whole-flight lunar-lander motion request.

The policy requests an absolute world velocity pair in metres per second, or
``None`` to coast with the engine off. Its only information choices are live
physical observations and a clock view consisting of the launch observation
plus elapsed time. Mission labels, phases, and pilot targets are not features.
"""

from collections.abc import Mapping, Sequence
import json
import math
import os
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F


ARMS = ("live", "clock")
VIEWS = ARMS
REQUEST_LIMIT_MPS = 65.0
FEATURE_SCALES = {
    "target_dx_m": 600.0,
    "height_above_target_m": 400.0,
    "velocity_mps": 65.0,
    "angular_rate_radps": 2.0,
    "fuel_kg": 6300.0,
    "mass_kg": 18000.0,
    "gravity_mps2": 2.0,
    "target_pad_half_width_m": 100.0,
    "clearance_m": 500.0,
    "elapsed_s": 90.0,
}
FEATURES = (
    "target_dx_fraction",
    "height_fraction",
    "world_vx_fraction",
    "world_vy_fraction",
    "sin_attitude",
    "cos_attitude",
    "angular_rate_fraction",
    "fuel_fraction",
    "mass_fraction",
    "gravity_fraction",
    "pad_half_width_fraction",
    "touchdown_clearance_fraction",
    "hull_clearance_fraction",
    "elapsed_fraction",
)
OBSERVATION_FIELDS = (
    "position_m",
    "velocity_mps",
    "attitude_rad",
    "angular_rate_radps",
    "mass_kg",
    "fuel_kg",
    "gravity_mps2",
    "target_dx_m",
    "height_above_target_m",
    "target_pad_half_width_m",
    "touchdown_clearance_m",
    "min_hull_clearance_m",
    "sim_time_s",
)
COAST = 0
TRACK = 1

SETTINGS = {
    "version": 1,
    "feature_names": FEATURES,
    "feature_scales": FEATURE_SCALES,
    "request_limit_mps": REQUEST_LIMIT_MPS,
    "action_modes": ("coast", "track"),
    "hidden_width": 64,
    "learning_rate": 0.0003,
    "ppo_epochs": 4,
    "ppo_minibatch_size": 256,
    "imitation_minibatch_size": 512,
    "clip_epsilon": 0.2,
    "gamma": 1.0,
    "gae_lambda": 0.95,
    "value_coefficient": 0.5,
    "entropy_coefficient": 0.002,
    "imitation_velocity_coefficient": 1.0,
    "gradient_clip_norm": 1.0,
    "initial_log_std": -1.2,
    "min_log_std": -3.0,
    "max_log_std": 0.5,
    "recommended_games_per_update": 20,
    "recommended_games_per_fit": 400,
}

_CHECKPOINT_KIND = "mixed-motion-policy"
_CHECKPOINT_VERSION = 1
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
    missing = [field for field in OBSERVATION_FIELDS if field not in observation]
    if missing:
        raise ValueError(f"observation is missing required fields: {', '.join(missing)}")
    position = observation["position_m"]
    velocity = observation["velocity_mps"]
    if not isinstance(position, Mapping) or not isinstance(velocity, Mapping):
        raise ValueError("observation position_m and velocity_mps must be mappings")
    if "x" not in position or "y" not in position or "x" not in velocity or "y" not in velocity:
        raise ValueError("observation position_m and velocity_mps need x and y")
    return {
        "x_m": _finite_number(position["x"], "observation position_m.x"),
        "y_m": _finite_number(position["y"], "observation position_m.y"),
        "vx_mps": _finite_number(velocity["x"], "observation velocity_mps.x"),
        "vy_mps": _finite_number(velocity["y"], "observation velocity_mps.y"),
        "attitude_rad": _finite_number(observation["attitude_rad"], "observation attitude_rad"),
        "angular_rate_radps": _finite_number(
            observation["angular_rate_radps"], "observation angular_rate_radps"
        ),
        "mass_kg": _finite_number(observation["mass_kg"], "observation mass_kg"),
        "fuel_kg": _finite_number(observation["fuel_kg"], "observation fuel_kg"),
        "gravity_mps2": _finite_number(observation["gravity_mps2"], "observation gravity_mps2"),
        "target_dx_m": _finite_number(observation["target_dx_m"], "observation target_dx_m"),
        "height_above_target_m": _finite_number(
            observation["height_above_target_m"], "observation height_above_target_m"
        ),
        "target_pad_half_width_m": _finite_number(
            observation["target_pad_half_width_m"], "observation target_pad_half_width_m"
        ),
        "touchdown_clearance_m": _finite_number(
            observation["touchdown_clearance_m"], "observation touchdown_clearance_m"
        ),
        "min_hull_clearance_m": _finite_number(
            observation["min_hull_clearance_m"], "observation min_hull_clearance_m"
        ),
        "sim_time_s": _finite_number(observation["sim_time_s"], "observation sim_time_s"),
    }


def observation_features(observation, elapsed_s=None):
    """Return fixed-scale physical features, excluding unknown adapter fields."""
    state = _snapshot_observation(observation)
    if elapsed_s is None:
        elapsed_s = state["sim_time_s"]
    return _features_from_snapshot(state, elapsed_s)


def _features_from_snapshot(state, elapsed_s):
    elapsed_s = _finite_number(elapsed_s, "elapsed_s")
    return [
        state["target_dx_m"] / FEATURE_SCALES["target_dx_m"],
        state["height_above_target_m"] / FEATURE_SCALES["height_above_target_m"],
        state["vx_mps"] / FEATURE_SCALES["velocity_mps"],
        state["vy_mps"] / FEATURE_SCALES["velocity_mps"],
        math.sin(state["attitude_rad"]),
        math.cos(state["attitude_rad"]),
        state["angular_rate_radps"] / FEATURE_SCALES["angular_rate_radps"],
        state["fuel_kg"] / FEATURE_SCALES["fuel_kg"],
        state["mass_kg"] / FEATURE_SCALES["mass_kg"],
        state["gravity_mps2"] / FEATURE_SCALES["gravity_mps2"],
        state["target_pad_half_width_m"] / FEATURE_SCALES["target_pad_half_width_m"],
        state["touchdown_clearance_m"] / FEATURE_SCALES["clearance_m"],
        state["min_hull_clearance_m"] / FEATURE_SCALES["clearance_m"],
        elapsed_s / FEATURE_SCALES["elapsed_s"],
    ]


def _squash(latent):
    return REQUEST_LIMIT_MPS * torch.tanh(latent)


def _hybrid_log_prob(logits, mean, log_std, modes, latent):
    categorical = torch.log_softmax(logits, dim=-1).gather(
        -1, modes.to(dtype=torch.long).unsqueeze(-1)
    ).squeeze(-1)
    normal = torch.distributions.Normal(mean, log_std.exp())
    normal_log_prob = normal.log_prob(latent)
    jacobian = torch.log(
        REQUEST_LIMIT_MPS * (1.0 - torch.tanh(latent).square()).clamp_min(1.0e-6)
    )
    gaussian = (normal_log_prob - jacobian).sum(dim=-1)
    return categorical + (modes == TRACK).to(gaussian.dtype) * gaussian


def _squashed_entropy(mean, log_std):
    nodes = torch.tensor(_GH_NODES, dtype=mean.dtype)
    weights = torch.tensor(_GH_WEIGHTS, dtype=mean.dtype)
    latent = mean.unsqueeze(-1) + math.sqrt(2.0) * log_std.exp().unsqueeze(-1) * nodes
    jacobian = torch.log(
        REQUEST_LIMIT_MPS * (1.0 - torch.tanh(latent).square()).clamp_min(1.0e-6)
    )
    expected_jacobian = (jacobian * weights).sum(dim=-1) / math.sqrt(math.pi)
    normal_entropy = log_std + 0.5 * _LOG_2_PI_E
    return (normal_entropy + expected_jacobian).sum(dim=-1)


class _ActorCritic(nn.Module):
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
        self.velocity_mean = nn.Linear(width, 2)
        self.value = nn.Linear(width, 1)
        self.log_std = nn.Parameter(
            torch.full((2,), SETTINGS["initial_log_std"], dtype=torch.float32)
        )
        with torch.no_grad():
            self.velocity_mean.weight.mul_(0.05)
            self.velocity_mean.bias.zero_()

    def forward(self, observations):
        hidden = self.body(observations)
        mean = self.velocity_mean(hidden)
        log_std = self.log_std.clamp(
            SETTINGS["min_log_std"], SETTINGS["max_log_std"]
        ).expand_as(mean)
        return self.mode_logits(hidden), mean, log_std, self.value(hidden).squeeze(-1)


class Policy:
    """One seeded actor/critic, with live or launch-plus-clock default view."""

    def __init__(self, seed: int, arm: str):
        if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
            raise ValueError("seed must be a nonnegative integer")
        if arm not in ARMS:
            raise ValueError(f"arm must be one of {', '.join(ARMS)}")
        # Fits run in separate processes; keeping Torch CPU kernels single
        # threaded avoids each concurrent fit creating its own large pool.
        if torch.get_num_threads() != 1:
            torch.set_num_threads(1)
        self.seed = seed
        self.arm = arm
        # Keep actor initialization from consuming or inheriting host RNG state.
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
        self.imitation_epochs = 0

    def session(self, deterministic: bool, *, view=None):
        if not isinstance(deterministic, bool):
            raise ValueError("deterministic must be a boolean")
        if view is None:
            view = self.arm
        if view not in VIEWS:
            raise ValueError(f"view must be one of {', '.join(VIEWS)}")
        return Session(self, deterministic=deterministic, view=view)

    def _decide(self, features, *, deterministic):
        observation = torch.tensor(features, dtype=torch.float32).unsqueeze(0)
        with torch.no_grad():
            logits, mean, log_std, value = self._model(observation)
            if not all(torch.isfinite(item).all() for item in (logits, mean, log_std, value)):
                raise FloatingPointError("actor produced a non-finite output")
            logits = logits[0]
            mean = mean[0]
            log_std = log_std[0]
            if deterministic:
                mode = logits.argmax(dim=-1)
                latent = mean
            else:
                mode = torch.multinomial(
                    torch.softmax(logits, dim=-1), 1, generator=self._sample_rng
                ).reshape(())
                if int(mode.item()) == TRACK:
                    noise = torch.randn(
                        mean.shape, dtype=mean.dtype, generator=self._sample_rng
                    )
                    latent = mean + log_std.exp() * noise
                else:
                    latent = torch.zeros_like(mean)
            if int(mode.item()) == TRACK:
                request = [float(number) for number in _squash(latent).tolist()]
            else:
                request = None
            log_prob = _hybrid_log_prob(
                logits.unsqueeze(0),
                mean.unsqueeze(0),
                log_std.unsqueeze(0),
                mode.reshape(1),
                latent.unsqueeze(0),
            )[0]
            record = {
                "features": [float(number) for number in features],
                "mode": int(mode.item()),
                "latent": [float(number) for number in latent.tolist()],
                "logp": float(log_prob.item()),
                "value": float(value[0].item()),
                "request": None if request is None else list(request),
            }
        if not all(math.isfinite(number) for number in record["features"] + record["latent"]):
            raise FloatingPointError("actor decision contains a non-finite value")
        if not math.isfinite(record["logp"]) or not math.isfinite(record["value"]):
            raise FloatingPointError("actor decision has a non-finite score")
        return request, record

    def update(self, batch: list[tuple["Session", list[float]]]):
        """Apply clipped PPO to completed games using terminal rewards and GAE."""
        if isinstance(batch, (str, bytes)) or not isinstance(batch, Sequence) or not batch:
            raise ValueError("PPO batch must be a nonempty sequence")

        rows = []
        game_rewards = []
        for game_index, item in enumerate(batch):
            if not isinstance(item, Sequence) or isinstance(item, (str, bytes)) or len(item) != 2:
                raise ValueError(f"PPO batch item {game_index} must be (session, rewards_list)")
            session, rewards = item
            if not isinstance(session, Session) or session.policy is not self:
                raise ValueError(f"PPO batch item {game_index} has a foreign session")
            if isinstance(rewards, (str, bytes)) or not isinstance(rewards, Sequence):
                raise ValueError(f"PPO batch item {game_index} rewards must be a sequence")
            if len(rewards) != len(session.steps) or not session.steps:
                raise ValueError(f"PPO batch item {game_index} reward and decision counts differ")
            episode_rewards = [
                _finite_number(reward, f"PPO batch item {game_index} reward")
                for reward in rewards
            ]
            game_rewards.append(math.fsum(episode_rewards))
            values = [step["value"] for step in session.steps]
            advantages = [0.0] * len(values)
            gae = 0.0
            next_value = 0.0
            for index in range(len(values) - 1, -1, -1):
                delta = episode_rewards[index] + SETTINGS["gamma"] * next_value - values[index]
                gae = delta + SETTINGS["gamma"] * SETTINGS["gae_lambda"] * gae
                advantages[index] = gae
                next_value = values[index]
            for step, reward, advantage in zip(session.steps, episode_rewards, advantages):
                features = step["features"]
                latent = step["latent"]
                if len(features) != len(FEATURES) or len(latent) != 2:
                    raise ValueError(f"PPO batch item {game_index} has an invalid saved decision")
                mode = step["mode"]
                if isinstance(mode, bool) or mode not in (COAST, TRACK):
                    raise ValueError(f"PPO batch item {game_index} has an invalid saved action mode")
                rows.append(
                    {
                        "features": [_finite_number(value, "saved feature") for value in features],
                        "latent": [_finite_number(value, "saved latent") for value in latent],
                        "mode": int(mode),
                        "logp": _finite_number(step["logp"], "saved logp"),
                        "value": _finite_number(step["value"], "saved value"),
                        "return": advantage + step["value"],
                        "advantage": advantage,
                    }
                )
        if not rows:
            raise ValueError("PPO batch contains no decisions")

        observations = torch.tensor([row["features"] for row in rows], dtype=torch.float32)
        modes = torch.tensor([row["mode"] for row in rows], dtype=torch.long)
        latents = torch.tensor([row["latent"] for row in rows], dtype=torch.float32)
        old_logp = torch.tensor([row["logp"] for row in rows], dtype=torch.float32)
        old_values = torch.tensor([row["value"] for row in rows], dtype=torch.float32)
        returns = torch.tensor([row["return"] for row in rows], dtype=torch.float32)
        advantages = torch.tensor([row["advantage"] for row in rows], dtype=torch.float32)
        tensors = (observations, latents, old_logp, old_values, returns, advantages)
        if any(not torch.isfinite(tensor).all() for tensor in tensors):
            raise ValueError("PPO batch values exceed finite float32 range")
        advantages = (advantages - advantages.mean()) / advantages.std(unbiased=False).clamp_min(1.0e-8)

        metrics = {name: [] for name in ("loss_actor", "loss_value", "entropy", "approx_kl", "clip_fraction")}
        count = len(rows)
        for _ in range(SETTINGS["ppo_epochs"]):
            permutation = torch.randperm(count, generator=self._shuffle_rng)
            for start in range(0, count, SETTINGS["ppo_minibatch_size"]):
                index = permutation[start : start + SETTINGS["ppo_minibatch_size"]]
                logits, mean, log_std, value = self._model(observations[index])
                new_logp = _hybrid_log_prob(logits, mean, log_std, modes[index], latents[index])
                log_ratio = new_logp - old_logp[index]
                ratio = torch.exp(log_ratio.clamp(min=-20.0, max=20.0))
                actor_loss = -torch.minimum(
                    ratio * advantages[index],
                    ratio.clamp(1.0 - SETTINGS["clip_epsilon"], 1.0 + SETTINGS["clip_epsilon"])
                    * advantages[index],
                ).mean()
                value_loss = 0.5 * (value - returns[index]).square().mean()
                probabilities = torch.softmax(logits, dim=-1)
                categorical_entropy = -(
                    probabilities * torch.log_softmax(logits, dim=-1)
                ).sum(dim=-1)
                entropy = (
                    categorical_entropy + probabilities[:, TRACK] * _squashed_entropy(mean, log_std)
                ).mean()
                loss = (
                    actor_loss
                    + SETTINGS["value_coefficient"] * value_loss
                    - SETTINGS["entropy_coefficient"] * entropy
                )
                if not torch.isfinite(loss):
                    raise FloatingPointError("PPO loss became non-finite")
                self._optimizer.zero_grad(set_to_none=True)
                loss.backward()
                grad_norm = torch.nn.utils.clip_grad_norm_(
                    self._model.parameters(), SETTINGS["gradient_clip_norm"]
                )
                if not torch.isfinite(grad_norm):
                    self._optimizer.zero_grad(set_to_none=True)
                    raise FloatingPointError("PPO gradient became non-finite")
                self._optimizer.step()
                if any(not torch.isfinite(parameter).all() for parameter in self._model.parameters()):
                    raise FloatingPointError("PPO parameters became non-finite")
                metrics["loss_actor"].append(float(actor_loss.detach().item()))
                metrics["loss_value"].append(float(value_loss.detach().item()))
                metrics["entropy"].append(float(entropy.detach().item()))
                metrics["approx_kl"].append(float((old_logp[index] - new_logp).mean().detach().item()))
                metrics["clip_fraction"].append(
                    float(((ratio - 1.0).abs() > SETTINGS["clip_epsilon"]).float().mean().detach().item())
                )

        self.updates += 1
        result = {
            "updates": self.updates,
            "games": len(batch),
            "decisions": count,
            "mean_episode_reward": math.fsum(game_rewards) / len(game_rewards),
        }
        result.update({name: math.fsum(values) / len(values) for name, values in metrics.items()})
        _check_json_finite(result, "PPO metrics")
        return result

    def imitate(self, demos: list[list[tuple[dict, object]]], epochs: int = 30):
        """Fit coast/track labels and conditional bounded velocity requests."""
        if isinstance(epochs, bool) or not isinstance(epochs, int) or epochs < 1:
            raise ValueError("epochs must be a positive integer")
        if isinstance(demos, (str, bytes)) or not isinstance(demos, Sequence) or not demos:
            raise ValueError("demos must be a nonempty sequence of demonstrations")

        feature_rows = []
        mode_rows = []
        velocity_rows = []
        for demo_index, demo in enumerate(demos):
            if isinstance(demo, (str, bytes)) or not isinstance(demo, Sequence) or not demo:
                raise ValueError(f"demo {demo_index} must be a nonempty sequence")
            initial_state = None
            for decision_index, pair in enumerate(demo):
                if not isinstance(pair, Sequence) or isinstance(pair, (str, bytes)) or len(pair) != 2:
                    raise ValueError(f"demo {demo_index} item {decision_index} must be (observation, request)")
                observation, request = pair
                if self.arm == "clock":
                    elapsed_s = _finite_number(
                        observation.get("sim_time_s") if isinstance(observation, Mapping) else None,
                        "demo observation sim_time_s",
                    )
                    if initial_state is None:
                        initial_state = _snapshot_observation(observation)
                    features = _features_from_snapshot(initial_state, elapsed_s)
                else:
                    features = observation_features(observation)
                if request is None:
                    mode = COAST
                    target = (0.0, 0.0)
                else:
                    if isinstance(request, (str, bytes)) or not isinstance(request, Sequence) or len(request) != 2:
                        raise ValueError(f"demo {demo_index} item {decision_index} request must be None or a pair")
                    target = tuple(
                        _finite_number(component, f"demo {demo_index} request velocity")
                        for component in request
                    )
                    if any(abs(component) > REQUEST_LIMIT_MPS for component in target):
                        raise ValueError(f"demo {demo_index} request exceeds +/-{REQUEST_LIMIT_MPS:g} m/s")
                    mode = TRACK
                feature_rows.append(features)
                mode_rows.append(mode)
                velocity_rows.append([component / REQUEST_LIMIT_MPS for component in target])
        if not feature_rows:
            raise ValueError("imitation demonstrations contain no decisions")

        observations = torch.tensor(feature_rows, dtype=torch.float32)
        modes = torch.tensor(mode_rows, dtype=torch.long)
        velocity_targets = torch.tensor(velocity_rows, dtype=torch.float32)
        if not all(torch.isfinite(tensor).all() for tensor in (observations, velocity_targets)):
            raise ValueError("imitation examples exceed finite float32 range")

        metrics = {name: [] for name in ("loss", "loss_mode", "loss_velocity", "velocity_mse_mps2")}
        count = len(feature_rows)
        for _ in range(epochs):
            permutation = torch.randperm(count, generator=self._shuffle_rng)
            for start in range(0, count, SETTINGS["imitation_minibatch_size"]):
                index = permutation[start : start + SETTINGS["imitation_minibatch_size"]]
                logits, mean, _log_std, _value = self._model(observations[index])
                mode_loss = F.cross_entropy(logits, modes[index])
                track_mask = modes[index] == TRACK
                if track_mask.any():
                    predicted = torch.tanh(mean[track_mask])
                    target = velocity_targets[index][track_mask]
                    velocity_loss = F.mse_loss(predicted, target)
                    physical_mse = F.mse_loss(
                        predicted * REQUEST_LIMIT_MPS, target * REQUEST_LIMIT_MPS
                    )
                else:
                    velocity_loss = mean.square().mean() * 0.0
                    physical_mse = velocity_loss
                loss = mode_loss + SETTINGS["imitation_velocity_coefficient"] * velocity_loss
                if not torch.isfinite(loss):
                    raise FloatingPointError("imitation loss became non-finite")
                self._optimizer.zero_grad(set_to_none=True)
                loss.backward()
                grad_norm = torch.nn.utils.clip_grad_norm_(
                    self._model.parameters(), SETTINGS["gradient_clip_norm"]
                )
                if not torch.isfinite(grad_norm):
                    self._optimizer.zero_grad(set_to_none=True)
                    raise FloatingPointError("imitation gradient became non-finite")
                self._optimizer.step()
                if any(not torch.isfinite(parameter).all() for parameter in self._model.parameters()):
                    raise FloatingPointError("imitation parameters became non-finite")
                metrics["loss"].append(float(loss.detach().item()))
                metrics["loss_mode"].append(float(mode_loss.detach().item()))
                metrics["loss_velocity"].append(float(velocity_loss.detach().item()))
                metrics["velocity_mse_mps2"].append(float(physical_mse.detach().item()))

        self.imitation_epochs += epochs
        result = {
            "examples": count,
            "coast_examples": mode_rows.count(COAST),
            "track_examples": mode_rows.count(TRACK),
            "epochs": epochs,
            "total_imitation_epochs": self.imitation_epochs,
        }
        result.update({name: math.fsum(values) / len(values) for name, values in metrics.items()})
        _check_json_finite(result, "imitation metrics")
        return result

    def save(self, path):
        """Create a JSON checkpoint at a new path; never overwrite an existing one."""
        path = Path(path)
        payload = {
            "kind": _CHECKPOINT_KIND,
            "version": _CHECKPOINT_VERSION,
            "seed": self.seed,
            "arm": self.arm,
            "updates": self.updates,
            "imitation_epochs": self.imitation_epochs,
            "settings": _json_settings(),
            "model": {
                key: value.detach().cpu().tolist()
                for key, value in self._model.state_dict().items()
            },
            "sample_rng": self._sample_rng.get_state().tolist(),
            "shuffle_rng": self._shuffle_rng.get_state().tolist(),
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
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
        """Restore a policy checkpoint for deterministic or sampled evaluation."""
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise ValueError(f"could not read mixed-motion checkpoint: {error}") from error
        if not isinstance(payload, Mapping):
            raise ValueError("mixed-motion checkpoint must be a JSON object")
        if payload.get("kind") != _CHECKPOINT_KIND or payload.get("version") != _CHECKPOINT_VERSION:
            raise ValueError("unsupported mixed-motion checkpoint kind or version")
        if payload.get("settings") != _json_settings():
            raise ValueError("mixed-motion checkpoint settings do not match this policy")
        seed = payload.get("seed")
        arm = payload.get("arm")
        updates = payload.get("updates")
        imitation_epochs = payload.get("imitation_epochs")
        if (
            isinstance(seed, bool)
            or not isinstance(seed, int)
            or seed < 0
            or arm not in ARMS
            or isinstance(updates, bool)
            or not isinstance(updates, int)
            or updates < 0
            or isinstance(imitation_epochs, bool)
            or not isinstance(imitation_epochs, int)
            or imitation_epochs < 0
        ):
            raise ValueError("mixed-motion checkpoint metadata is invalid")
        policy = cls(seed, arm)
        model_state = payload.get("model")
        expected_state = policy._model.state_dict()
        if not isinstance(model_state, Mapping) or set(model_state) != set(expected_state):
            raise ValueError("mixed-motion checkpoint model state is incomplete")
        restored = {}
        for key, expected in expected_state.items():
            try:
                value = torch.tensor(model_state[key], dtype=torch.float32)
            except (TypeError, ValueError, RuntimeError) as error:
                raise ValueError(f"invalid model tensor {key!r} in mixed-motion checkpoint") from error
            if value.shape != expected.shape or not torch.isfinite(value).all():
                raise ValueError(f"invalid model tensor shape or values for {key!r}")
            restored[key] = value
        policy._model.load_state_dict(restored, strict=True)
        policy.updates = updates
        policy.imitation_epochs = imitation_epochs
        for field, generator in (
            ("sample_rng", policy._sample_rng),
            ("shuffle_rng", policy._shuffle_rng),
        ):
            state = payload.get(field)
            if not isinstance(state, list) or not state:
                raise ValueError(f"mixed-motion checkpoint {field} is invalid")
            try:
                generator.set_state(torch.tensor(state, dtype=torch.uint8))
            except (TypeError, ValueError, RuntimeError) as error:
                raise ValueError(f"mixed-motion checkpoint {field} is invalid") from error
        return policy


class Session:
    """Per-game policy view and the saved decisions needed by PPO."""

    def __init__(self, policy, *, deterministic, view):
        self.policy = policy
        self.deterministic = deterministic
        self.view = view
        self.steps = []
        self._initial_state = None

    def act(self, obs: dict):
        if self.view == "live":
            state = _snapshot_observation(obs)
            features = _features_from_snapshot(state, state["sim_time_s"])
        elif self.view == "clock":
            if self._initial_state is None:
                state = _snapshot_observation(obs)
                elapsed_s = state["sim_time_s"]
                if abs(elapsed_s) > 1.0e-9:
                    raise ValueError("clock view must begin with the launch observation at time zero")
                self._initial_state = state
            else:
                if not isinstance(obs, Mapping) or "sim_time_s" not in obs:
                    raise ValueError("clock view requires current sim_time_s")
                elapsed_s = _finite_number(obs["sim_time_s"], "observation sim_time_s")
            features = _features_from_snapshot(self._initial_state, elapsed_s)
        else:
            raise AssertionError("session view was not validated")
        request, record = self.policy._decide(features, deterministic=self.deterministic)
        self.steps.append(record)
        return None if request is None else [float(component) for component in request]


def _json_settings():
    return json.loads(json.dumps(SETTINGS, allow_nan=False))


def _check_json_finite(value, label):
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError, OverflowError) as error:
        raise FloatingPointError(f"{label} are not finite JSON values") from error
