"""Leak and provenance tests for the archived-PIPM capture script (ADR-0054, #333)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import capture_pipm_archive as pipm  # noqa: E402
from lebron_capture_common import sha256_hex  # noqa: E402


def test_csv_schema_emits_headers_and_season_counts_only() -> None:
    raw = (
        b"Player,Season,Team,GP,MP,O-PIPM,D-PIPM,PIPM,Wins Added\n"
        b"A Player,2017-18,GSW,79,2600,7.77,-1.23,6.54,15.43\n"
        b"B Player,2016-17,SAS,74,2474,3.21,0.12,3.33,9.87\n"
    )
    result = pipm.github.schema(raw)
    assert result["rows"] == 2
    assert result["columns"][5:8] == ["O-PIPM", "D-PIPM", "PIPM"]
    assert result["rows_by_season"] == {"2016-17": 1, "2017-18": 1}
    dumped = json.dumps(result)
    for value in ("7.77", "6.54", "15.43", "A Player", "GSW"):
        assert value not in dumped


def test_html_schema_emits_no_cell_values() -> None:
    rows = "".join(f"<tr><td>P{i}</td><td>{i}.25</td></tr>" for i in range(5))
    raw = f"<html><table><tr><th>Player</th><th>PIPM</th></tr>{rows}</table></html>".encode()
    result = pipm.wayback.schema(raw)
    assert result["tables"] == [{"rows": 5, "columns": ["Player", "PIPM"], "rows_by_season": {}}]
    assert "P3" not in json.dumps(result) and "3.25" not in json.dumps(result)


def test_verified_receipt_requires_matching_bytes(tmp_path: Path) -> None:
    (tmp_path / "a.html").write_bytes(b"stored")
    receipt = tmp_path / "a.receipt.json"
    receipt.write_text(json.dumps({"file": "a.html", "sha256": sha256_hex(b"stored")}))
    assert pipm.verified(receipt, tmp_path) is not None
    (tmp_path / "a.html").write_bytes(b"tampered")
    assert pipm.verified(receipt, tmp_path) is None
    assert pipm.verified(tmp_path / "missing.receipt.json", tmp_path) is None


def test_sources_are_archives_or_github_copies_only() -> None:
    # The live BBall Index site is never requested: Wayback URLs go through the archive's CDX.
    for _, url, match in pipm.WAYBACK_PAGES:
        assert not url.startswith(("http:", "https:")) and "/api/" not in url
        assert match in ("exact", "prefix")


def test_redirected_snapshot_is_not_stored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pipm, "WAYBACK_PAGES", (("page", "example.org/pipm/", "exact"),))
    monkeypatch.setattr(pipm.wayback, "DELAY_SECONDS", 0)
    monkeypatch.setattr(
        pipm,
        "wayback_snapshots",
        lambda url, match: [("20250218102550", "D", "http://example.org/pipm/")],
    )
    moved = "https://web.archive.org/web/20250302095523id_/http://example.org/pipm/"
    monkeypatch.setattr(pipm.wayback, "fetch", lambda url: (b"<html></html>", moved))
    unavailable: list[str] = []
    assert pipm.capture_wayback(tmp_path, unavailable) == []
    assert unavailable and unavailable[0].startswith("redirected")
    assert not list(tmp_path.rglob("*.html"))


def test_verified_rejects_redirected_or_corrupt_receipts(tmp_path: Path) -> None:
    (tmp_path / "a.html").write_bytes(b"x")
    receipt = tmp_path / "a.receipt.json"
    fields = {"file": "a.html", "sha256": sha256_hex(b"x"), "source_url": "s", "final_url": "f"}
    receipt.write_text(json.dumps(fields))
    assert pipm.verified(receipt, tmp_path) is None
    receipt.write_text("{not json")
    assert pipm.verified(receipt, tmp_path) is None
