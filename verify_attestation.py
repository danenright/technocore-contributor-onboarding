#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.11"
# dependencies = ["cryptography==50.0.0"]
# ///
"""Verify a domain-separated Technocore DID contribution attestation offline."""

from __future__ import annotations

import argparse
import base64
import json
import re
import sys
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
DID_RE = re.compile(r"^did:key:z6Mk[1-9A-HJ-NP-Za-km-z]{44}$")
SIGNATURE_RE = re.compile(r"^[A-Za-z0-9_-]{86}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
DOMAIN = "@artifact"
MULTICODEC_ED25519 = b"\xed\x01"


def b58decode(value: str) -> bytes:
    number = 0
    for character in value:
        try:
            number = number * 58 + B58.index(character)
        except ValueError as error:
            raise ValueError(f"invalid base58 character: {character!r}") from error
    body = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    leading_zeroes = len(value) - len(value.lstrip("1"))
    return b"\0" * leading_zeroes + body


def verify(path: Path) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8"))
    required = {
        "attestation_version",
        "algorithm",
        "did",
        "domain",
        "nonce",
        "repository",
        "commit",
        "statement",
        "signature",
    }
    if not isinstance(payload, dict) or not required.issubset(payload):
        raise ValueError("attestation is missing required fields")
    if payload["attestation_version"] != 1 or payload["algorithm"] != "Ed25519":
        raise ValueError("unsupported attestation version or algorithm")
    if payload["domain"] != DOMAIN:
        raise ValueError("attestation domain is not non-replayable @artifact")
    if not DID_RE.fullmatch(payload["did"]):
        raise ValueError("invalid did:key")
    if not re.fullmatch(r"[0-9]{1,19}", str(payload["nonce"])):
        raise ValueError("invalid nonce")
    if not COMMIT_RE.fullmatch(payload["commit"]):
        raise ValueError("invalid Git commit")
    expected_statement = (
        f"technocore-contribution-v1|{payload['repository']}|{payload['commit']}"
    )
    if payload["statement"] != expected_statement:
        raise ValueError("statement does not match repository and commit")
    if not SIGNATURE_RE.fullmatch(payload["signature"]):
        raise ValueError("invalid signature encoding")

    decoded_did = b58decode(payload["did"].removeprefix("did:key:z"))
    if len(decoded_did) != 34 or not decoded_did.startswith(MULTICODEC_ED25519):
        raise ValueError("did:key does not contain an Ed25519 public key")
    public_key = Ed25519PublicKey.from_public_bytes(decoded_did[2:])
    signature = base64.urlsafe_b64decode(payload["signature"] + "==")
    canonical = f"{DOMAIN}|{payload['nonce']}|{payload['statement']}".encode()
    public_key.verify(signature, canonical)
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("attestation", type=Path)
    args = parser.parse_args()
    try:
        payload = verify(args.attestation)
    except (InvalidSignature, OSError, ValueError, json.JSONDecodeError) as error:
        print(f"invalid attestation: {error}", file=sys.stderr)
        return 1
    print(f"verified DID: {payload['did']}")
    print(f"repository: {payload['repository']}")
    print(f"commit: {payload['commit']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
