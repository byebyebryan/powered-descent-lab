import hashlib
from io import BytesIO
import json
from pathlib import Path
import struct
import tarfile
import tempfile
import unittest

from transfer_qualification import mirror_commands


def json_bytes(value):
    return (json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def command_hash(actions):
    digest = hashlib.sha256()
    for action in actions:
        command = action["command"]
        digest.update(
            struct.pack(
                "<Qdd",
                action["physics_step"],
                command["throttle_frac"],
                command["target_attitude_rad"],
            )
        )
    return digest.hexdigest()


def make_archive(path, actions, handoff_tick):
    scenario = {"id": path.stem, "mission": {"goal": "landing"}}
    landed = False
    outcome = {
        "landed": landed,
        "commands_sha256": command_hash(actions),
        "prefix_sha256": command_hash(
            actions
            if handoff_tick is None
            else [entry for entry in actions if entry["physics_step"] < handoff_tick]
        ),
        "handoff": None if handoff_tick is None else {"physics_step": handoff_tick},
    }
    evaluation = {
        "integrity_passed": True,
        "agent_descriptor_unchanged": True,
        "verified_target_landing": landed,
        "scenario": scenario,
        "replay": {"physical_prefix_verified": True, "complete_episode_verified": True},
        "execution": {"episode": {"run": {"actions": actions}}},
    }
    members = {
        "scenario.json": json_bytes(scenario),
        "outcome.json": json_bytes(outcome),
        "transitions.json": json_bytes([]),
        "evaluation.json": json_bytes(evaluation),
        "reconstruction.json": json_bytes({"whole_summary_equal": True}),
    }
    member_hashes = {
        name: hashlib.sha256(data).hexdigest() for name, data in members.items()
    }
    proof = {
        "schema": "flat-transfer-proof-v1",
        "verified_target_landing": landed,
        "integrity_passed": True,
        "physical_replay": True,
        "controller_reconstruction": True,
        "planner_reconstruction": True,
        "neutral_replay_passes": 3,
        "commands_sha256": outcome["commands_sha256"],
        "member_sha256": member_hashes,
    }
    members["proof.json"] = json_bytes(proof)
    with tarfile.open(path, "w:gz") as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, fileobj=BytesIO(data))
    return path


def action(tick, throttle, attitude):
    return {
        "physics_step": tick,
        "command": {"throttle_frac": throttle, "target_attitude_rad": attitude},
    }


class TransferQualificationTest(unittest.TestCase):
    def test_mirror_reports_common_prefix_transfer_prefix_and_unequal_full_tapes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            positive = make_archive(
                root / "positive.tar.gz",
                [action(0, 0.4, 0.10), action(60, 0.7, 0.25), action(120, 1.0, 0.4), action(180, 0.8, 0.3)],
                120,
            )
            negative = make_archive(
                root / "negative.tar.gz",
                [action(0, 0.4, -0.10), action(60, 0.6, -0.24), action(120, 0.75, -0.38)],
                180,
            )

            result = mirror_commands(positive, negative)

        self.assertEqual(result["command_counts"]["positive"], 4)
        self.assertEqual(result["command_counts"]["negative"], 3)
        self.assertTrue(result["unequal_tape_lengths"])
        self.assertEqual(result["prefix"]["command_count"], 3)
        self.assertAlmostEqual(result["prefix"]["max_throttle_delta_frac"], 0.25)
        self.assertAlmostEqual(result["prefix"]["max_reflected_attitude_delta_rad"], 0.02)
        owned = result["transfer_owned_prefix"]
        self.assertEqual(owned["earliest_first_terminal_handoff_tick"], 120)
        self.assertEqual(owned["command_count"], 2)
        self.assertAlmostEqual(owned["max_throttle_delta_frac"], 0.1)
        self.assertAlmostEqual(owned["max_reflected_attitude_delta_rad"], 0.01)
        self.assertFalse(result["full_tape"]["pairwise_comparison_complete"])
        self.assertIsNone(result["full_tape"]["max_throttle_delta_frac"])
        self.assertEqual(result["full_tape"]["positive_max_throttle_frac"], 1.0)

    def test_mirror_reports_full_pairwise_deltas_when_tape_lengths_match(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            positive = make_archive(
                root / "positive.tar.gz", [action(0, 0.5, 0.2), action(60, 0.8, 0.3)], 60
            )
            negative = make_archive(
                root / "negative.tar.gz", [action(0, 0.5, -0.2), action(60, 0.7, -0.28)], 60
            )

            result = mirror_commands(positive, negative)

        self.assertFalse(result["unequal_tape_lengths"])
        self.assertTrue(result["full_tape"]["pairwise_comparison_complete"])
        self.assertAlmostEqual(result["full_tape"]["max_throttle_delta_frac"], 0.1)
        self.assertAlmostEqual(result["full_tape"]["max_reflected_attitude_delta_rad"], 0.02)

    def test_mirror_rejects_command_tape_that_does_not_match_native_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            positive = make_archive(root / "positive.tar.gz", [action(0, 0.5, 0.2)], None)
            negative = make_archive(root / "negative.tar.gz", [action(0, 0.5, -0.2)], None)

            # Rebuild the proof around the archive's intact members, then corrupt
            # only the outcome hash to exercise command-tape verification.
            with tarfile.open(negative, "r:gz") as archive:
                contents = {
                    member.name: archive.extractfile(member).read()
                    for member in archive.getmembers()
                    if member.name != "proof.json"
                }
            outcome = json.loads(contents["outcome.json"])
            outcome["commands_sha256"] = "0" * 64
            contents["outcome.json"] = json_bytes(outcome)
            member_hashes = {
                name: hashlib.sha256(data).hexdigest()
                for name, data in contents.items()
            }
            proof = {
                "schema": "flat-transfer-proof-v1",
                "verified_target_landing": False,
                "integrity_passed": True,
                "physical_replay": True,
                "controller_reconstruction": True,
                "planner_reconstruction": True,
                "neutral_replay_passes": 3,
                "commands_sha256": "0" * 64,
                "member_sha256": member_hashes,
            }
            with tarfile.open(negative, "w:gz") as archive:
                for name, data in {**contents, "proof.json": json_bytes(proof)}.items():
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    archive.addfile(info, fileobj=BytesIO(data))

            with self.assertRaisesRegex(ValueError, "command tape does not match"):
                mirror_commands(positive, negative)


if __name__ == "__main__":
    unittest.main()
