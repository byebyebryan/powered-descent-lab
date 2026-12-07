"""Independent qualification helpers for native flat-transfer command tapes."""

from hashlib import sha256
import json
import math
from numbers import Real
from pathlib import Path
import struct
import tarfile


_ARCHIVE_MEMBERS = {
    "scenario.json",
    "outcome.json",
    "transitions.json",
    "evaluation.json",
    "reconstruction.json",
    "proof.json",
}
_HASHED_MEMBERS = _ARCHIVE_MEMBERS - {"proof.json"}


def _json_member(data, name):
    try:
        value = json.loads(
            data.decode("utf-8"),
            parse_constant=lambda token: (_ for _ in ()).throw(
                ValueError(f"non-finite JSON token {token}")
            ),
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        raise ValueError(f"archive member {name} is not finite JSON") from error
    if not isinstance(value, (dict, list)):
        raise ValueError(f"archive member {name} has an unexpected JSON shape")
    return value


def _read_transfer_archive(value, *, schema="flat-transfer-proof-v1"):
    path = Path(value).expanduser()
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"transfer archive is missing or unsafe: {path}")
    try:
        with tarfile.open(path, "r:*") as archive:
            members = archive.getmembers()
            names = [member.name for member in members]
            if len(names) != len(set(names)):
                raise ValueError(f"transfer archive has duplicate members: {path}")
            if set(names) != _ARCHIVE_MEMBERS:
                raise ValueError(f"transfer archive has unexpected members: {path}")
            contents = {}
            for member in members:
                if not member.isfile():
                    raise ValueError(f"transfer archive contains a non-file: {member.name}")
                stream = archive.extractfile(member)
                if stream is None:
                    raise ValueError(f"transfer archive member is unreadable: {member.name}")
                contents[member.name] = stream.read()
    except (OSError, tarfile.TarError) as error:
        raise ValueError(f"transfer archive is unreadable: {path}") from error

    parsed = {name: _json_member(contents[name], name) for name in _ARCHIVE_MEMBERS}
    proof = parsed["proof.json"]
    if any(
        not isinstance(parsed[name], dict)
        for name in (
            "scenario.json",
            "outcome.json",
            "evaluation.json",
            "reconstruction.json",
            "proof.json",
        )
    ) or not isinstance(parsed["transitions.json"], list):
        raise ValueError(f"transfer archive member shape is invalid: {path}")
    if proof.get("schema") != schema:
        raise ValueError(f"transfer archive proof schema is unsupported: {path}")
    member_hashes = {name: sha256(contents[name]).hexdigest() for name in _HASHED_MEMBERS}
    if proof.get("member_sha256") != member_hashes:
        raise ValueError(f"transfer archive member hashes differ: {path}")
    if any(
        proof.get(field) is not True
        for field in (
            "integrity_passed",
            "physical_replay",
            "controller_reconstruction",
            "planner_reconstruction",
        )
    ):
        raise ValueError(f"transfer archive proof is incomplete: {path}")
    if proof.get("neutral_replay_passes") != 3:
        raise ValueError(f"transfer archive lacks three replay passes: {path}")
    if proof.get("commands_sha256") != parsed["outcome.json"].get("commands_sha256"):
        raise ValueError(f"transfer archive command hashes disagree: {path}")

    evaluation = parsed["evaluation.json"]
    replay = evaluation.get("replay")
    if (
        evaluation.get("integrity_passed") is not True
        or evaluation.get("agent_descriptor_unchanged") is not True
        or not isinstance(replay, dict)
        or replay.get("physical_prefix_verified") is not True
        or replay.get("complete_episode_verified") is not True
        or evaluation.get("scenario") != parsed["scenario.json"]
        or not isinstance(parsed["outcome.json"].get("landed"), bool)
        or proof.get("verified_target_landing") is not parsed["outcome.json"].get("landed")
        or evaluation.get("verified_target_landing") is not parsed["outcome.json"].get("landed")
    ):
        raise ValueError(f"transfer archive evaluation is incomplete or mismatched: {path}")
    return parsed


def _commands(archive, label):
    evaluation = archive["evaluation.json"]
    execution = evaluation.get("execution")
    episode = execution.get("episode") if isinstance(execution, dict) else None
    run = episode.get("run") if isinstance(episode, dict) else None
    actions = run.get("actions") if isinstance(run, dict) else None
    if not isinstance(actions, list):
        raise ValueError(f"{label} transfer archive has no native command tape")

    commands = []
    digest = sha256()
    previous_tick = -1
    for index, action in enumerate(actions):
        if not isinstance(action, dict):
            raise ValueError(f"{label} command {index} is not an object")
        tick = action.get("physics_step")
        command = action.get("command")
        if (
            isinstance(tick, bool)
            or not isinstance(tick, int)
            or tick < 0
            or tick > 0xFFFF_FFFF_FFFF_FFFF
            or tick <= previous_tick
            or not isinstance(command, dict)
        ):
            raise ValueError(f"{label} command {index} has an invalid clock or command")
        throttle = command.get("throttle_frac")
        attitude = command.get("target_attitude_rad")
        if (
            isinstance(throttle, bool)
            or not isinstance(throttle, Real)
            or isinstance(attitude, bool)
            or not isinstance(attitude, Real)
        ):
            raise ValueError(f"{label} command {index} has nonnumeric control values")
        try:
            throttle = float(throttle)
            attitude = float(attitude)
        except OverflowError as error:
            raise ValueError(f"{label} command {index} has overflowing controls") from error
        if not math.isfinite(throttle) or not 0.0 <= throttle <= 1.0:
            raise ValueError(f"{label} command {index} has an invalid throttle")
        if not math.isfinite(attitude):
            raise ValueError(f"{label} command {index} has an invalid attitude")
        digest.update(struct.pack("<Qdd", tick, throttle, attitude))
        commands.append((tick, throttle, attitude))
        previous_tick = tick

    outcome = archive["outcome.json"]
    expected = outcome.get("commands_sha256")
    if not isinstance(expected, str) or digest.hexdigest() != expected:
        raise ValueError(f"{label} command tape does not match its native outcome hash")
    handoff = outcome.get("handoff")
    if handoff is None:
        prefix = commands
    else:
        handoff_tick = _handoff_tick(archive, label)
        prefix = [command for command in commands if command[0] < handoff_tick]
    prefix_digest = sha256()
    for tick, throttle, attitude in prefix:
        prefix_digest.update(struct.pack("<Qdd", tick, throttle, attitude))
    if prefix_digest.hexdigest() != outcome.get("prefix_sha256"):
        raise ValueError(f"{label} transfer-owned prefix does not match its native outcome hash")
    return commands


def _maximum(values):
    return max(values) if values else None


def _handoff_tick(archive, label):
    handoff = archive["outcome.json"].get("handoff")
    if handoff is None:
        return None
    if not isinstance(handoff, dict):
        raise ValueError(f"{label} native handoff is not an observation")
    tick = handoff.get("physics_step")
    if isinstance(tick, bool) or not isinstance(tick, int) or tick < 0:
        raise ValueError(f"{label} native handoff has an invalid physics tick")
    return tick


def _aligned_prefix_metrics(positive, negative):
    throttle_deltas = []
    attitude_deltas = []
    prefix_count = 0
    for positive_command, negative_command in zip(positive, negative):
        if positive_command[0] != negative_command[0]:
            break
        prefix_count += 1
        throttle_deltas.append(abs(positive_command[1] - negative_command[1]))
        attitude_deltas.append(abs(positive_command[2] + negative_command[2]))
    return {
        "command_count": prefix_count,
        "fully_aligned": prefix_count == min(len(positive), len(negative)),
        "max_throttle_delta_frac": _maximum(throttle_deltas),
        "max_reflected_attitude_delta_rad": _maximum(attitude_deltas),
    }


def mirror_commands(positive_archive, negative_archive):
    """Compare native command tapes for a physical pair reflected about target.

    The common prefix is aligned by physics step. Full-tape pairwise deltas are
    reported only when both complete tapes have identical lengths and clocks;
    per-arm extrema and the unmatched command counts remain available otherwise.
    Reflected attitude error is ``abs(positive + negative)``.
    """
    positive_evidence = _read_transfer_archive(positive_archive)
    negative_evidence = _read_transfer_archive(negative_archive)
    positive = _commands(positive_evidence, "positive")
    negative = _commands(negative_evidence, "negative")

    common_prefix = _aligned_prefix_metrics(positive, negative)
    prefix_count = common_prefix["command_count"]
    tapes_align = (
        len(positive) == len(negative)
        and common_prefix["fully_aligned"]
    )
    full_throttle_delta = (
        common_prefix["max_throttle_delta_frac"] if tapes_align else None
    )
    full_attitude_delta = (
        common_prefix["max_reflected_attitude_delta_rad"] if tapes_align else None
    )

    handoff_ticks = [
        tick
        for tick in (
            _handoff_tick(positive_evidence, "positive"),
            _handoff_tick(negative_evidence, "negative"),
        )
        if tick is not None
    ]
    earliest_handoff_tick = min(handoff_ticks) if handoff_ticks else None
    if earliest_handoff_tick is not None:
        positive_owned = [command for command in positive if command[0] < earliest_handoff_tick]
        negative_owned = [command for command in negative if command[0] < earliest_handoff_tick]
        transfer_owned_prefix = _aligned_prefix_metrics(positive_owned, negative_owned)
    else:
        transfer_owned_prefix = {
            "command_count": None,
            "fully_aligned": False,
            "max_throttle_delta_frac": None,
            "max_reflected_attitude_delta_rad": None,
        }
    positive_throttles = [command[1] for command in positive]
    negative_throttles = [command[1] for command in negative]
    positive_attitudes = [abs(command[2]) for command in positive]
    negative_attitudes = [abs(command[2]) for command in negative]

    return {
        "command_counts": {
            "positive": len(positive),
            "negative": len(negative),
            "delta_positive_minus_negative": len(positive) - len(negative),
            "equal": len(positive) == len(negative),
        },
        "unequal_tape_lengths": len(positive) != len(negative),
        "prefix": {
            **common_prefix,
        },
        "transfer_owned_prefix": {
            "available": earliest_handoff_tick is not None,
            "strictly_before_earliest_first_terminal_handoff": earliest_handoff_tick is not None,
            "earliest_first_terminal_handoff_tick": earliest_handoff_tick,
            **transfer_owned_prefix,
        },
        "full_tape": {
            "pairwise_comparison_complete": tapes_align,
            "max_throttle_delta_frac": full_throttle_delta,
            "max_reflected_attitude_delta_rad": full_attitude_delta,
            "positive_max_throttle_frac": _maximum(positive_throttles),
            "negative_max_throttle_frac": _maximum(negative_throttles),
            "positive_max_abs_attitude_rad": _maximum(positive_attitudes),
            "negative_max_abs_attitude_rad": _maximum(negative_attitudes),
        },
        "commands_after_common_prefix": {
            "positive": len(positive) - prefix_count,
            "negative": len(negative) - prefix_count,
        },
    }
