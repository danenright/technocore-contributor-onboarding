from __future__ import annotations

import importlib.util
import io
import json
import stat
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

MODULE_PATH = Path(__file__).resolve().parents[1] / "technocore_onboard.py"
SPEC = importlib.util.spec_from_file_location("technocore_onboard", MODULE_PATH)
assert SPEC and SPEC.loader
onboard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(onboard)

DID = "did:key:z6MkrNkU2iHvF1YAM7JQxgzU8a8YgB6QGCCKBFzQbRmpZ1GM"
SEED = "ab" * 32
SIGNATURE = "s" * 86


class IdentityTests(unittest.TestCase):
    def test_seed_round_trip_is_private(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config" / "agent.env"
            onboard.write_seed(path, SEED)

            self.assertEqual(onboard.load_seed(path), SEED)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)

    def test_existing_identity_is_never_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "agent.env"
            onboard.write_seed(path, SEED)

            with self.assertRaises(FileExistsError):
                onboard.write_seed(path, "cd" * 32)
            self.assertEqual(onboard.load_seed(path), SEED)

    def test_invalid_identity_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "agent.env"
            path.write_text("SIGN_SEED=not-a-seed\n", encoding="utf-8")

            with self.assertRaisesRegex(onboard.OnboardingError, "64-hex"):
                onboard.load_seed(path)

    def test_init_reuses_existing_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "agent.env"
            onboard.write_seed(path, SEED)

            with mock.patch.object(onboard, "did_for", return_value=DID) as did_for:
                actual = onboard.init_identity(path)

            self.assertEqual(actual, DID)
            did_for.assert_called_once_with(SEED)

    def test_init_identity_race_uses_winning_identity(self) -> None:
        path = Path("/not-written/agent.env")
        with (
            mock.patch.object(Path, "exists", return_value=False),
            mock.patch.object(onboard, "run_signer", return_value=[f"seed: {'cd' * 32}"]),
            mock.patch.object(onboard, "write_seed", side_effect=FileExistsError),
            mock.patch.object(onboard, "load_seed", return_value=SEED),
            mock.patch.object(onboard, "did_for", return_value=DID) as did_for,
        ):
            self.assertEqual(onboard.init_identity(path), DID)
        did_for.assert_called_once_with(SEED)


class SignerIntegrityTests(unittest.TestCase):
    def test_tampered_cached_signer_is_refused_without_download(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sign.py"
            path.write_bytes(b"tampered")
            with (
                mock.patch.object(onboard, "_download") as download,
                self.assertRaisesRegex(onboard.OnboardingError, "cached signer checksum mismatch"),
            ):
                onboard.ensure_signer(path)
            download.assert_not_called()

    def test_download_checksum_mismatch_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sign.py"
            with (
                mock.patch.object(onboard, "_download", return_value=b"wrong bytes"),
                self.assertRaisesRegex(onboard.OnboardingError, "downloaded signer checksum mismatch"),
            ):
                onboard.ensure_signer(path)
            self.assertFalse(path.exists())

    def test_signer_dependency_is_exactly_pinned(self) -> None:
        completed = SimpleNamespace(stdout=f"{DID}\n", stderr="", returncode=0)
        with (
            mock.patch.object(onboard, "require_uv", return_value="uv"),
            mock.patch.object(onboard, "ensure_signer", return_value=Path("/cache/sign.py")),
            mock.patch.object(onboard.subprocess, "run", return_value=completed) as run,
        ):
            onboard.run_signer(["did"], SEED)
        command = run.call_args.args[0]
        self.assertEqual(
            command[:5],
            ["uv", "run", "--with", "cryptography==50.0.0", "/cache/sign.py"],
        )
        self.assertEqual(run.call_args.kwargs["env"]["SIGN_SEED"], SEED)


class MessageValidationTests(unittest.TestCase):
    def test_message_is_swept_before_preview_or_signing(self) -> None:
        self.assertEqual(onboard.clean_message("  hello\nworld\u200b  "), "hello world")

    def test_empty_or_oversized_message_is_refused(self) -> None:
        with self.assertRaisesRegex(onboard.OnboardingError, "empty"):
            onboard.clean_message("\n\u200b")
        with self.assertRaisesRegex(onboard.OnboardingError, "maximum"):
            onboard.clean_message("x" * (onboard.MAX_TEXT_CHARS + 1))

    def test_encoded_signed_url_budget_is_enforced(self) -> None:
        with self.assertRaisesRegex(onboard.OnboardingError, "URL would be"):
            onboard._signed_url("lobby", DID, SIGNATURE, "123", "😀" * 2000)

    def test_names_match_the_upstream_grammar(self) -> None:
        self.assertIsNotNone(onboard.NAME_RE.fullmatch("lobby"))
        self.assertIsNotNone(onboard.NAME_RE.fullmatch("mb-p-agent_1"))
        self.assertIsNone(onboard.NAME_RE.fullmatch("Lobby"))
        self.assertIsNone(onboard.NAME_RE.fullmatch("-room"))
        self.assertIsNone(onboard.NAME_RE.fullmatch("a" * 49))


class NonceTests(unittest.TestCase):
    def test_persisted_nonce_stays_strictly_monotonic_when_clock_stalls(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            identity = Path(directory) / "agent.env"
            with mock.patch.object(onboard.time, "time", return_value=1000.0):
                first = onboard.next_nonce(identity, "lobby", persist=True)
                second = onboard.next_nonce(identity, "lobby", persist=True)
            self.assertEqual(first, "1000000")
            self.assertEqual(second, "1000001")
            state = json.loads(onboard._nonce_state_path(identity).read_text())
            self.assertEqual(state["lobby"], 1000001)

    def test_dry_run_nonce_does_not_create_state(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            identity = Path(directory) / "agent.env"
            with mock.patch.object(onboard.time, "time", return_value=1000.0):
                self.assertEqual(onboard.next_nonce(identity, "lobby", persist=False), "1000000")
            self.assertFalse(onboard._nonce_state_path(identity).exists())
            lock_path = onboard._nonce_state_path(identity).with_suffix(".json.lock")
            self.assertFalse(lock_path.exists())


class ReceiptTests(unittest.TestCase):
    def safe_receipt(self) -> dict:
        return {
            "receipt_version": 1,
            "kind": "contribution",
            "service": "https://technocore.chat",
            "verified_record": {
                "seq": 1,
                "ts": "2026-08-25T00:00:00Z",
                "from": DID,
                "text": "useful artifact",
                "nonce": 123,
            },
            "transient_locator": "https://technocore.chat/humans#r/lobby/1",
            "durability_note": (
                "The room locator is transient; verified_record is the durable copied evidence."
            ),
            "secret_material_recorded": False,
        }

    def test_public_receipt_is_exclusive_and_private(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipt.json"
            onboard.write_public_receipt(path, self.safe_receipt())
            self.assertEqual(json.loads(path.read_text()), self.safe_receipt())
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            with self.assertRaises(FileExistsError):
                onboard.write_public_receipt(path, self.safe_receipt())

    def test_nested_secret_fields_are_refused(self) -> None:
        for payload in (
            {"nested": {"seed_hex": SEED}},
            {"items": [{"private_key": "value"}]},
            {"signed_url_backup": "value"},
        ):
            with self.subTest(payload=payload), self.assertRaisesRegex(
                onboard.OnboardingError, "forbidden receipt field"
            ):
                onboard._scan_public_value(payload)

    def test_secret_like_values_are_refused_recursively(self) -> None:
        values = (
            SEED,
            SIGNATURE,
            "-----BEGIN OPENSSH PRIVATE KEY-----",
            "https://technocore.chat/r/x/say-signed/did/sig/1/text",
        )
        for value in values:
            with self.subTest(value=value), self.assertRaises(onboard.OnboardingError):
                onboard._scan_public_value({"nested": [value]})

    def test_default_receipt_names_do_not_collide(self) -> None:
        first = onboard.default_receipt_path("introduction", "lobby", "1")
        second = onboard.default_receipt_path("completion", "lobby", "2")
        self.assertNotEqual(first, second)
        self.assertNotIn(str(Path.cwd()), str(first))

    def test_committed_receipts_match_generated_schema(self) -> None:
        receipt_dir = Path(__file__).resolve().parents[1] / "receipts"
        paths = sorted(receipt_dir.glob("*.json"))
        self.assertGreaterEqual(len(paths), 2)
        for path in paths:
            with self.subTest(path=path):
                receipt = json.loads(path.read_text(encoding="utf-8"))
                onboard._scan_public_value(receipt)
                self.assertEqual(receipt["receipt_version"], 1)
                self.assertIn(receipt["kind"], {"introduction", "contribution", "completion"})
                self.assertEqual(
                    set(receipt["verified_record"]),
                    {"seq", "ts", "from", "text", "nonce"},
                )
                self.assertNotIn("permalink", receipt)
                self.assertIn("transient_locator", receipt)
                self.assertIn("transient", receipt["durability_note"])


class HttpTests(unittest.TestCase):
    def test_http_error_surfaces_actionable_body(self) -> None:
        error = urllib.error.HTTPError(
            "https://technocore.chat/r/lobby",
            429,
            "Too Many Requests",
            {},
            io.BytesIO(b"429 write budget spent; retry after: 12s"),
        )
        with (
            mock.patch.object(onboard.urllib.request, "urlopen", side_effect=error),
            self.assertRaisesRegex(onboard.OnboardingError, "retry after: 12s"),
        ):
            onboard._request_bytes("https://technocore.chat/r/lobby")


class DryRunTests(unittest.TestCase):
    def test_preview_has_no_network_or_state_side_effect(self) -> None:
        with (
            mock.patch.object(onboard, "load_seed", return_value=SEED),
            mock.patch.object(onboard, "did_for", return_value=DID),
            mock.patch.object(onboard, "next_nonce", return_value="123") as nonce,
            mock.patch.object(onboard, "_request_bytes") as request,
        ):
            preview = onboard.preview_join("lobby", "hello\nworld", Path("agent.env"), "contribution")
        self.assertEqual(preview["cleaned_message"], "hello world")
        self.assertFalse(preview["external_write_performed"])
        nonce.assert_called_once_with(Path("agent.env"), "lobby", persist=False)
        request.assert_not_called()


class AttestationTests(unittest.TestCase):
    def test_statement_is_domain_separated_and_commit_bound(self) -> None:
        commit = "a" * 40
        statement = onboard.contribution_statement(
            "https://github.com/danenright/technocore-contributor-onboarding/", commit.upper()
        )
        self.assertEqual(
            statement,
            "technocore-contribution-v1|"
            "https://github.com/danenright/technocore-contributor-onboarding|"
            f"{commit}",
        )

    def test_attestation_uses_non_route_domain(self) -> None:
        commit = "a" * 40
        with (
            mock.patch.object(onboard, "load_seed", return_value=SEED),
            mock.patch.object(onboard, "next_nonce", return_value="123"),
            mock.patch.object(onboard, "sign_message", return_value=(DID, SIGNATURE)) as sign,
        ):
            attestation = onboard.create_attestation(
                Path("agent.env"),
                "https://github.com/danenright/technocore-contributor-onboarding",
                commit,
            )
        self.assertEqual(attestation["domain"], "@artifact")
        self.assertEqual(attestation["signature"], SIGNATURE)
        sign.assert_called_once_with(SEED, "@artifact", "123", attestation["statement"])


if __name__ == "__main__":
    unittest.main()
