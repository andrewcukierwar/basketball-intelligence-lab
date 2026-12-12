from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from bil.models.m12_team import (
    ARM_SPECS,
    ActualGame,
    EventRates,
    ScoredGame,
    ShootingRates,
    event_rates,
    event_rates_for_spec,
    expanding_direct_predictions,
    fixed_pace_for_season,
    game_from_parts,
    pre_dev_fixed_pace48,
    score_games,
)

HOME_SHOOTING = ShootingRates(three_share=0.4, made_two_per_fga=0.3, made_three_per_fga=0.2)
AWAY_SHOOTING = ShootingRates(three_share=0.0, made_two_per_fga=0.5, made_three_per_fga=0.0)
HOME_EVENTS = EventRates(
    tov_rate=0.1,
    ft_rate=0.3,
    ft_conversion=0.75,
    separate_trips_per_fga=0.1,
    and_ones_per_fga=0.0,
    continuation=0.0,
)
AWAY_EVENTS = EventRates(
    tov_rate=20 / 110,
    ft_rate=0.0,
    ft_conversion=0.0,
    separate_trips_per_fga=0.0,
    and_ones_per_fga=0.0,
    continuation=0.0,
)


def test_hand_computed_game_matches_count_core():
    # Same arithmetic as the lead count-core fixture: 110 pace, home 90 FGA.
    game = game_from_parts(110, HOME_SHOOTING, AWAY_SHOOTING, HOME_EVENTS, AWAY_EVENTS)
    assert game.home.fga == pytest.approx(90)
    assert game.home.points == pytest.approx(128.25)
    assert game.away.points == pytest.approx(90)
    assert game.total == pytest.approx(218.25)
    assert game.margin == pytest.approx(38.25)


def test_incoherent_rates_are_rejected_by_count_core():
    # FTA/FGA below the trip rate cannot fund the ordinary trips.
    bad_events = replace(HOME_EVENTS, ft_rate=0.05)
    with pytest.raises(ValueError, match="incoherent"):
        game_from_parts(100, HOME_SHOOTING, AWAY_SHOOTING, bad_events, AWAY_EVENTS)
    impossible_shooting = ShootingRates(
        three_share=0.1, made_two_per_fga=0.3, made_three_per_fga=0.2
    )
    with pytest.raises(ValueError, match="incoherent"):
        game_from_parts(100, impossible_shooting, AWAY_SHOOTING, HOME_EVENTS, AWAY_EVENTS)


class _FakeForecast:
    def __init__(self, control: dict[str, float], candidate: dict[str, float]) -> None:
        self._values = {"control": control, "candidate": candidate}

    def control(self, channel: str) -> float:
        return self._values["control"][channel]

    def candidate(self, channel: str) -> float:
        return self._values["candidate"][channel]


def test_event_modes_and_single_channel_ablation():
    base = {
        name: 0.1
        for name in (
            "tov_rate",
            "ft_rate",
            "ft_conversion",
            "shooting_foul_trips_per_fga",
            "and_one_per_fga",
            "orb_given_reboundable_miss",
        )
    }
    candidate = {**base, "tov_rate": 0.2, "ft_rate": 0.4}
    forecast = _FakeForecast(base, candidate)
    control = event_rates(forecast, "control")
    cand = event_rates(forecast, "candidate")
    assert control.tov_rate == 0.1 and cand.tov_rate == 0.2
    spec = next(s for s in ARM_SPECS if s.name == "evt_tov")
    ablated = event_rates_for_spec(spec, control, cand)
    assert ablated.tov_rate == 0.2
    assert ablated.ft_rate == control.ft_rate  # only tov switched


def test_primary_spec_is_predeclared_and_league_benchmark_present():
    primary = ARM_SPECS[0]
    assert (primary.name, primary.pace_kind, primary.shooting_arm, primary.event_mode) == (
        "primary",
        "rolling",
        "prior_season_box_team",
        "control",
    )
    names = [s.name for s in ARM_SPECS]
    assert "shooting_prior_league" in names  # explicit simple benchmark
    assert "all_alternatives" in names


def test_fixed_pace_selection_and_predev_fit():
    shared = [
        SimpleNamespace(season_start_year=2019, pace48=90.0),
        SimpleNamespace(season_start_year=2020, pace48=100.0),
        SimpleNamespace(season_start_year=2021, pace48=999.0),
    ]
    assert pre_dev_fixed_pace48(shared) == pytest.approx(95.0)
    assert fixed_pace_for_season(2021, 95.0, 98.0) == 95.0
    assert fixed_pace_for_season(2022, 95.0, 98.0) == 95.0
    assert fixed_pace_for_season(2023, 95.0, 98.0) == 98.0
    assert fixed_pace_for_season(2025, 95.0, 98.0) == 98.0


def _actual(day_offset: int, game_id: str, home_pts: float, away_pts: float, minutes: float = 48.0):
    return ActualGame(
        game_id=game_id,
        season_start_year=2021,
        game_date=date(2021, 10, 19) + timedelta(days=day_offset),
        home_team_id="H",
        away_team_id="A",
        home_points_final=home_pts,
        away_points_final=away_pts,
        minutes=minutes,
    )


def test_direct_rolling_summaries_and_reconciliation():
    games = [_actual(i, f"002000000{i:04d}", 110.0, 100.0) for i in range(12)]
    target = _actual(12, "0020000000012", 0.0, 0.0)
    out = expanding_direct_predictions([*games, target], eval_seasons=(2021,), min_train=30)
    pred = out[target.game_id]
    # Rolling control: home scored 110 and allowed 100; away allowed 110.
    assert pred.rolling_home_points == pytest.approx(110.0)
    assert pred.rolling_away_points == pytest.approx(100.0)
    assert pred.home_points + pred.away_points == pytest.approx(pred.total)
    assert pred.home_points - pred.away_points == pytest.approx(pred.margin)
    assert pred.fallback is not None  # only 12 training games


def test_direct_model_has_no_future_or_same_day_influence():
    games = [_actual(i, f"002000{i:04d}", 100.0 + i, 100.0) for i in range(40)]
    same_day = _actual(40, "0020000040", 120.0, 90.0)
    same_day_other = ActualGame(
        game_id="0020000041",
        season_start_year=2021,
        game_date=same_day.game_date,
        home_team_id="H",
        away_team_id="B",
        home_points_final=200.0,
        away_points_final=50.0,
        minutes=48.0,
    )
    later = _actual(41, "0020000042", 300.0, 0.0)
    first = expanding_direct_predictions(
        [*games, same_day, same_day_other, later], eval_seasons=(2021,)
    )
    poisoned_other = replace(same_day_other, home_points_final=0.0, away_points_final=300.0)
    poisoned_later = replace(later, home_points_final=0.0, away_points_final=300.0)
    second = expanding_direct_predictions(
        [*games, same_day, poisoned_other, poisoned_later], eval_seasons=(2021,)
    )
    assert first[same_day.game_id].total == pytest.approx(second[same_day.game_id].total)
    assert first[same_day.game_id].margin == pytest.approx(second[same_day.game_id].margin)
    # The poisoned later game itself does move (proves the mutation was real).
    assert first[later.game_id].total != pytest.approx(second[later.game_id].total)


def test_ot_proxy_and_no_ot_subset():
    regulation = _actual(0, "0020000001", 110.0, 100.0)
    overtime = _actual(1, "0020000002", 120.0, 110.0, minutes=53.0)

    def scored(game: ActualGame) -> ScoredGame:
        return ScoredGame(
            game_id=game.game_id,
            season_start_year=2021,
            game_date=game.game_date,
            actual=game,
            predictions={
                "primary": (game.home_points_regulation, game.away_points_regulation),
                "direct_ridge": (game.home_points_regulation, game.away_points_regulation),
                "pace_fixed": (game.home_points_regulation, game.away_points_regulation),
            },
            pace_primary=99.0,
            three_share_primary=0.4,
        )

    result = score_games([scored(regulation), scored(overtime)], bootstrap_draws=50)
    entry = result["sets"]["development_2021_22"]
    assert entry["ot_games"] == 1 and entry["no_ot_games"] == 1
    assert entry["arms"]["primary"]["total"]["mae"] == pytest.approx(0.0)
    assert entry["no_ot"]["primary"]["total"]["mae"] == pytest.approx(0.0)
    assert overtime.home_points_regulation == pytest.approx(120.0 * 48 / 53)


def test_paired_contrast_uses_matched_keys_only():
    games = []
    for i in range(6):
        game = _actual(i, f"002000000{i}", 110.0, 100.0)
        predictions: dict[str, tuple[float, float]] = {"primary": (110.0, 100.0)}
        if i < 4:  # direct missing on the last two games
            predictions["direct_ridge"] = (100.0, 100.0)
        games.append(
            ScoredGame(
                game_id=game.game_id,
                season_start_year=2021,
                game_date=game.game_date,
                actual=game,
                predictions=predictions,
                pace_primary=99.0,
                three_share_primary=0.4,
            )
        )
    result = score_games(games, bootstrap_draws=50)
    paired = result["sets"]["development_2021_22"]["paired"]["direct_ridge_minus_primary"]
    assert paired["total"]["n_matched"] == 4
    assert paired["total"]["week"]["delta_mae"] == pytest.approx(10.0)


@pytest.fixture
def evidence(monkeypatch):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import m12_team_evidence

    return m12_team_evidence


def test_export_names_must_be_distinct_before_loading(evidence, tmp_path):
    source = tmp_path / "pred.csv"
    source.write_text("original")
    for a, b in (("shared", "shared"), ("shared", "shared/child"), ("pred.csv", "other")):
        with pytest.raises(FileExistsError, match="collide"):
            evidence.run(
                SimpleNamespace(
                    data_root=tmp_path,
                    output=tmp_path / a,
                    shooting_predictions=source,
                    teamline_output=tmp_path / b,
                )
            )
    assert source.read_text() == "original" and not (tmp_path / "shared").exists()


def test_resealed_shooting_input_does_not_replace_study_pin(evidence, tmp_path):
    import hashlib

    source = tmp_path / "pred.csv"
    source.write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256"):
        evidence._read_shooting(source, hashlib.sha256(b"changed").hexdigest())


def test_publish_cannot_replace_existing_or_other_staged_output(evidence, tmp_path):
    previous = tmp_path / "evidence.tmp"
    previous.write_text("independent")
    path = tmp_path / "evidence"
    evidence._publish(path, "first")
    with pytest.raises(FileExistsError):
        evidence._publish(path, "second")
    assert path.read_text() == "first" and previous.read_text() == "independent"


def test_event_cutoff_mismatch(evidence):
    g = SimpleNamespace(game_id="x", game_date=date(2022, 10, 21), season_start_year=2022)
    event = SimpleNamespace(
        opp_team_id="B",
        game_date=g.game_date,
        season_start_year=2022,
        forecast_origin_utc="2022-10-21T10:00:00+00:00",
    )
    with pytest.raises(ValueError, match="forecast_origin"):
        evidence._validate_event_forecast(event, g, "A", "B")


def test_cli_uses_frozen_hash_by_default(evidence, monkeypatch, tmp_path):
    import sys

    expected = "cbe167a79ae574d4e09eb4fe748a50d873d9ff64e6fe53016c7bac2daf89ba34"
    source = tmp_path / "changed.csv"
    source.write_bytes(b"mutated")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "cmd",
            "--data-root",
            str(tmp_path),
            "--output",
            str(tmp_path / "out"),
            "--shooting-predictions",
            str(source),
        ],
    )
    assert evidence.SHOOTING_SHA256 == expected
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        evidence.main()
    assert not (tmp_path / "out").exists()
