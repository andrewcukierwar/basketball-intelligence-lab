"""Checks for the APEX T-30 minutes builder."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from bil.models.apex_upstream.minutes import FEATURES, alloc_group_240, build_feature_panel


def test_coach_features_lag_games_and_skip_copied_slate() -> None:
    ids = ["0022600001", "0022600002", "0022600003", "0022600004"]
    games = pd.DataFrame(
        {
            "game_id": ids,
            "game_date": pd.date_range("2026-12-01", periods=4),
            "season_end": 2027,
            "seg": "regular",
            "home_team_id": 10,
            "away_team_id": 20,
        }
    )
    context, box = [], []
    shared = {}
    for i, gid in enumerate(ids):
        for t in (10, 20):
            context.append(
                dict(
                    game_id=gid,
                    team_id=t,
                    rest_days=2,
                    b2b=False,
                    three_in_four=False,
                    conference_seed=4,
                    eliminated_by_wins_bound=False,
                    head_coach_id=(100 if i != 1 else 101) if t == 10 else pd.NA,
                )
            )
            shared[gid, t] = {p: 30.0 for p in range(t, t + 8)}
            # The stand-in copies a five-player box with a player absent from
            # every prior roster. It must never enter the feature history.
            for p in range(t, t + 8) if i != 2 else range(t + 4, t + 9):
                box.append(
                    dict(game_id=gid, team_id=t, player_id=p, minutes=30.0 if i != 2 else 48.0)
                )
    data = {name: pd.DataFrame() for name in ("app", "inj", "contracts", "pidx", "birth", "picks")}
    data.update(
        games=games,
        box=pd.DataFrame(box),
        ctx=pd.DataFrame(context),
        reported_teams=pd.DataFrame(columns=["game_id", "team_id"]),
    )
    standins = frozenset([ids[2]])
    panel = build_feature_panel(data, shared, standins)
    assert set(panel.game_id) == set(ids)
    live = panel[panel.game_id == ids[2]]
    assert len(live) == 16
    assert live[["actual_min", "actual_played"]].isna().all().all()
    assert not any(column.startswith("actual") for column in FEATURES)
    home = panel[panel.team_id == 10].groupby("game_id").first()
    # First observation of a coach gets defaults. The returning coach
    # regains the original eight-player rotation after a coach change.
    assert home.coach_top5.tolist() == pytest.approx([0.66, 0.66, 5 / 8, 5 / 8])
    assert home.coach_top7.tolist() == pytest.approx([0.835, 0.835, 7 / 8, 7 / 8])
    assert home.team_gnum.tolist() == [0, 1, 2, 2]
    assert (panel.loc[panel.team_id == 20, "coach_top5"] == 0.66).all()
    data["box"] = data["box"].loc[~data["box"].game_id.isin(standins)]
    pd.testing.assert_frame_equal(panel, build_feature_panel(data, shared, standins))


def test_t30_allocation_closes_and_caps() -> None:
    result = alloc_group_240(np.arange(8), np.array([100, 10, 9, 8, 7, 6, 5, 0]))
    assert result.sum() == pytest.approx(240.0)
    assert result.max() <= 48.0
    assert result[-1] == 0.0


def test_april_exclusion_and_two_year_returning_star_prior() -> None:
    # Season 2025: 10 games in Nov (star pid=10 plays 34m), 4 games in Apr (star rests, scrub pid=19 plays 34m)
    # Season 2026: 10 games in Nov (star pid=10 misses whole season)
    # Season 2027 Opening Night: star pid=10 returns -> should get prev_avg=34*0.92, prev_lag=2, missed_streak=0!
    games_rows = []
    box_rows = []
    ctx_rows = []
    shared: dict[tuple[str, int], dict[int, float]] = {}

    def _add_game(gid: str, gdate: str, s_end: int, home_mins: dict[int, float]) -> None:
        games_rows.append(
            dict(
                game_id=gid,
                game_date=pd.Timestamp(gdate),
                season_end=s_end,
                seg="regular",
                home_team_id=10,
                away_team_id=20,
            )
        )
        for t in (10, 20):
            ctx_rows.append(
                dict(
                    game_id=gid,
                    team_id=t,
                    rest_days=2,
                    b2b=False,
                    three_in_four=False,
                    conference_seed=4,
                    eliminated_by_wins_bound=False,
                    head_coach_id=100,
                )
            )
            mins_d = home_mins if t == 10 else {20 + k: 30.0 for k in range(8)}
            shared[gid, t] = mins_d
            for pid, m in mins_d.items():
                box_rows.append(dict(game_id=gid, team_id=t, player_id=pid, minutes=m))

    for i in range(10):
        _add_game(
            f"0022400{i:03d}",
            f"2024-11-{10 + i:02d}",
            2025,
            {10: 34.0, 11: 30.0, 12: 30.0, 13: 30.0, 14: 30.0, 15: 30.0, 16: 30.0, 17: 26.0},
        )
    for i in range(4):
        _add_game(
            f"0022401{i:03d}",
            f"2025-04-{1 + i:02d}",
            2025,
            {19: 34.0, 11: 30.0, 12: 30.0, 13: 30.0, 14: 30.0, 15: 30.0, 16: 30.0, 17: 26.0},
        )
    for i in range(10):
        _add_game(
            f"0022500{i:03d}",
            f"2025-11-{10 + i:02d}",
            2026,
            {18: 34.0, 11: 30.0, 12: 30.0, 13: 30.0, 14: 30.0, 15: 30.0, 16: 30.0, 17: 26.0},
        )
    _add_game(
        "0022600001",
        "2026-10-20",
        2027,
        {10: 34.0, 11: 30.0, 12: 30.0, 13: 30.0, 14: 30.0, 15: 30.0, 16: 30.0, 17: 26.0},
    )

    data = {name: pd.DataFrame() for name in ("app", "inj", "contracts", "birth", "picks")}
    data.update(
        games=pd.DataFrame(games_rows),
        box=pd.DataFrame(box_rows),
        ctx=pd.DataFrame(ctx_rows),
        pidx=pd.DataFrame([dict(player_id=10, position="G", height_in=77.0, draft_number=12.0)]),
        reported_teams=pd.DataFrame(columns=["game_id", "team_id"]),
    )
    panel = build_feature_panel(data, shared, frozenset())
    star27 = panel[(panel["game_id"] == "0022600001") & (panel["player_id"] == 10)].iloc[0]
    assert star27["prev_avg"] == pytest.approx(34.0 * 0.92)
    assert star27["prev_lag"] == pytest.approx(2.0)
    assert star27["missed_streak"] == pytest.approx(0.0)
    assert star27["draft_number"] == pytest.approx(12.0)


def test_newcomers_players_without_draft_column_merges_draft_parquet(
    tmp_path: pytest.TempPathFactory,
) -> None:
    from datetime import date
    from pathlib import Path

    import duckdb

    from bil.models.apex_upstream.config import BuildConfig

    root = Path(str(tmp_path))
    enrich_dir = root / "data/processed/nba-enrich-v2"
    enrich_dir.mkdir(parents=True)
    pd.DataFrame(
        [{"player_id": 1, "position": "G", "height_in": 76.0, "draft_number": 5.0}]
    ).to_parquet(enrich_dir / "player_index.parquet", index=False)

    newcomers = root / "newcomers"
    newcomers.mkdir()
    # Intentionally omit draft_number from players.parquet (matching live m15-newcomers-2027-v1!)
    pd.DataFrame([{"player_id": 2, "position": "F", "height_in": 80.0}]).to_parquet(
        newcomers / "players.parquet", index=False
    )
    pd.DataFrame([{"draft_year": 2026, "player_id": 2, "overall_pick": 1}]).to_parquet(
        newcomers / "draft.parquet", index=False
    )

    cfg = BuildConfig(
        root=root,
        refresh=root,
        out=root / "out",
        snapshots=root,
        panels=root,
        ft_dir=None,
        day=date(2026, 12, 30),
        standins=frozenset(),
        newcomers=newcomers,
    )
    con = duckdb.connect()
    pidx = con.execute(
        f"SELECT player_id, position, height_in FROM {cfg.with_newcomers('player_index.parquet', 'players.parquet', 'player_id, position, height_in')}"
    ).fetchdf()
    draft_df = con.execute(
        f"""
        SELECT player_id, MIN(draft_number) AS draft_number FROM (
            SELECT CAST(player_id AS BIGINT) AS player_id, TRY_CAST(draft_number AS DOUBLE) AS draft_number
            FROM read_parquet('{cfg.root}/data/processed/nba-enrich-v2/player_index.parquet')
            WHERE player_id IS NOT NULL AND TRY_CAST(draft_number AS DOUBLE) > 0
            UNION ALL
            SELECT CAST(player_id AS BIGINT) AS player_id, TRY_CAST(overall_pick AS DOUBLE) AS draft_number
            FROM read_parquet('{newcomers / "draft.parquet"}')
            WHERE player_id IS NOT NULL AND TRY_CAST(overall_pick AS DOUBLE) > 0
        ) GROUP BY 1
        """
    ).fetchdf()
    pidx = pidx.merge(draft_df, on="player_id", how="left").set_index("player_id")
    assert pidx.loc[1, "draft_number"] == pytest.approx(5.0)
    assert pidx.loc[2, "draft_number"] == pytest.approx(1.0)
