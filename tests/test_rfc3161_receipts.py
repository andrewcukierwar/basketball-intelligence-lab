"""Synthetic tests for vendored RFC 3161 receipts (#678): verbatim profiles, pinned
fallback on forced primary failure (mocked network), pin-mismatch rejection. No real
network and no private data: tokens are issued by an in-test local TSA."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from bil.evaluation import rfc3161_receipts
from bil.evaluation.rfc3161_receipts import (
    CA_SHA256,
    MAX_RECEIPT_BYTES,
    PRIMARY,
    PROFILES,
    SIGNER_SHA256,
    Profile,
    ReceiptError,
)

OPENSSL = shutil.which("openssl", path="/opt/homebrew/bin") or shutil.which("openssl")


def _openssl_ts_capable() -> bool:
    if OPENSSL is None:
        return False
    version = subprocess.run([OPENSSL, "version"], capture_output=True, text=True).stdout
    return version.startswith("OpenSSL") and not version.startswith(("OpenSSL 0", "OpenSSL 1"))


needs_openssl = pytest.mark.skipif(not _openssl_ts_capable(), reason="needs OpenSSL >= 3")


def test_profiles_are_copied_verbatim_from_shadow_receipt() -> None:
    assert PRIMARY == "freetsa"
    assert [p.tsa_id for p in PROFILES] == ["freetsa", "sectigo", "digicert"]
    freetsa, sectigo, digicert = PROFILES
    assert freetsa.url == "https://freetsa.org/tsr"
    assert freetsa.ca_file == "cacert.pem" and freetsa.signer_file == "tsa.crt"
    assert (
        freetsa.ca_pin
        == CA_SHA256
        == "2151b61137ffa86bf664691ba67e7da0b19f98c758e3d228d5d8ebf27e044438"
    )
    assert (
        freetsa.signer_pin
        == SIGNER_SHA256
        == "8bfb0305bb64e2571ca507552ef3245cb1c2fee8728e0ff8689225081ea13467"
    )
    assert sectigo.url == "https://timestamp.sectigo.com"
    assert sectigo.ca_file == "usertrust-rsa-ca.pem"
    assert sectigo.ca_pin == "e793c9b02fd8aa13e21c31228accb08119643b749c898964b1746d46c3d4cbd2"
    assert sectigo.issuer_organization == "Sectigo Limited"
    assert sectigo.issuer_name_prefix == "Sectigo Public Time Stamping CA "
    assert sectigo.signer_file is None and sectigo.signer_pin is None
    assert digicert.url == "http://timestamp.digicert.com"
    assert digicert.ca_file == "digicert-trusted-root-g4.pem"
    assert digicert.ca_pin == "552f7bdcf1a7af9e6ce672017f4f12abf77240c78e761ac203d1d9d20ac89988"
    assert digicert.issuer_organization == "DigiCert, Inc."
    assert digicert.issuer_name_prefix == "DigiCert Trusted G4 TimeStamping "


def test_vendored_trust_material_matches_every_pin() -> None:
    for profile in PROFILES:
        rfc3161_receipts._check_pins(profile, rfc3161_receipts.DEFAULT_CERTS)
    assert (
        hashlib.sha256((rfc3161_receipts.DEFAULT_CERTS / "cacert.pem").read_bytes()).hexdigest()
        == CA_SHA256
    )


def test_root_pin_mismatch_is_rejected(tmp_path: Path) -> None:
    certs = tmp_path / "certs"
    shutil.copytree(rfc3161_receipts.DEFAULT_CERTS, certs)
    shutil.copy(certs / "digicert-trusted-root-g4.pem", certs / "usertrust-rsa-ca.pem")
    with pytest.raises(ReceiptError, match="sectigo root certificate pin mismatch"):
        rfc3161_receipts._check_pins(PROFILES[1], certs)


def _local_tsa(home: Path, data: Path) -> tuple[Path, Path]:
    """An unpinned self-signed TSA issuing a token over ``data``; returns (reply, ca)."""
    assert OPENSSL is not None
    home.mkdir(parents=True, exist_ok=True)
    config = home / "tsa.cnf"
    config.write_text(
        "[ req ]\ndistinguished_name = dn\n[ dn ]\n"
        "[ ca_ext ]\nbasicConstraints = critical,CA:true\nkeyUsage = critical,keyCertSign\n"
        "[ tsa_ext ]\nbasicConstraints = CA:false\nextendedKeyUsage = critical,timeStamping\n"
        "[ tsa ]\ndefault_tsa = tsa1\n[ tsa1 ]\n"
        f"serial = {home / 'serial'}\nsigner_cert = {home / 'leaf.pem'}\n"
        f"signer_key = {home / 'leaf.key'}\ncerts = {home / 'leaf.pem'}\n"
        "signer_digest = sha256\ndefault_policy = 1.2.3.4.1\n"
        "digests = sha1, sha256, sha512\ness_cert_id_alg = sha256\n"
        "ess_cert_id_chain = no\naccuracy = secs:1\n",
        encoding="ascii",
    )
    (home / "serial").write_text("01\n", encoding="ascii")

    def run(*args: str) -> None:
        subprocess.run([OPENSSL, *args], check=True, capture_output=True, cwd=home)

    run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem",
        "-subj", "/O=Unpinned/CN=Unpinned Root", "-days", "30", "-config", str(config),
        "-extensions", "ca_ext")  # fmt: skip
    run("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "leaf.key", "-out", "leaf.csr",
        "-subj", "/O=Unpinned/CN=Unpinned Timestamp Leaf", "-config", str(config))  # fmt: skip
    run("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-out",
        "leaf.pem", "-days", "30", "-extfile", str(config), "-extensions", "tsa_ext",
        "-set_serial", "2")  # fmt: skip
    run("ts", "-query", "-data", str(data), "-sha256", "-cert", "-out", "q.tsq")
    run("ts", "-reply", "-config", str(config), "-section", "tsa1", "-queryfile", "q.tsq",
        "-out", "r.tsr")  # fmt: skip
    return home / "r.tsr", home / "ca.pem"


def _local_profile(certs: Path, tsa_id: str, url: str, ca: Path) -> Profile:
    shutil.copy(ca, certs / "local-ca.pem")
    return Profile(
        tsa_id,
        url,
        "local-ca.pem",
        rfc3161_receipts._der_sha256(certs / "local-ca.pem"),
        issuer_organization="Unpinned",
        issuer_name_prefix="Unpinned Root",
    )


def _fetcher(responses: dict[str, Any]) -> Any:
    calls: list[str] = []

    def fetch(url: str, _query: bytes) -> bytes:
        calls.append(url)
        outcome = responses[url]
        if isinstance(outcome, BaseException):
            raise outcome
        return bytes(outcome)

    fetch.calls = calls  # type: ignore[attr-defined]
    return fetch


@needs_openssl
def test_forced_primary_failure_falls_back_in_fixed_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert OPENSSL is not None
    stage = tmp_path / "stage"
    stage.mkdir()
    manifest = stage / "forecast.json"
    manifest.write_text('{"synthetic": true}\n', encoding="utf-8")
    token, ca = _local_tsa(tmp_path / "tsa", manifest)
    certs = tmp_path / "certs"
    certs.mkdir()
    primary = _local_profile(certs, "local-primary", "http://primary.invalid/tsr", ca)
    fallback = _local_profile(certs, "local-fallback", "http://fallback.invalid/tsr", ca)
    monkeypatch.setattr(rfc3161_receipts, "PROFILES", (primary, fallback))
    fetch = _fetcher(
        {
            "http://primary.invalid/tsr": TimeoutError("timed out"),
            "http://fallback.invalid/tsr": token.read_bytes(),
        }
    )
    signed, tsa_id, attempts = rfc3161_receipts.timestamp_with_fallback(
        stage, manifest, certs, OPENSSL, fetch
    )
    assert tsa_id == "local-fallback"
    assert [a["tsa_id"] for a in attempts] == ["local-primary", "local-fallback"]
    assert attempts[0]["ok"] is False and attempts[1]["ok"] is True
    assert fetch.calls == ["http://primary.invalid/tsr", "http://fallback.invalid/tsr"]
    assert (stage / "forecast.tsr").read_bytes() == token.read_bytes()
    assert isinstance(signed, datetime) and signed.tzinfo is UTC


@needs_openssl
def test_all_authorities_down_fails_closed_without_a_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert OPENSSL is not None
    stage = tmp_path / "stage"
    stage.mkdir()
    manifest = stage / "forecast.json"
    manifest.write_text("{}", encoding="utf-8")
    token, ca = _local_tsa(tmp_path / "tsa", manifest)
    certs = tmp_path / "certs"
    certs.mkdir()
    only = _local_profile(certs, "local-only", "http://only.invalid/tsr", ca)
    monkeypatch.setattr(rfc3161_receipts, "PROFILES", (only,))
    fetch = _fetcher({"http://only.invalid/tsr": TimeoutError("down")})
    with pytest.raises(ReceiptError, match="every pinned timestamp authority failed"):
        rfc3161_receipts.timestamp_with_fallback(stage, manifest, certs, OPENSSL, fetch)
    assert not (stage / "forecast.tsr").exists()


@needs_openssl
def test_wrong_digest_and_unsigned_sidecar_are_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert OPENSSL is not None
    manifest = tmp_path / "forecast.json"
    manifest.write_text("signed\n", encoding="utf-8")
    token, ca = _local_tsa(tmp_path / "tsa", manifest)
    certs = tmp_path / "certs"
    certs.mkdir()
    only = _local_profile(certs, "local-only", "http://only.invalid/tsr", ca)
    monkeypatch.setattr(rfc3161_receipts, "PROFILES", (only,))
    other = tmp_path / "other.json"
    other.write_text("other\n", encoding="utf-8")
    with pytest.raises(ReceiptError, match="no pinned timestamp authority"):
        rfc3161_receipts.verify_receipt(token, other, certs, OPENSSL)
    garbage = tmp_path / "garbage.tsr"
    garbage.write_bytes(b"not a timestamp reply")
    with pytest.raises(ReceiptError, match="no pinned timestamp authority"):
        rfc3161_receipts.verify_receipt(garbage, manifest, certs, OPENSSL)


@needs_openssl
def test_oversized_receipt_fails_closed(tmp_path: Path) -> None:
    assert OPENSSL is not None
    big = tmp_path / "big.tsr"
    big.write_bytes(b"\0" * (MAX_RECEIPT_BYTES + 1))
    manifest = tmp_path / "forecast.json"
    manifest.write_text("{}", encoding="utf-8")
    with pytest.raises(ReceiptError, match="size limit"):
        rfc3161_receipts.verify_receipt(big, manifest, None, OPENSSL)
