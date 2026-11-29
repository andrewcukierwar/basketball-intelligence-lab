import importlib
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
study = importlib.import_module("rapm_action_exposure_study")


def test_team_game_metric_sums_control_points_before_squaring():
    y = np.asarray([0.0, 100.0, 0.0, 100.0])
    rows = {
        "game_id": np.asarray([1, 1, 1, 2]),
        "offense_home": np.asarray([True, True, False, True]),
        "stable": y + [100, -100, 100, -100],
        "event": y.copy(),
        "clock": y.copy(),
        "event_fixed": y.copy(),
    }
    result = study._metrics(rows, y)
    assert result["games"] == 2
    assert result["team_games"] == 3
    assert result["arms"]["stable"]["team_game_rmse"] == pytest.approx(np.sqrt(2 / 3))
    assert result["arms"]["event"]["versus_stable"]["mse"]["interval_95"] == [-10000, -10000]


def test_score_rejects_unpinned_forecast_before_outcome_access(tmp_path, monkeypatch):
    (tmp_path / "receipt.json").write_text("{}")
    monkeypatch.setattr(study, "verify_protocol", lambda *_: {})
    monkeypatch.setattr(study, "outcomes", lambda *_: pytest.fail("outcomes opened"))
    with pytest.raises(ValueError, match="receipt digest"):
        study.score(tmp_path, tmp_path, "unverified", "protocol")


def test_outcome_reconciliation_binds_requested_keys_before_cutoff(monkeypatch, tmp_path):
    from contextlib import contextmanager
    from datetime import date

    import duckdb
    from rapm_lineup_exposure import count

    @contextmanager
    def archive(*_):
        with duckdb.connect() as con:
            con.execute("""
                CREATE TABLE cohort AS SELECT i AS row_id, '001' AS game_id, 1 AS stream_revision,
                  i AS possession_seq, DATE '2019-10-01' + i::INTEGER AS game_date,
                  'H' AS offense_team_id FROM range(2) t(i);
                CREATE TABLE possession_disposition AS SELECT game_id, stream_revision,
                  possession_seq, 2 AS control_points FROM cohort;
                CREATE TABLE model_row AS SELECT game_id, stream_revision,
                  possession_seq, 2 AS model_points FROM cohort;
                CREATE TABLE score_allocation AS SELECT game_id, stream_revision, possession_seq,
                  'control_possession' AS possession_reason,
                  2 AS points_delta, 'H' AS scoring_team_id FROM cohort;
                UPDATE possession_disposition SET control_points = 99 WHERE possession_seq = 1;
            """)
            assert count(con, "SELECT count(*) FROM cohort") == 2
            yield con, None

    monkeypatch.setattr(study, "registered_exposure", archive)
    rows = {
        "row_id": np.asarray([0, 1]),
        "game_id": np.asarray([1, 1]),
        "stream_revision": np.asarray([1, 1]),
        "possession_seq": np.asarray([0, 1]),
        "season": np.asarray([2019, 2019]),
    }
    first = {key: values[:1] for key, values in rows.items()}
    np.testing.assert_array_equal(study.outcomes(tmp_path, first, before=date(2019, 10, 2)), [200])
    with pytest.raises(AssertionError):
        study.outcomes(tmp_path, rows, before=date(2019, 10, 2))
    with pytest.raises(ValueError, match="control-point reconciliation"):
        study.outcomes(tmp_path, rows)
