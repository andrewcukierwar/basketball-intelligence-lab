"""This season's source files: old rows stay as they were and this season's are replaced."""

import json
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from bil.models.apex_upstream import sources
from bil.models.apex_upstream.config import ENRICH, HUSTLE, SHOTS


def _write(path: Path, **columns: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(columns).to_parquet(path)


@pytest.fixture
def feed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """The publisher's code is tested elsewhere. Here it returns two games of this season."""
    _write(tmp_path / HUSTLE, game_id=["0022500001", "0022600001"], trk_touches=[1, 2])
    _write(
        tmp_path / SHOTS,
        game_id=["0022500001", "0022600001"], season_end=[2026, 2027], shot_clock=[1.0, 2.0],
    )  # fmt: skip
    report = {"games_not_in_table": 0, "feed_rows_without_box": 0}
    monkeypatch.setattr(sources.sm, "fetch", lambda clone, folders: {"commit": "abc"})
    monkeypatch.setattr(sources.sm, "build", lambda *a: None)
    monkeypatch.setattr(sources.sm, "load", lambda *a: None)
    monkeypatch.setattr(
        sources.shot_clock, "build",
        lambda clone, out, seasons: _write(
            out / "shots.parquet",
            game_id=["0022600001", "0022600002"], season_end=[2027] * 2, shot_clock=[8.0, 9.0],
        ),
    )  # fmt: skip
    monkeypatch.setattr(
        sources.hustle_games, "prepare",
        lambda db, *names: db.execute(
            "CREATE TABLE filled AS SELECT * FROM "
            "(VALUES ('0022600001', 8), ('0022600002', 9)) t(game_id, trk_touches)"
        ),
    )  # fmt: skip
    monkeypatch.setattr(sources.hustle_games, "reconcile", lambda *a: report)
    return report


def test_only_this_seasons_rows_are_new(tmp_path: Path, feed: dict[str, int]) -> None:
    out = tmp_path / "days/games-1"
    said = sources.games(tmp_path, tmp_path / "clone", out)
    assert said["games"] == {"hustle.parquet": 2, "shots.parquet": 2} and said["commit"] == "abc"
    for name, column in (("hustle", "trk_touches"), ("shots", "shot_clock")):
        rows = duckdb.sql(f"SELECT {column} FROM '{out / name}.parquet' ORDER BY 1").fetchall()
        assert rows == [(1,), (8,), (9,)]


def test_lost_rows_leave_no_folder(tmp_path: Path, feed: dict[str, int]) -> None:
    feed["feed_rows_without_box"] = 1
    with pytest.raises(ValueError, match="lost"):
        sources.games(tmp_path, tmp_path / "clone", tmp_path / "days/games-1")
    assert not list((tmp_path / "days").iterdir())


def test_newcomers_are_one_whole_class(tmp_path: Path) -> None:
    ids = list(range(100, 160))
    _write(tmp_path / ENRICH / "player_index.parquet", player_id=[1, 100])
    _write(tmp_path / "draft", draft_year=[2026] * 60, player_id=ids, overall_pick=range(1, 61))
    body = dict.fromkeys(
        ("height_wo_shoes", "wingspan", "standing_reach", "hand_length", "max_vertical_leap",
         "lane_agility_time", "three_quarter_sprint"), [1.0, 2.0])  # fmt: skip
    _write(
        tmp_path / "combine", season=[2027] * 2, player_id=[100, 101], weight=["200", ""], **body
    )
    _write(
        tmp_path / "roster", season=[2027, 2027, 2026], player_id=[100, 101, 102],
        position=["G", "F", "C"], height=["6-4", "6-9", "7-0"],
    )  # fmt: skip
    files = [tmp_path / n for n in ("draft", "combine", "roster")]
    sources.newcomers(tmp_path, *files, tmp_path / "out")
    rows = duckdb.sql(f"FROM '{tmp_path / 'out/players.parquet'}'").fetchall()
    assert rows == [(101, "F", 81)]  # 100 is known already and 102 is of another season
    said = json.loads((tmp_path / "out/manifest.json").read_text())
    assert said["rows"]["draft.parquet"] == 60
    _write(files[0], draft_year=[2025] * 60, player_id=ids, overall_pick=range(1, 61))
    with pytest.raises(ValueError, match="not the class"):
        sources.newcomers(tmp_path, *files, tmp_path / "again")
