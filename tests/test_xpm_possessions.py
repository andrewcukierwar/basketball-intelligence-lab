"""Tests for xPM luck-adjusted possession targets and game-state controls (#352).

Synthetic data, plus one real-data garbage-time parity check that skips without the private
warehouse. Spec: docs/research/xpm-methodology.md §3.2, §3.3.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import numpy as np
import pytest

from bil.models.lebron.luck import ATTEMPT_SQL, OWNED_SQL, X_3P, X_FT, pad
from bil.models.rapm.context_ablation import CONTEXT_SQL
from bil.models.rapm.final_context_masks import garbage_time as rapm_garbage_time
from bil.models.xpm import possessions as xp

DATA = Path("/Volumes/Mini SSD/code/basketball-intelligence-lab/data")


def f(*values: float) -> np.ndarray[Any, np.dtype[np.float64]]:
    return np.array(values, dtype=np.float64)


# --- Expected-points arithmetic ---------------------------------------------------------------


def test_expected_points_each_weight_is_exact() -> None:
    points = f(2.0, 0.0, 3.0)
    d_ft, d_fg3, d_fg2 = f(0.25, -0.5, 0.0), f(0.1, 0.4, -0.2), f(0.3, -0.6, 0.5)
    for w2 in (0.0, 0.25, 0.5):
        got = xp.expected_points(points, d_ft, d_fg3, d_fg2, w2)
        want = points + d_ft + 3 * d_fg3 + w2 * 2 * d_fg2
        assert np.allclose(got, want, rtol=0, atol=1e-15)
    data = {
        "model_points": points,
        "d_ft": d_ft,
        "d_fg3": d_fg3,
        "d_fg2": d_fg2,
    }
    targets = xp.target_arrays(data)
    assert set(targets) == {"y_raw", "y_w0", "y_w25", "y_w50"}
    assert np.array_equal(targets["y_raw"], points)  # raw equals actual points
    assert np.allclose(targets["y_w25"], points + d_ft + 3 * d_fg3 + 0.5 * d_fg2)
    assert np.allclose(targets["y_w50"], points + d_ft + 3 * d_fg3 + d_fg2)
    assert np.allclose(targets["y_w0"], points + d_ft + 3 * d_fg3)


def test_a_possession_with_a_known_shot_mix() -> None:
    # 2 FTA (1 made), one 3PA made, one 2PA missed: points = 1 + 3 = 4.
    p_ft, p_3, p_2 = 0.8, 0.35, 0.5
    d_ft = (p_ft - 1) + (p_ft - 0)
    d_3 = p_3 - 1
    d_2 = p_2 - 0
    y = xp.expected_points(f(4.0), f(d_ft), f(d_3), f(d_2), 0.25)
    assert y[0] == pytest.approx(4 + (0.8 - 1 + 0.8) + 3 * (0.35 - 1) + 0.25 * 2 * 0.5)


# --- Strict as-of p̂ ---------------------------------------------------------------------------


def synthetic_rating(
    attempts: list[tuple[Any, ...]], now: int = 2019, *, recenter: bool = True
) -> duckdb.DuckDBPyConnection:
    """attempts: (game_id, seq, possession_seq, game_date, shooter, cls, made)."""
    db = duckdb.connect()
    db.execute(
        "CREATE TABLE owned (game_id VARCHAR, stream_revision INTEGER, seq INTEGER, "
        "possession_seq INTEGER, shooter_id BIGINT, cls VARCHAR, pts INTEGER, "
        "allocated INTEGER, ownership VARCHAR)"
    )
    db.execute(
        "CREATE TABLE mr (game_id VARCHAR, stream_revision INTEGER, possession_seq INTEGER, "
        "game_date DATE, season_type VARCHAR, offense_team_id VARCHAR, defense_team_id VARCHAR)"
    )
    for game, seq, pos, day, shooter, cls, made in attempts:
        value = {"ft": 1, "fg3": 3, "fg2": 2}[cls] * made
        db.execute(
            "INSERT INTO owned VALUES (?, 0, ?, ?, ?, ?, ?, ?, 'owned')",
            [game, seq, pos, shooter, cls, value, pos if made else None],
        )
        db.execute(
            "INSERT INTO mr SELECT ?, 0, ?, CAST(? AS DATE), 'regular', 'A', 'B' "
            "WHERE NOT EXISTS (SELECT 1 FROM mr WHERE game_id = ? AND possession_seq = ?)",
            [game, pos, day, game, pos],
        )
    # prior season (now - 1): shooter 7 went 60/100 FT, 30/100 3P, 400/800 2P; league .75/.35/.5.
    db.execute(
        "CREATE TABLE pl (year INTEGER, id BIGINT, game_date DATE, ftm BIGINT, fta BIGINT, "
        "fg3m BIGINT, fg3a BIGINT, fg2m BIGINT, fg2a BIGINT)"
    )
    db.execute(
        f"INSERT INTO pl VALUES ({now - 1}, 7, DATE '{now - 1}-12-01', 60, 100, 30, 100, 400, 800)"
    )
    db.execute(
        "CREATE TABLE tl (year INTEGER, ftm BIGINT, fta BIGINT, fg3m BIGINT, fg3a BIGINT, "
        "fg2m BIGINT, fg2a BIGINT)"
    )
    db.execute(f"INSERT INTO tl VALUES ({now - 1}, 75, 100, 35, 100, 50, 100)")
    xp.build_rated(db, now, recenter=recenter)
    return db


def p_hats(db: duckdb.DuckDBPyConnection) -> dict[tuple[str, int], float]:
    return {(g, s): p for g, s, p in db.execute("SELECT game_id, seq, p_hat FROM rated").fetchall()}


ATTEMPTS = [
    ("g1", 1, 1, "2019-11-01", 7, "ft", 1),
    ("g1", 2, 1, "2019-11-01", 7, "ft", 0),
    ("g1", 3, 2, "2019-11-01", 7, "fg3", 1),
    ("g1", 4, 3, "2019-11-01", 7, "fg2", 1),
    ("g2", 1, 1, "2019-11-03", 7, "ft", 1),
    ("g2", 2, 2, "2019-11-03", 7, "fg3", 0),
    ("g2", 3, 3, "2019-11-03", 7, "fg2", 0),
    ("g3", 1, 1, "2019-11-07", 7, "ft", 1),
    ("g3", 2, 2, "2019-11-07", 7, "fg3", 0),
    ("g3", 3, 3, "2019-11-07", 7, "fg2", 1),
    ("g1", 5, 4, "2019-11-01", 8, "ft", 1),  # a shooter without a prior season
]


def test_p_hat_matches_padding_and_uses_only_earlier_dates() -> None:
    p = p_hats(synthetic_rating(ATTEMPTS))
    league = {"ft": 0.75, "fg3": 0.35, "fg2": 0.5}
    x = {"ft": X_FT, "fg3": X_3P, "fg2": xp.X_2P}
    prior = {
        "ft": pad(60, 100, league["ft"], x["ft"]),
        "fg3": pad(30, 100, league["fg3"], x["fg3"]),
        "fg2": pad(400, 800, league["fg2"], x["fg2"]),
    }
    # Opening date: no earlier model-row attempts, so p̂ is the padded prior-season rate.
    assert p[("g1", 1)] == pytest.approx(prior["ft"])
    assert p[("g1", 3)] == pytest.approx(prior["fg3"])
    assert p[("g1", 4)] == pytest.approx(prior["fg2"])
    # g2: g1's attempts only (FT 1/2, 3P 1/1, 2P 1/1). Same-date attempts never count.
    assert p[("g2", 1)] == pytest.approx(pad(1, 2, prior["ft"], X_FT))
    assert p[("g2", 2)] == pytest.approx(pad(1, 1, prior["fg3"], X_3P))
    assert p[("g2", 3)] == pytest.approx(pad(1, 1, prior["fg2"], xp.X_2P))
    # g3: g1 and g2 (FT 2/3, 3P 1/2, 2P 1/2).
    assert p[("g3", 1)] == pytest.approx(pad(2, 3, prior["ft"], X_FT))
    assert p[("g3", 2)] == pytest.approx(pad(1, 2, prior["fg3"], X_3P))
    assert p[("g3", 3)] == pytest.approx(pad(1, 2, prior["fg2"], xp.X_2P))
    # No prior season: padded toward the league rate (a missing prior has zero attempts).
    assert p[("g1", 5)] == pytest.approx(pad(0, 0, pad(0, 0, league["ft"], X_FT), X_FT))


def test_no_look_ahead_across_dates_or_within_the_game_clock() -> None:
    base = p_hats(synthetic_rating(ATTEMPTS))
    # Flip every later outcome and drop the last game: earlier p̂ must not move.
    flipped = [
        (g, s, pos, d, sh, c, 1 - made if d > "2019-11-01" else made)
        for g, s, pos, d, sh, c, made in ATTEMPTS
    ]
    later = p_hats(synthetic_rating(flipped))
    for key in (("g1", 1), ("g1", 2), ("g1", 3), ("g1", 4), ("g1", 5)):
        assert later[key] == base[key]
    truncated = p_hats(synthetic_rating([a for a in ATTEMPTS if a[0] != "g3"]))
    for key, value in truncated.items():
        assert value == base[key]
    # Within a date, an earlier attempt's outcome never reaches a later attempt in the same game.
    same_day = [
        (g, s, pos, d, sh, c, 1 - made if (g, s) == ("g1", 1) else made)
        for g, s, pos, d, sh, c, made in ATTEMPTS
    ]
    changed = p_hats(synthetic_rating(same_day))
    for s in (1, 2, 3, 4, 5):
        assert changed[("g1", s)] == base[("g1", s)]
    # A later date does see the earlier date's attempts, so its p̂ differs from the opener's.
    assert base[("g2", 1)] != base[("g1", 1)]


def test_possession_deltas_sum_p_hat_minus_made_by_class() -> None:
    db = synthetic_rating(ATTEMPTS)
    p = p_hats(db)
    row = db.execute(
        "SELECT fta, ftm, fg3a, fg3m, fg2a, fg2m, d_ft, d_fg3, d_fg2 FROM delta "
        "WHERE game_id = 'g1' AND possession_seq = 1"
    ).fetchone()
    assert row is not None
    assert row[:6] == (2, 1, 0, 0, 0, 0)
    assert row[6] == pytest.approx((p[("g1", 1)] - 1) + (p[("g1", 2)] - 0))
    assert row[7] == 0 and row[8] == 0


# --- Ownership consistency with #138 and #314 --------------------------------------------------


def test_ownership_extends_314_to_two_point_attempts() -> None:
    db = duckdb.connect()
    db.execute(
        "CREATE TABLE ev (game_id VARCHAR, stream_revision INTEGER, seq INTEGER, team_id VARCHAR, "
        "kind VARCHAR, source_event_id VARCHAR, home_delta INTEGER, away_delta INTEGER)"
    )
    db.execute(
        "CREATE TABLE ea (game_id VARCHAR, stream_revision INTEGER, seq INTEGER, role VARCHAR, player_id VARCHAR)"
    )
    db.execute(
        "CREATE TABLE pos (game_id VARCHAR, stream_revision INTEGER, possession_seq INTEGER, "
        "start_seq INTEGER, end_seq INTEGER, offense_team_id VARCHAR)"
    )
    db.execute(
        "CREATE TABLE sa (game_id VARCHAR, stream_revision INTEGER, seq INTEGER, possession_seq INTEGER)"
    )
    db.execute("CREATE TABLE cls (game_id VARCHAR, event_id VARCHAR, cls VARCHAR)")
    # Possessions: 1 (T1, seq 1-10), 2 (T2, 11-20), 3 and 4 overlap for T1 (21-30).
    for pos, start, end, team in (
        (1, 1, 10, "T1"),
        (2, 11, 20, "T2"),
        (3, 21, 30, "T1"),
        (4, 21, 30, "T1"),
    ):
        db.execute("INSERT INTO pos VALUES ('g', 0, ?, ?, ?, ?)", [pos, start, end, team])
    shots = [
        (2, "T1", 0, "fg2"),  # missed 2: owned by possession 1
        (4, "T1", 2, "fg2"),  # made 2: allocated to possession 1
        (6, "T1", 3, "fg3"),  # made 3: allocated
        (8, "T1", 1, "ft"),  # made FT: allocated
        (13, "T2", 0, "fg3"),  # missed 3 in T2's possession
        (22, "T1", 0, "fg2"),  # missed 2 in two overlapping T1 possessions: ambiguous
        (25, "T1", 2, "fg2"),  # made, but never allocated
        (40, "T1", 0, "fg2"),  # missed outside any possession
        (15, "T1", 0, "fg2"),  # a T1 miss in T2's possession range: no T1 possession
    ]
    for seq, team, pts, cls in shots:
        home, away = (pts, 0) if team == "T1" else (0, pts)
        kind = "free_throw" if cls == "ft" else "shot"
        db.execute(
            "INSERT INTO ev VALUES ('g', 0, ?, ?, ?, ?, ?, ?)",
            [seq, team, kind, str(seq), home, away],
        )
        db.execute("INSERT INTO ea VALUES ('g', 0, ?, 'shooter', '99')", [seq])
        db.execute("INSERT INTO cls VALUES ('g', ?, ?)", [str(seq), cls])
        if pts and seq != 25:
            db.execute("INSERT INTO sa VALUES ('g', 0, ?, 1)", [seq])
    db.execute(ATTEMPT_SQL)

    db.execute(OWNED_SQL)  # #314: ft and fg3 only
    old = dict(db.execute("SELECT seq, ownership FROM owned").fetchall())
    assert set(old) == {6, 8, 13}
    assert 2 not in old and 4 not in old  # #314's SQL never touches fg2

    db.execute(xp.OWNED_XPM_SQL)
    state = dict(db.execute("SELECT seq, ownership FROM owned").fetchall())
    owner = dict(db.execute("SELECT seq, possession_seq FROM owned").fetchall())
    assert state[2] == "owned" and owner[2] == 1
    assert state[4] == "owned" and owner[4] == 1  # the allocated possession holds the points
    assert state[6] == "owned" and state[8] == "owned" and state[13] == "owned"
    assert owner[13] == 2
    assert state[22] == "miss_ambiguous"
    assert state[25] == "made_unallocated"
    assert state[40] == "miss_no_possession"
    assert state[15] == "miss_no_possession"
    # #314 outcomes for ft and fg3 are unchanged by widening the class filter.
    assert {s: old[s] for s in (6, 8, 13)} == {s: state[s] for s in (6, 8, 13)}


# --- Pre-possession context ---------------------------------------------------------------------


def test_context_sql_excludes_the_possessions_own_events() -> None:
    db = duckdb.connect()
    db.execute(
        "CREATE TABLE event (game_id VARCHAR, stream_revision INTEGER, seq INTEGER, "
        "elapsed_ms DOUBLE, home_delta INTEGER, away_delta INTEGER)"
    )
    for seq, elapsed, home, away in (
        (1, 1000, 2, 0),
        (2, 5000, 0, 3),
        (3, 9000, 3, 0),
        (4, 12000, 0, 2),
    ):
        db.execute("INSERT INTO event VALUES ('g', 0, ?, ?, ?, ?)", [seq, elapsed, home, away])
    db.execute(
        "CREATE TABLE game (game_id VARCHAR, revision INTEGER, home_team_id VARCHAR, neutral_site BOOLEAN)"
    )
    db.execute("INSERT INTO game VALUES ('g', 1, 'H', false)")
    db.execute(
        "CREATE TABLE model_row (game_id VARCHAR, offense_team_id VARCHAR, season_type VARCHAR, "
        "offense_player_ids VARCHAR[], defense_player_ids VARCHAR[], model_points DOUBLE, "
        "game_date DATE, season_start_year SMALLINT, period SMALLINT, start_seq INTEGER, "
        "stream_revision INTEGER, possession_seq INTEGER, game_revision INTEGER)"
    )
    for start, pos in ((1, 1), (3, 2), (4, 3)):
        db.execute(
            "INSERT INTO model_row VALUES ('g', 'H', 'regular', [], [], 3, DATE '2019-11-01', 2019, 1, "
            "?, 0, ?, 1)",
            [start, pos],
        )
    db.execute(f"CREATE TABLE context AS {CONTEXT_SQL}")
    rows = db.execute(
        "SELECT possession_seq, home_before, away_before, elapsed_before_ms FROM context ORDER BY 1"
    ).fetchall()
    # Possession 2 starts at seq 3: only seqs 1 and 2 are known. Seq 3's own points never leak.
    assert rows == [(1, 0, 0, 0.0), (2, 2, 3, 5000.0), (3, 5, 3, 9000.0)]


# --- Garbage time and foul state ---------------------------------------------------------------


def test_garbage_rule_matches_223_on_edges() -> None:
    period = np.array([3, 4, 4, 4, 5, 4, 1, 4], dtype=np.int64)
    home = f(80, 90, 90, 90, 100, 70, 40, 100)
    away = f(50, 70, 71, 69.5, 120, 90, 10, 80)
    mine = xp.garbage_time(period, home, away)
    theirs = rapm_garbage_time(
        SimpleNamespace(data={"period": period, "home_before": home, "away_before": away})  # type: ignore[arg-type]
    )
    assert np.array_equal(mine, theirs)
    assert mine.tolist() == [False, True, False, True, True, True, False, True]


@pytest.mark.skipif(
    not (DATA / "processed" / "2021-22").exists(), reason="private warehouse absent"
)
def test_garbage_rule_matches_223_on_a_real_season(tmp_path: Path) -> None:
    from bil.models.rapm.multiseason import load_season

    load = load_season(DATA / "processed", 2021, range(2018, 2023), tmp_path)
    home = np.asarray(load.data["home_before"], dtype=np.float64)
    away = np.asarray(load.data["away_before"], dtype=np.float64)
    period = np.asarray(load.data["period"], dtype=np.int64)
    mine = xp.garbage_time(period, home, away)
    assert mine.any() and not mine.all()
    assert np.array_equal(mine, rapm_garbage_time(load))
    # xPM's own build carries the same covariates.
    state = xp.game_state(
        period,
        home,
        away,
        np.asarray(load.data["offense_home"], dtype=bool),
        np.asarray(load.data["neutral"], dtype=bool),
        np.asarray(load.data["elapsed_before_ms"], dtype=np.float64),
    )
    assert np.array_equal(state["garbage"], mine)


def test_foul_state_flag_edges() -> None:
    period = np.array([4, 4, 4, 4, 4, 4, 3, 5, 4, 4], dtype=np.int64)
    remaining = f(60, 60, 60, 60, 60.5, 0, 30, 59, 30, 30)
    margin = f(1, 10, 0, 11, 5, 5, 5, 5, -5, 10.5)
    got = xp.foul_state(period, remaining, margin)
    assert got.tolist() == [True, True, False, False, False, True, False, True, False, False]


def test_foul_wide_widens_the_clock_and_the_lead() -> None:
    period = np.full(6, 4, dtype=np.int64)
    remaining = f(120, 120.5, 100, 100, 100, 100)
    margin = f(1, 5, 12, 13, 11, 0)
    got = xp.foul_state(
        period, remaining, margin, seconds=xp.FOUL_WIDE_SECONDS, lead=xp.FOUL_WIDE_LEAD
    )
    assert got.tolist() == [True, False, True, False, True, False]


def test_game_state_covariates_and_gt_weight() -> None:
    period = np.array([4, 4, 2, 5], dtype=np.int64)
    home = f(100, 80, 30, 120)
    away = f(95, 105, 31, 100)
    offense_home = np.array([True, True, False, True])
    neutral = np.array([False, False, True, False])
    # elapsed before the possession: 2:00 left in Q4, 0:30 left in Q4, 30 s into Q2, 4:50 into OT.
    elapsed = f(2_760_000, 2_880_000 - 30_000, 750_000, 2_880_000 + 290_000)
    state = xp.game_state(period, home, away, offense_home, neutral, elapsed)
    assert state["margin"].tolist() == [5.0, -25.0, 1.0, 20.0]
    assert state["margin_clipped"].tolist() == [5.0, -20.0, 1.0, 20.0]
    assert state["margin_clipped_x_late"].tolist() == [5.0, -20.0, 0.0, 20.0]
    assert state["offense_home"].tolist() == [1.0, 1.0, 0.0, 1.0]  # neutral site codes zero
    assert state["garbage"].tolist() == [False, True, False, True]
    assert state["gt_weight"].tolist() == [1.0, 0.5, 1.0, 0.5]
    assert state["final_two_minutes"].tolist() == [1.0, 1.0, 0.0, 1.0]
    assert state["foul_state"].tolist() == [False, False, False, False]
    assert state["foul_state_wide"].tolist() == [True, False, False, False]
    assert state["remaining_s"].tolist() == [120.0, 30.0, 690.0, 10.0]


# --- League recentering (Original amendment, 2026-12-07) ----------------------------------------


def deltas(db: duckdb.DuckDBPyConnection) -> dict[tuple[str, int], float]:
    return {
        (g, s): d
        for g, s, d in db.execute("SELECT game_id, seq, recenter_delta FROM rated").fetchall()
    }


def test_recentering_matches_the_as_of_league_gap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(xp, "RECENTER_MIN_ATTEMPTS", 3)
    db = synthetic_rating(ATTEMPTS)
    raw = dict(
        ((g, s), p)
        for g, s, p in db.execute("SELECT game_id, seq, p_hat_raw FROM rated").fetchall()
    )
    cur = p_hats(db)
    d = deltas(db)
    # g1 (opening date): no prior attempts, so delta is zero and p_hat is unchanged.
    assert all(d[("g1", s)] == 0 for s in range(1, 6))
    # g2: three earlier FT attempts league-wide (shooter 7 made 1 of 2, shooter 8 made 1 of 1).
    gap = 2 / 3 - (raw[("g1", 1)] + raw[("g1", 2)] + raw[("g1", 5)]) / 3
    assert d[("g2", 1)] == pytest.approx(gap)
    assert cur[("g2", 1)] == pytest.approx(raw[("g2", 1)] + gap)
    # 3P and 2P have only one earlier attempt on g2's date, below the threshold.
    assert d[("g2", 2)] == 0 and d[("g2", 3)] == 0
    assert d[("g3", 2)] == 0  # two earlier 3PA only


def test_recentering_threshold_is_500_by_default() -> None:
    assert xp.RECENTER_MIN_ATTEMPTS == 500
    db = synthetic_rating(ATTEMPTS)
    assert set(deltas(db).values()) == {0.0}
    assert p_hats(db) == dict(
        ((g, s), p)
        for g, s, p in db.execute("SELECT game_id, seq, p_hat_raw FROM rated").fetchall()
    )


@pytest.mark.parametrize("mode", xp.RECENTER_MODES)
def test_recentering_never_looks_ahead(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    monkeypatch.setattr(xp, "RECENTER_MIN_ATTEMPTS", 2)
    monkeypatch.setattr(xp, "RECENTER_MODE", mode)
    base = deltas(synthetic_rating(ATTEMPTS))
    flipped = [
        (g, s, pos, d, sh, c, 1 - made if d > "2019-11-03" else made)
        for g, s, pos, d, sh, c, made in ATTEMPTS
    ]
    later = deltas(synthetic_rating(flipped))
    truncated = deltas(synthetic_rating([a for a in ATTEMPTS if a[0] != "g3"]))
    assert any(v != 0 for v in base.values())
    for key in (("g1", 1), ("g1", 4), ("g2", 1), ("g2", 2), ("g2", 3)):
        assert later[key] == base[key]
    for key, value in truncated.items():
        assert value == base[key]
    # A same-date outcome never feeds the delta of its own date.
    same_day = [
        (g, s, pos, d, sh, c, 1 - made if g == "g2" else made)
        for g, s, pos, d, sh, c, made in ATTEMPTS
    ]
    changed = deltas(synthetic_rating(same_day))
    assert all(changed[("g2", s)] == base[("g2", s)] for s in (1, 2, 3))


def test_recentered_p_hat_is_clipped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(xp, "RECENTER_MIN_ATTEMPTS", 3)
    monkeypatch.setattr(xp, "P_HAT_CLIP", (0.35, 0.60))
    cur = p_hats(synthetic_rating(ATTEMPTS))
    assert min(cur.values()) == 0.35 and max(cur.values()) == 0.60


def test_disabling_recentering_gives_the_314_padding(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(xp, "RECENTER_MIN_ATTEMPTS", 1)
    off = synthetic_rating(ATTEMPTS, recenter=False)
    on = synthetic_rating(ATTEMPTS, recenter=True)
    assert p_hats(off) != p_hats(on)
    assert set(deltas(off).values()) == {0.0}
    prior = pad(60, 100, 0.75, X_FT)
    p = p_hats(off)
    assert p[("g2", 1)] == pytest.approx(pad(1, 2, prior, X_FT))
    assert p[("g3", 1)] == pytest.approx(pad(2, 3, prior, X_FT))


# --- #427: recentering without double counting ------------------------------------------------


def shooting_season(rates: list[float]) -> list[tuple[Any, ...]]:
    """20 FT a day by two shooters without a prior season (prior = league .75); deterministic
    makes at each day's rate."""
    from datetime import date, timedelta

    out: list[tuple[Any, ...]] = []
    for k, rate in enumerate(rates):
        day = (date(2019, 10, 22) + timedelta(days=k)).isoformat()
        for j in range(20):
            made = 1 if ((j * 7) % 20) / 20 < rate else 0
            out.append((f"g{k:03d}", j + 1, j + 1, day, 9 if j % 2 else 10, "ft", made))
    return out


def late_bias(db: duckdb.DuckDBPyConnection, column: str = "p_hat") -> float:
    row = db.execute(
        f"SELECT avg({column} - made) FROM rated WHERE game_date >= DATE '2020-01-20'"
    ).fetchone()
    assert row is not None
    return float(row[0])


def test_cumulative_recentering_overshoots_a_constant_shift(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A season-long shift above the prior: own makes already pull p̂_raw up, so adding the
    season-to-date residual double counts it late in the season. The #427 rules do not."""
    monkeypatch.setattr(xp, "RECENTER_MIN_ATTEMPTS", 20)
    season = shooting_season([0.9] * 120)
    bias = {}
    for mode in xp.RECENTER_MODES:
        monkeypatch.setattr(xp, "RECENTER_MODE", mode)
        bias[mode] = late_bias(synthetic_rating(season))
    assert bias["cumulative"] > 0.01  # overshoot: p̂ above the realized rate
    assert abs(bias["trailing"]) < 0.002 and abs(bias["prior"]) < 0.002


def test_trailing_recentering_does_not_carry_an_early_slump(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cold first 20 days, then shooting at the prior: the late bias of the trailing rule is
    smaller than the cumulative rule's and than no recentering's."""
    monkeypatch.setattr(xp, "RECENTER_MIN_ATTEMPTS", 20)
    season = shooting_season([0.5] * 20 + [0.75] * 100)
    bias = {}
    for mode in xp.RECENTER_MODES:
        monkeypatch.setattr(xp, "RECENTER_MODE", mode)
        db = synthetic_rating(season)
        bias[mode] = late_bias(db)
    raw = late_bias(db, "p_hat_raw")
    assert abs(bias["trailing"]) < abs(bias["cumulative"]) < abs(raw)
    assert abs(bias["trailing"]) < 0.01


def test_trailing_window_drops_attempts_older_than_the_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(xp, "RECENTER_MIN_ATTEMPTS", 1)
    monkeypatch.setattr(xp, "RECENTER_MODE", "trailing")
    season = shooting_season([0.5] * 40)
    db = synthetic_rating(season)
    # delta on day 35 uses the 30 days ending on day 34 (days 5 to 34), never days 0 to 4
    got = db.execute(
        "SELECT DISTINCT recenter_delta FROM rated WHERE game_date = DATE '2019-11-26'"
    ).fetchall()
    want = db.execute(
        "SELECT avg(made) - avg(p_hat_raw) FROM rated WHERE game_date BETWEEN "
        "DATE '2019-10-27' AND DATE '2019-11-25'"
    ).fetchone()
    assert want is not None and len(got) == 1
    assert got[0][0] == pytest.approx(want[0])


def test_prior_mode_shifts_only_the_prior_share(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(xp, "RECENTER_MIN_ATTEMPTS", 3)
    monkeypatch.setattr(xp, "RECENTER_MODE", "prior")
    db = synthetic_rating(ATTEMPTS)
    rows = {
        (g, s): (raw, pp, w, d, p)
        for g, s, raw, pp, w, d, p in db.execute(
            "SELECT game_id, seq, p_hat_raw, p_prior, w_prior, recenter_delta, p_hat FROM rated"
        ).fetchall()
    }
    # g2 FT: the three g1 FT attempts (2 made) against their prior-season means
    gap = 2 / 3 - (rows[("g1", 1)][1] + rows[("g1", 2)][1] + rows[("g1", 5)][1]) / 3
    raw, _, w, d, p = rows[("g2", 1)]
    assert w == pytest.approx(X_FT / (2 + X_FT))
    assert d == pytest.approx(w * gap)
    assert p == pytest.approx(raw + w * gap)


def test_unknown_recentering_mode_raises() -> None:
    with pytest.raises(ValueError, match="unknown recentering mode"):
        xp.build_rated(duckdb.connect(), 2019, mode="weekly")
