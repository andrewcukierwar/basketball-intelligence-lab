"""Small 31-season replay checking the player and team snapshot clocks."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from bil.models import bil_xrapm_pure as pure
from bil.models.apex.config import ROOKIE_GATED_COLS, TRACKING_CURATED_COLS
from bil.models.apex_upstream.config import BuildConfig
from bil.models.apex_upstream.ratings import _scale_features, build_ratings

DAY = dt.date(2026, 12, 27)
PREVIOUS = DAY - dt.timedelta(days=1)
STANDIN = "0022600446"


def _panel(path: Path, date: dt.date, gid: int, value: float) -> None:
    # Two opposing lineups, one possession each way.
    np.savez(
        path,
        day=np.full(2, date.toordinal()),
        gid=np.full(2, gid),
        reg=np.ones(2, dtype=bool),
        ctx=np.zeros((2, 8)),
        ot=np.arange(2) + pure.FIRST_TEAM_ID,
        dt=np.arange(2)[::-1] + pure.FIRST_TEAM_ID,
        idx=np.arange(2),
        ft=np.ones(2),
        off=np.arange(1, 11).reshape(2, 5),
        defn=np.arange(1, 11).reshape(2, 5)[::-1],
        Y=np.array([[value] * 3 + [value, 0, 0, 0], [0] * 7]),
    )


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> BuildConfig:
    panels = tmp_path / "panels"
    panels.mkdir()
    for y in range(1996, 2026):
        _panel(panels / f"{y}.npz", dt.date(y, 12, 2), 20_000_001 + (y % 100) * 100_000, 100)
    _panel(panels / "2026.npz", PREVIOUS, 22600445, 100)
    np.save(tmp_path / "players_2027.npy", np.arange(1, 12))

    age = tmp_path / "season/data/processed/player-age-v2-2026-11-29"
    age.mkdir(parents=True)
    draft = tmp_path / "data/processed/nba-enrich-v2"
    draft.mkdir(parents=True)
    pd.DataFrame([dict(first_season=1997, birth_date=dt.date(1976, 1, 1), player_id=1)]).to_parquet(
        age / "player_age.parquet"
    )
    pd.DataFrame([dict(player_id=1, draft_year=1996, overall_pick=1)]).to_parquet(
        draft / "draft_history.parquet"
    )

    # A new pre-tip candidate (11) is on the slate without a single appearance.
    schedule = pd.DataFrame(
        {
            "season_end": 2027,
            "game_date": [PREVIOUS, DAY, DAY + dt.timedelta(days=1)],
            "player_id": [1, 1, 2],
        }
    )
    schedule.assign(scale_pool=True).to_parquet(tmp_path / "skeleton_2027.parquet")
    schedule.assign(player_id=[1, 11, 2]).to_parquet(tmp_path / "rotation_2027.parquet")
    schedule.assign(**{k: 0.0 for k in (*ROOKIE_GATED_COLS, *TRACKING_CURATED_COLS)}).to_parquet(
        tmp_path / "enrich_v2_2027.parquet"
    )
    base = pure.BoxLogs(
        np.array([1]),
        np.array([dt.date(1996, 11, 3).toordinal()]),
        np.ones((1, len(pure._COLUMNS))),
    )
    monkeypatch.setattr(pure, "load_box_logs", lambda *_: base)

    # A copied stand-in box and future box both have impossible players. Either would
    # cause a hard index failure if admitted by the ratings builder.
    raw = tmp_path / "season/data/raw/2026-27/issue-861-v3r4"
    raw.mkdir(parents=True)
    cols = "min poss pts ast tov stl blk oreb dreb pf fga fg3a fta fgm fg3m ftm plus_minus usg_pct ast_pct pie e_net_rating".split()
    pd.DataFrame(
        {
            "game_date": [DAY, DAY + dt.timedelta(days=1)],
            "game_id": [STANDIN, "0022600459"],
            "player_id": 999,
            "team_id": pure.FIRST_TEAM_ID,
            **dict.fromkeys(cols, 1),
        }
    ).to_parquet(raw / "player_game_logs.parquet")
    return BuildConfig(
        root=tmp_path,
        refresh=tmp_path,
        out=tmp_path,
        panels=panels,
        snapshots=tmp_path,
        ft_dir=tmp_path,
        day=DAY,
        standins=frozenset({STANDIN}),
    )


def test_causal_ratings_on_slate_without_possessions(replay: BuildConfig) -> None:
    def snapshots() -> tuple[pd.DataFrame, pd.DataFrame]:
        build_ratings(replay)
        return tuple(
            pd.read_parquet(replay.out / f"{table}_apex_daily_2027.parquet")
            for table in ("ratings", "team")
        )

    players, teams = snapshots()
    assert list(players["player_id"]) == [1, 1, 11]
    assert set(players.game_date) == {PREVIOUS, DAY}
    assert teams.groupby("game_date").size().to_dict() == {PREVIOUS: 30, DAY: 30}
    assert len(pd.read_parquet(replay.out / "gold_history_2027.parquet")) == 31 * 10
    _panel(replay.out / "panels/2026.npz", PREVIOUS, 22600445, 300)
    for before, after in zip((players, teams), snapshots(), strict=True):
        pd.testing.assert_frame_equal(
            before[before.game_date == PREVIOUS], after[after.game_date == PREVIOUS]
        )
        assert not before[before.game_date == DAY].equals(after[after.game_date == DAY])


@pytest.mark.parametrize(
    ("day", "gid", "error"),
    [(DAY, int(STANDIN), "Stand-in"), (DAY + dt.timedelta(days=1), 22600459, "future")],
)
def test_rejects_contaminated_possessions(
    replay: BuildConfig, day: dt.date, gid: int, error: str
) -> None:
    _panel(replay.out / "panels/2026.npz", day, gid, 100)
    with pytest.raises(ValueError, match=error):
        build_ratings(replay)


def test_late_report_cannot_rescale_early_players() -> None:
    a = np.array([[1.0, 2.0], [2.0, 3.0]])
    early = _scale_features(a, np.ones(2, dtype=bool))
    late = _scale_features(np.vstack([a, [30.0, 50.0]]), np.array([True, True, False]))
    np.testing.assert_array_equal(early, late[:2])
    np.testing.assert_array_equal(late[2], [4.0, 4.0])


def test_last_week_includes_games_after_monday(replay: BuildConfig) -> None:
    # December 2, 1997 was a Tuesday. Its only game is in the season's final week.
    build_ratings(replay)
    history = pd.read_parquet(replay.out / "gold_history_2027.parquet")
    final = history.loc[history.season_end == 1998, "net_rating"]
    _panel(replay.out / "panels/1997.npz", dt.date(1997, 12, 2), 29700001, 300)
    build_ratings(replay)
    after = pd.read_parquet(replay.out / "gold_history_2027.parquet")
    assert not final.equals(after.loc[after.season_end == 1998, "net_rating"])
