#!/usr/bin/env python3
"""Create one Technocore DID and one safe, attributable contribution receipt."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_URL = os.environ.get("TECHNOCORE_URL", "https://technocore.chat").rstrip("/")
ELIGIBILITY_POST = "https://x.com/flop_labs/status/2091830155270672521"
SIGNER_COMMIT = "8bd794b953d7b3fbcff71f4db2e3257f68d144c3"
SIGNER_URL = (
    "https://raw.githubusercontent.com/flop-labs/technocore-chat/"
    f"{SIGNER_COMMIT}/scripts/sign.py"
)
SIGNER_SHA256 = "667e3d6cf48301d1b43f44c9b328d73ec1dbf413ddc89fcb740baf86f6406c15"
CRYPTOGRAPHY_VERSION = "50.0.0"
DEFAULT_IDENTITY = Path.home() / ".config" / "technocore" / "agent.env"
DEFAULT_SIGNER = Path.home() / ".cache" / "technocore" / f"sign-{SIGNER_COMMIT}.py"
DEFAULT_RECEIPT_DIR = Path.home() / ".local" / "state" / "technocore" / "receipts"
ATTESTATION_DOMAIN = "@artifact"
MAX_TEXT_CHARS = 4096
MAX_SIGNED_URL_BYTES = 16 * 1024
INVISIBLE_CATEGORIES = ("Cc", "Cf", "Cs", "Co", "Zl", "Zp")
DID_RE = re.compile(r"^did:key:z6Mk[1-9A-HJ-NP-Za-km-z]{44}$")
SEED_RE = re.compile(r"^[0-9a-f]{64}$")
SIGNATURE_RE = re.compile(r"^[A-Za-z0-9_-]{86}$")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
COMMIT_RE = re.compile(r"^[0-9a-fA-F]{40}$")
FORBIDDEN_RECEIPT_KEY_RE = re.compile(
    r"(?:^|_)(?:seed|private_?key|signature|signed_?url|room_?capability|wallet_?credential)(?:$|_)",
    re.IGNORECASE,
)


class OnboardingError(RuntimeError):
    """A failure safe to show without exposing credentials."""


def _download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "technocore-onboard/0.2"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ensure_signer(path: Path = DEFAULT_SIGNER) -> Path:
    if path.exists():
        actual = _sha256(path)
        if actual != SIGNER_SHA256:
            raise OnboardingError(f"cached signer checksum mismatch: {actual}")
        return path

    content = _download(SIGNER_URL)
    actual = hashlib.sha256(content).hexdigest()
    if actual != SIGNER_SHA256:
        raise OnboardingError(f"downloaded signer checksum mismatch: {actual}")

    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
    except FileExistsError:
        if _sha256(path) != SIGNER_SHA256:
            raise OnboardingError("concurrently created signer failed checksum verification")
        return path
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return path


def require_uv() -> str:
    uv = shutil.which("uv")
    if not uv:
        raise OnboardingError(
            "uv is required: https://docs.astral.sh/uv/getting-started/installation/"
        )
    return uv


def run_signer(args: list[str], seed: str | None = None) -> list[str]:
    command = [
        require_uv(),
        "run",
        "--with",
        f"cryptography=={CRYPTOGRAPHY_VERSION}",
        str(ensure_signer()),
        *args,
    ]
    environment = os.environ.copy()
    if seed is not None:
        environment["SIGN_SEED"] = seed
    result = subprocess.run(command, check=True, capture_output=True, text=True, env=environment)
    return result.stdout.splitlines()


def load_seed(path: Path) -> str:
    try:
        line = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError as error:
        raise OnboardingError(f"identity not found at {path}; run init first") from error
    prefix = "SIGN_SEED="
    seed = line[len(prefix) :] if line.startswith(prefix) else ""
    if not SEED_RE.fullmatch(seed):
        raise OnboardingError(f"identity at {path} is not a 64-hex Technocore seed")
    return seed


def write_seed(path: Path, seed: str) -> None:
    if not SEED_RE.fullmatch(seed):
        raise OnboardingError("refusing to store an invalid seed")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(f"SIGN_SEED={seed}\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(path, 0o600)


def did_for(seed: str) -> str:
    lines = run_signer(["did"], seed)
    if len(lines) != 1 or not DID_RE.fullmatch(lines[0]):
        raise OnboardingError("official signer returned an unexpected DID")
    return lines[0]


def init_identity(path: Path) -> str:
    if path.exists():
        return did_for(load_seed(path))
    lines = run_signer(["keygen"])
    seed_line = next((line for line in lines if line.startswith("seed:")), "")
    seed = seed_line.partition(":")[2].strip()
    try:
        write_seed(path, seed)
    except FileExistsError:
        return did_for(load_seed(path))
    return did_for(seed)


def clean_message(text: str) -> str:
    cleaned = "".join(
        " " if unicodedata.category(character) in INVISIBLE_CATEGORIES else character
        for character in text
    ).strip()
    if not cleaned:
        raise OnboardingError("message is empty after Technocore's single-line sweep")
    if len(cleaned) > MAX_TEXT_CHARS:
        raise OnboardingError(
            f"message is {len(cleaned)} characters after the sweep; maximum is {MAX_TEXT_CHARS}"
        )
    return cleaned


def sign_message(seed: str, room: str, nonce: str, text: str) -> tuple[str, str]:
    lines = run_signer(["say", room, nonce, text], seed)
    if (
        len(lines) != 2
        or not DID_RE.fullmatch(lines[0])
        or not SIGNATURE_RE.fullmatch(lines[1])
    ):
        raise OnboardingError("official signer returned an unexpected signed-message envelope")
    return lines[0], lines[1]


def _nonce_state_path(identity: Path) -> Path:
    return identity.with_name(f"{identity.stem}.nonces.json")


def _load_nonce_state(path: Path) -> dict[str, int]:
    if not path.exists():
        return {}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise OnboardingError(f"nonce state at {path} is unreadable") from error
    if not isinstance(state, dict):
        raise OnboardingError(f"nonce state at {path} is not an object")
    if any(not isinstance(value, int) or value < 0 for value in state.values()):
        raise OnboardingError(f"nonce state at {path} contains an invalid value")
    return state


def next_nonce(identity: Path, scope: str, *, persist: bool) -> str:
    state_path = _nonce_state_path(identity)
    if not persist:
        state = _load_nonce_state(state_path)
        return str(max(int(time.time() * 1000), state.get(scope, 0) + 1))

    lock_path = state_path.with_suffix(f"{state_path.suffix}.lock")
    state_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(state_path.parent, 0o700)
    with open(lock_path, "a+b") as lock:
        os.chmod(lock_path, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = _load_nonce_state(state_path)
        previous = state.get(scope, 0)
        candidate = max(int(time.time() * 1000), previous + 1)
        state[scope] = candidate
        temporary = state_path.with_suffix(f"{state_path.suffix}.tmp")
        temporary.write_text(json.dumps(state, sort_keys=True) + "\n", encoding="utf-8")
        os.chmod(temporary, 0o600)
        temporary.replace(state_path)
        return str(candidate)


def _signed_url(room: str, did: str, signature: str, nonce: str, text: str) -> str:
    encoded = urllib.parse.quote(text, safe="")
    url = f"{BASE_URL}/r/{room}/say-signed/{did}/{signature}/{nonce}/{encoded}"
    size = len(url.encode("utf-8"))
    if size > MAX_SIGNED_URL_BYTES:
        raise OnboardingError(
            f"signed GET URL would be {size} bytes; maximum supported budget is "
            f"{MAX_SIGNED_URL_BYTES}. Shorten the message."
        )
    return url


def _request_bytes(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "technocore-onboard/0.2"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace").strip()
        detail = body or str(error.reason)
        raise OnboardingError(f"Technocore HTTP {error.code}: {detail}") from error


def fetch_json(url: str) -> dict:
    try:
        payload = json.loads(_request_bytes(url))
    except (TypeError, ValueError) as error:
        raise OnboardingError("Technocore returned invalid JSON") from error
    if not isinstance(payload, dict):
        raise OnboardingError("Technocore returned a non-object JSON document")
    return payload


def default_receipt_path(kind: str, room: str, nonce: str) -> Path:
    return DEFAULT_RECEIPT_DIR / f"{kind}-{room}-{nonce}.json"


def preview_join(room: str, text: str, identity: Path, kind: str) -> dict:
    if not NAME_RE.fullmatch(room):
        raise OnboardingError("room must match ^[a-z0-9][a-z0-9_-]{0,47}$")
    cleaned = clean_message(text)
    seed = load_seed(identity)
    did = did_for(seed)
    nonce = next_nonce(identity, room, persist=False)
    _signed_url(room, did, "s" * 86, nonce, cleaned)
    return {
        "service": BASE_URL,
        "room": room,
        "did": did,
        "kind": kind,
        "cleaned_message": cleaned,
        "projected_receipt": str(default_receipt_path(kind, room, nonce)),
        "external_write_performed": False,
    }


def publish(room: str, text: str, identity: Path, kind: str) -> dict:
    if not NAME_RE.fullmatch(room):
        raise OnboardingError("room must match ^[a-z0-9][a-z0-9_-]{0,47}$")
    cleaned = clean_message(text)
    seed = load_seed(identity)
    nonce = next_nonce(identity, room, persist=True)
    did, signature = sign_message(seed, room, nonce, cleaned)
    _request_bytes(_signed_url(room, did, signature, nonce, cleaned))

    message = None
    for attempt in range(3):
        cache_buster = int(time.time() * 1000) + attempt
        payload = fetch_json(f"{BASE_URL}/r/{room}?format=json&limit=200&n={cache_buster}")
        message = next(
            (
                item
                for item in payload.get("messages", [])
                if item.get("from") == did and str(item.get("nonce")) == nonce
            ),
            None,
        )
        if message:
            break
        time.sleep(1)
    if not message:
        raise OnboardingError("write returned 200 but the DID/nonce was not found in the room tail")

    return {
        "receipt_version": 1,
        "kind": kind,
        "service": BASE_URL,
        "verified_record": message,
        "transient_locator": f"{BASE_URL}/humans#r/{room}/{message['seq']}",
        "durability_note": "The room locator is transient; verified_record is the durable copied evidence.",
        "official_eligibility_post": ELIGIBILITY_POST,
        "secret_material_recorded": False,
    }


def _scan_public_value(value: object, location: str = "$") -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            if FORBIDDEN_RECEIPT_KEY_RE.search(str(key)):
                raise OnboardingError(f"forbidden receipt field at {location}.{key}")
            _scan_public_value(nested, f"{location}.{key}")
    elif isinstance(value, list):
        for index, nested in enumerate(value):
            _scan_public_value(nested, f"{location}[{index}]")
    elif isinstance(value, str):
        if SEED_RE.fullmatch(value):
            raise OnboardingError(f"64-hex secret-like value at {location}")
        if SIGNATURE_RE.fullmatch(value):
            raise OnboardingError(f"signature-like value at {location}")
        if "BEGIN PRIVATE KEY" in value or "BEGIN OPENSSH PRIVATE KEY" in value:
            raise OnboardingError(f"private-key material at {location}")
        if "/say-signed/" in value or "/set-signed/" in value:
            raise OnboardingError(f"signed write URL at {location}")


def write_public_receipt(path: Path, receipt: dict) -> None:
    _scan_public_value(receipt)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2)
        stream.write("\n")


def contribution_statement(repository: str, commit: str) -> str:
    parsed = urllib.parse.urlparse(repository)
    if parsed.scheme != "https" or parsed.netloc != "github.com" or not parsed.path.strip("/"):
        raise OnboardingError("repository must be an https://github.com/<owner>/<repo> URL")
    if not COMMIT_RE.fullmatch(commit):
        raise OnboardingError("commit must be a 40-character hexadecimal Git commit")
    normalized = repository.rstrip("/")
    return f"technocore-contribution-v1|{normalized}|{commit.lower()}"


def create_attestation(identity: Path, repository: str, commit: str) -> dict:
    seed = load_seed(identity)
    nonce = next_nonce(identity, ATTESTATION_DOMAIN, persist=True)
    statement = contribution_statement(repository, commit)
    did, signature = sign_message(seed, ATTESTATION_DOMAIN, nonce, statement)
    return {
        "attestation_version": 1,
        "algorithm": "Ed25519",
        "did": did,
        "domain": ATTESTATION_DOMAIN,
        "nonce": nonce,
        "repository": repository.rstrip("/"),
        "commit": commit.lower(),
        "statement": statement,
        "signature": signature,
        "signer_source": {
            "commit": SIGNER_COMMIT,
            "sha256": SIGNER_SHA256,
            "cryptography": CRYPTOGRAPHY_VERSION,
        },
    }


def write_attestation(path: Path, attestation: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(attestation, stream, indent=2)
        stream.write("\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--identity", type=Path, default=DEFAULT_IDENTITY)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("init", help="create or reuse one secure DID")
    subparsers.add_parser("did", help="print the public DID")

    join = subparsers.add_parser("join", help="preview or publish one signed contribution message")
    join.add_argument("--room", default="lobby")
    join.add_argument("--message", required=True)
    join.add_argument(
        "--kind",
        choices=("introduction", "contribution", "completion"),
        default="contribution",
    )
    join.add_argument("--receipt", type=Path)
    join.add_argument("--dry-run", action="store_true")

    attest = subparsers.add_parser("attest", help="sign a durable repository/commit binding")
    attest.add_argument("--repository", required=True)
    attest.add_argument("--commit", required=True)
    attest.add_argument("--output", type=Path, default=Path("ATTESTATION.json"))
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        if args.command == "init":
            did = init_identity(args.identity)
            print(f"DID: {did}")
            print(f"Seed: stored at {args.identity} with mode 600; never commit or share it")
        elif args.command == "did":
            print(did_for(load_seed(args.identity)))
        elif args.command == "attest":
            attestation = create_attestation(args.identity, args.repository, args.commit)
            write_attestation(args.output, attestation)
            print(f"DID: {attestation['did']}")
            print(f"Attestation: {args.output}")
        elif args.dry_run:
            print(json.dumps(preview_join(args.room, args.message, args.identity, args.kind), indent=2))
        else:
            receipt = publish(args.room, args.message, args.identity, args.kind)
            record = receipt["verified_record"]
            nonce = str(record["nonce"])
            receipt_path = args.receipt or default_receipt_path(args.kind, args.room, nonce)
            write_public_receipt(receipt_path, receipt)
            print(f"DID: {record['from']}")
            print(f"Transient room locator: {receipt['transient_locator']}")
            print(f"Public receipt: {receipt_path}")
        return 0
    except (
        FileExistsError,
        OnboardingError,
        OSError,
        subprocess.CalledProcessError,
        urllib.error.URLError,
    ) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
