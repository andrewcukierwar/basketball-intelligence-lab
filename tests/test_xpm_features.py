"""Tests for the xPM box and demographic prior and the rolling box layer (#353). Synthetic data."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pytest

from bil.features.box import MS_PER_36, Appearance, aggregate
from bil.models.darko.rookie_prior import RookieAttributes
from bil.models.xpm import features as xf

C = xf.COL


def sums_row(**kw: float) -> np.ndarray:
    row = np.zeros((1, len(xf.SUMS)))
    for k, v in kw.items():
        row[0, C[k]] = v
    return row


LEAGUE = np.zeros(len(xf.SUMS))
for _k, _v in dict(
    minutes=10_000.0, games=400.0, g_known=400.0, starts=100.0, poss=9_600.0, fg2m=900.0,
    fg2a=1800.0, fg3m=300.0, fg3a=900.0, ftm=500.0, fta=650.0, ast=600.0, oreb=250.0,
    dreb=800.0, stl=170.0, blk=110.0, tov=330.0, pf=500.0,
).items():  # fmt: skip
    LEAGUE[C[_k]] = _v


def test_padding_arithmetic_for_percentages_and_per36() -> None:
    row = sums_row(minutes=480.0, games=10, g_known=10, starts=10, fg3m=30, fg3a=100, ast=50)
    rates = xf.padded_rates(row, LEAGUE)[0]
    mu3 = 300.0 / 900.0
    assert rates[xf.RATE_CODES.index("fg3_pct")] == pytest.approx(
        (30 + 242.61 * mu3) / (100 + 242.61)
    )
    poss48 = 48 * 9_600.0 / 10_000.0
    x_min = 55.57 * 48 / poss48
    mu_ast = 600.0 / 10_000.0
    assert rates[xf.RATE_CODES.index("ast_per_36")] == pytest.approx(
        36 * (50 + x_min * mu_ast) / (480 + x_min)
    )
    assert rates[xf.RATE_CODES.index("mpg")] == pytest.approx((480 + 5 * 25.0) / (10 + 5))
    assert rates[xf.RATE_CODES.index("gs_share")] == pytest.approx((10 + 10 * 0.25) / (10 + 10))


def test_zero_minute_player_sits_at_league_rates_and_is_finite() -> None:
    rates = xf.padded_rates(sums_row(), LEAGUE)[0]
    assert np.all(np.isfinite(rates))
    assert rates[xf.RATE_CODES.index("fg3_pct")] == pytest.approx(300 / 900)
    assert rates[xf.RATE_CODES.index("mpg")] == pytest.approx(25.0)
    assert rates[xf.RATE_CODES.index("fta_per_36")] == pytest.approx(36 * 650 / 10_000)


def test_unpadded_rates_match_box_v1_features_and_new_features() -> None:
    games = [
        Appearance("0022200001", "7", "1", "2", "regular", date(2022, 10, 20), 30 * 60_000,
                   6, 14, 2, 5, 3, 4, 17, 1, 4, 5, 2, 1, 1, 3),
        Appearance("0022200010", "7", "1", "3", "regular", date(2022, 10, 25), 20 * 60_000,
                   3, 8, 1, 4, 0, 2, 7, 0, 2, 2, 1, 0, 2, 4),
    ]  # fmt: skip
    acc = aggregate(games).values()
    row = sums_row(
        minutes=50.0, games=2, g_known=2, starts=1,
        fg2m=(6 - 2) + (3 - 1), fg2a=(14 - 5) + (8 - 4), fg3m=3, fg3a=9, ftm=3, fta=6,
        ast=7, oreb=1, dreb=6, stl=1, blk=3, tov=3, pf=3 + 4,
    )  # fmt: skip
    # box-v1 rates are not defined for the second game's fg2 here: compare via totals instead
    rates = dict(zip(xf.RATE_CODES, xf.padded_rates(row, LEAGUE, x_scale=0.0)[0], strict=True))
    assert rates["fg3_pct"] == pytest.approx(acc["fg3_pct"].value)
    assert rates["ft_pct"] == pytest.approx(acc["ft_pct"].value)
    assert rates["fga_per_36"] == pytest.approx(acc["fga_per_36"].value)
    assert rates["ast_per_36"] == pytest.approx(acc["ast_per_36"].value)
    assert rates["pf_per_36"] == pytest.approx(acc["pf_per_36"].value)
    new = {f.code: f for f in xf.NEW_FEATURES}
    pts = sum(g.pts or 0 for g in games)
    assert rates["pts_per_36"] == pytest.approx(pts * 36 / 50)
    assert aggregate(games).values()["fg2_pct"].value == pytest.approx(rates["fg2_pct"])
    for code in ("pts_per_36", "fg3a_per_36", "usage_per_36", "ts_pct", "fta_rate"):
        value = aggregate_new(new[code], games)
        assert value == pytest.approx(rates[code]), code
    assert MS_PER_36 == 36 * 60_000


def aggregate_new(feature: xf.Feature, games: list[Appearance]) -> float:
    num = sum(feature.numerator(g) or 0 for g in games)
    den = sum(feature.denominator(g) or 0 for g in games)
    return num * feature.scale / den


def test_dated_parent_selection_uses_only_origins_closing_the_prior_season() -> None:
    closes = {
        "extended@2006-06-21": 2005,
        "extended@2007-06-15": 2006,
        "extended@2016-06-20": 2015,
        "extended@2023-06-13": 2022,
        "contiguous@2023-06-13": 2022,
    }
    pick = xf.origin_closing
    assert pick(closes, "extended", 2004) is None
    assert pick(closes, "extended", 2005) == "extended@2006-06-21"
    assert pick(closes, "extended", 2010) == "extended@2007-06-15"
    assert pick(closes, "extended", 2022) == "extended@2023-06-13"
    # an evaluation season (2023+) never reaches a later origin: output season s uses s - 1
    for season in (2023, 2024, 2025):
        assert pick(closes, "extended", season - 1) == "extended@2023-06-13"


def attrs_table() -> xf.AttributeTable:
    full = RookieAttributes("1", date(2020, 10, 20), date(1999, 3, 1), 80, 2020, 5, "lottery", None)
    unknown = RookieAttributes("2", date(2021, 10, 20), None, None, None, None, "missing", None)
    return xf.AttributeTable.from_rookie({"1": full, "2": unknown}, {"1": 2020, "2": 2021})


def test_demographics_match_rookie_attributes_design_and_gate_on_known_as_of() -> None:
    table = attrs_table()
    day = date(2021, 11, 1)
    got = table.demographics(
        np.array([1]), np.array([day.toordinal()]), np.zeros(len(xf.DEMO_COLUMNS))
    )[0]
    want = RookieAttributes(
        "1", date(2020, 10, 20), date(1999, 3, 1), 80, 2020, 5, "lottery"
    ).design(day)
    assert want is not None
    assert got[0] == pytest.approx(want[0])
    assert got[3] == pytest.approx(want[1])
    assert got[4] == pytest.approx(want[2])
    assert got[2] == 0.0 and got[7] == 0.0
    assert got[6] == pytest.approx(np.log1p(1))  # one season after the first
    # a date before known_as_of reads the record as of known_as_of, never earlier information
    early = table.demographics(np.array([1]), np.array([date(2019, 1, 1).toordinal()]), None)[0]
    debut = table.demographics(np.array([1]), np.array([date(2020, 10, 20).toordinal()]), None)[0]
    assert np.allclose(early, debut)
    # missing attributes are imputed and flagged
    fill = np.array([0.5, 0.25, 0.0, -0.5, 0, 0, 0, 0])
    miss = table.demographics(np.array([2]), np.array([date(2021, 11, 1).toordinal()]), fill)[0]
    assert miss[7] == 1.0 and miss[0] == 0.5 and miss[3] == -0.5


def synthetic_context(
    seasons: tuple[int, ...] = (2020, 2021),
    players: int = 8,
    debut: dict[int, int] | None = None,
    span: int = 150,
) -> xf.Context:
    """Box rows every other day for ``players`` players; ``debut[p]`` is a player's first season."""
    debut = debut or {}
    rng = np.random.default_rng(1)
    rows: list[tuple[int, int, int, bool, int, np.ndarray]] = []
    for season in seasons:
        opener = date(season, 10, 20).toordinal()
        for d in range(0, span, 2):
            for p in range(1, players + 1):
                if season < debut.get(p, 0):
                    continue
                vec = np.zeros(len(xf.SUMS))
                m = 20.0 + p
                vec[[C["minutes"], C["games"], C["g_known"]]] = (m, 1, 1)
                vec[C["starts"]] = float(p < 6)
                vec[C["fg2a"]], vec[C["fg2m"]] = rng.integers(3, 10), rng.integers(1, 4)
                vec[C["fg3a"]], vec[C["fg3m"]] = rng.integers(1, 7), rng.integers(0, 3)
                vec[C["fta"]], vec[C["ftm"]] = 3, 2
                vec[C["ast"]] = rng.integers(0, 6)
                vec[C["poss"]] = m * 2.0
                rows.append((season, opener + d, p, True, p, vec))
    box = xf.BoxTable(
        season=np.array([r[0] for r in rows]),
        day=np.array([r[1] for r in rows], dtype=np.int64),
        regular=np.array([r[3] for r in rows]),
        player=np.array([r[2] for r in rows], dtype=np.int64),
        team=np.array(["t"] * len(rows)),
        game=np.array(["g"] * len(rows)),
        values=np.vstack([r[5] for r in rows]),
    )
    attrs = xf.AttributeTable.from_rookie(
        {
            str(p): RookieAttributes(
                str(p),
                date(debut.get(p, seasons[0]), 10, 20),
                date(1995, 1, 1),
                78 + p % 5,
                None,
                None,
                "missing",
            )
            for p in range(1, players + 1)
        },
        {str(p): debut.get(p, seasons[0] - 1) for p in range(1, players + 1)},
    )
    return xf.Context.build(box, attrs)


def synthetic_parent() -> dict[str, xf.Parent]:
    rng = np.random.default_rng(2)
    out = {}
    for variant, demo in (("demo", True), ("box", False)):
        names = xf.column_names(demo)
        fits = {
            (m, s): xf.Ridge(
                names, np.zeros(len(names)), np.ones(len(names)), rng.normal(0, 0.1, len(names)),
                0.0, 1.0, 10,
            )
            for m in xf.MAPPINGS
            for s in xf.SIDES
        }  # fmt: skip
        out[variant] = xf.Parent("o", variant, np.zeros(len(xf.DEMO_COLUMNS)), fits, (2019,))
    return out


def test_rolling_box_window_is_strict_and_stays_inside_the_season() -> None:
    ctx = synthetic_context()
    parent = synthetic_parent()
    opener = date.fromordinal(ctx.opener[2021])
    d = date.fromordinal(opener.toordinal() + 60)
    snap = xf.rolling_box(ctx, parent, 2021, d)
    # the window is [opener + 0, d): games on or after d never count, nor 2020's games
    in_window = (
        (ctx.box.season == 2021)
        & (ctx.box.day >= opener.toordinal())
        & (ctx.box.day < d.toordinal())
    )
    expected = ctx.box.values[in_window & (ctx.box.player == 3), C["minutes"]].sum()
    got = snap["minutes_90"][list(snap["player_id"]).index(3)]
    assert got == pytest.approx(expected)
    # opener day: empty window, finite output, driven by P
    first = xf.rolling_box(ctx, parent, 2021, opener)
    assert np.all(first["minutes_90"] == 0)
    assert all(np.all(np.isfinite(v)) for v in first.values())


def test_future_games_cannot_change_earlier_rolling_values() -> None:
    ctx = synthetic_context()
    parent = synthetic_parent()
    d = date.fromordinal(ctx.opener[2021] + 40)
    before = xf.rolling_box(ctx, parent, 2021, d)
    keep = ctx.box.day < d.toordinal()
    short = xf.BoxTable(
        ctx.box.season[keep], ctx.box.day[keep], ctx.box.regular[keep], ctx.box.player[keep],
        ctx.box.team[keep], ctx.box.game[keep], ctx.box.values[keep],
    )  # fmt: skip
    ctx2 = xf.Context.build(short, ctx.attrs)
    after = xf.rolling_box(ctx2, parent, 2021, d)
    for key in ("p_off", "p_def", "b90_off", "b90_def", "box_p_off", "minutes_90"):
        assert np.allclose(before[key], after[key]), key


def test_returning_player_with_no_recent_games_gets_finite_league_level_box_rating() -> None:
    ctx = synthetic_context()
    parent = synthetic_parent()
    d = date.fromordinal(ctx.opener[2021] + 140)
    # drop player 3's games in the last 100 days before d: the window thins to nothing
    mask = ~(
        (ctx.box.player == 3) & (ctx.box.day >= d.toordinal() - 100) & (ctx.box.season == 2021)
    )
    thin = xf.BoxTable(
        *(getattr(ctx.box, f.name)[mask] for f in __import__("dataclasses").fields(xf.BoxTable))
    )
    ctx2 = xf.Context.build(thin, ctx.attrs)
    snap = xf.rolling_box(ctx2, parent, 2021, d)
    at = list(snap["player_id"]).index(3)
    assert snap["minutes_90"][at] == 0
    assert np.isfinite(snap["b90_off"][at]) and np.isfinite(snap["p_off"][at])


def test_ridge_ignores_constant_inputs_and_is_finite_without_labels_of_variance() -> None:
    x = np.column_stack([np.zeros(6), np.arange(6.0)])
    r = xf.fit_ridge(("a", "b"), x, np.arange(6.0), np.ones(6), 1.0)
    assert r.beta[0] == 0.0
    assert np.all(np.isfinite(r.predict(np.array([[1.0, 2.0]]))))


def test_b90_window_starts_ninety_days_back_once_past_the_opener() -> None:
    ctx = synthetic_context(span=240)
    parent = synthetic_parent()
    opener = ctx.opener[2021]
    d = opener + 150
    snap = xf.rolling_box(ctx, parent, 2021, date.fromordinal(d))
    window = (ctx.box.season == 2021) & (ctx.box.day >= d - 90) & (ctx.box.day < d)
    assert d - 90 > opener
    want = ctx.box.values[window & (ctx.box.player == 2), C["minutes"]].sum()
    assert snap["minutes_90"][list(snap["player_id"]).index(2)] == pytest.approx(want)
    full_season = ctx.box.values[
        (ctx.box.season == 2021) & (ctx.box.day < d) & (ctx.box.player == 2), C["minutes"]
    ].sum()
    assert want < full_season


def test_season_of_handles_the_2020_bubble() -> None:
    days = np.array(
        [date(2020, 7, 31), date(2020, 10, 5), date(2020, 12, 22), date(2021, 7, 1)],
        dtype="datetime64[D]",
    )
    ordinals = np.array([d.astype(object).toordinal() for d in days])
    assert list(xf.season_of(ordinals)) == [2019, 2019, 2020, 2021]
    assert list(xf.season_of(np.array([date(2019, 7, 1).toordinal()]))) == [2019]


def test_missing_source_seasons_raise_instead_of_falling_back() -> None:
    ctx = synthetic_context()
    parent = synthetic_parent()
    with pytest.raises(ValueError, match="no box rows"):
        xf.feature_matrix(ctx, "ahead", 2020, np.array([1]), demographics=False, impute=None)
    with pytest.raises(ValueError, match="previous-season"):
        xf.rolling_box(ctx, parent, 2020, date(2020, 12, 1))


def test_prior_as_of_filters_rows_dated_after_the_day() -> None:
    rows = {
        "player_id": np.array([1, 2, 3]),
        "as_of_day": np.array([100, 150, 200]),
        "p_off": np.array([0.1, 0.2, 0.3]),
    }
    got = xf.prior_as_of(rows, 150)
    assert list(got["player_id"]) == [1, 2]
    assert list(xf.prior_as_of(rows, 99)["player_id"]) == []


def tiny_labels() -> tuple[xf.Targets, dict[str, int], xf.Context]:
    debut = {p: 2006 for p in range(21, 31)}
    ctx = synthetic_context(tuple(range(2004, 2010)), 30, debut, span=60)
    rng = np.random.default_rng(5)
    closes = {
        "extended@2006-06-21": 2005,
        "extended@2007-06-15": 2006,
        "extended@2008-06-18": 2007,
    }
    targets: xf.Targets = {}
    for origin, close in closes.items():
        label = {}
        for season in range(2005, close + 1):
            for p in range(1, 31):
                if season >= debut.get(p, 0):
                    label[(season, p)] = (
                        float(rng.normal(0, 1.5)),
                        float(rng.normal(0, 1)),
                        400.0,
                        400.0,
                    )
        targets[origin] = label
    return targets, closes, ctx


def test_dated_parents_and_falsification_run_end_to_end() -> None:
    targets, closes, ctx = tiny_labels()
    alpha = {f"{m}/{s}": 1.0 for m in xf.MAPPINGS for s in xf.SIDES}
    parents, used = xf.dated_parents(ctx, targets, closes, alpha, (2005, 2006, 2007, 2009))
    assert parents[2005] is None and used[2005] is None
    assert used[2006] == "extended@2006-06-21" and used[2009] == "extended@2008-06-18"
    parent = parents[2009]
    assert parent is not None and parent["demo"].label_seasons == (2005, 2006, 2007)
    assert parent["box"].fits[("ahead", "off")].names == xf.column_names(False)
    result = xf.falsify_demographics(ctx, targets, closes, alpha, resamples=50)
    assert set(result["folds"]) == {"2006", "2007"}
    for name in ("all", "rookie", "low_experience"):
        entry = result["slices"][name]
        assert entry["demo"]["rows"] > 0
        assert np.isfinite(entry["paired"]["total"]["box_minus_demo_mse"])
    rows = xf.prior_rows(ctx, parents[2009] or {}, 2009)
    assert np.all(np.isfinite(rows["p_off"])) and "after_opener" in rows


DATA = Path("/Volumes/Mini SSD/code/basketball-intelligence-lab/data")


@pytest.mark.skipif(
    not (DATA / "raw/nba-draft-2026-12-07/manifest.json").exists(), reason="private warehouse"
)
def test_load_attributes_wires_the_pinned_draft_history_without_leaks() -> None:
    digests: dict[str, str] = {}
    box = xf.load_box(DATA, digests)
    table = xf.load_attributes(DATA, box, digests)
    first_day = {}
    for i in np.argsort(box.day, kind="stable"):
        first_day.setdefault(int(box.player[i]), int(box.day[i]))
    rookies = np.array(
        [p for p, d in first_day.items() if date.fromordinal(d) >= date(2022, 10, 1)
         and date.fromordinal(d) < date(2023, 7, 1)]
    )  # fmt: skip
    at = table.position(rookies)
    assert np.all(at >= 0)
    known = np.isfinite(table.pick[at]) | (table.undrafted[at] > 0)
    assert known.all()  # 100% of 2022-23 rookies carry a drafted pick or an undrafted flag
    drafted = np.isfinite(table.pick[at])
    assert drafted.sum() > 30 and (table.pick[at][drafted] <= 60).all()
    # the draft is known only from its own date: demographics at the debut read the pick
    demo = table.demographics(rookies, table.known_as_of[at], None)
    assert np.all(demo[drafted, 4] > 0)


# --- #425: demographics imputation, daily schedule end, returning veterans ---------------------


def test_known_age_survives_missing_height() -> None:
    """A known birth date with no height keeps the real age terms; only height is imputed."""
    vet = RookieAttributes("3", date(2005, 10, 20), date(1985, 1, 1), None, 2005, 10, "lottery")
    table = xf.AttributeTable.from_rookie({"3": vet}, {"3": 2005})
    fill = np.array([0.5, 0.25, 0.0, -0.5, 0, 0, 0, 0])
    day = date(2023, 1, 1)
    got = table.demographics(np.array([3]), np.array([day.toordinal()]), fill)[0]
    age = (day.toordinal() - date(1985, 1, 1).toordinal()) / 365.2425
    assert got[0] == pytest.approx((age - 21.0) / 3.0)
    assert got[1] == pytest.approx(((age - 21.0) / 3.0) ** 2)
    assert got[2] == pytest.approx((age - xf.AGE_HINGE) / 3.0) and got[2] > 0
    assert got[3] == -0.5 and got[7] == 1.0
    # the reverse: known height, unknown birth date keeps the height (the age of this veteran,
    # 15+ seasons in, is the rookie mean plus 15 years under #454)
    tall = RookieAttributes("4", date(2005, 10, 20), None, 83, 2005, 10, "lottery")
    table = xf.AttributeTable.from_rookie({"4": tall}, {"4": 2005})
    got = table.demographics(np.array([4]), np.array([day.toordinal()]), fill)[0]
    assert got[0] == pytest.approx(0.5 + 15 / 3.0)
    assert got[3] == pytest.approx(1.0) and got[7] == 1.0


def test_daily_schedule_runs_to_the_last_regular_season_date() -> None:
    from bil.models.xpm import rolling as xr

    ctx = synthetic_context(seasons=(2022, 2023), span=200)
    weekly = {
        str(s): [date.fromordinal(ctx.opener[s] + 7 * k).isoformat() for k in range(25)]
        for s in (2022, 2023)
    }  # the last weekly cutoff is opener + 168
    out = xr.cutoff_schedule({"schedule": weekly}, ctx)
    assert out[2022] == [date.fromisoformat(d) for d in weekly["2022"]]  # tuning: weekly
    last = date.fromordinal(int(ctx.box.day[ctx.box.season == 2023].max()))
    assert last.toordinal() == ctx.opener[2023] + 198
    days = out[2023]
    assert days[0] == date.fromordinal(ctx.opener[2023]) and days[-1] == last
    assert all((b - a).days == 1 for a, b in zip(days, days[1:], strict=False))


def test_returning_veteran_who_missed_last_season_stays_in_the_universe() -> None:
    ctx = synthetic_context(seasons=(2019, 2020, 2021))
    gone = (ctx.box.player == 3) & (ctx.box.season == 2020)
    # player 3 also sits out the first 30 days of 2021
    late = (ctx.box.player == 3) & (ctx.box.season == 2021) & (ctx.box.day < ctx.opener[2021] + 30)
    keep = ~(gone | late)
    import dataclasses

    box = xf.BoxTable(*(getattr(ctx.box, f.name)[keep] for f in dataclasses.fields(xf.BoxTable)))
    ctx = xf.Context.build(box, ctx.attrs)
    parent = synthetic_parent()
    back = int(box.day[(box.player == 3) & (box.season == 2021)].min())
    for day in (ctx.opener[2021], back):
        snap = xf.rolling_box(ctx, parent, 2021, date.fromordinal(day))
        assert 3 in snap["player_id"].tolist(), date.fromordinal(day)
        at = snap["player_id"].tolist().index(3)
        assert np.isfinite(snap["p_off"][at]) and snap["minutes_90"][at] == 0
    # membership is strictly as of the cutoff: dropping his 2021 games changes nothing earlier
    early = xf.rolling_box(ctx, parent, 2021, date.fromordinal(ctx.opener[2021]))
    future = ~((box.player == 3) & (box.season == 2021))
    short = xf.BoxTable(*(getattr(box, f.name)[future] for f in dataclasses.fields(xf.BoxTable)))
    same = xf.rolling_box(xf.Context.build(short, ctx.attrs), parent, 2021,
                          date.fromordinal(ctx.opener[2021]))  # fmt: skip
    assert early["player_id"].tolist() == same["player_id"].tolist()


def test_players_gone_past_the_r_horizon_leave_the_universe() -> None:
    ctx = synthetic_context(seasons=(2014, 2019, 2020, 2021), players=4)
    import dataclasses

    keep = ~((ctx.box.player == 2) & (ctx.box.season >= 2019))  # last played in 2014-15
    box = xf.BoxTable(*(getattr(ctx.box, f.name)[keep] for f in dataclasses.fields(xf.BoxTable)))
    ctx = xf.Context.build(box, ctx.attrs)
    snap = xf.rolling_box(ctx, synthetic_parent(), 2021, date.fromordinal(ctx.opener[2021]))
    assert 2 not in snap["player_id"].tolist()


def test_veteran_with_unknown_birth_gets_rookie_mean_age_plus_seasons() -> None:
    """#454: an unknown birth date three seasons after debut is imputed as the rookie mean age
    plus three years, with consistent age terms; a rookie keeps the column means."""
    table = attrs_table()
    fill = np.array([0.5, 0.25, 0.1, -0.5, 0, 0, 0, 0])
    rookie = table.demographics(np.array([2]), np.array([date(2021, 11, 1).toordinal()]), fill)[0]
    assert rookie[:4].tolist() == [0.5, 0.25, 0.1, -0.5]
    vet = table.demographics(np.array([2]), np.array([date(2024, 11, 1).toordinal()]), fill)[0]
    z = 0.5 + 3 / 3.0
    assert vet[0] == pytest.approx(z) and vet[1] == pytest.approx(z**2)
    assert vet[2] == 0.0  # 21 + 3 * 1.5 = 25.5 is below the hinge
    assert vet[3] == -0.5 and vet[7] == 1.0
    assert vet[6] == pytest.approx(np.log1p(3))
    old = table.demographics(np.array([2]), np.array([date(2040, 11, 1).toordinal()]), fill)[0]
    z_cap = 0.5 + 15 / 3.0  # 19 seasons since debut cap at 15
    age = 21.0 + 3.0 * z_cap
    assert old[0] == pytest.approx(z_cap) and old[1] == pytest.approx(z_cap**2)
    assert old[2] == pytest.approx((age - xf.AGE_HINGE) / 3.0) and old[2] > 0
    # uncapped hinge: rookie mean age 33 (z = 4) plus 3 seasons is 36
    hinge = table.demographics(
        np.array([2]),
        np.array([date(2024, 11, 1).toordinal()]),
        np.array([4.0, 16, 0, 0, 0, 0, 0, 0]),
    )[0]
    assert hinge[2] == pytest.approx((36.0 - xf.AGE_HINGE) / 3.0)
    # an unknown player (no record) keeps the means; impute=None keeps zeros
    absent = table.demographics(np.array([9]), np.array([date(2024, 11, 1).toordinal()]), fill)[0]
    assert absent[:3].tolist() == [0.5, 0.25, 0.1]
    bare = table.demographics(np.array([2]), np.array([date(2024, 11, 1).toordinal()]), None)[0]
    assert bare[:3].tolist() == [0.0, 0.0, 0.0]


def test_age_imputation_is_aligned_in_a_mixed_batch() -> None:
    """#454: one call mixing a known-age veteran, an unknown-age veteran and rookie, and an
    absent player imputes each row by its own rule."""
    known = RookieAttributes("1", date(2015, 10, 20), date(1995, 1, 1), 80, 2015, 5, "lottery")
    vet = RookieAttributes("2", date(2016, 10, 20), None, 79, 2016, None, "missing")
    rookie = RookieAttributes("3", date(2021, 10, 20), None, None, 2021, None, "missing")
    table = xf.AttributeTable.from_rookie(
        {"1": known, "2": vet, "3": rookie}, {"1": 2015, "2": 2016, "3": 2021}
    )
    fill = np.array([0.5, 0.25, 0.1, -0.5, 0, 0, 0, 0])
    day = date(2021, 11, 1).toordinal()
    got = table.demographics(np.array([3, 9, 2, 1]), np.full(4, day), fill)
    assert got[0, :3].tolist() == [0.5, 0.25, 0.1]  # rookie
    assert got[1, :3].tolist() == [0.5, 0.25, 0.1]  # absent
    assert got[2, 0] == pytest.approx(0.5 + 5 / 3.0)  # five seasons since 2016
    age = (day - date(1995, 1, 1).toordinal()) / 365.2425
    assert got[3, 0] == pytest.approx((age - 21.0) / 3.0)  # known age kept
    assert got[2, 3] == pytest.approx((79 - 78) / 5.0) and got[3, 7] == 0.0
