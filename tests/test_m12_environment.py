from dataclasses import replace
from datetime import UTC, date, datetime

import numpy as np
import pytest

from bil.evaluation import m12_environment as env


def row(**kwargs):
    r = dict(
        game_id="002abc",
        game_date=date(2022, 3, 13),
        season=2021,
        team_id=1,
        opponent_id=2,
        designated_home=True,
        neutral_site=False,
        venue_id="sky",
        city="Denver",
        timezone="America/Denver",
        venue_role="home",
        trip_game=2,
        venue_elevation_city_ft=5280.0,
        denver_or_salt_lake=True,
        previous_game_date=date(2022, 3, 12),
        rest_days=0,
        b2b=True,
        three_in_four=True,
        four_in_six=False,
        travel_miles=800.0,
        standings_through=date(2022, 3, 11),
        win_pct=0.6,
        games_back_cutoff=-1.0,
        eliminated_by_wins_bound=False,
        tip=datetime(2022, 3, 13, 20, tzinfo=UTC),
    )
    return r | kwargs


def pair(**kwargs):
    h = row(**kwargs)
    return [
        h,
        h | dict(team_id=2, opponent_id=1, designated_home=False, venue_role="away", trip_game=4),
    ]


def prior(zone):
    return row(
        game_id="002older", game_date=date(2022, 3, 12), timezone=zone, previous_game_date=None
    )


def test_dst_and_previous_arena_clock():
    # Same club on both dates. The prior arena, not franchise or home status, sets travel.
    assert env.hour(row()["tip"], "America/Denver") == 14
    assert env.side(row(), prior("America/Denver"))["east"] == 0
    east = env.side(row(), prior("America/Phoenix"))
    assert east["east"] == 1 and east["early_shift"] == 1 and east["early"] == 3
    west = env.side(row(), prior("America/New_York"))
    assert west["west"] == 2 and west["early_shift"] == -2
    assert env.hour(datetime(2022, 11, 6, 20, tzinfo=UTC), "America/Denver") == 13
    with pytest.raises(ValueError):
        env.side(row(tip=datetime(2022, 3, 13)), None)


def test_rescheduled_game_ignores_stale_time():
    stale = row(tip=datetime(2022, 3, 10, 20, tzinfo=UTC))
    fields = env.side(stale, prior("America/Phoenix"))
    assert fields["missing_tip"] == 1
    assert fields["early"] == fields["early_shift"] == 0
    assert fields["east"] == 1 and fields["b2b"] == 1


def test_opening_missing_and_neutral():
    first = env.side(
        row(
            previous_game_date=None,
            rest_days=None,
            travel_miles=None,
            b2b=False,
            tip=None,
            win_pct=None,
            standings_through=None,
        ),
        None,
    )
    assert first["unknown_route"] == first["missing_tip"] == 1
    assert first["miles"] == first["record"] == first["extra_rest"] == 0
    rows = pair(neutral_site=True)
    for r in rows:
        r.update(venue_role="neutral", trip_game=None)
    ctx = env.contexts(rows)["002abc"]
    assert ctx.neutral and not ctx.supported
    assert ctx.values["city"] == ctx.values["road"] == 0
    assert not any(k.startswith(("home:", "venue:")) for k in ctx.values)
    assert env.contexts(pair())["002abc"].values["road"] == -3


@pytest.mark.parametrize(
    "change",
    [
        {"standings_through": date(2022, 3, 13)},
        {"previous_game_date": date(2022, 3, 15)},
        {"venue_elevation_city_ft": 1609.0},
        {"standings_through": None},
    ],
)
def test_guard(change):
    with pytest.raises(ValueError):
        env.side(row(**change), None)


def test_altitude_exposure():
    assert env.side(row(), prior("America/Denver"))["recent_high"] == 1
    assert env.side(row(rest_days=3), prior("America/Denver"))["recent_high"] == 0
    assert env.side(row(), None)["recent_high"] == 0


def test_future_schedule_and_grading_invariance():
    early = pair()
    future = pair(
        game_id="002def", game_date=date(2022, 3, 17), previous_game_date=date(2022, 3, 13)
    )
    first = env.contexts(early + future)["002abc"]
    future[0].update(win_pct=0.8)
    early[0].update(postgame_attendance=5500, postgame_empty_reported=False)
    assert env.contexts(future + early)["002abc"] == first
    assert not any("postgame" in k for k in env.FIELDS)
    with pytest.raises(ValueError):
        env.contexts(early + early)
    with pytest.raises(ValueError):
        env.contexts([early[0], early[1] | {"opponent_id": 66}])


def test_fit_clock_and_shared_margin():
    train = env.contexts(pair())["002abc"]
    params = env.models([train], np.array([1.0]))
    later = replace(train, day=date(2023, 12, 2), season=2023)
    with pytest.raises(ValueError):
        env.models([later], np.array([1.0]))
    p = env.predict([later], np.array([2.0]), params)
    assert p[0, 0] == 2.0
    assert "record" not in params["adjusted_schedule"]
    assert "east" not in params["adjusted_race"]
    assert "home:1" in params["adjusted"] and "venue:sky" in params["adjusted"]
    assert "venue:sky" not in params["basic"]
    assert (
        env.predict([later, replace(later, values={"b2b": 1.0})], np.array([2.0, 9.0]), params)[
            0
        ].tolist()
        == p[0].tolist()
    )


def test_week_resampling_recomputes_rmse_and_weights_games():
    losses = np.array([[[4.0, 1.0]], [[16.0, 3.0]], [[1.0, 8.0]]])
    got = env.resample(losses, [0, 0, 1], 10)
    for sample, picks in zip(
        got, np.random.default_rng(535).integers(2, size=(10, 2)), strict=True
    ):
        combined = np.concatenate([losses[:2] if x == 0 else losses[2:] for x in picks])
        expected = combined.mean(axis=0)
        expected[:, 0] **= 0.5
        np.testing.assert_allclose(sample, expected)


def test_scoring_and_no_sample():
    r = env.contexts(pair())["002abc"]
    names = list(env.models([r], np.array([4.0])))
    p = np.zeros((1, len(names)))
    p[0, names.index("adjusted_schedule")] = 2
    out = env.score([r], p, np.array([5.0]), 10.0, names, 10)
    assert out["scores"]["adjusted"] == pytest.approx([5, np.log(2)])
    assert out["contrasts"]["adjusted_schedule"]["delta"][0] == -2
    assert env.score([], p, np.array([]), 10.0, names, 10)["scores"] is None
    with pytest.raises(ValueError):
        env.score([r], p, np.array([0.0]), 10.0, names, 10)


def test_pins(tmp_path):
    path = tmp_path / "data"
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="drift"):
        env.checked(path, "0" * 64)
