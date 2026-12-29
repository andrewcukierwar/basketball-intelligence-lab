"""No private artifacts needed to check the historical state replay."""

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from bil.models.tip_state import filter_slate, forecast


def calendar():
    return pd.DataFrame(
        dict(
            day=pd.to_datetime(
                ["2014-01-01", "2014-01-05", "2014-11-01", "2014-11-01", "2014-11-02"]
            ),
            year=[2014, 2014, 2015, 2015, 2015],
            game_id=[f"002130000{i}" for i in range(5)],
            home=1610612737,
            away=1610612738,
            candidate=3.0,
            schedule=2.0,
            margin=15.0,
            live=18.0,
            stable=10.0,
            three=1.0,
            ft=0.0,
            spacing=0.1,
            exertion=1.0,
            overtime=0.0,
            race=0.5,
            dense=1.0,
            heavy=0.0,
        )
    )


def test_same_day_batch_and_year_lock():
    original = calendar()
    prediction = forecast(original)
    changed = original.copy()
    changed.loc[2:, ["margin", "live", "stable"]] = -20.0
    after = forecast(changed)
    assert prediction.candidate.iloc[0] == prediction.candidate.iloc[1]
    assert after.candidate.iloc[0] == prediction.candidate.iloc[0]
    assert after.physical.equals(prediction.physical)
    assert after.candidate.iloc[2] != prediction.candidate.iloc[2]


def test_panel_fallback_uses_only_closed_games():
    frame = calendar()
    frame[["live", "stable"]] = np.nan
    first = filter_slate(frame)
    assert first.loc[0, "competitive"] == 2 and first.loc[1, "competitive"] > 2
    frame.loc[2, "home"] = frame.away.iloc[2]
    with pytest.raises(ValueError, match="team"):
        forecast(frame)
    with pytest.raises(ValueError, match="unordered"):
        filter_slate(calendar().iloc[::-1])


def test_tracking_uses_calendar_days(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from tip_state import tracking

    schedule = calendar().iloc[:4].copy()
    schedule.day = pd.to_datetime(["2014-01-01", "2014-01-05", "2014-01-06", "2014-04-01"])
    path = tmp_path / "boxscore-tracking-672/mirror-v3"
    path.mkdir(parents=True)
    game = schedule.iloc[0]
    with duckdb.connect() as db:
        rows = pd.DataFrame(
            dict(
                game_id=game.game_id,
                game_date=game.day,
                team_id=[game.home, game.away],
                trk_distance=[20.0, 17.0],
                trk_seconds=[265 * 60, 240 * 60],
                trk_contested_field_goals_attempted=[40, 60],
                trk_uncontested_field_goals_attempted=[60, 40],
            )
        )
        db.from_df(rows).write_parquet(str(path / "player_game.parquet"))
        panel = tracking(db, tmp_path, schedule, 2015).sort_values("game_id")
    assert panel.overtime.tolist() == [0, 24, 0, 0]
    assert panel.spacing.tolist() == pytest.approx([0, 0.4, 0.4, 0])
    assert panel.exertion.iloc[1] > 0
