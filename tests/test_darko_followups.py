from datetime import UTC, date, datetime

import numpy as np

from bil.features.box import FEATURES, Appearance
from bil.models.availability_minutes import Member, RosterAt
from bil.models.darko.box_forecast import box_rates, pregame_roles
from bil.models.darko.career_projection import Panel, kalman_replay
from bil.models.darko.dpm import KalmanSkillTracker
from bil.models.darko.kalman_skills import StatKalmanParams
from bil.models.darko.oncourt_blend import blend_components
from bil.models.darko.rookie_prior import RookieAttributes, RookiePrior
from bil.models.team_outcomes import BoxIndex


def _params() -> dict[str, StatKalmanParams]:
    return {
        f.code: StatKalmanParams(f.code, 0.4, 1.0, 3.0, 0.01, 0.1, 0.1, float(f.scale))
        for f in FEATURES
    }


def _played(day: int, game: str, *, player: str = "1", pts: int = 10) -> Appearance:
    return Appearance(
        game,
        player,
        "100",
        "200",
        "regular",
        date(2024, 10, day),
        18 * 60_000,
        4,
        8,
        0,
        2,
        2,
        2,
        pts,
        1,
        3,
        2,
        1,
        1,
        0,
        2,
    )


def test_reference_blend_preserves_curve_and_common_center() -> None:
    box = np.array([[2.0, 1.0], [-1.0, -1.0], [1.0, 3.0]])
    on_off = np.array([[0.0, 0.0], [5.0, 2.0], [-2.0, 4.0]])
    exposure = np.array([0.0, 10000.0, 1.0e12])
    b = blend_components(box, on_off, exposure)
    np.testing.assert_allclose(b.on_off_share[1], [0.5, 0.625])
    np.testing.assert_allclose(b.combined[0], b.box[0])
    np.testing.assert_allclose(b.combined[2], b.on_off[2], atol=1.0e-6)
    np.testing.assert_allclose(b.combined, b.box * (1 - b.on_off_share) + b.on_off * b.on_off_share)
    np.testing.assert_allclose(
        np.average(b.combined, weights=exposure, axis=0), [0.0, 0.0], atol=1e-9
    )


def test_vectorized_kalman_replay_matches_dated_tracker() -> None:
    rows = [_played(1, "0022400001"), _played(3, "0022400002"), _played(4, "0022400003")]
    params = _params()
    tracker = KalmanSkillTracker(rows, params, {})
    pred, _ = kalman_replay(
        Panel.build(rows), params, date(2024, 10, 3), date(2024, 10, 5), date(2024, 10, 1)
    )
    for forecast, day in zip(pred, (3, 4), strict=True):
        np.testing.assert_allclose(forecast, tracker.advance_to(date(2024, 10, day)).means["1"])


def test_rookie_prior_does_not_use_future_or_missing_metadata() -> None:
    from bil.models.darko.dpm import RidgeModel

    origin = date(2024, 10, 5)
    prior = RookiePrior(date(2024, 7, 1), _params(), {"ast_per_36": RidgeModel(np.zeros(4), 5.0)})
    attributes = RookieAttributes(
        "1", date(2024, 10, 4), date(2003, 10, 4), 78, None, None, "undrafted"
    )
    assert prior.as_of(origin, "1", attributes)["ast_per_36"] == (5.0, 1.0)
    assert prior.as_of(date(2024, 10, 3), "1", attributes)["ast_per_36"] == (0.4, 1.0)
    assert prior.as_of(origin, "1")["ast_per_36"] == (0.4, 1.0)


def test_pregame_role_excludes_same_day_outcomes_and_uses_verified_membership() -> None:
    rows = [_played(1, "0022400001"), _played(3, "0022400002", player="2")]
    index = BoxIndex.build({2024: rows})
    day = date(2024, 10, 3)
    starts = {("0022400001", "100"): frozenset({1})}
    inferred = pregame_roles(index, starts, 2024, "100", day)
    assert list(inferred) == [1]
    assert inferred[1].probability_play == 2 / 3
    assert inferred[1].probability_start == 0.5

    roster = RosterAt(
        datetime(2024, 10, 3, 18, tzinfo=UTC),
        frozenset({"100"}),
        {
            2: Member(2, "100", "Rookie"),
        },
        (),
    )
    dated = pregame_roles(index, starts, 2024, "100", day, roster)
    assert list(dated) == [2]
    assert dated[2].minutes_if_playing == 16


def test_box_rates_use_shot_mix_and_add_rebounds() -> None:
    proj = np.array([0.5, 0.4, 0.8, 0.25, 20, 5, 6, 2, 3, 7, 1, 1, 2])
    np.testing.assert_allclose(box_rates(proj), [25, 10, 6, 2])
