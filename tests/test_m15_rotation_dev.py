"""Synthetic checks, no archived player data required."""

import pytest

from bil.evaluation.m15_rotation_dev import forecast, missed_minutes


def test_missing_pool_mass_counts_as_zero_prediction() -> None:
    assert missed_minutes([40.0] * 6, [40.0] * 5 + [10.0]) == 30
    with pytest.raises(ValueError):
        missed_minutes([40.0] * 6, [45.0] * 6)


def test_rotation_sampling_reproduces_and_conserves_minutes() -> None:
    inputs = [(i, 1.0, 0.5, 24.0) for i in range(1, 11)]
    inputs.append((11, 0.0, 0.0, 0.0))
    sims = forecast("0022200001", 1, inputs, 6.0, 10)
    assert sims == forecast("0022200001", 1, inputs, 6.0, 10)
    assert all(sum(s) == 240 and max(s) <= 48 and s[-1] == 0 for s in sims)


def test_season_boundary_and_paired_skip(tmp_path):
    import duckdb

    from bil.evaluation.m15_rotation_dev import run

    archive = tmp_path / "historical.parquet"
    duckdb.connect().execute(
        """copy (
      select yr season_end, ('002'||(yr-2001)::varchar||'00001') game_id,1 team_id,0 is_playoffs,1 has_report,
      i player_id, if(yr=2023,0.3,1.0) p_play,0.5 p_start,24 cond_min,24 min_t30,
      if(i=1,14,24) actual_min,1 actual_played,0 st_questionable
      from (values (2020),(2022),(2023),(2025)) y(yr) cross join range(1,11) p(i)
    ) to ? (format parquet)""",
        [str(archive)],
    )
    result = run(archive, draws=4)
    assert result["eligible"] == 2 and len(result["skipped"]) == 1
    assert result["means"]["all"][0] == 1
    assert result["means"]["all"][1][0] == 10
