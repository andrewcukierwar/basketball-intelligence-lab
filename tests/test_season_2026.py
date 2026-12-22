"""The 2026-27 extension (#861), on synthetic data; its real audit is in docs/research."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pytest

from bil.data import market_eval_season as market
from bil.data import sdv_live as live
from bil.data import season_audit as audit
from bil.data import season_extension as ext
from bil.data.pilot_sources import sha256_file
from bil.models import m12_live_ratings as ratings

ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / "docs/research/m12-season-2026.json"


def write(path: Path, query: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect() as db:
        db.execute(f"COPY ({query}) TO '{path}' (FORMAT parquet)")
    return path


# --- conversion -------------------------------------------------------------


@pytest.mark.parametrize(
    ("x", "y", "three", "area", "band"),
    [
        (0, 10, False, "Restricted Area", "Less Than 8 ft."),
        (0, 90, False, "In The Paint (Non-RA)", "8-16 ft."),
        (0, 200, False, "Mid-Range", "16-24 ft."),
        (0, 260, True, "Above the Break 3", "24+ ft."),
        (0, 600, True, "Backcourt", "Back Court Shot"),
    ],
)
def test_zone(x: int, y: int, three: bool, area: str, band: str) -> None:
    assert live.zone(x, y, three) == (area, band)


def play(number: int, kind: str, person: int = 0, clock: str = "PT05M00.00S") -> dict[str, Any]:
    return {
        "game_id": "0022600001", "period": 1, "clock": clock, "action_type": kind,
        "action_number": number, "person_id": person,
    }  # fmt: skip


def test_incoming_compares_the_fives_around_a_whole_run_of_substitutions() -> None:
    home, away = frozenset({1, 2, 3, 4, 5}), frozenset({11, 12, 13, 14, 15})
    plays = [
        play(1, "Substitution", 1),
        play(2, "Substitution", 2),
        play(3, "Rebound", 3, "PT04M50.00S"),
    ]
    lineups = {
        ("0022600001", 1): (home, away),
        ("0022600001", 3): (frozenset({3, 4, 5, 6, 7}), away),
    }
    assert live.incoming(plays, 0, lineups) == {6, 7}
    assert live.incoming(plays, 1, lineups) == {6, 7}
    # The last run of a game has no row after it, so nobody is named.
    assert live.incoming(plays[:2], 0, lineups) == frozenset()


# --- overlay ----------------------------------------------------------------


@pytest.fixture
def main(tmp_path: Path) -> Path:
    root = tmp_path / "main"
    for relative in (
        f"{ext.SPLITS}/2025-26/x", f"{ext.CONTEXT}/manifest.json", f"{ext.DRAFT}/manifest.json",
        "raw/2025-26/issue/x", "processed/other/x", f"{ext.SDV}/espn/nba_schedule_2026.parquet",
        ext.COPIES["espn_schedule"],
    ):  # fmt: skip
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_text("original")
    return root


def test_overlay_shows_the_old_files_and_never_writes_through_them(
    main: Path, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    ext.overlay(main, data)
    assert (data / ext.SPLITS / "2025-26/x").read_text() == "original"
    assert (data / "processed/other").is_symlink()
    assert not (data / ext.SPLITS).is_symlink()
    assert not (data / ext.DRAFT / "manifest.json").is_symlink()
    for relative in (f"{ext.CONTEXT}/manifest.json", ext.COPIES["espn_schedule"]):
        assert (data / relative).is_symlink()
        ext._place(data, relative).write_text("new")
        assert (data / relative).read_text() == "new"
        assert (main / relative).read_text() == "original"
    with pytest.raises(ext.ExtensionError, match="original data folder"):
        ext._place(data, "processed/other/y")
    assert set(ext._files(data)) == {
        f"{ext.CONTEXT}/manifest.json", ext.COPIES["espn_schedule"], f"{ext.DRAFT}/manifest.json",
    }  # fmt: skip


def test_a_changed_file_or_record_is_refused(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data/file").write_text("changed")
    record = {"version": ext.VERSION, "files": {"file": "0" * 64}}
    with pytest.raises(ext.ExtensionError, match="file differs"):
        ext._register_data(tmp_path / "data", record)
    (tmp_path / "extension.json").write_text(json.dumps(record))
    with pytest.raises(ext.ExtensionError, match="differs from its pin"):
        ext.register(tmp_path, "0" * 64)


def test_swap_reaches_every_copy_of_a_pin(monkeypatch: pytest.MonkeyPatch) -> None:
    from bil.evaluation import sub13_shotquality
    from bil.models import bil_xrapm_pure, m12_impact_v2

    old = sub13_shotquality.PANEL_CACHE_MANIFEST_SHA256
    modules = (sub13_shotquality, bil_xrapm_pure, m12_impact_v2)
    for module in modules:
        monkeypatch.setattr(module, "PANEL_CACHE_MANIFEST_SHA256", old)
    ext._swap(old, "f" * 64)
    try:
        assert {m.PANEL_CACHE_MANIFEST_SHA256 for m in modules} == {"f" * 64}
    finally:
        ext._swap("f" * 64, old)


def test_the_new_draft_class_loads_only_for_the_live_season(tmp_path: Path) -> None:
    path = write(tmp_path / ext.COPIES["draft"], "SELECT 9 person_id, 2027 season, 1 overall_pick")

    class Module:
        @staticmethod
        def _load_auxiliary_priors(data_root: Path, last_season: int) -> Any:
            return {}, {5: (2026, 3)}

    ext._extend_draft(Module, tmp_path, sha256_file(path))
    ext._extend_draft(Module, tmp_path, sha256_file(path))  # registering twice changes nothing
    assert Module._load_auxiliary_priors(tmp_path, ext.YEAR - 1)[1] == {5: (2026, 3)}
    assert Module._load_auxiliary_priors(tmp_path, ext.YEAR)[1] == {5: (2026, 3), 9: (2027, 1)}


# --- ratings ----------------------------------------------------------------


def test_join_links_reviewed_files_and_keeps_new_ones(tmp_path: Path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    for folder, names in ((old, ("2025", "2026")), (new, ("2026",))):
        folder.mkdir()
        entries = {n: {"file": f"{n}.npz", "sha256": folder.name} for n in names}
        for n in names:
            (folder / f"{n}.npz").write_text(folder.name)
        (folder / "manifest.json").write_text(json.dumps({"seasons": entries}))
    ratings._join(old, new, "seasons")
    seasons = json.loads((new / "manifest.json").read_text())["seasons"]
    assert {k: v["sha256"] for k, v in seasons.items()} == {"2025": "old", "2026": "new"}
    assert (new / "2025.npz").read_text() == "old"
    assert (new / "2026.npz").read_text() == "new"


# --- audit ------------------------------------------------------------------


def test_shape_refuses_a_value_that_is_not_finite(tmp_path: Path) -> None:
    good = write(tmp_path / "a.parquet", "SELECT 1.5::DOUBLE v, NULL::INT w UNION ALL SELECT 2, 1")
    bad = write(tmp_path / "b.parquet", "SELECT 'nan'::DOUBLE v")
    with duckdb.connect() as db:
        types, empty = audit._shape(db, good)
        assert types == {"v": "DOUBLE", "w": "INTEGER"} and empty == {"v": 0.0, "w": 0.5}
        with pytest.raises(ext.ExtensionError, match="NaN"):
            audit._shape(db, bad)


def extension(root: Path, days: int, points: float = 1.0) -> Path:
    """A tiny extension with one game a day; ``points`` is what every table says about them."""
    rows = f"range(1, {days + 1}) t(d)"
    game = "'g' || d AS game_id"
    for name in audit.TABLES:
        write(
            audit.path(root / "data", name),
            f"SELECT {game}, 1 AS stream_revision, 't' AS team_id, 'p' AS player_id, "
            f"{points}::DOUBLE AS v FROM {rows}",
        )
    cut = date(2026, 11, 1).toordinal()
    ids = np.array([f"g{d}" for d in range(1, days + 1)])
    ones = np.full(days, points)
    (root / ext.PANEL_CACHE).mkdir()
    np.savez(
        root / ext.PANEL_CACHE / f"{ext.LABEL}.npz",
        game_id=ids, known_ord=cut + np.arange(1, days + 1), y_pp100=ones, y_luck_pp100=ones,
        context=ones[:, None], stable=ones > 0, offense_team=ids, seg_offense=np.arange(days),
        seg_possession=np.arange(days),
    )  # fmt: skip
    through = date.fromordinal(cut + days).isoformat()
    (root / "extension.json").write_text(json.dumps({"through": through}))
    return root


def stops_use(test: dict[str, Any]) -> list[str]:
    return audit.failures(
        {
            "tables": {}, "possession_checks": {}, "context": {"released_differences": {}},
            "later_games_change_nothing": [test],
        }
    )  # fmt: skip


def test_later_games_may_not_change_earlier_rows(tmp_path: Path) -> None:
    for name in ("full", "early", "moved"):
        (tmp_path / name).mkdir()
    full = extension(tmp_path / "full", 5)
    same = audit.later_games_change_nothing(full, extension(tmp_path / "early", 3))
    assert stops_use(same) == [] and same["panel"]["luck_rows_checked"] == 3
    moved = audit.later_games_change_nothing(full, extension(tmp_path / "moved", 3, 2.0))
    assert {f.split(":")[0] for f in stops_use(moved)} >= {"matchups", "shots", "panel"}


# --- market lines -----------------------------------------------------------


def test_market_coverage_counts_games_without_showing_prices(tmp_path: Path) -> None:
    query = " UNION ALL ".join(
        f"SELECT '{g}' game_id, '{p}' provider_id, "
        + ", ".join(
            f"{v} {phase}_{f}"
            for phase in ("open", "close")
            for f, v in zip(market.FIELDS, values, strict=True)
        )
        for g, p, values in (
            ("a", "100", ("-3.5", "220.5", "-160", "140")),
            ("b", "100", ("2.0", "NULL", "-120", "100")),
            ("a", "58", ("-4", "221", "-170", "150")),
        )
    )
    write(tmp_path / "betting_lines.parquet", query)
    receipt = {"sha256": sha256_file(tmp_path / "betting_lines.parquet")}
    (tmp_path / "capture.json").write_text(json.dumps(receipt))
    held = market.lines(tmp_path)
    assert held["a"]["close"]["spread"] == -3.5
    found = market.coverage(held, {"a", "b", "c"})
    assert (found["games"], found["with_a_line"], found["counts"]["close_total"]) == (3, 2, 1)
    assert (found["closing_favourite_agrees"], found["closing_favourite_disagrees"]) == (1, 1)
    (tmp_path / "capture.json").write_text(json.dumps({"sha256": "0"}))
    with pytest.raises(ValueError, match="changed"):
        market.lines(tmp_path)


# --- the committed record ---------------------------------------------------


def test_the_committed_record_is_complete_and_clean() -> None:
    record = json.loads(RECORD.read_text())
    assert record["audit"]["failures"] == []
    assert record["extension"]["through"] == record["audit"]["through"]
    pins = [*record["extension"]["files"].values(), record["ratings"]["ratings_sha256"]]
    assert len(pins) > 40 and all(len(p) == 64 for p in pins)
    needed = {*ext.COPIES.values(), f"{ext.MATCHUPS}/{ext.YEAR}.parquet"}
    assert needed <= record["extension"]["files"].keys()
    assert all(len(r["sha256"]) == 64 for r in record["extension"]["capture"].values())
    assert "prices" not in json.dumps(record["market_lines"]).lower()
