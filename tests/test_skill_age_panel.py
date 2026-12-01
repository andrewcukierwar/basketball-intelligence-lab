"""Same-day and future box rows cannot affect dated age or league features."""

from dataclasses import replace
from datetime import date, datetime

import numpy as np
import pytest

from bil.data.player_identity import EASTERN, AgeRecord
from bil.features.box import Appearance
from bil.models.skill_age_panel import CODES, panel_days


def _row(game: str, player: int, day: str) -> Appearance:
    return Appearance.from_record(
        {
            "game_id": game,
            "player_id": player,
            "team_id": 1,
            "opp_team_id": 2,
            "game_date": day,
            "min": 30,
            "fgm": 4,
            "fga": 8,
            "fg3m": 1,
            "fg3a": 2,
        }
    )


def test_cutoff_panel_ignores_same_day_and_future_appearances():
    earlier = _row("002200001", 1, "2021-01-12")
    today = _row("002210001", 2, "2021-10-19")
    later = _row("002210002", 3, "2021-10-20")
    roster = {
        1: AgeRecord(
            1,
            "verified",
            date(1999, 8, 17),
            datetime(2026, 1, 1, tzinfo=EASTERN),
            (2020,),
            ("c" * 64,),
        )
    }
    logs = {2018: [], 2019: [], 2020: [earlier], 2021: [today, later]}
    initial, subsequent = list(panel_days(2021, logs, roster))
    modified = {
        **logs,
        2021: [replace(today, player_id="30", fga=90, fgm=90), replace(later, player_id="40")],
    }
    repeated = next(panel_days(2021, modified, roster))
    assert repeated.players == initial.players == (1,)
    assert initial.age == pytest.approx(((initial.day - roster[1].birth_date).days / 365.25,))
    assert initial.status == ("verified",)
    np.testing.assert_array_equal(repeated.totals, initial.totals)
    assert initial.totals[1].sum() == 0
    assert subsequent.players == (1, 2)
    assert subsequent.first_observed_in_current_season == (False, True)
    assert subsequent.status == ("verified", "missing_id")
    assert np.isnan(subsequent.age[1])
    idx = CODES.index("fg3_pct")
    assert subsequent.totals[1, idx].tolist() == [1, 2, 1, 0, 0]
    assert subsequent.latest[1, idx] == initial.day.toordinal()


def test_panel_refuses_uncertain_training_scope():
    with pytest.raises(ValueError, match="three prior-season"):
        next(panel_days(2021, {2021: []}, {}))


def test_parquet_export_preserves_origin_keys_and_null_age(tmp_path, monkeypatch):
    import duckdb

    from bil.models import skill_age_panel

    monkeypatch.setattr(skill_age_panel, "PANEL_SEASONS", (2021,))
    logs = {
        2018: [],
        2019: [],
        2020: [_row("002200001", 1, "2021-01-12")],
        2021: [_row("002210001", 2, "2021-10-19"), _row("002210002", 3, "2021-10-20")],
    }
    result = skill_age_panel._write_panel(tmp_path, logs, {})
    assert result["2021"]["player_origins"] == 3
    with duckdb.connect() as db:
        player = db.execute(
            "SELECT player_id, age_years FROM read_parquet(?) ORDER BY cutoff, player_id",
            [str(tmp_path / "player-origins.parquet")],
        ).fetchall()
        assert player == [(1, None), (1, None), (2, None)]
        rows = db.execute(
            "SELECT count(*) FROM read_parquet(?) WHERE latest_observed_date >= cutoff",
            [str(tmp_path / "league-opportunities.parquet")],
        ).fetchone()
        assert rows == (0,)
