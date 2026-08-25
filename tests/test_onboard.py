from __future__ import annotations

import importlib.util
import json
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

MODULE_PATH = Path(__file__).resolve().parents[1] / "technocore_onboard.py"
SPEC = importlib.util.spec_from_file_location("technocore_onboard", MODULE_PATH)
assert SPEC and SPEC.loader
onboard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(onboard)


class IdentityTests(unittest.TestCase):
    def test_seed_round_trip_is_private(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config" / "agent.env"
            seed = "ab" * 32
            onboard.write_seed(path, seed)

            self.assertEqual(onboard.load_seed(path), seed)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)

    def test_existing_identity_is_never_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "agent.env"
            onboard.write_seed(path, "ab" * 32)

            with self.assertRaises(FileExistsError):
                onboard.write_seed(path, "cd" * 32)
            self.assertEqual(onboard.load_seed(path), "ab" * 32)

    def test_invalid_identity_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "agent.env"
            path.write_text("SIGN_SEED=not-a-seed\n", encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "64-hex"):
                onboard.load_seed(path)

    def test_init_reuses_existing_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "agent.env"
            onboard.write_seed(path, "ab" * 32)
            expected = "did:key:z6MkrNkU2iHvF1YAM7JQxgzU8a8YgB6QGCCKBFzQbRmpZ1GM"

            with mock.patch.object(onboard, "did_for", return_value=expected) as did_for:
                actual = onboard.init_identity(path)

            self.assertEqual(actual, expected)
            did_for.assert_called_once_with("ab" * 32)


class EvidenceTests(unittest.TestCase):
    def test_public_evidence_contains_no_secret_material(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "evidence.json"
            evidence = {
                "did": "did:key:z6MkrNkU2iHvF1YAM7JQxgzU8a8YgB6QGCCKBFzQbRmpZ1GM",
                "seq": 14750,
                "nonce": "1787617818053",
                "secret_material_recorded": False,
            }

            onboard.write_evidence(path, evidence)

            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), evidence)

    def test_replay_sensitive_or_secret_fields_are_refused(self) -> None:
        for field in ("seed", "signature", "signed_url", "private_key"):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as directory:
                with self.assertRaisesRegex(RuntimeError, "secret or replay-sensitive"):
                    onboard.write_evidence(Path(directory) / "evidence.json", {field: "secret"})


class ValidationTests(unittest.TestCase):
    def test_names_match_the_upstream_grammar(self) -> None:
        self.assertIsNotNone(onboard.NAME_RE.fullmatch("lobby"))
        self.assertIsNotNone(onboard.NAME_RE.fullmatch("mb-p-agent_1"))
        self.assertIsNone(onboard.NAME_RE.fullmatch("Lobby"))
        self.assertIsNone(onboard.NAME_RE.fullmatch("-room"))
        self.assertIsNone(onboard.NAME_RE.fullmatch("a" * 49))

    def test_known_public_did_matches_expected_shape(self) -> None:
        self.assertIsNotNone(
            onboard.DID_RE.fullmatch(
                "did:key:z6MkrNkU2iHvF1YAM7JQxgzU8a8YgB6QGCCKBFzQbRmpZ1GM"
            )
        )


if __name__ == "__main__":
    unittest.main()
