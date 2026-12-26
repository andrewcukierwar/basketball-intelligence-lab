"""Paired comparison, calendar and holdout guards for #982."""

import json
from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from bil.evaluation import role_982 as score
from bil.models import bil_xrapm_pure as pure
from bil.models.m12_direct_margin_v2 import GameExampleV2 as Game

DAY = date(2024, 12, 19)
D = DAY.toordinal()
G = Game(22400006, "0022400006", 2024, DAY, "1610612737", "1610612738", False, 6.0, 0.0, 0.0, 100.0)
N = len(score.ARMS)


def ratings():
    ids = np.arange(1, 11)
    x = np.zeros((10, 2, N))
    x[:, 0] = ids[:, None]
    x[:, 1] = ids[:, None] * 2
    return score.Ratings(ids, x, np.percentile(x, 15, axis=0))


def test_split_possession_uses_negative_defense_and_earlier_exposure_for_returning_veteran():
    ids = np.arange(1, 13)
    values = np.zeros((13, len(pure._COLUMNS)))
    values[:, 0] = 3000
    values[11, 0] = 2499
    logs = pure.BoxLogs(np.r_[ids, 12], np.r_[np.full(12, D - 5), D], values)
    z = {
        "game_code": np.full(3, G.game_id),
        "regular": np.array([True, True, False]),
        "known_ord": np.full(3, D),
        "offense_team": np.full(3, G.home_team),
        "defense_team": np.full(3, G.away_team),
        "seg_possession": np.array([0, 0, 1, 1, 2]),
        "seg_share": np.array([0.75, 0.25, 1.0, 0.0, 1.0]),
        "seg_offense": np.array([[1, 2, 3, 4, p] for p in (5, 12, 11, 12, 5)]),
        "seg_defense": np.tile(np.arange(6, 11), (5, 1)),
    }
    snap = ratings()
    rows, x, thin = score.lineups(z, [G], {D: snap}, ids, logs)
    assert rows.tolist() == [0, 1]
    np.testing.assert_allclose(x[:, 1], -80.0)
    np.testing.assert_allclose(x[0, 0], 0.75 * 15 + 0.25 * (10 + snap.cold[0]))
    np.testing.assert_allclose(x[1, 0], 10 + snap.cold[0])
    assert thin.tolist() == [True, False]
    with pytest.raises(ValueError, match="mismatch"):
        score.lineups(z, [replace(G, day=DAY + timedelta(days=1))], {D: snap}, ids, logs)
    with pytest.raises(ValueError, match="mismatch"):
        score.lineups(z, [replace(G, away_team="1610612739")], {D: snap}, ids, logs)
    z["seg_share"][0] = 0.7
    with pytest.raises(ValueError, match="weights"):
        score.lineups(z, [G], {D: snap}, ids, logs)


def test_game_gap_uses_only_projected_minutes_and_adds_good_defense():
    home, away = (G.game_id, G.home_team), (G.game_id, G.away_team)
    m = {home: {i: 48 for i in range(1, 6)}, away: {i: 48 for i in range(6, 11)}}
    snap = ratings()
    np.testing.assert_allclose(score.gaps([G], m, {D: snap})[G.game_id], 3 * (15 - 40))
    m[home][11] = m[home].pop(5)
    np.testing.assert_allclose(
        score.gaps([G], m, {D: snap})[G.game_id], 3 * (10 - 40) + snap.cold.sum(0)
    )
    m[home][11] = 47
    with pytest.raises(ValueError, match="rotation"):
        score.gaps([G], m, {D: snap})


def test_lineup_regressions_use_completed_seasons_and_match_ols():
    rng = np.random.default_rng(982)
    context = rng.normal(size=(300, 8))
    sig = rng.normal(size=(300, 2, N))
    y = 110 + context[:, 0] + sig[:, 0, 0] * 2 + sig[:, 1, 0] * 0.8
    a, b = score.LineupHead(), score.LineupHead()
    for h in (a, b):
        h.predict_then_update(2018, context, sig, y)
    first = a.predict_then_update(2019, context, sig, y)
    second = b.predict_then_update(2019, context, sig, y + 100)
    for got, other in zip(first, second, strict=True):
        np.testing.assert_array_equal(got, other)
    pred, unit, coef = first
    np.testing.assert_allclose(pred[:, 0], y, atol=1e-5)
    np.testing.assert_allclose(coef[0], [2.0, 0.8], atol=1e-5)
    x = np.column_stack([np.ones(300), context])
    offset = sig[:, :, 0].sum(1)
    np.testing.assert_allclose(
        unit[:, 0], x @ np.linalg.lstsq(x, y - offset, rcond=None)[0] + offset, atol=1e-5
    )
    assert not np.allclose(
        a.predict_then_update(2020, context, sig, y)[0],
        b.predict_then_update(2020, context, sig, y)[0],
    )
    with pytest.raises(ValueError, match="advance"):
        b.predict_then_update(2020, context, sig, y)


def test_comparison_resamples_whole_weeks_in_pairs():
    errors = np.array([[1.0, 0.5], [1.0, 0.5], [3.0, 2.5]])
    stats = score.summarize(errors, np.array([D, D + 1, D + 7]), ("v1", "adaptive"))
    assert stats["weeks"] == 2
    pair = stats["adaptive_minus"]["v1"]
    np.testing.assert_allclose(pair["ci95"], [-0.5, pair["delta"]])
    assert pair["delta"] == pytest.approx(np.sqrt(6.75 / 3) - np.sqrt(11 / 3))
    with pytest.raises(ValueError, match="invalid"):
        score.summarize(errors * float("nan"), np.array([D, D, D]), ("v1", "adaptive"))


def test_paired_player_days_are_required(tmp_path):
    new, old = tmp_path / "new.parquet", tmp_path / "v1.parquet"
    t = {
        "day": [D, D],
        "player_id": [2, 1],
        "box_through": [D - 1, D - 2],
        "panel_through": [D - 1, D - 1],
    }
    for side in ("offense", "defense"):
        for i, prefix in enumerate(["", "prior_", "fixed_", "basic_"]):
            t[prefix + side] = [2.0 + i, 1.0 + i]
    pq.write_table(pa.table(t), new)

    def reference(ids):
        pq.write_table(
            pa.table(
                {
                    "before_games_on": [DAY] * len(ids),
                    "player_id": ids,
                    "offense": [7.0] * len(ids),
                    "defense": [-1.0] * len(ids),
                }
            ),
            old,
        )

    reference([1, 2])
    r = score.ratings(new, old)[D]
    np.testing.assert_array_equal(r.values[0, 0], [7, 1, 3, 4, 2])
    reference([1, 3])
    with pytest.raises(ValueError, match="unmatched"):
        score.ratings(new, old)
    reference([1, 2, 2])
    with pytest.raises(ValueError, match="duplicate"):
        score.ratings(new, old)


def test_later_run_must_reproduce_snapshots_and_both_forecasts(tmp_path):
    predictions = {
        f"{k}-{y}.npz": "A" for k in ("margins", "possessions") for y in range(2020, 2025)
    }
    ratings = {f"{y}.parquet": "B" for y in range(2018, 2025)}
    (tmp_path / "report.json").write_text(
        json.dumps(
            {"fit": {"end": 2024, "files": ratings, "src": "version"}, "predictions": predictions}
        )
    )
    score.check_development(predictions, ratings, tmp_path, "version")
    with pytest.raises(ValueError, match="ratings"):
        score.check_development(predictions, ratings | {"2018.parquet": "X"}, tmp_path, "version")
    for k in ("margins", "possessions"):
        with pytest.raises(ValueError, match="forecasts"):
            score.check_development(
                predictions | {f"{k}-2021.npz": "X"}, ratings, tmp_path, "version"
            )
    with pytest.raises(ValueError, match="source changed"):
        score.check_development(predictions, ratings, tmp_path, "different")
