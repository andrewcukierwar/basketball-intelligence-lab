"""Independent RFC 3161 receipts for sealed payloads (vendored from the #44 shadow runtime).

Vendored (#678, read-only copy) from the private #44 runtime file
``box-shadow-44/runtime/src/bil/shadow_receipt.py`` (SHA-256
``4494dfc48a431ee10e5eff03c05627dc56e32eef80e75920f50b686d09f43727``, read 2026-12-15).
The authority profiles -- URLs, certificate pins and issuer constraints -- plus the PEM
trust material are copied verbatim (``tsa_certs/`` package data next to this module).
Only these adaptations are made, none of which change the trust decision:

* ``certs`` defaults to the vendored package data instead of a caller-supplied directory
  (an explicit ``certs`` path is still accepted, e.g. for tests);
* ``openssl`` defaults to ``/opt/homebrew/bin/openssl`` or ``PATH`` lookup;
* :func:`sha256_file` is a local chunked implementation (the private original imported
  it from ``bil.data.pilot_sources``);
* the query/response filenames derive from the payload stem (``forecast.json`` ->
  ``forecast.tsq``/``forecast.tsr``, matching the #44 naming for sealed forecasts).

Original #44 semantics, unchanged: freeTSA is the registered authority; Sectigo and
DigiCert are pinned fallbacks tried in a fixed order only when the previous authority
fails. Verification never trusts an unsigned sidecar to choose the trust anchor: a
receipt is accepted only if it verifies offline against one of the allowlisted,
hash-pinned profiles below. The private #44 runtime, plist and protocol are untouched.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import ssl
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

TSA_URL = "https://freetsa.org/tsr"
CA_SHA256 = "2151b61137ffa86bf664691ba67e7da0b19f98c758e3d228d5d8ebf27e044438"
SIGNER_SHA256 = "8bfb0305bb64e2571ca507552ef3245cb1c2fee8728e0ff8689225081ea13467"
MAX_RECEIPT_BYTES = 64 * 1024
REQUEST_TIMEOUT_SECONDS = 20
PRIMARY = "freetsa"
DEFAULT_CERTS = Path(__file__).parent / "tsa_certs"


class ReceiptError(ValueError):
    """The timestamp authority, signature, imprint or clock could not be verified."""


@dataclass(frozen=True)
class Profile:
    """One allowlisted authority and the offline trust anchor its receipts must chain to.

    FreeTSA pins the exact PEM files of its CA and static leaf. The commercial authorities
    rotate their responder leaves, so they pin the DER SHA-256 fingerprint of a root that
    appears in public root stores, and constrain the issuing timestamping CA and EKU.
    """

    tsa_id: str
    url: str
    ca_file: str
    ca_pin: str
    signer_file: str | None = None
    signer_pin: str | None = None
    issuer_organization: str | None = None
    issuer_name_prefix: str | None = None


PROFILES: tuple[Profile, ...] = (
    Profile(PRIMARY, TSA_URL, "cacert.pem", CA_SHA256, "tsa.crt", SIGNER_SHA256),
    Profile(
        "sectigo",
        "https://timestamp.sectigo.com",
        "usertrust-rsa-ca.pem",
        # USERTrust RSA Certification Authority. Sectigo's ESS signing-certificate attribute
        # names the cross-signed Time Stamping Root R46, so the chain must end here.
        "e793c9b02fd8aa13e21c31228accb08119643b749c898964b1746d46c3d4cbd2",
        issuer_organization="Sectigo Limited",
        issuer_name_prefix="Sectigo Public Time Stamping CA ",
    ),
    Profile(
        "digicert",
        "http://timestamp.digicert.com",
        "digicert-trusted-root-g4.pem",
        # DigiCert Trusted Root G4. Plain HTTP is acceptable: only the imprint leaves the
        # host and the reply is verified offline against this pinned root.
        "552f7bdcf1a7af9e6ce672017f4f12abf77240c78e761ac203d1d9d20ac89988",
        issuer_organization="DigiCert, Inc.",
        issuer_name_prefix="DigiCert Trusted G4 TimeStamping ",
    ),
)


def sha256_file(path: Path) -> str:
    """SHA-256 hex digest of a file's bytes (the RFC 3161 imprint of a sealed payload)."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_openssl(openssl: str | None) -> str:
    if openssl is not None:
        return openssl
    found = shutil.which("openssl", path="/opt/homebrew/bin") or shutil.which("openssl")
    if found is None:
        raise ReceiptError("openssl executable not found (expected OpenSSL >= 3)")
    return found


def _resolve_certs(certs: Path | None) -> Path:
    return DEFAULT_CERTS if certs is None else certs


def _openssl(openssl: str, *args: str, cwd: Path | None = None) -> str:
    return _command(openssl, "ts", *args, cwd=cwd)


def _command(openssl: str, *args: str, cwd: Path | None = None, stdin: str | None = None) -> str:
    result = subprocess.run(
        [openssl, *args],
        capture_output=True,
        cwd=cwd,
        input=stdin,
        text=True,
        timeout=20,
        env={**os.environ, "LC_ALL": "C"},
        check=False,
    )
    if result.returncode:
        raise ReceiptError(f"OpenSSL {args[0]} failed: {result.stderr.strip()}")
    return result.stdout


def _certificates(text: str) -> list[str]:
    return re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", text, re.DOTALL)


def _single_der(path: Path) -> bytes:
    """The DER bytes of a file holding exactly one PEM object, which must be a certificate.

    OpenSSL loads every PEM object in a -CAfile, including TRUSTED CERTIFICATE blocks, so
    a pin over one block must not tolerate any other object in the same file.
    """
    text = path.read_text(encoding="ascii")
    pems = _certificates(text)
    if len(pems) != 1 or text.count("-----BEGIN ") != 1:
        raise ReceiptError(f"{path.name} must hold exactly one certificate")
    return ssl.PEM_cert_to_DER_cert(pems[0])


def _der_sha256(path: Path) -> str:
    return sha256(_single_der(path)).hexdigest()


def _check_pins(profile: Profile, certs: Path) -> None:
    ca = certs / profile.ca_file
    if profile.signer_file is None:
        if _der_sha256(ca) != profile.ca_pin:
            raise ReceiptError(f"{profile.tsa_id} root certificate pin mismatch")
        return
    signer = certs / profile.signer_file
    if sha256_file(ca) != profile.ca_pin or sha256_file(signer) != profile.signer_pin:
        raise ReceiptError("timestamp authority certificate pin mismatch")


def _anchor(profile: Profile, certs: Path, temporary: Path) -> str:
    """The -CAfile argument: FreeTSA's whole pinned file, or a file rebuilt from pinned DER."""
    if profile.signer_file is not None:
        return profile.ca_file
    der = _single_der(certs / profile.ca_file)
    if sha256(der).hexdigest() != profile.ca_pin:
        raise ReceiptError(f"{profile.tsa_id} root certificate pin mismatch")
    anchor = temporary / "anchor.pem"
    anchor.write_text(ssl.DER_cert_to_PEM_cert(der), encoding="ascii")
    return str(anchor)


def _name_field(name: str, field: str) -> list[str]:
    """Values of one attribute in an RFC 2253 name, honoring escaped commas."""
    if "+" in re.sub(r"\\.", "", name):
        raise ReceiptError("multi-valued name attributes are not accepted")
    values = re.findall(rf"(?:^|(?<!\\),){field}=((?:\\.|[^,\\])*)", name)
    return [re.sub(r"\\(.)", r"\1", value) for value in values]


def _check_signer(profile: Profile, signer_pem: str, certs: Path, openssl: str) -> None:
    if profile.signer_file is not None:
        expected = ssl.PEM_cert_to_DER_cert(
            (certs / profile.signer_file).read_text(encoding="ascii")
        )
        if ssl.PEM_cert_to_DER_cert(signer_pem) != expected:
            raise ReceiptError("timestamp signer differs from its certificate pin")
        return
    fields = _command(
        openssl,
        "x509",
        "-noout",
        "-issuer",
        "-subject",
        "-ext",
        "extendedKeyUsage",
        "-nameopt",
        "RFC2253",
        stdin=signer_pem,
    )
    issuer = re.findall(r"^issuer=(.*)$", fields, re.MULTILINE)
    subject = re.findall(r"^subject=(.*)$", fields, re.MULTILINE)
    if len(issuer) != 1 or len(subject) != 1:
        raise ReceiptError(f"{profile.tsa_id} signer has no unique issuer or subject")
    common = _name_field(issuer[0], "CN")
    if (
        _name_field(issuer[0], "O") != [profile.issuer_organization]
        or _name_field(subject[0], "O") != [profile.issuer_organization]
        or len(common) != 1
        or not common[0].startswith(profile.issuer_name_prefix or "\0")
    ):
        raise ReceiptError(f"{profile.tsa_id} signer was not issued by its timestamping CA")
    if not re.search(
        r"^X509v3 Extended Key Usage: critical\n\s+Time Stamping\n", fields, re.MULTILINE
    ):
        raise ReceiptError(f"{profile.tsa_id} signer lacks an exclusive critical timestamping EKU")


def _verify_with(
    profile: Profile, receipt: Path, digest: str, certs: Path, openssl: str
) -> datetime:
    _check_pins(profile, certs)
    if receipt.stat().st_size > MAX_RECEIPT_BYTES:
        raise ReceiptError("timestamp response exceeds its size limit")
    receipt = receipt.resolve()
    with tempfile.TemporaryDirectory(prefix="bil-tsa-") as temporary:
        return _verify_in(profile, receipt, digest, certs, openssl, Path(temporary))


def _verify_in(
    profile: Profile, receipt: Path, digest: str, certs: Path, openssl: str, temporary: Path
) -> datetime:
    # OpenSSL ts tokenizes the -untrusted value as a list of certificate paths.
    # Run in the pinned certificate directory to support workspace paths with spaces.
    # Commercial profiles use the intermediates embedded in the token (requested with
    # -cert); the only trusted certificate is the pinned root passed as -CAfile.
    untrusted = ["-untrusted", profile.signer_file] if profile.signer_file else []
    _openssl(
        openssl,
        "-verify",
        "-digest",
        digest,
        "-in",
        str(receipt),
        "-CAfile",
        _anchor(profile, certs, temporary),
        *untrusted,
        cwd=certs,
    )
    token = temporary / "token.der"
    used = temporary / "signer.pem"
    _openssl(openssl, "-reply", "-in", str(receipt), "-token_out", "-out", str(token))
    # The RFC 3161 verifier above checks the trust chain and imprint. CMS also tells us
    # which exact leaf certificate produced the verified signature.
    certfile = ["-certfile", profile.signer_file] if profile.signer_file else []
    _command(
        openssl,
        "cms",
        "-verify",
        "-binary",
        "-inform",
        "DER",
        "-in",
        str(token),
        *certfile,
        "-noverify",
        "-signer",
        str(used),
        "-out",
        os.devnull,
        cwd=certs,
    )
    signers = _certificates(used.read_text(encoding="ascii"))
    if len(signers) != 1:
        raise ReceiptError("timestamp signer differs from its certificate pin")
    _check_signer(profile, signers[0], certs, openssl)
    fields = _openssl(openssl, "-reply", "-in", str(receipt), "-text")
    if re.findall(r"^Hash Algorithm: (.+)$", fields, re.MULTILINE) != ["sha256"]:
        raise ReceiptError("timestamp uses an unexpected imprint algorithm")
    times = re.findall(r"^Time stamp: (.+) GMT$", fields, re.MULTILINE)
    if len(times) != 1:
        raise ReceiptError("timestamp has no unique signed UTC time")
    for pattern in ("%b %d %H:%M:%S %Y", "%b %d %H:%M:%S.%f %Y"):
        try:
            return datetime.strptime(times[0], pattern).replace(tzinfo=UTC)
        except ValueError:
            continue
    raise ReceiptError("timestamp UTC time is invalid")


def verify_receipt(
    receipt: Path, manifest: Path, certs: Path | None = None, openssl: str | None = None
) -> tuple[datetime, str]:
    """Offline check against each allowlisted profile; return the signed time and TSA id."""
    certs_dir = _resolve_certs(certs)
    openssl_bin = _resolve_openssl(openssl)
    if receipt.stat().st_size > MAX_RECEIPT_BYTES:
        raise ReceiptError("timestamp response exceeds its size limit")
    digest = sha256_file(manifest)
    failures = []
    for profile in PROFILES:
        try:
            return _verify_with(profile, receipt, digest, certs_dir, openssl_bin), profile.tsa_id
        except (OSError, ValueError) as error:
            failures.append(f"{profile.tsa_id}: {error}")
    raise ReceiptError(
        "no pinned timestamp authority verifies this receipt; " + "; ".join(failures)
    )


def verify_timestamp(
    receipt: Path, manifest: Path, certs: Path | None = None, openssl: str | None = None
) -> datetime:
    """Offline check of the pinned trust chain, manifest imprint and signed time."""
    return verify_receipt(receipt, manifest, certs, openssl)[0]


def verify_sealed_receipt(
    sealed_dir: Path, certs: Path | None = None, openssl: str | None = None
) -> tuple[datetime, str]:
    """Verify ``forecast.tsr`` over ``forecast.json`` in a sealed forecast directory."""
    return verify_receipt(sealed_dir / "forecast.tsr", sealed_dir / "forecast.json", certs, openssl)


def _request(url: str, query: bytes) -> bytes:
    request = Request(url, data=query, headers={"Content-Type": "application/timestamp-query"})
    with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        if response.headers.get_content_type() != "application/timestamp-reply":
            raise ReceiptError("unexpected timestamp response type")
        signed: bytes = response.read(MAX_RECEIPT_BYTES + 1)
    if len(signed) > MAX_RECEIPT_BYTES:
        raise ReceiptError("timestamp response exceeds its size limit")
    return signed


def timestamp_with_fallback(
    directory: Path,
    manifest: Path,
    certs: Path | None = None,
    openssl: str | None = None,
    fetch: Callable[[str, bytes], bytes] = _request,
) -> tuple[datetime, str, list[dict[str, Any]]]:
    """Send only the manifest's SHA-256 imprint to each authority in order until one verifies.

    Any transport error, wrong content type, oversized reply, RFC 3161 rejection or failed
    offline verification moves on to the next allowlisted authority. If every authority
    fails, raise without leaving a receipt behind. ``certs=None`` uses the vendored
    package-data trust material; ``openssl=None`` resolves the system OpenSSL >= 3.
    """
    certs_dir = _resolve_certs(certs)
    openssl_bin = _resolve_openssl(openssl)
    query, receipt = directory / f"{manifest.stem}.tsq", directory / f"{manifest.stem}.tsr"
    _openssl(openssl_bin, "-query", "-data", str(manifest), "-sha256", "-cert", "-out", str(query))
    digest = sha256_file(manifest)
    attempts: list[dict[str, Any]] = []
    for profile in PROFILES:
        try:
            _check_pins(profile, certs_dir)
            receipt.write_bytes(fetch(profile.url, query.read_bytes()))
            at = _verify_with(profile, receipt, digest, certs_dir, openssl_bin)
        except Exception as error:  # every failure is a failover trigger
            receipt.unlink(missing_ok=True)
            attempts.append({"tsa_id": profile.tsa_id, "ok": False, "reason": str(error)[:500]})
            continue
        attempts.append({"tsa_id": profile.tsa_id, "ok": True})
        return at, profile.tsa_id, attempts
    raise ReceiptError(
        "every pinned timestamp authority failed: "
        + "; ".join(f"{a['tsa_id']}: {a['reason']}" for a in attempts)
    )


def timestamp_sealed_forecast(
    sealed_dir: Path,
    certs: Path | None = None,
    openssl: str | None = None,
    fetch: Callable[[str, bytes], bytes] = _request,
) -> tuple[datetime, str, list[dict[str, Any]]]:
    """Timestamp ``forecast.json`` inside a sealed forecast directory (``forecast.tsr``)."""
    return timestamp_with_fallback(sealed_dir, sealed_dir / "forecast.json", certs, openssl, fetch)


def timestamp(
    directory: Path,
    manifest: Path,
    certs: Path | None = None,
    openssl: str | None = None,
    fetch: Callable[[str, bytes], bytes] = _request,
) -> datetime:
    """Timestamp with fallback and return only the verified signed time."""
    return timestamp_with_fallback(directory, manifest, certs, openssl, fetch)[0]
