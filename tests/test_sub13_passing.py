"""Clock, population, estimation and gate checks for the #738 development predecessor."""

import hashlib
import json
from dataclasses import replace
from datetime import date, timedelta

import duckdb
import numpy as np
import pytest

from bil.evaluation import sub13_passing as passing
from bil.evaluation.sub13_baseline import Forecast
from bil.evaluation.sub13_passing import (
    Tracking,
    corrections,
    design,
    load_priors,
    prior,
    team_columns,
)
from bil.evaluation.sub13_passing_screen import gates, paired
from bil.evaluation.sub13_rotation import Game
from bil.features.box import Appearance
from bil.models.sub13_minutes import Workload
from bil.models.team_outcomes import BoxIndex


def game(i=1, day=0, season=2021, margin=3.0):
    return Game(
        i,
        str(i),
        season,
        date(season, 11, 1) + timedelta(days=day),
        "H",
        "A",
        False,
        margin,
        1.0,
        0.0,
        100.0,
    )


def boxes(year=2021):
    return [
        Appearance.from_record(
            {
                "game_id": f"002{(year - 1) % 100:02d}00001",
                "game_date": date(year, 4, 10),
                "player_id": pid,
                "team_id": "old",
                "opp_team_id": "opponent",
                "season_type": "regular",
                "min": 100,
                "ast": count,
            }
        )
        for pid, count in [(1, 12), (2, 4), (3, 2)]
    ]


def tracking():
    return [
        Tracking(1, 2021, "Regular Season", "Totals", 100, 200, 6),
        Tracking(2, 2021, "Regular Season", "Totals", 100, 100, 0),
        Tracking(3, 2021, "Regular Season", "Totals", 100, 99, 75),
        Tracking(4, 2021, "Regular Season", "Totals", 100, 300, 200),
    ]


def test_prior_excludes_playoffs_and_does_not_mix_eligibility_or_seasons():
    b, t = boxes(), tracking()
    expected = prior(2021, game().day, b, t)
    assert expected == prior(
        2021,
        game().day,
        [*b[::-1], replace(b[0], game_id="0042000001", season_type="playoffs", ast=999)],
        [*t[::-1], t[0]._replace(stage="Playoffs", secondary=99)],
    )
    assert expected.box[1] == pytest.approx(18 * 6 / 600)
    # Player 3 has too few passes, player 4 no box. Neither affects the league rate.
    assert set(expected.tracked) == {1, 2}
    assert expected.audit["at_least_100_passes_without_box"] == 1
    assert expected.audit["joined"] == 3
    off = prior(2021, game().day, b, [t[0]._replace(minutes=90), *t[1:]])
    assert off.audit["absolute_minutes_gap_over_five"] == 1
    assert off.audit["max_absolute_minutes_gap"] == 10
    assert expected.tracked[1] == pytest.approx((36 * 50 / 600 / 15, 100 * 2 / 700 / 0.5))
    assert expected.tracked[2] == pytest.approx((-36 * 50 / 600 / 15, -100 * 2 / 600 / 0.5))
    assert prior(2021, game().day, b, t[:2]).tracked == expected.tracked
    for bad in (
        t[0]._replace(end_year=2022),
        t[0]._replace(mode="PerGame"),
        t[0]._replace(secondary=201),
        t[0]._replace(passes=-1),
        t[0]._replace(minutes=float("nan")),
        t[0]._replace(secondary=None),
    ):
        with pytest.raises(ValueError, match="tracking"):
            prior(2021, game().day, b, [bad, t[1]])
    with pytest.raises(ValueError, match="tracking"):
        prior(2021, game().day, b, t + t[:1])
    with pytest.raises(ValueError, match="eligible"):
        prior(2021, game().day, b, t[2:])


def test_box_keys_and_dates_must_precede_the_first_forecast():
    b, t = boxes(), tracking()
    for bad in (
        b + b[:1],
        [replace(b[0], season_type="playoffs"), *b[1:]],
        [replace(b[0], game_date=date(2021, 10, 18)), *b[1:]],
        boxes(2022),
        [replace(b[0], ast=None)],
        [replace(b[0], ast=-1)],
        [replace(b[0], game_date=game().day - timedelta(days=1))],
    ):
        with pytest.raises(ValueError, match="prior box"):
            prior(2021, game().day, bad, t)
    with pytest.raises(ValueError, match="season"):
        prior(2023, game(season=2023).day, boxes(2023), t)


def test_loader_checks_verified_sources_and_uses_only_previous_regular_seasons(
    tmp_path, monkeypatch
):
    games = []
    logs = {}
    hashes = {}
    with duckdb.connect() as db:
        for y in range(2014, 2023):
            games.append(game(y, season=y))
            logs[y - 1] = boxes(y)
            path = tmp_path / f"player_tracking_passing_{y}.parquet"
            db.execute(
                f"""COPY (SELECT 1 AS player_id, {y} AS season,
                'Regular Season' AS season_type, 'Totals' AS per_mode,
                120 AS min, 500 AS passes_made, 2 AS secondary_ast)
                TO ? (FORMAT PARQUET)""",
                [str(path)],
            )
            hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    receipt = tmp_path / "nba_stats_leaguedash-manifest.json"
    receipt.write_text(
        json.dumps({"assets": [{"name": k, "sha256": v} for k, v in hashes.items()]})
    )
    with pytest.raises(ValueError, match="manifest drift"):
        load_priors(tmp_path, games, logs)
    monkeypatch.setattr(
        passing,
        "PIN",
        hashlib.sha256(
            json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
    )
    extra = tmp_path / "player_tracking_passing_2023.parquet"
    extra.write_bytes(b"never read current or future season")
    result, record = load_priors(tmp_path, games, logs)
    assert hashes == record and set(result) == set(range(2014, 2023))
    assert set(result[2021].tracked) == {1}
    assert result[2021].tracked[1] == pytest.approx((0, 0), abs=1e-14)
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="verified receipt"):
        load_priors(tmp_path, games, logs)


def test_minutes_remain_on_unseen_and_low_exposure_players():
    rates = prior(2021, game().day, boxes(), tracking())
    rates = replace(rates, box={**rates.box, 5: 0})
    x, mass = team_columns(rates, {1: 24, 3: 48, 4: 48, 5: 48, 6: 48, 7: 24})
    assert mass == {"eligible": 24, "low_passes": 48, "no_box": 120, "no_tracking": 48}
    np.testing.assert_allclose(
        x, [rates.box[1] / 2 + rates.box[3], *(v / 2 for v in rates.tracked[1])]
    )
    with pytest.raises(ValueError, match="minutes"):
        team_columns(rates, {1: 239})


def side(pid):
    mins = {pid: 48, 9: 48, 10: 48, 11: 48, 12: 48}
    return Workload({"return": mins}, "reported", 0, 0, 0)


def test_fixed_rotation_orientation_and_later_files_do_not_change_the_past():
    g, h = game(), game(2, season=2022)
    panel = {1: (side(1), side(2)), 2: (side(2), side(1))}
    rates = prior(2021, g.day, boxes(), tracking())
    years = {2021: rates, 2022: replace(rates, target=2022)}
    x, coverage = design([g, h], BoxIndex(), panel, years)
    np.testing.assert_allclose(x[0], -x[1])
    assert x[0, 0] == pytest.approx(rates.box[1] - rates.box[2])
    assert coverage["pooled"]["tracking_share"] == pytest.approx(0.2)
    assert coverage["2022"]["no_box"] == 384
    changed = {**years, 2022: replace(years[2022], tracked={})}
    z, _ = design([g, h], BoxIndex(), panel, changed)
    np.testing.assert_array_equal(x[0], z[0])
    assert z[1, 2] != x[1, 2]
    with pytest.raises(ValueError, match="season"):
        design([g, h], BoxIndex(), panel, {2021: years[2022], 2022: years[2022]})
    with pytest.raises(ValueError, match="Return"):
        design([g], BoxIndex(), {}, years)


def test_warm_projected_minutes_ignore_same_day_and_fall_back_to_prior_roster():
    warm = game(season=2020)
    rates = replace(prior(2021, game().day, boxes(), tracking()), target=2020)
    past = [
        replace(line, team_id=team, game_date=date(2020, 6, 1))
        for team, line in zip(("H", "A"), boxes(2020)[:2], strict=True)
    ]
    current = replace(past[1], game_id="0022000001", game_date=warm.day, team_id="H")
    x, _ = design([warm], BoxIndex.build({2019: past}), {}, {2020: rates})
    z, _ = design([warm], BoxIndex.build({2019: past, 2020: [current]}), {}, {2020: rates})
    np.testing.assert_allclose(x[0, 0], 5 * (rates.box[1] - rates.box[2]))
    np.testing.assert_array_equal(x, z)


def test_nested_ridge_cutoff_and_future_labels():
    games = [game(i, i) for i in range(50)]
    fc = {i: Forecast(0, 0.5) for i in range(50)}
    x = np.ones((50, 3))
    f = corrections(games, fc, x)
    for width, arm in enumerate(passing.ARMS, 1):
        assert f[arm][34] == fc[34]
        # Monday 35 has 34 matured rows. All included columns equal one.
        assert f[arm][35].margin == pytest.approx(34 * width * 3 / (196 + 34 * width))
    x[:, 2] = 0
    without = corrections(games, fc, x)
    assert without["secondary"] == without["volume"] == f["volume"]
    assert without["box"] == f["box"]
    games[34] = replace(games[34], margin=-60)
    after = corrections(games, fc, x)
    for arm in passing.ARMS:
        assert without[arm][41] == after[arm][41]
        assert without[arm][42] != after[arm][42]
    with pytest.raises(ValueError, match="ordered"):
        corrections(games[::-1], fc, x)
    with pytest.raises(ValueError, match="ordered"):
        corrections([game(season=2023)], {1: fc[1]}, x[:1])


def test_previous_season_calibration_excludes_all_target_season_outcomes(monkeypatch):
    games = [game(i, i // 2, 2020, 3 if i % 2 else -3) for i in range(200)]
    games += [game(i, i - 200) for i in range(200, 244)]
    fc = {g.game_id: Forecast(1, 0.5) for g in games}
    seen = []

    def platt(pred, y, scale):
        seen.append((len(y), sum(y)))
        return 0, 1

    monkeypatch.setattr(passing.v2, "fit_platt", platt)
    corrections(games, fc, np.zeros((244, 3)))
    assert set(seen) == {(200, 100)}


def test_paired_direction_and_all_gates():
    games = [game(i, i * 7) for i in range(3)]
    arms = {"rotation": 0, "box": 0.5, "volume": 1, "secondary": 1.5}
    stats = paired(
        games, {a: {g.game_id: Forecast(x, 0.5) for g in games} for a, x in arms.items()}
    )
    assert len(stats) == 6 and stats["secondary_minus_volume"]["ci95"] == [-0.5, -0.5]
    periods = ("2021", "2022", "pooled")
    contrasts = {k: stats for k in periods}
    coverage = {k: {"tracking_share": 0.8} for k in periods}
    values = {
        a: {"margin_rmse": 14 - x, "win_log_loss": 0.60, "bias_pred_minus_actual": 0, "win_bias": 0}
        for a, x in arms.items()
    }
    scores = {k: values for k in periods}
    assert all(gates(scores, coverage, contrasts).values())
    for ctrl in ("volume", "rotation"):
        worse = {**values, ctrl: values["secondary"]}
        assert not gates({**scores, "2021": worse}, coverage, contrasts)["both_seasons_" + ctrl]
        tied = {**stats, "secondary_minus_" + ctrl: {"ci95": [-1.0, 0.0]}}
        assert not gates(scores, coverage, {**contrasts, "pooled": tied})["interval_" + ctrl]
        for metric, v, flag in [
            ("margin_rmse", 12.505, "practical_"),
            ("win_log_loss", 0.598, "log_loss_"),
        ]:
            better = {**values, ctrl: {**values[ctrl], metric: v}}
            assert not gates({**scores, "pooled": better}, coverage, contrasts)[flag + ctrl]
    low = {**coverage, "2022": {"tracking_share": 0.799}}
    assert not gates(scores, low, contrasts)["coverage"]
    for field, bad, flag in [
        ("win_bias", -0.021, "win_bias"),
        ("bias_pred_minus_actual", 1.01, "bias"),
    ]:
        shifted = {**values, "secondary": {**values["secondary"], field: bad}}
        assert not gates({**scores, "pooled": shifted}, coverage, contrasts)[flag]
    tied_box = {**values, "box": values["secondary"]}
    assert not gates({**scores, "pooled": tied_box}, coverage, contrasts)["beat_box"]
    with pytest.raises(ValueError, match="development"):
        gates({**scores, "stress": values}, coverage, contrasts)
