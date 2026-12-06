"""Tests for PIPM player-level luck-adjusted On/Off and AVG (#330)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import duckdb
import pytest

from bil.models.pipm import onoff

# --- S6 worked example (spec §3.1) -------------------------------------------------------------

KAWHI_STATE = {
    # Offense: 7,742 team possessions, 62.1% on; teammate FT% 76.3%; 1,533 teammate 3PA at 39.5%.
    "poss": 0.621 * 7742,
    "pts": 5550.0,
    "tm_fta": 642.0,
    "tm_ftm": 482.0,
    "tm_3a": 780.0,
    "tm_3m": 326.0,
    "t_poss": 7742.0,
    "t_pts": 8637.0,
    "t_fta": 1000.0,
    "t_ftm": 763.0,
    "t_3a": 1533.0,
    "t_3m": 1533 * 0.395,
    "own_fta": 0.0,
    "own_ftm": 0.0,
    "own_3a": 0.0,
    "own_3m": 0.0,
    # Defense: 7,767 possessions, 61.9% on; team opponent 3P% 34.4%, FT% 77.1%; the pinned
    # points-allowed total (about 8,047) is implied by S6's 102.79 and is an input, not a check.
    "dposs": 0.619 * 7767,
    "dpts": 5136.0,
    "op_fta": 1019.0,
    "op_ftm": 804.0,
    "op_3a": 1202.0,
    "op_3m": 452.0,
    "t_dposs": 7767.0,
    "t_dpts": 8047.0,
    "t_ofta": 1000.0,
    "t_oftm": 771.0,
    "t_of3a": 1000.0,
    "t_of3m": 344.0,
    "mp": 2474.0,
    "lg_pts": 106.0,
    "lg_poss": 100.0,
    "pr_ft_own": 0.75,
    "pr_3_own": 0.35,
    "pr_ft_opp": 0.75,
    "pr_3_opp": 0.35,
}


def _component_db(states: list[dict[str, float]]) -> duckdb.DuckDBPyConnection:
    db = duckdb.connect()
    cols = list(KAWHI_STATE)
    db.execute(
        "CREATE TABLE state (cutoff DATE, team BIGINT, player BIGINT, "
        + ", ".join(f"{c} DOUBLE" for c in cols)
        + ")"
    )
    for i, s in enumerate(states):
        values = [date(2017, 6, 1), 1, i + 1, *(s[c] for c in cols)]
        db.execute(f"INSERT INTO state VALUES ({', '.join('?' * len(values))})", values)
    db.execute(
        onoff.COMPONENT_SQL.format(
            xft=0.0,
            x3=0.0,
            adjusted=onoff._components("adj_pts", "adj_dpts", ""),
            raw=onoff._components("pts", "dpts", "_raw"),
        )
    )
    return db


def _fetch(db: duckdb.DuckDBPyConnection, sql: str) -> list[dict[str, Any]]:
    cursor = db.execute(sql)
    names = [d[0] for d in cursor.description]
    return [dict(zip(names, r, strict=True)) for r in cursor.fetchall()]


def test_kawhi_from_raw_inputs_is_within_s6_rounding() -> None:
    # From S6's raw inputs the code differs from S6's figures only by S6's intermediate rounding.
    r = _fetch(_component_db([KAWHI_STATE]), "SELECT * FROM stint")[0]
    assert r["adj_o_ft"] == pytest.approx(642 * 0.763 - 482)  # 7.846; S6 rounds to 7.7
    assert r["adj_d_ft"] == pytest.approx(1019 * 0.771 - 804)  # -18.351; S6 -18.1
    assert r["adj_d_3"] == pytest.approx(3 * (1202 * 0.344 - 452))  # -115.54; S6 -115.6
    p_tilde = (326 + 1533 * 0.395) / (780 + 1533)
    assert r["adj_o_3"] == pytest.approx(3 * (780 * p_tilde - 326))  # -35.59; S6 -35.1
    # Conservation: off-court points are the team total minus adjusted on-court points.
    off = 100 * (8637 - r["adj_pts"]) / (7742 - r["poss"])
    assert r["o_onoff"] == pytest.approx(r["ortg_on"] - off)


def _exact_kawhi() -> dict[str, float]:
    """Team totals chosen so the code's rates equal S6's stated intermediates (spec §3.1)."""
    pool_3m = 314.3 / 780 * (780 + 1533) - 326  # makes p-tilde exactly 314.3 / 780
    return dict(
        KAWHI_STATE,
        t_fta=642.0,
        t_ftm=489.7,
        t_3a=1533.0,
        t_3m=pool_3m,
        t_ofta=1019.0,
        t_oftm=785.9,
        t_of3a=1202.0,
        t_of3m=413.5,
    )


def test_kawhi_s6_fixture_exactly() -> None:
    r = _fetch(_component_db([_exact_kawhi()]), "SELECT * FROM stint")[0]
    assert r["adj_o_ft"] == pytest.approx(7.7, abs=1e-9)
    assert r["adj_o_3"] == pytest.approx(-35.1, abs=1e-9)
    assert r["adj_d_ft"] == pytest.approx(-18.1, abs=1e-9)
    assert r["adj_d_3"] == pytest.approx(-115.5, abs=1e-9)  # S6 prints -115.6 (unrounded rate)
    assert r["adj_pts"] == pytest.approx(5522.6, abs=1e-9)
    assert r["t_pts"] - r["adj_pts"] == pytest.approx(3114.4, abs=1e-9)
    # Ratings within 0.1: S6's possession shares are rounded to 0.1%.
    assert r["ortg_on"] == pytest.approx(114.86, abs=0.1)
    assert r["o_onoff"] == pytest.approx(8.71, abs=0.1)
    assert r["drtg_on"] == pytest.approx(104.11, abs=0.1)
    # Signs and identities: offense moves about 1.5 below raw; defense improves about 7.3 from
    # S6's raw -8.6 (the points-allowed total is pinned from S6's own 102.79, so 0.2 tolerance).
    assert r["o_onoff_raw"] - r["o_onoff"] == pytest.approx(1.5, abs=0.1)
    assert r["d_onoff_raw"] == pytest.approx(-8.6, abs=0.2)
    assert r["d_onoff"] - r["d_onoff_raw"] == pytest.approx(7.3, abs=0.1)
    assert r["d_onoff"] < 0


def test_avg_signs_against_league() -> None:
    r = _fetch(_component_db([_exact_kawhi()]), "SELECT * FROM stint")[0]
    assert r["lg_rtg"] == pytest.approx(106.0)
    assert r["o_avg"] == pytest.approx(r["ortg_on"] - 106.0)
    assert r["d_avg"] == pytest.approx(106.0 - r["drtg_on"])  # positive = better defense
    assert r["o_avg_raw"] == pytest.approx(100 * 5550 / r["poss"] - 106.0)


def test_zero_possession_rules() -> None:
    never_off = dict(KAWHI_STATE, dposs=KAWHI_STATE["t_dposs"])
    never_on = dict(KAWHI_STATE, poss=0.0, pts=0.0, tm_fta=0.0, tm_ftm=0.0, tm_3a=0.0, tm_3m=0.0)
    a, b = _fetch(_component_db([never_off, never_on]), "SELECT * FROM stint ORDER BY player")
    assert a["d_onoff"] == 0 and a["d_onoff_raw"] == 0
    assert a["d_avg"] != 0  # on-court rating is still defined
    assert b["o_onoff"] == 0 and b["o_avg"] == 0 and b["o_onoff_raw"] == 0 and b["o_avg_raw"] == 0


# --- Synthetic league (season and as-of clocks) ------------------------------------------------

A, B, C = 10, 20, 30  # teams
START = date(2020, 1, 1)


def _league(n_days: int, extra_days: int = 0) -> duckdb.DuckDBPyConnection:
    """Three teams; each day A plays B and C plays A or B; player 1 is traded from A to C."""
    db = duckdb.connect()
    db.execute(
        "CREATE TABLE rows (game_id VARCHAR, stream_revision INT, possession_seq INT, "
        "gdate DATE, off_team BIGINT, def_team BIGINT, off_ids BIGINT[], def_ids BIGINT[], "
        "pts DOUBLE, parity INT)"
    )
    db.execute(
        "CREATE TABLE att (gdate DATE, off_team BIGINT, def_team BIGINT, shooter BIGINT, "
        "cls VARCHAR, made INT, off_ids BIGINT[], def_ids BIGINT[], parity INT)"
    )
    db.execute("CREATE TABLE mins (team BIGINT, player BIGINT, gdate DATE, mp DOUBLE, parity INT)")
    db.execute(
        "CREATE TABLE prior (team BIGINT, ft_own DOUBLE, fg3_own DOUBLE, ft_opp DOUBLE, "
        "fg3_opp DOUBLE)"
    )
    db.execute("INSERT INTO prior VALUES (10, 0.8, 0.4, 0.7, 0.3)")
    db.execute("CREATE TABLE prior_league AS SELECT 0.75 AS ft, 0.35 AS fg3")
    roster = {A: [1, 2, 3, 4, 5, 6], B: [11, 12, 13, 14, 15, 16], C: [21, 22, 23, 24, 25, 26]}
    for day in range(n_days + extra_days):
        d = START + timedelta(days=day)
        if day >= 3:  # the trade
            roster[A] = [7, 2, 3, 4, 5, 6]
            roster[C] = [1, 22, 23, 24, 25, 26]
        games = [(A, B), (C, A if day % 2 else B)]
        for g, (home, away) in enumerate(games):
            gid = f"002{day:04d}{g}"
            for seq in range(40):
                off, de = (home, away) if seq % 2 == 0 else (away, home)
                # Player 1 or player 6 sits on alternate possessions so off-court samples exist.
                lineup = [p for p in roster[off] if p != (6 if seq % 4 < 2 else 1)][:5]
                dlineup = [p for p in roster[de] if p != (6 if seq % 4 < 2 else 1)][:5]
                pts = float((seq * 7 + day * 3 + off) % 4)
                db.execute(
                    "INSERT INTO rows VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [gid, seq, d, off, de, lineup, dlineup, pts, day % 2],
                )
                if seq % 3 == 0:
                    shooter = lineup[seq % 5]
                    cls = "fg3" if seq % 2 == 0 else "ft"
                    made = int((seq + day) % 3 == 0)
                    db.execute(
                        "INSERT INTO att VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        [d, off, de, shooter, cls, made, lineup, dlineup, day % 2],
                    )
            for team in (home, away):
                for p in roster[team][:5]:
                    db.execute("INSERT INTO mins VALUES (?, ?, ?, 30.0, ?)", [team, p, d, day % 2])
    return db


def _run(db: duckdb.DuckDBPyConnection, clock: str) -> tuple[list[dict[str, Any]], ...]:
    onoff._clock(db, clock)
    stints = _fetch(db, "SELECT * FROM stint ORDER BY cutoff, team, player")
    players = _fetch(db, "SELECT * FROM player ORDER BY cutoff, player")
    return stints, players


def test_lineup_accounting_and_signs() -> None:
    stints, _ = _run(_league(6), "season")
    by_team: dict[int, float] = {}
    for s in stints:
        by_team[s["team"]] = by_team.get(s["team"], 0.0) + s["poss"]
        # Raw On/Off is exactly the on-court minus off-court team rating.
        off = (
            100 * (s["t_pts"] - s["pts"]) / (s["t_poss"] - s["poss"])
            if s["t_poss"] > s["poss"]
            else None
        )
        if off is not None and s["poss"] > 0:
            assert s["o_onoff_raw"] == pytest.approx(100 * s["pts"] / s["poss"] - off)
    for team, total in by_team.items():
        t_poss = next(s["t_poss"] for s in stints if s["team"] == team)
        assert total == pytest.approx(5 * t_poss)


def test_traded_player_is_possession_weighted() -> None:
    stints, players = _run(_league(6), "season")
    mine = [s for s in stints if s["player"] == 1]
    assert {s["team"] for s in mine} == {A, C}
    p = next(r for r in players if r["player"] == 1)
    assert p["stints"] == 2
    assert p["poss"] == pytest.approx(sum(s["poss"] for s in mine))
    expected = sum(s["poss"] * s["o_onoff"] for s in mine) / sum(s["poss"] for s in mine)
    assert p["o_onoff"] == pytest.approx(expected)
    assert p["mp"] == pytest.approx(sum(s["mp"] for s in mine))
    assert p["shrink"] == pytest.approx((p["mp"] / onoff.FULL_MINUTES) ** 0.5)


def test_asof_has_zero_leakage() -> None:
    before = _run(_league(6), "asof")
    after = _run(_league(6, extra_days=4), "asof")
    last = START + timedelta(days=5)
    for kind, keys in ((0, ("cutoff", "team", "player")), (1, ("cutoff", "player"))):
        early = {tuple(r[k] for k in keys): r for r in after[kind] if r["cutoff"] <= last}
        assert len(early) == len(before[kind])
        for r in before[kind]:
            twin = early[tuple(r[k] for k in keys)]
            for key, value in r.items():
                if isinstance(value, float):
                    assert twin[key] == pytest.approx(value, nan_ok=True), key
    before = before[1]
    # The first cutoff has no earlier games, so nobody has a state yet.
    assert min(r["cutoff"] for r in before) == START + timedelta(days=1)


def test_asof_pads_toward_prior_and_season_clock_does_not() -> None:
    # As of day 2, only day 1 counts: the same games as a one-day season clock.
    db = _league(2)
    onoff._clock(db, "asof")
    padded = _fetch(
        db, f"SELECT * FROM stint WHERE team = {A} AND cutoff = DATE '2020-01-02' ORDER BY player"
    )
    db = _league(1)
    onoff._clock(db, "season")
    season = _fetch(db, f"SELECT * FROM stint WHERE team = {A} ORDER BY player")
    assert [r["player"] for r in padded] == [r["player"] for r in season]
    assert [r["o_onoff_raw"] for r in padded] == pytest.approx([r["o_onoff_raw"] for r in season])
    assert any(abs(a["adj_pts"] - b["adj_pts"]) > 1e-9 for a, b in zip(padded, season, strict=True))


def test_teammate_exclusion_ignores_own_shots() -> None:
    """S6: a player's own FTs and threes are never adjusted, on court or in the pool."""
    base = _league(6)
    n_own = base.execute(
        f"SELECT count(*) FROM att WHERE shooter = 2 AND off_team = {A} AND cls = 'ft'"
    ).fetchone()
    assert n_own is not None and n_own[0] > 0
    stints0, _ = _run(base, "season")
    flipped = _league(6)
    flipped.execute(f"UPDATE att SET made = 1 - made WHERE shooter = 2 AND off_team = {A}")
    stints1, _ = _run(flipped, "season")
    s0 = {(s["team"], s["player"]): s for s in stints0}
    s1 = {(s["team"], s["player"]): s for s in stints1}
    # Player 2's own makes enter neither his teammate attempts nor his teammate pool.
    for key in ("adj_o_ft", "adj_o_3"):
        assert s1[(A, 2)][key] == pytest.approx(s0[(A, 2)][key]), key
    # His teammates' adjustments do change: his shots are their teammates' shots.
    assert any(abs(s1[(A, p)]["adj_o_ft"] - s0[(A, p)]["adj_o_ft"]) > 1e-9 for p in (3, 4, 5, 6))


def test_asof_padded_rate_values() -> None:
    db = _league(3)
    onoff._clock(db, "asof")
    rows = _fetch(
        db,
        f"SELECT s.*, k.adj_o_ft, k.adj_d_ft FROM state s JOIN stint k "
        f"USING (cutoff, team, player) WHERE team = {A}",
    )
    assert rows
    for r in rows:
        assert r["pr_ft_own"] == pytest.approx(0.8) and r["pr_ft_opp"] == pytest.approx(0.7)
        p_tm = (r["t_ftm"] - r["own_ftm"] + onoff.X_FT * 0.8) / (
            r["t_fta"] - r["own_fta"] + onoff.X_FT
        )
        p_opp = (r["t_oftm"] + onoff.X_FT * 0.7) / (r["t_ofta"] + onoff.X_FT)
        assert r["adj_o_ft"] == pytest.approx(r["tm_fta"] * p_tm - r["tm_ftm"])
        assert r["adj_d_ft"] == pytest.approx(r["op_fta"] * p_opp - r["op_ftm"])
    # A team with no prior season falls back to the prior league rate.
    other = _fetch(db, f"SELECT DISTINCT pr_ft_own FROM state WHERE team = {B}")
    assert [r["pr_ft_own"] for r in other] == pytest.approx([0.75])


def test_player_shrunk_columns() -> None:
    _, players = _run(_league(4), "season")
    for p in players:
        for c in onoff.COMPONENTS:
            assert p[f"{c}_shrunk"] == pytest.approx(p[c] * p["shrink"])
            assert p[f"{c}_raw_shrunk"] == pytest.approx(p[f"{c}_raw"] * p["shrink"])
