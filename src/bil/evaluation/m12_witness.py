"""Offline #540 witness process. Only for synthetic rehearsal under one temporary root.

The witness takes bytes and a slot, never a clock from the forecaster. A separate
reader trusts the public key supplied at setup, not anything inside the receipt.
A same-host simulation cannot attest to the host clock or operator independence.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any


def encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value: bytes) -> str:
    return sha256(value).hexdigest()


def _openssl(*args: str, data: bytes = b"") -> bytes:
    return subprocess.run(
        ["openssl", *args], input=data, capture_output=True, check=True, timeout=10
    ).stdout


def initialize(root: Path) -> bytes:
    """One fresh offline authority per rehearsal. Retain the returned key with the grader."""
    root.mkdir(mode=0o700)
    key = root / "fixture.pem"
    _openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", str(key))
    return _openssl("pkey", "-in", str(key), "-pubout")


def _accept(root: Path, slot: str, payload: bytes) -> bytes:
    """First complete signed bundle wins. A retry returns precisely the original bytes."""
    if not re.fullmatch(r"denominator|002[0-9]{7}", slot):
        raise ValueError("invalid rehearsal slot")
    target = root / slot
    if not target.exists():
        # Compute the commitment before recording first observation. Start over
        # with a new clock if interrupted before the atomic commit.
        commitment = digest(payload)
        record = {"slot": slot, "sha256": commitment, "seen": datetime.now(UTC).isoformat()}
        signature = _openssl(
            "dgst", "-sha256", "-sign", str(root / "fixture.pem"), data=encode(record)
        )
        envelope = encode(
            {"receipt": record, "signature": signature.hex(), "payload": payload.decode()}
        )
        with TemporaryDirectory(dir=root) as work:
            stage = Path(work) / "pending"
            with stage.open("xb") as stream:
                stream.write(envelope)
                stream.flush()
                os.fsync(stream.fileno())
            stage.chmod(0o400)
            try:
                os.link(stage, target)
            except FileExistsError:
                pass  # Another submission won. Compare it below.
            fd = os.open(root, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    stored = target.read_bytes()
    if json.loads(stored)["payload"].encode() != payload:
        raise ValueError("conflicting submission for sealed slot")
    return stored


def submit(root: Path, slot: str, payload: bytes) -> bytes:
    """Simulate an independent service restart on every request."""
    result = subprocess.run(
        [sys.executable, "-m", "bil.evaluation.m12_witness", str(root), slot],
        input=payload,
        capture_output=True,
        timeout=15,
    )
    if result.returncode:
        raise ValueError("witness refused submission")
    return result.stdout


def open_receipt(public: bytes, slot: str, raw: bytes) -> tuple[datetime, dict[str, Any]]:
    """Verify without the writer, its private key or its storage."""
    try:
        envelope = json.loads(raw)
        record = envelope["receipt"]
        payload = envelope["payload"].encode()
        if (
            set(envelope) != {"receipt", "signature", "payload"}
            or set(record) != {"slot", "sha256", "seen"}
            or encode(envelope) != raw
            or record["slot"] != slot
            or record["sha256"] != digest(payload)
            or not re.fullmatch("[0-9a-f]+", envelope["signature"])
        ):
            raise ValueError("invalid commitment")
        with TemporaryDirectory() as work:
            key, sig = Path(work) / "key", Path(work) / "sig"
            key.write_bytes(public)
            sig.write_bytes(bytes.fromhex(envelope["signature"]))
            _openssl(
                "dgst", "-sha256", "-verify", str(key), "-signature", str(sig), data=encode(record)
            )
        seen = datetime.fromisoformat(record["seen"])
        body = json.loads(payload)
        if seen.utcoffset() is None or not isinstance(body, dict) or encode(body) != payload:
            raise ValueError("malformed receipt")
        return seen, body
    except (
        KeyError,
        ValueError,
        AttributeError,
        TypeError,
        OverflowError,
        RecursionError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        raise ValueError("unverifiable receipt") from exc


def recover(root: Path, public: bytes, slot: str) -> bytes:
    """After a caller restart, recover the first signed bytes without regeneration."""
    if not re.fullmatch(r"denominator|002[0-9]{7}", slot):
        raise ValueError("invalid rehearsal slot")
    raw = (root / slot).read_bytes()
    open_receipt(public, slot, raw)
    return raw


if __name__ == "__main__":
    sys.stdout.buffer.write(_accept(Path(sys.argv[1]), sys.argv[2], sys.stdin.buffer.read()))
