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
