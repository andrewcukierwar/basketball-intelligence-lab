"""JALEN v2: corrected prior, talent stacking, starting fives and runner rules (#909, #915, #916)."""

from __future__ import annotations

import argparse
import shutil
from dataclasses import replace
from datetime import date, timedelta
from itertools import combinations, product
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import numpy as np
import pytest
from test_bil_xrapm_pure import DAYS, MONDAY, PLAYERS, N, box, panel

from bil.evaluation import bil_joint_run as joint
from bil.evaluation import jalen_v2_run as run
from bil.evaluation.sub13_baseline import Forecast
from bil.models import bil_xrapm_pure as pure
from bil.models import jalen_v2 as m
from bil.models.starting_fives import Fives

ALL = [d for days in DAYS.values() for d in days]
STEPS = [(y, d) for y, days in DAYS.items() for d in days]
SHRINK = 0.85


def blocks(change_from: int | None = None) -> list[pure.Block]:
    out = []
    for season, days in DAYS.items():
        z = panel(season, days, season)
        if change_from is not None:
            z["y_pp100"] = np.where(z["known_ord"] >= change_from, 900.0, z["y_pp100"])
        y = np.column_stack([z["y_pp100"], z["y_luck_pp100"], z["y_luck_pp100"]])
        out += pure.season_blocks(season, z, PLAYERS, pure.daily, y)
    return out


def flat_prior() -> dict[int, tuple[np.ndarray, np.ndarray]]:
    rng = np.random.default_rng(1)
    return {d: (rng.normal(size=(N, 3)), rng.normal(size=(N, 3))) for d in ALL}


# --- Signals and the corrected prior ----------------------------------------------------------------


def test_signals_use_earlier_games_only() -> None:
    logs = box(ALL)
    cut = MONDAY + 12
    late = logs.values.copy()
    late[logs.day >= cut] *= 3
    a = m.signals(logs, PLAYERS, STEPS, {101: MONDAY - 9000}, 2005)
    b = m.signals(replace(logs, values=late), PLAYERS, STEPS, {101: MONDAY - 9000}, 2005)
    assert a[cut].shape == (N, len(m.SIGNALS))
    for day in ALL:
        assert np.array_equal(a[day], b[day]) == (day <= cut)


def test_signals_read_age_load_and_time_missed() -> None:
    day = MONDAY + 60
    logs = pure.BoxLogs(
        np.array([101, 101, 102]),
        np.array([MONDAY, MONDAY + 40, MONDAY + 59]),
        np.zeros((3, len(pure._COLUMNS))),
    )
    logs.values[:, pure._C["min"]] = [30, 30, 36]
    age = 38 * 365.25
    x = m.signals(logs, PLAYERS, [(2005, day)], {101: int(day - age)}, 2005)[day]
    first = dict(zip(m.SIGNALS, x[0], strict=True))
    assert first["past 32"] == pytest.approx(4, abs=0.01)
    assert first["past 35"] == pytest.approx(3, abs=0.01)
    assert first["missed time"] == pytest.approx(2 * 40 / 30)  # back after 40 days, not yet decayed
    assert first["veteran mileage"] == pytest.approx(np.log1p(0.06))
    never = dict(zip(m.SIGNALS, x[5], strict=True))
    assert never["no recent game"] == 2 and never["new to the league"] == 2


def test_corrected_prior_is_a_ridge_on_earlier_days(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(m, "FIRST_SIGNALS", 2005)
    s = m.Settings(penalty=50.0)
    made, prior = blocks(), flat_prior()
    rng = np.random.default_rng(2)
    given = {d: rng.normal(size=(N, len(m.SIGNALS))) for d in ALL}
    out = m.corrected_prior(made, prior, given, SHRINK, s)

    # The last day by one direct solve: each season has its own league average.
    k, last = len(m.SIGNALS), ALL[-1]
    size = 2 + 8 + 2 * k
    gram = np.diag(np.r_[np.zeros(2), np.full(8, s.context_penalty), np.full(2 * k, s.penalty)])
    right = np.zeros((size, 3))
    for b in made:
        if b.week >= last:
            continue
        p = b.players.size
        into = np.zeros((pure.FIXED + 2 * p, size))
        into[0, b.season - 2005] = 1
        into[1:9, 2:10] = np.eye(8)
        into[pure.FIXED : pure.FIXED + p, 10 : 10 + k] = given[b.week][b.players]
        into[pure.FIXED + p :, 10 + k :] = given[b.week][b.players]
        known = np.zeros((pure.FIXED + 2 * p, 3))
        known[pure.FIXED : pure.FIXED + p] = SHRINK * prior[b.week][0][b.players]
        known[pure.FIXED + p :] = SHRINK * prior[b.week][1][b.players]
        gram += into.T @ b.gram @ into
        right += into.T @ (b.moment - b.gram @ known)
    weights = np.linalg.solve(gram, right)[10:]
    np.testing.assert_allclose(
        SHRINK * (out[last][0] - prior[last][0]), given[last] @ weights[:k], atol=1e-8
    )
    np.testing.assert_allclose(
        SHRINK * (out[last][1] - prior[last][1]), given[last] @ weights[k:], atol=1e-8
    )
    np.testing.assert_allclose(out[ALL[0]][0], prior[ALL[0]][0], atol=1e-12)


def test_corrected_prior_never_sees_its_own_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(m, "FIRST_SIGNALS", 2005)
    cut, prior = MONDAY + 12, flat_prior()
    given = {d: np.random.default_rng(d).normal(size=(N, len(m.SIGNALS))) for d in ALL}
    a, b = (
        m.corrected_prior(blocks(c), prior, given, SHRINK, m.Settings(penalty=5.0))
        for c in (None, cut)
    )
    for day in ALL:
        assert np.array_equal(a[day][0], b[day][0]) == (day <= cut)


# --- Stacking ---------------------------------------------------------------------------------------


def snapshot(day: int, seed: int = 4) -> pure.Snapshot:
    rng = np.random.default_rng(seed)
    o, d = rng.normal(0, 3, N), rng.normal(0, 2, N)
    team = np.zeros((2, pure.TEAMS))
    team[:, :2] = rng.normal(size=(2, 2))
    return pure.Snapshot(
        day, day - 1, PLAYERS, o - o.mean(), d - d.mean(), team[0], team[1], np.ones((N, 3))
    )


def planted(rule: m.Stacking, size: int = 40_000) -> tuple[dict[str, Any], pure.Snapshot]:
    z = panel(2016, [MONDAY], 7)
    z = {k: np.resize(v, (size, *v.shape[1:])) for k, v in z.items()}
    rng = np.random.default_rng(8)
    pick = np.argsort(rng.random((size, 12)), axis=1)[:, :5]
    flip = z["offense_team"] - pure.FIRST_TEAM_ID
    z["seg_offense"] = PLAYERS[pick + 12 * flip[:, None]]
    z["seg_defense"] = PLAYERS[pick[:, ::-1] + 12 * (1 - flip)[:, None]]
    z["seg_possession"], z["seg_share"] = np.arange(size), np.ones(size)
    snap = snapshot(MONDAY)
    o = snap.offense[z["seg_offense"] - 101]
    d = snap.defense[z["seg_defense"] - 101].sum(1)
    points = 110 + o.sum(1) - d + rule.crowding * o.sum(1) ** 2 + rule.star * o.max(1)
    points += rule.clash * o.sum(1) * d + rng.normal(0, 1, size)
    return {**z, "y_pp100": points, "y_luck_pp100": points}, snap


def test_stacking_recovers_planted_terms() -> None:
    want = m.Stacking(crowding=-0.03, star=0.4, clash=-0.02)
    z, snap = planted(want)
    got = m.stacking([m.lineup_moments(z, {MONDAY: snap})], m.Settings(stacking_pull=0.0))
    assert got.crowding == pytest.approx(want.crowding, abs=0.002)
    assert got.star == pytest.approx(want.star, abs=0.03)
    assert got.clash == pytest.approx(want.clash, abs=0.002)


def test_stacking_skips_playoffs_and_days_without_ratings() -> None:
    z, snap = planted(m.ADDITIVE, 2000)
    assert m.stacking([]) == m.ADDITIVE
    assert m.stacking([m.lineup_moments(z, {MONDAY + 1: snap})]) == m.ADDITIVE
    z["regular"] = np.zeros_like(z["regular"])
    assert m.stacking([m.lineup_moments(z, {MONDAY: snap})]) == m.ADDITIVE


def test_additive_sides_equal_the_old_projection() -> None:
    snap = snapshot(MONDAY)
    home = {int(p): 240 / 9 for p in PLAYERS[:8]} | {999: 240 / 9}  # 999 has no rating
    away = {int(p): 20.0 for p in PLAYERS[12:]}
    first = pure.FIRST_TEAM_ID
    got = m.stacked_sides(snap, (home, away), (first, first + 1), m.ADDITIVE)
    want = (*pure.project(snap, home, first), *pure.project(snap, away, first + 1))
    np.testing.assert_allclose(got, want, atol=1e-12)


def test_stacked_sides_match_five_players_on_the_floor() -> None:
    snap, first = snapshot(MONDAY), pure.FIRST_TEAM_ID
    home = {int(p): 48.0 for p in PLAYERS[:5]}
    away = {int(p): 48.0 for p in PLAYERS[12:17]}
    rule = m.Stacking(crowding=-0.02, star=0.3, clash=-0.01, offense=1.1, defense=0.9)
    ho, hd, ao, ad = m.stacked_sides(snap, (home, away), (first, first + 1), rule)
    o, d = snap.offense, snap.defense
    mine, theirs = o[:5].sum(), d[12:17].sum()
    # Points per 100 for the home offense against the away defense.
    want = 1.1 * mine - 0.9 * theirs - 0.02 * mine**2 + 0.3 * o[:5].max() - 0.01 * mine * theirs
    want += snap.team_offense[0] - snap.team_defense[1]
    assert ho - ad == pytest.approx(want)
    # The clash is split evenly: half off the home offense, half onto the away defense.
    plain = snap.team_offense[0] + 1.1 * mine - 0.02 * mine**2 + 0.3 * o[:5].max()
    assert ho == pytest.approx(plain - 0.005 * mine * theirs)
    assert ad == pytest.approx(snap.team_defense[1] + 0.9 * theirs + 0.005 * mine * theirs)
    # And the away offense against the home defense, by symmetry.
    swapped = m.stacked_sides(snap, (away, home), (first + 1, first), rule)
    np.testing.assert_allclose((ao, ad, ho, hd), swapped)


def test_floor_averages_match_enumeration() -> None:
    rating, on = np.array([4.0, 1.0, -2.0]), np.array([0.5, 0.75, 0.25])
    best = total = 0.0
    for who in product([0, 1], repeat=3):
        chance = np.prod(np.where(who, on, 1 - on))
        if any(who):
            best += chance * rating[np.array(who, bool)].max()
            total += chance
    assert m._best_on_floor(rating, on) == pytest.approx(best / total)
    assert m._squared_sum(rating, np.ones(3)) == pytest.approx(9.0)


def test_squared_sum_matches_every_five_man_lineup() -> None:
    # Four certain players and two who share the fifth place.
    rating = np.array([0.0, 0.0, 0.0, 0.0, 1.0, -1.0])
    assert m._squared_sum(rating, np.array([1, 1, 1, 1, 0.5, 0.5])) == pytest.approx(1.0)
    rating = np.random.default_rng(5).normal(0, 3, 9)
    lineups = [sum(rating[list(c)]) ** 2 for c in combinations(range(9), 5)]
    assert m._squared_sum(rating, np.full(9, 5 / 9)) == pytest.approx(np.mean(lineups))


# --- Starting fives ---------------------------------------------------------------------------------


def taught() -> Fives:
    f = Fives()
    for _ in range(4):
        f.learn("1", {1: 30.0}, {1, 2, 3, 4, 5}, {1, 2, 3, 4, 5, 6})
    return f


def test_a_regular_left_off_the_five_loses_minutes() -> None:
    f = taught()
    given = {1: 36.0, 2: 34.0, 3: 30.0, 4: 30.0, 5: 30.0, 6: 40.0, 7: 40.0}
    out = f.minutes("1", given, {2, 3, 4, 5, 6})
    assert sum(out.values()) == pytest.approx(240)
    assert out[1] / out[2] == pytest.approx(36 * f.odds / 34)  # f.odds is 0.5 before any miss
    assert out[7] / out[2] == pytest.approx(40 / 34)  # a reserve is not a surprise


def test_an_incomplete_five_changes_nothing() -> None:
    given = {1: 36.0, 2: 34.0}
    for five in (None, set(), {1, 2, 3, 4}, {1, 2, 3, 4, 5, 6}):
        assert taught().minutes("1", given, five) == given


def test_low_and_unlisted_starters_get_a_starters_share() -> None:
    given = {1: 40.0, 2: 40.0, 3: 40.0, 4: 4.0}
    out = Fives().minutes("1", given, {1, 2, 3, 4, 5})
    assert out[4] / out[1] == pytest.approx(16 / 40)
    assert out[5] / out[1] == pytest.approx(18 / 40)


def test_official_inactive_players_get_zero_minutes_without_touching_starters() -> None:
    f = taught()
    given = {1: 36.0, 2: 34.0, 3: 30.0, 4: 30.0, 5: 30.0, 6: 40.0, 7: 40.0}
    baseline = f.minutes("1", given, {2, 3, 4, 5, 6})
    assert f.minutes("1", given, {2, 3, 4, 5, 6}, inactive=()) == baseline
    out = f.minutes("1", given, {2, 3, 4, 5, 6}, inactive={1, 7, 2})
    assert sum(out.values()) == pytest.approx(240)
    assert out[1] == 0.0 and out[7] == 0.0
    assert out[2] > 0.0  # a confirmed starter is never zeroed even if defensively overlapping
    assert out[6] > baseline[6]  # remaining active players absorb the inactive minutes


def game(i: int, day: date, season: int = 2024) -> Any:
    return SimpleNamespace(
        game_id=i, day=day, season=season, home_team="1610612737", away_team="1610612738",
        margin=float(i % 7 - 3), neutral=False, week_monday_ord=day.toordinal() // 7,
    )  # fmt: skip


def test_fives_learn_only_after_the_day_is_over() -> None:
    day = date(2024, 11, 1)
    games = [game(i, day + timedelta(days=i // 2)) for i in range(12)]
    teams = ("1610612737", "1610612738")
    projected = {(g.game_id, t): {p: 30.0 for p in range(8)} for g in games for t in teams}
    five = {k: {0, 1, 2, 3, 4} if k[0] < 8 else {1, 2, 3, 4, 5} for k in projected}
    full = run.Played(five, {k: {p: 30.0 for p in range(8)} for k in projected})
    sat = {k: ({p: 30.0 for p in range(1, 8)} if k[0] >= 8 else v) for k, v in full.minutes.items()}
    a = run.with_fives(games, projected, full)
    b = run.with_fives(games, projected, run.Played(five, sat))
    for k in projected:
        assert (a[k] == b[k]) == (k[0] < 10)  # games 8 and 9 share the first changed day


# --- Runner -----------------------------------------------------------------------------------------


def test_player_cards_scale_with_earlier_seasons_only() -> None:
    teams = [str(pure.FIRST_TEAM_ID + t) for t in range(30)]
    rng = np.random.default_rng(3)
    games, minutes, five = [], {}, {}
    skill = rng.normal(0, 4, 30)
    for y in (2018, 2019):
        for i in range(300):
            h, a = rng.choice(30, 2, replace=False) if i >= 30 else (i, (i + 1) % 30)
            g = game(y * 1000 + i, date(y, 11, 1) + timedelta(days=i // 10), y)
            g.home_team, g.away_team = teams[h], teams[a]
            g.margin = float(skill[h] - skill[a] + rng.normal())
            games.append(g)
            for t in (h, a):
                minutes[g.game_id, teams[t]] = {int(t) * 10 + j: 48.0 for j in range(5)}
    ids = np.array([t * 10 + j for t in range(30) for j in range(5)])
    net = np.repeat(skill, 5) / 5
    # Twice as spread out as the truth in the first season, right in the second.
    ratings = {g.day.toordinal(): (ids, net * (2 if g.season == 2018 else 1)) for g in games}
    cards = run.player_cards(games, run.Played(five, minutes), ratings, range(2018, 2020))
    assert "past_scale" not in cards["2018"]
    assert cards["2019"]["past_scale"] == pytest.approx(0.5, abs=0.03)
    assert cards["2019"]["net_rmse_centered"] < 0.3 < cards["2019"]["net_rmse_scaled"]


def test_verdict() -> None:
    def card(delta: float, high: float, loss: float) -> dict[str, Any]:
        pair = {"delta_rmse": delta, "ci95": [-1.0, high]}
        arms = {run.CANDIDATE: {"win_log_loss": 0.6 + loss}, run.CHAMPION: {"win_log_loss": 0.6}}
        return {"paired": {f"{run.CANDIDATE}_minus_{run.CHAMPION}": pair}, "arms": arms}

    assert run.verdict(card(-0.02, -0.001, 0.0))["beats"]
    close = run.verdict(card(-0.02, 0.01, 0.0))
    assert close["recommend"] and not close["beats"]
    assert not run.verdict(card(0.001, 0.01, 0.0))["recommend"]
    assert not run.verdict(card(-0.02, -0.001, 0.002))["recommend"]


@pytest.fixture
def sealed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> argparse.Namespace:
    """A small build folder whose record counts as committed."""
    games = [
        game(y * 100 + i, date(y, 11, 1) + timedelta(days=7 * (i // 4)), y)
        for y in (2017, 2024, 2025)
        for i in range(20)
    ]
    shared = SimpleNamespace(pool=games)
    kept = [g for g in games if g.season >= 2018]
    rng = np.random.default_rng(6)
    arms = (run.CANDIDATE, run.FIVES, run.PLAIN, *run.BASES)
    made = {k: {g.game_id: Forecast(float(rng.normal()), 0.5) for g in kept} for k in arms}
    ratings = tmp_path / "ratings"
    joint.write_ratings({MONDAY: snapshot(MONDAY)}, ratings)
    record = {
        "source_tree": "tree", "protocol_sha256": run.digest(run.weekly.ROOT / run.PROTOCOL),
        "ratings_sha256": run.digest(ratings),
    }  # fmt: skip
    run.before.seal(tmp_path / "build", made, record, issue=909)
    ratings.rename(tmp_path / "build/ratings.parquet")
    blank = tmp_path / "blank"
    blank.touch()
    raw = (tmp_path / "build/results.json").read_bytes()
    monkeypatch.setattr(run.weekly, "committed", lambda _: raw)
    monkeypatch.setattr(run.weekly, "source_tree", lambda: "tree")
    monkeypatch.setattr(run, "CACHE", run.digest(blank))
    monkeypatch.setattr(run, "APPEARANCES", run.digest(blank))
    monkeypatch.setattr(run.fr, "load_shared", lambda *_: shared)
    monkeypatch.setattr(run, "played", lambda _: run.Played({}, {}))
    monkeypatch.setattr(run, "marker", lambda: tmp_path / run.OPENED)
    monkeypatch.setattr(run, "player_cards", lambda *_: {str(run.LOCKED): {}})
    return argparse.Namespace(
        cache=blank, appearances=blank, build=tmp_path / "build", output=tmp_path / "out"
    )


def test_final_opens_the_locked_season_once(sealed: argparse.Namespace) -> None:
    copy = sealed.build.with_name("copy")
    shutil.copytree(sealed.build, copy)
    record = run.final(sealed)
    assert record["locked_season"]["games"] == 20
    assert record["eight_seasons_mostly_design_data"]["games"] == 40
    assert record["selected"] == run.CANDIDATE and not record["prospective_claim"]
    assert run.before._sealed(sealed.output).keys() == run.before._sealed(sealed.build).keys()
    sealed.build, sealed.output = copy, sealed.output.with_name("elsewhere")
    with pytest.raises(ValueError, match="already opened"):
        run.final(sealed)
    assert not sealed.output.exists()


def test_a_bad_input_stops_final_before_it_opens_anything(
    sealed: argparse.Namespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    scored: list[Any] = []
    monkeypatch.setattr(run, "summary", lambda *a: scored.append(a))
    ratings = sealed.build / "ratings.parquet"
    good = ratings.read_bytes()
    ratings.write_bytes(good + b"x")
    with pytest.raises(ValueError, match="ratings changed"):
        run.final(sealed)
    ratings.write_bytes(good)
    forecasts = sealed.build / "predictions.json"
    good = forecasts.read_bytes()
    forecasts.write_bytes(good + b" ")
    with pytest.raises(ValueError, match="predictions changed"):
        run.final(sealed)
    forecasts.write_bytes(good)
    monkeypatch.setattr(run.weekly, "source_tree", lambda: "changed")
    with pytest.raises(ValueError, match="code changed"):
        run.final(sealed)
    monkeypatch.setattr(run.weekly, "committed", lambda _: b"{}")
    with pytest.raises(ValueError, match="not the committed one"):
        run.final(sealed)
    assert not scored and not run.marker().exists()


def test_the_marker_is_shared_by_every_worktree() -> None:
    found = run.marker()
    assert found.name == run.OPENED and (found.parent / "objects").is_dir()


def test_the_closing_line_tool_refuses_a_build(
    sealed: argparse.Namespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = sealed.build.with_name("lines.parquet")
    with duckdb.connect() as db:
        db.execute(
            "COPY (SELECT 1 AS game_id, 2.0 AS value, 'regular' AS segment, 'spread' AS market, "
            f"'close' AS phase) TO '{lines}' (FORMAT parquet)"
        )
    monkeypatch.setattr(run.weekly, "LINES_SHA256", run.digest(lines))
    sealed.run, sealed.lines = sealed.build, lines
    with pytest.raises(KeyError, match="selected"):
        run.weekly.run_close(sealed)
    assert not (sealed.build / "close.json").exists()


def test_v1_arms_may_hold_warm_up_games() -> None:
    games = [game(i, date(2024, 11, 1)) for i in range(3)]
    old = {i: Forecast(1.0, 0.5) for i in range(-5, 3)}
    assert run.common(games, {"joint": old})["joint"].keys() == {0, 1, 2}
    with pytest.raises(KeyError):
        run.common(games, {"new": {0: Forecast(1.0, 0.5)}})


def test_net_ratings_survive_the_file(tmp_path: Path) -> None:
    snaps = {MONDAY: snapshot(MONDAY), MONDAY + 1: snapshot(MONDAY + 1, 5)}
    joint.write_ratings(snaps, tmp_path / "ratings.parquet")
    got = run.nets(tmp_path)
    for day, s in snaps.items():
        np.testing.assert_array_equal(got[day][0], s.players)
        np.testing.assert_allclose(got[day][1], s.offense + s.defense)
