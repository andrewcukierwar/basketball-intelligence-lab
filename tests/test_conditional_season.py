"""ADR-0044 conditional-research opt-in for the 2025–26 V3-event pipeline (#133)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_rapm_rows import COMMIT, _pilot

from bil.data import pilot, pilot_sources
from bil.data.pilot_check import check_build
from bil.data.rapm_rows import build_rows

ARCHIVE_2025 = {
    "nbastatsv3_2025.tar.xz": (
        "790a01ea3f0b2f8335d96bd687e21501551fc8cdea3ada83457ee3208a940671",
        8_967_164,
    ),
    "nbastatsv3_po_2025.tar.xz": (
        "22f8479396ee7c5cd5a286f884eab4f9020d145e49cdfd7499d8abad5e70852c",
        614_224,
    ),
    "cdnnba_2025.tar.xz": (
        "a5d1bed30778430816b755676649cb2e3690ea62df5d96f4d9d6e9a8b8839339",
        19_290_552,
    ),
    "cdnnba_po_2025.tar.xz": (
        "3a633c7f53f7012b49836e0687a29eaabaca570bafef45b08bab94a6e0828f0a",
        919_392,
    ),
    "shotdetail_2025.tar.xz": (
        "dcb6c29edda8463132ab62f63118b5cee80d751bcbee9ad98fa38ebe12e6d33c",
        2_825_192,
    ),
    "shotdetail_po_2025.tar.xz": (
        "3c7cf568af492ff3fa7c348d8de82ac8cff74bd37f1040c0daedc073ed5ede34",
        191_764,
    ),
}


def test_2025_refused_without_opt_in() -> None:
    with pytest.raises(ValueError, match="confirmatory holdout"):
        pilot_sources.pinned_season(2025)
    with pytest.raises(ValueError, match="confirmatory holdout"):
        pilot_sources.season_sources(2025)
    assert pilot_sources.SEASONS[-1] == 2024


def test_2025_accepted_with_opt_in_and_other_years_still_refused() -> None:
    assert pilot_sources.pinned_season(2025, conditional=True) == 2025
    for year in (2026, 2030):
        with pytest.raises(ValueError, match="confirmatory holdout"):
            pilot_sources.pinned_season(year, conditional=True)
    with pytest.raises(ValueError, match="No pinned"):
        pilot_sources.pinned_season(2000, conditional=True)


def test_conditional_sources_are_v3_only_and_pinned() -> None:
    sources = pilot_sources.season_sources(2025, conditional=True)
    by_name = {s.name: s for s in sources}
    archives = {n: (s.sha256, s.size_bytes) for n, s in by_name.items() if "tar.xz" in n}
    assert archives == ARCHIVE_2025
    assert not any(
        n.startswith(("nbastats_", "nbastats_po", "datanba", "pbpstats")) for n in by_name
    )
    team = by_name["team_game_logs.parquet"]
    assert team.uri.endswith("/team_game_logs/season=2026/data.parquet")
    assert team.sha256 == "78cb539ad03d9facac58837f0d1938e734fcd62b35d6e5f86206a570c645b2e3"
    assert by_name["player_game_logs.parquet"].size_bytes == 1_673_418
    assert pilot_sources.has_livedata(2025, conditional=True)
    assert not pilot_sources.has_datanba(2025, conditional=True)
    evidence = [s.name for s in pilot_sources.season_evidence_sources(2025, conditional=True)]
    assert evidence == ["cdnnba_2025.tar.xz", "cdnnba_po_2025.tar.xz"]


def test_existing_seasons_are_unchanged_by_the_opt_in() -> None:
    for year in (2022, 2024):
        sources = pilot_sources.season_sources(year)
        assert pilot_sources.season_sources(year, conditional=True) == sources
        pins = pilot_sources._ARCHIVE_PINS[year]
        feeds = ("nbastats", "nbastatsv3", "shotdetail", "cdnnba", "datanba")
        expected = [f"{stem}_{year}.tar.xz" for feed in feeds for stem in (feed, f"{feed}_po")]
        assert [s.name for s in sources[:10]] == expected
        for source in sources[:10]:
            stem = source.name.removesuffix(f"_{year}.tar.xz")
            assert (source.sha256, source.size_bytes) == pins[stem]
        assert not pilot_sources.is_conditional(year, True)


def test_conditional_season_refuses_v2_event_source(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no V2 events"):
        next(
            pilot._season_games(
                None,  # type: ignore[arg-type]
                tmp_path,
                {},
                set(),
                tmp_path,
                "0" * 64,
                "now",
                2025,
                event_source="v2",
                conditional=True,
            )
        )


def test_snapshot_marker_must_match_the_opt_in(tmp_path: Path) -> None:
    target = tmp_path / "snapshot"
    target.mkdir()
    record = {
        "schema_version": 1,
        "season_start_year": 2025,
        "attribution": pilot_sources.ATTRIBUTION,
        "terms": pilot_sources.NBA_TERMS,
        "artifacts": [],
    }
    (target / "snapshot.json").write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError, match="holdout"):
        pilot_sources.load_snapshot(target)
    with pytest.raises(ValueError, match="marker"):
        pilot_sources.load_snapshot(target, conditional=True)


def _conditional_pilot(tmp_path: Path, marked: bool) -> tuple[Path, str]:
    def mutate(data: dict[str, object]) -> None:
        data["season_start_year"] = 2025

    pilot_dir, _ = _pilot(tmp_path, mutate, season=2025)
    manifest_path = pilot_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if marked:
        manifest["conditional_research"] = "ADR-0044"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return pilot_dir, pilot_sources.sha256_file(manifest_path)


def test_rapm_rows_refuse_2025_without_opt_in(tmp_path: Path) -> None:
    pilot_dir, pin = _conditional_pilot(tmp_path, marked=True)
    with pytest.raises(ValueError, match="holdout"):
        build_rows(pilot_dir, tmp_path / "out", COMMIT, pin)
    assert not (tmp_path / "out").exists()


def test_rapm_rows_require_a_marked_pilot_manifest(tmp_path: Path) -> None:
    pilot_dir, pin = _conditional_pilot(tmp_path, marked=False)
    with pytest.raises(ValueError, match="marker"):
        build_rows(pilot_dir, tmp_path / "out", COMMIT, pin, conditional=True)


def test_rapm_rows_record_the_conditional_marker(tmp_path: Path) -> None:
    pilot_dir, pin = _conditional_pilot(tmp_path, marked=True)
    manifest = build_rows(pilot_dir, tmp_path / "out", COMMIT, pin, conditional=True)
    assert manifest["conditional_research"] == "ADR-0044"
    assert manifest["season_start_year"] == 2025


def test_check_build_refuses_2025_without_opt_in(tmp_path: Path) -> None:
    pilot_dir, _ = _conditional_pilot(tmp_path, marked=True)
    with pytest.raises(ValueError, match="holdout"):
        check_build(pilot_dir, tmp_path)
