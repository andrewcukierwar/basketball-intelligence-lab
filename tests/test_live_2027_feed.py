"""Synthetic tests for the #675 live feed rebuild wrapper (no real data)."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import numpy as np
import pytest

from bil.data import live_2027_feed as feed
from bil.data.pilot_sources import sha256_file


def _write_parquet(path: Path, columns: list[tuple[str, str]], rows: list[tuple[Any, ...]]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect() as conn:
        cols = ", ".join(f'"{name}" {dtype}' for name, dtype in columns)
        conn.execute(f"CREATE TABLE t ({cols})")
        if rows:
            placeholders = ", ".join("?" for _ in columns)
            conn.executemany(f"INSERT INTO t VALUES ({placeholders})", rows)
        conn.execute(f"COPY t TO '{path}' (FORMAT PARQUET)")
    return sha256_file(path)


def test_assert_crosswalk_exact_passes_with_non_admitted_games() -> None:
    counts = feed.assert_crosswalk_exact(
        ["exact", "exact"],
        [("exact", True), ("team_identity_conflict", False)],
    )
    assert counts["player_status_counts"] == {"exact": 2}
    assert counts["admitted_game_status_counts"] == {"exact": 1}
    assert counts["non_admitted_game_rows"] == 1


def test_assert_crosswalk_exact_rejects_empty_players() -> None:
    with pytest.raises(feed.LiveFeedError, match="empty"):
        feed.assert_crosswalk_exact([], [("exact", True)])


def test_assert_crosswalk_exact_rejects_bad_player_status() -> None:
    with pytest.raises(feed.LiveFeedError, match="non-admitted"):
        feed.assert_crosswalk_exact(["exact", "ambiguous"], [("exact", True)])


def test_assert_crosswalk_exact_rejects_admitted_non_exact_game() -> None:
    with pytest.raises(feed.LiveFeedError, match="non-exact"):
        feed.assert_crosswalk_exact(["exact"], [("score_conflict", True)])


def test_capture_date_stamp_prefers_captured_utc(tmp_path: Path) -> None:
    manifest_path = tmp_path / "captures" / "postgame_github" / "whatever" / "manifest.json"
    stamp = feed.capture_date_stamp(manifest_path, {"captured_utc": "2026-12-14T08:30:05Z"})
    assert stamp == "2026-12-14"


def test_capture_date_stamp_falls_back_to_dir_name(tmp_path: Path) -> None:
    manifest_path = tmp_path / "20261202T032146Z" / "manifest.json"
    assert feed.capture_date_stamp(manifest_path, {}) == "2026-12-02"


def test_capture_date_stamp_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(feed.LiveFeedError, match="cannot derive"):
        feed.capture_date_stamp(tmp_path / "nope" / "manifest.json", {})


def test_output_guard_refuses_code_tree_but_allows_data(tmp_path: Path) -> None:
    assert feed._ensure_output_allowed(tmp_path / "out").is_absolute()
    with pytest.raises(feed.LiveFeedError, match="code tree"):
        feed._ensure_output_allowed(feed.REPO_ROOT / "src" / "out")
    allowed = feed._ensure_output_allowed(feed.REPO_ROOT / "data" / "processed" / "out")
    assert allowed == (feed.REPO_ROOT / "data" / "processed" / "out").resolve()


def _fake_crosswalk_builder(
    player_statuses: list[str],
    calls: list[str],
    *,
    manifest_player_counts: dict[str, int] | None = None,
    manifest_game_counts: dict[str, int] | None = None,
):
    def build(store: Path, output_dir: Path, *, manifest_path: Path | None = None) -> dict:
        calls.append("crosswalk")
        player_sha = _write_parquet(
            output_dir / "player_crosswalk.parquet",
            [("match_status", "VARCHAR")],
            [(s,) for s in player_statuses],
        )
        game_rows = (
            [("exact", True), ("team_identity_conflict", False)]
            if "exact" in player_statuses
            else [("exact", True)]
        )
        game_sha = _write_parquet(
            output_dir / "game_crosswalk.parquet",
            [("match_status", "VARCHAR"), ("admitted", "BOOLEAN")],
            game_rows,
        )
        team_sha = _write_parquet(
            output_dir / "team_game_logs.parquet",
            [("game_id", "VARCHAR")],
            [("0022600001",)],
        )
        from collections import Counter

        return {
            "player_reconciliation": {
                "status_counts": manifest_player_counts
                if manifest_player_counts is not None
                else dict(sorted(Counter(player_statuses).items()))
            },
            "game_reconciliation": {
                "admitted_games": 1,
                "status_counts": manifest_game_counts
                if manifest_game_counts is not None
                else dict(sorted(Counter(status for status, _ in game_rows).items())),
            },
            "clocks": {"max_game_date": "2026-12-10", "min_game_date": "2026-10-20"},
            "outputs": {
                "player_crosswalk.parquet": {"sha256": player_sha, "rows": len(player_statuses)},
                "game_crosswalk.parquet": {"sha256": game_sha, "rows": 2},
                "team_game_logs.parquet": {"sha256": team_sha, "rows": 1},
            },
        }

    return build


def _fake_reconciled_builder(calls: list[str]):
    def build(
        store: Path,
        crosswalk_dir: Path,
        output_dir: Path,
        *,
        manifest_path: Path | None = None,
    ) -> dict:
        calls.append("reconciled")
        rows_sha = _write_parquet(
            output_dir / "model_row_2026_27_reconciled.parquet",
            [("game_id", "VARCHAR")],
            [("0022600001",), ("0022600002",)],
        )
        recon_sha = _write_parquet(
            output_dir / "game_reconciliation_reconciled.parquet",
            [("game_id", "VARCHAR")],
            [("0022600001",), ("0022600002",)],
        )
        return {
            "reconciliation": {
                "feed_games": 3,
                "accepted_games": 2,
                "quarantined_games": 1,
            },
            "outputs": {
                "model_row_2026_27_reconciled.parquet": {"sha256": rows_sha, "rows": 2},
                "game_reconciliation_reconciled.parquet": {"sha256": recon_sha, "rows": 2},
            },
        }

    return build


def _fake_load(_reconciled_dir: Path) -> SimpleNamespace:
    return SimpleNamespace(
        season=2026,
        data={
            "game_id": np.array(["0022600001", "0022600002", "0022600002"]),
            "game_date": np.array(
                ["2026-12-09", "2026-12-10", "2026-12-10"], dtype="datetime64[D]"
            ),
            "model_points": np.array([2.0, 0.0, 3.0]),
        },
    )


def _store_manifest(tmp_path: Path) -> Path:
    manifest_path = (
        tmp_path / "store" / "captures" / "postgame_github" / "20261214T083005Z" / "manifest.json"
    )
    manifest_path.parent.mkdir(parents=True)
    manifest_path.write_text(
        json.dumps({"captured_utc": "2026-12-14T08:30:05Z", "entries": []}), encoding="utf-8"
    )
    return manifest_path


def test_build_live_feed_end_to_end_synthetic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(feed, "build_espn_box_crosswalk", _fake_crosswalk_builder(["exact"], calls))
    monkeypatch.setattr(feed, "build_reconciled_2027_silver", _fake_reconciled_builder(calls))
    monkeypatch.setattr(feed, "load_reconciled_2027_season_load", _fake_load)
    manifest_path = _store_manifest(tmp_path)
    output_dir = tmp_path / "live-feed-v1" / "2026-12-14"

    receipt = feed.build_live_feed(tmp_path / "store", output_dir, manifest_path=manifest_path)

    assert calls == ["crosswalk", "reconciled"]
    assert receipt["capture_date_stamp"] == "2026-12-14"
    assert receipt["capture_manifest_sha256"] == sha256_file(manifest_path)
    assert receipt["game_counts"]["accepted_games"] == 2
    assert receipt["game_counts"]["quarantined_games"] == 1
    assert receipt["season_load_check"] == {
        "season": 2026,
        "games": 2,
        "rows": 3,
        "max_game_date": "2026-12-10",
    }
    assert receipt["max_game_date"] == "2026-12-10"
    assert receipt["crosswalk_assert"]["non_admitted_game_rows"] == 1
    # Every listed output hash is present and matches the file on disk.
    for rel, entry in receipt["outputs"].items():
        assert entry["sha256"] == sha256_file(output_dir / rel)
    on_disk = json.loads((output_dir / "receipt.json").read_text(encoding="utf-8"))
    assert on_disk["capture_manifest_sha256"] == receipt["capture_manifest_sha256"]


def test_build_live_feed_fails_closed_before_reconciled_on_bad_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        feed,
        "build_espn_box_crosswalk",
        _fake_crosswalk_builder(["exact", "ambiguous"], calls),
    )
    monkeypatch.setattr(feed, "build_reconciled_2027_silver", _fake_reconciled_builder(calls))
    monkeypatch.setattr(feed, "load_reconciled_2027_season_load", _fake_load)
    manifest_path = _store_manifest(tmp_path)
    output_dir = tmp_path / "live-feed-v1" / "2026-12-14"

    with pytest.raises(feed.LiveFeedError, match="non-admitted"):
        feed.build_live_feed(tmp_path / "store", output_dir, manifest_path=manifest_path)
    assert calls == ["crosswalk"]  # reconciled builder never ran
    assert not (output_dir / "receipt.json").exists()


def test_build_live_feed_refuses_existing_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(feed, "build_espn_box_crosswalk", _fake_crosswalk_builder(["exact"], calls))
    manifest_path = _store_manifest(tmp_path)
    output_dir = tmp_path / "live-feed-v1" / "2026-12-14"
    output_dir.mkdir(parents=True)

    with pytest.raises(feed.LiveFeedError, match="already exists"):
        feed.build_live_feed(tmp_path / "store", output_dir, manifest_path=manifest_path)
    assert calls == []


def test_build_live_feed_rejects_manifest_parquet_player_count_disagreement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # NB4 (#675 r1): manifest says 1 exact player, the parquet holds 2.
    calls: list[str] = []
    monkeypatch.setattr(
        feed,
        "build_espn_box_crosswalk",
        _fake_crosswalk_builder(["exact", "exact"], calls, manifest_player_counts={"exact": 1}),
    )
    monkeypatch.setattr(feed, "build_reconciled_2027_silver", _fake_reconciled_builder(calls))
    monkeypatch.setattr(feed, "load_reconciled_2027_season_load", _fake_load)
    manifest_path = _store_manifest(tmp_path)
    output_dir = tmp_path / "live-feed-v1" / "2026-12-14"

    with pytest.raises(feed.LiveFeedError, match="player status counts disagree"):
        feed.build_live_feed(tmp_path / "store", output_dir, manifest_path=manifest_path)
    assert calls == ["crosswalk"]  # reconciled builder never ran
    assert not (output_dir / "receipt.json").exists()


def test_build_live_feed_rejects_manifest_parquet_game_count_disagreement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        feed,
        "build_espn_box_crosswalk",
        _fake_crosswalk_builder(["exact"], calls, manifest_game_counts={"exact": 2}),
    )
    monkeypatch.setattr(feed, "build_reconciled_2027_silver", _fake_reconciled_builder(calls))
    monkeypatch.setattr(feed, "load_reconciled_2027_season_load", _fake_load)
    manifest_path = _store_manifest(tmp_path)
    output_dir = tmp_path / "live-feed-v1" / "2026-12-14"

    with pytest.raises(feed.LiveFeedError, match="game status counts disagree"):
        feed.build_live_feed(tmp_path / "store", output_dir, manifest_path=manifest_path)
    assert calls == ["crosswalk"]
