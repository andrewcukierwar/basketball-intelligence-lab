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


def test_kawhi_offense_matches_s6() -> None:
    r = _fetch(_component_db([KAWHI_STATE]), "SELECT * FROM stint")[0]
    # Recomputed from S6's inputs; S6 rounds intermediates (489.7 FTM, 40.3% -> 314.3 made).
    assert r["adj_o_ft"] == pytest.approx(7.7, abs=0.2)
    assert r["adj_o_3"] == pytest.approx(-35.1, abs=0.5)
    assert r["adj_pts"] == pytest.approx(5522.6, abs=0.5)
    assert r["ortg_on"] == pytest.approx(114.86, abs=0.1)
    assert r["o_onoff"] == pytest.approx(8.71, abs=0.1)
    # The off-court side absorbs the adjustment: the team total is conserved.
    off_pts = r["t_pts"] - r["adj_pts"]
    assert off_pts == pytest.approx(3114.4, abs=0.5)
    # S6: the adjusted offensive on-off is "about 1.5 points worse than the true value".
    assert r["o_onoff_raw"] - r["o_onoff"] == pytest.approx(1.5, abs=0.1)


def test_kawhi_s6_intermediates_exactly() -> None:
    # S6's stated intermediates give its stated adjustments to the stated precision.
    assert round(489.7 - 482, 1) == 7.7
    p_tilde = (780 * 0.418 + 1533 * 0.395) / (780 + 1533)
    assert round(p_tilde, 3) == 0.403
    assert round(3 * (314.3 - 326), 1) == -35.1
    assert round(785.9 - 804, 1) == -18.1
    assert 3 * (413.5 - 452) == pytest.approx(-115.6, abs=0.1)
    assert round(5550 + 7.7 - 35.1, 1) == 5522.6
    assert round(8637 - 5522.6, 1) == 3114.4


def test_kawhi_defense_matches_s6() -> None:
    r = _fetch(_component_db([KAWHI_STATE]), "SELECT * FROM stint")[0]
    assert r["adj_d_3"] == pytest.approx(-115.6, abs=0.1)
    assert r["adj_d_ft"] == pytest.approx(-18.1, abs=0.3)
    assert r["drtg_on"] == pytest.approx(104.11, abs=0.1)
    # Positive means better defense; S6's raw -8.6 becomes about -1.3, a change of 7.3.
    assert r["d_onoff_raw"] == pytest.approx(-8.6, abs=0.2)
    assert r["d_onoff"] - r["d_onoff_raw"] == pytest.approx(7.3, abs=0.1)
    assert r["d_onoff"] < 0


def test_zero_possession_rules() -> None:
    s = dict(KAWHI_STATE, dposs=KAWHI_STATE["t_dposs"])  # never off the floor on defense
    r = _fetch(_component_db([s]), "SELECT * FROM stint")[0]
    assert r["d_onoff"] == 0 and r["d_onoff_raw"] == 0
    assert r["d_avg"] != 0  # on-court rating is still defined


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
    _, before = _run(_league(6), "asof")
    _, after = _run(_league(6, extra_days=4), "asof")
    last = START + timedelta(days=5)
    early = {(r["cutoff"], r["player"]): r for r in after if r["cutoff"] <= last}
    assert len(early) == len(before)
    for r in before:
        twin = early[(r["cutoff"], r["player"])]
        for key, value in r.items():
            if isinstance(value, float):
                assert twin[key] == pytest.approx(value, nan_ok=True), key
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
