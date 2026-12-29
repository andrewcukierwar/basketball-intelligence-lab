"""Historical T−0 replay invariants, no private files required."""

import runpy
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from bil.models.tip_margin import replay, rotation_delta

scripts = Path(__file__).resolve().parents[1] / "scripts"
revisions = runpy.run_path(str(scripts / "tip_margin_replay.py"))["revisions"]


def test_forecasts_precede_entire_day_and_fit_excludes_current_season():
    df = pd.DataFrame(
        dict(
            game_id=list("abcdef"),
            year=[2019] * 3 + [2020] * 3,
            day=[1, 1, 2, 3, 3, 4],
            home=1,
            away=2,
            margin=12.0,
            three=6.0,
            ft=1.0,
            schedule=2.0,
            h2=6.0,
            v1=2.0,
            delta=-0.5,
        )
    )
    original = replay(df)
    assert list(original.candidate[:3]) == [3.5] * 3
    assert original.candidate.iloc[-1] > 3.5
    df.loc[3:, ["margin", "ft", "three"]] = -100.0
    changed = replay(df.iloc[::-1])
    pd.testing.assert_frame_equal(
        original.loc[:4, ["candidate", "team"]], changed.loc[:4, ["candidate", "team"]]
    )
    assert changed.candidate.iloc[-1] != original.candidate.iloc[-1]
    df.loc[1, "game_id"] = "a"
    with pytest.raises(ValueError, match="calendar"):
        replay(df)


def test_cutoffs_source_priority_and_no_clearance_by_omission():
    with duckdb.connect() as db:
        db.execute("""
        CREATE TABLE tips AS SELECT 1 game_id,2 team_id,timestamptz '2025-01-02 01:00:00+00' tip;
        CREATE TABLE players AS SELECT game_id,team_id,player_id,status,source,
            tip - lead * interval '1 minute' AS published_at FROM tips CROSS JOIN (VALUES
            (30,1,'out','official_pdf'), (30,2,'out','official_pdf'),
            (20,3,'out','official_pdf'), (1,1,'out','official_pdf'),
            (1,4,'out','official_pdf'),(1,4,'available','other'), (1,5,'available','official_pdf'),
            (0,4,'available','official_pdf'),(-1,1,'available','official_pdf')
        ) t(lead,player_id,status,source);
        CREATE TABLE submissions AS SELECT DISTINCT game_id,team_id,published_at,source,'reported' AS state FROM players
        """)
        assert revisions(db)[["player_id", "status"]].values.tolist() == [
            [4, "out"],
            [5, "available"],
        ]


def test_reprice_scratch_and_clearance():
    side = pd.DataFrame(
        dict(
            player_id=range(6),
            min_t30=40.0,
            cond_min=40.0,
            p_play=1.0,
            net_rating=[6.0, 0, 0, 0, 0, 0],
            status="",
        )
    )
    assert rotation_delta(side) == 0
    side.loc[0, "status"] = "out"
    assert rotation_delta(side) == pytest.approx(-5)
    side.loc[0, ["status", "p_play", "min_t30"]] = ["available", 0.0, 0.0]
    side.loc[1:, "min_t30"] = 48.0
    assert rotation_delta(side) == pytest.approx(5)
    side.loc[0, "player_id"] = 1
    with pytest.raises(ValueError, match="rotation"):
        rotation_delta(side)


def test_cold_start_and_missing_control_keep_games():
    df = pd.DataFrame(
        dict(
            game_id=["a", "b"],
            year=[2015, 2016],
            day=[1, 2],
            home=1,
            away=2,
            margin=2.0,
            three=0.0,
            ft=0.0,
            schedule=2.0,
            h2=[np.nan, 6.0],
            v1=np.nan,
            delta=0.0,
        )
    )
    assert replay(df).candidate.tolist() == pytest.approx([2, 4.1])


def test_strict_threshold_and_ceiling():
    score = runpy.run_path(str(scripts / "tip_margin_score.py"))
    df = pd.DataFrame(
        dict(
            day=pd.to_datetime(["2017-01-01", "2017-01-15"]),
            margin=4.0,
            close=3.0,
            candidate=3.5,
            prior=3.0,
            reference=2.0,
            team=2.0,
            delta=[0.0, 0.5],
        )
    )
    result = score["compare"](df)
    assert not result["passed"] and result["gain"] == result["lo"] == result["hi"] == 0.5
    assert result["ceiling"] == pytest.approx(1 - np.sqrt(0.125))
    df["candidate"] = 3.51
    assert score["compare"](df)["passed"]


def test_swapped_ledger_fails_before_loading_lines(tmp_path):
    score = runpy.run_path(str(scripts / "tip_margin_score.py"))
    fake = tmp_path / "fake"
    fake.write_bytes(b"changed")
    with pytest.raises(ValueError, match="locked"):
        score["score"](fake, tmp_path / "nonexistent")


def test_state_arm_uses_same_paired_gate():
    score = runpy.run_path(str(scripts / "tip_margin_score.py"))
    games = pd.DataFrame(
        dict(
            day=pd.to_datetime(["2016-11-11", "2016-11-12"]),
            margin=[5.0, -1.0],
            close=[2.0, 2.0],
            candidate=[5.0, 1.0],
            anchor=0.0,
            physical=1.0,
        )
    )
    result = score["compare"](games)
    assert result["gain"] == pytest.approx(3 - np.sqrt(2))
    assert result["passed"] and "ceiling" not in result
