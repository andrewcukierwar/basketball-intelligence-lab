"""Tests for BPM 2.0 ratings (#337): S8 arithmetic, team invariants, carry, leakage, arm switches.

Synthetic data only. Spec: docs/research/bpm-methodology.md.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import duckdb
import numpy as np
import pytest

from bil.models.bpm import rating, spec
from bil.models.bpm.spec import ARMS, Arm

B_FIT = 1.06
START = date(2019, 10, 22)
TEAMS = (1, 2, 3, 4)
STATS = ("fga", "fg3m", "fta", "pts", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf")
S8_LEBRON = {
    "adj_pts": 30.4,
    "fg3m": 2.2,
    "ast": 11.5,
    "tov": 5.4,
    "oreb": 1.7,
    "dreb": 9.7,
    "stl": 1.6,
    "blk": 0.8,
    "pf": 2.4,
    "fga": 24.0,
    "fta": 9.5,
}


# --- Synthetic league --------------------------------------------------------------------------


def _game(day: int, pair: int, a: int, b: int) -> tuple[list[Any], list[Any]]:
    """Team-game and player-game rows for one game, seeded by (day, pair) alone (no leakage)."""
    rng = np.random.default_rng(1000 * day + pair)
    gdate = START + timedelta(days=day)
    gid = f"00219{day:02d}{pair:02d}"
    poss = float(rng.integers(92, 104))
    players: list[Any] = []
    totals: dict[int, dict[str, float]] = {}
    for team in (a, b):
        shares = rng.dirichlet(np.arange(8, 0, -1.0) + 3)
        total = dict.fromkeys(STATS, 0.0)
        for k in range(8):
            mins = round(float(240 * shares[k]), 1)
            if mins < 1.0:
                mins = 1.0
            rate = mins / 48
            fga = float(rng.poisson(17 * rate))
            fg3m = float(min(rng.poisson(2.5 * rate), fga))
            fta = float(rng.poisson(6 * rate))
            pts = float(2 * fga * 0.5 + fg3m + 0.75 * fta)
            row = {
                "fga": fga,
                "fg3m": fg3m,
                "fta": fta,
                "pts": pts,
                "oreb": float(rng.poisson(1.2 * rate * (1 + k % 3))),
                "dreb": float(rng.poisson(4 * rate * (1 + k % 3))),
                "ast": float(rng.poisson(3 * rate)),
                "stl": float(rng.poisson(1.0 * rate)),
                "blk": float(rng.poisson(0.7 * rate * (1 + k % 3))),
                "tov": float(rng.poisson(2.0 * rate)),
                "pf": float(rng.poisson(2.2 * rate)),
            }
            for s in STATS:
                total[s] += row[s]
            players.append(
                [gid, gdate, team, team * 100 + k, mins, round(mins / 48 * poss, 2)]
                + [row[s] for s in STATS]
            )
        totals[team] = total
    teams = [
        [gdate, a, b, totals[a]["pts"], totals[b]["pts"], poss, poss]
        + [totals[a][s] for s in ("fga", "fta", "oreb", "dreb", "ast", "stl", "blk", "pf")]
        + [gid],
        [gdate, b, a, totals[b]["pts"], totals[a]["pts"], poss, poss]
        + [totals[b][s] for s in ("fga", "fta", "oreb", "dreb", "ast", "stl", "blk", "pf")]
        + [gid],
    ]
    return teams, players


def make_db(days: int, traded: bool = False, clock: str = "asof") -> duckdb.DuckDBPyConnection:
    db = duckdb.connect()
    db.execute(rating.GLOBAL_SQL)
    db.execute(
        "CREATE TABLE bd (g VARCHAR, gdate DATE, team BIGINT, player BIGINT, min DOUBLE, "
        "poss DOUBLE, fga DOUBLE, fg3m DOUBLE, fta DOUBLE, pts DOUBLE, oreb DOUBLE, dreb DOUBLE, "
        "ast DOUBLE, stl DOUBLE, blk DOUBLE, tov DOUBLE, pf DOUBLE)"
    )
    db.execute(
        "CREATE TABLE tg (gdate DATE, team BIGINT, opp BIGINT, pts DOUBLE, opp_pts DOUBLE, "
        "poss DOUBLE, opp_poss DOUBLE, fga DOUBLE, fta DOUBLE, oreb DOUBLE, dreb DOUBLE, "
        "ast DOUBLE, stl DOUBLE, blk DOUBLE, pf DOUBLE, g VARCHAR)"
    )
    pairings = [((1, 2), (3, 4)), ((1, 3), (2, 4)), ((1, 4), (2, 3))]
    for day in range(days):
        for pair, (a, b) in enumerate(pairings[day % 3]):
            team_rows, player_rows = _game(day, pair, a, b)
            for row in team_rows:
                db.execute(f"INSERT INTO tg VALUES ({', '.join('?' * 16)})", row)
            for row in player_rows:
                if traded and row[3] == 107 and day >= days // 2:
                    row[2] = 2  # player 107 moves from team 1 to team 2 midway
                db.execute(f"INSERT INTO bd VALUES ({', '.join('?' * 17)})", row)
    db.execute("CREATE TABLE lead (gdate DATE, team BIGINT, lsum DOUBLE, n DOUBLE)")
    rng = np.random.default_rng(5)
    for day in range(days):
        for team in TEAMS:
            db.execute(
                "INSERT INTO lead VALUES (?, ?, ?, ?)",
                [START + timedelta(days=day), team, float(rng.normal(0, 150)), 100.0],
            )
    db.execute("CREATE TABLE roster (player BIGINT, pos DOUBLE)")
    for team in TEAMS:
        for k in range(8):
            db.execute(
                "INSERT INTO roster VALUES (?, ?)", [team * 100 + k, [1.5, 3.5, 5.0, 2.5][k % 4]]
            )
    db.execute("CREATE TABLE prior_t (team BIGINT, t DOUBLE, t_o DOUBLE)")
    for team in TEAMS:
        db.execute("INSERT INTO prior_t VALUES (?, ?, ?)", [team, 2.0 * team - 5, team - 2.5])
    if clock == "season":
        db.execute("CREATE TABLE cutoffs AS SELECT DATE '9999-12-31' AS cutoff")
    else:
        db.execute(rating.ASOF_CUTOFFS_SQL)
    return db


def rows(db: duckdb.DuckDBPyConnection, table: str) -> list[dict[str, Any]]:
    cur = db.execute(f"SELECT * FROM {table}")
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


def add_prior(db: duckdb.DuckDBPyConnection, year: int = 2018) -> None:
    """Previous-season descriptive ratings per arm: distinct values so carry is checkable."""
    for i, arm in enumerate(ARMS):
        for k in range(8):
            player = 100 + k
            db.execute(
                "INSERT INTO desc_player VALUES (?, ?, ?, ?, ?, 2000.0, 70.0)",
                [arm.name, year, player, 1.0 * i + k / 10, 0.5 * i + k / 20],
            )
    # A retired player with a prior rating but no minutes this season.
    for i, arm in enumerate(ARMS):
        db.execute(
            "INSERT INTO desc_player VALUES (?, ?, 999, ?, ?, 2000.0, 70.0)",
            [arm.name, year, 7.0 + i, 3.0],
        )


# --- S8 arithmetic -----------------------------------------------------------------------------


def test_s8_lebron_fixture() -> None:
    p, r = 2.3, 1.0
    expected = {
        "ast": 0.727,
        "oreb": 0.473,
        "dreb": 0.137,
        "stl": 1.252,
        "blk": 1.125,
    }
    for name, value in expected.items():
        assert spec.interp(spec.POSITION_COEF["bpm"][name], p) == pytest.approx(value, abs=0.0015)
    assert spec.interp(spec.POSITION_COEF["bpm"]["adj_pts"], p) == pytest.approx(0.860)
    assert spec.interp(spec.ROLE_COEF["bpm"]["fga"], r) == pytest.approx(-0.560)
    assert spec.interp(spec.ROLE_COEF["bpm"]["fta"], r) == pytest.approx(-0.246)
    assert spec.position_constant("bpm", p) == pytest.approx(-0.3, abs=0.05)
    assert spec.role_constant("bpm", r) == pytest.approx(-2.8, abs=0.05)
    assert spec.raw_rating("bpm", S8_LEBRON, p, r) == pytest.approx(15.6, abs=0.15)


def test_sql_raw_matches_python() -> None:
    db = duckdb.connect()
    values = {**S8_LEBRON, "pts100": 0.0}
    cols = ", ".join(
        f"{v!r} AS {k if k == 'adj_pts' else k + '100'}" for k, v in values.items() if k != "pts100"
    )
    for position, role in ((2.3, 1.0), (4.6, 3.7), (1.0, 5.0), (5.0, 2.0)):
        for kind, sql in (("bpm", rating.raw_sql("bpm")), ("obpm", rating.raw_sql("obpm"))):
            got = db.execute(
                f"SELECT {sql} FROM (SELECT {position} AS position, {role} AS role, {cols})"
            ).fetchall()[0][0]
            assert got == pytest.approx(spec.raw_rating(kind, S8_LEBRON, position, role))


def test_constants_shape() -> None:
    assert spec.position_constant("bpm", 3.0) == 0 and spec.position_constant("bpm", 4.5) == 0
    assert spec.position_constant("bpm", 1.0) == pytest.approx(-0.818)
    assert spec.position_constant("obpm", 1.0) == pytest.approx(-1.698)
    assert spec.role_constant("bpm", 1.0) == pytest.approx(-2.774)
    assert spec.role_constant("bpm", 5.0) == pytest.approx(2.774)
    assert spec.role_constant("obpm", 1.0) == pytest.approx(-0.860)
    mid = {n: 1.0 for n in S8_LEBRON}
    # Position and role 3.0: midpoint coefficients and zero constants.
    total = sum(spec.interp(p, 3.0) for p in spec.POSITION_COEF["bpm"].values())
    total += sum(spec.interp(p, 3.0) for p in spec.ROLE_COEF["bpm"].values())
    assert spec.raw_rating("bpm", mid, 3.0, 3.0) == pytest.approx(total)


# --- Normalization -----------------------------------------------------------------------------


def test_normalize_shift_mean_and_clipping() -> None:
    values = np.array([0.2, 0.5, 1.0, 5.4, 6.0, 2.0, 2.5, 9.0, -3.0])
    weights = np.array([10.0, 20, 5, 30, 40, 100, 100, 3, 1])
    groups = np.array([0, 0, 0, 0, 0, 1, 1, 1, 1])
    k = spec.normalize_shift(values, weights, groups, 2)
    clipped = np.clip(values + k[groups], 1, 5)
    for g in (0, 1):
        mask = groups == g
        assert abs(np.average(clipped[mask], weights=weights[mask]) - 3.0) < 1e-9
    assert clipped.max() == 5.0 and clipped.min() == 1.0  # clipping binds


def test_pipeline_position_role_normalized() -> None:
    db = make_db(8, clock="season")
    rating.prepare_clock(db, "season", B_FIT, 2019)
    for table in ("kk",):
        assert db.execute(f"SELECT count(*) FROM {table}").fetchall()[0][0] == 4
    check = db.execute(
        """SELECT s.team, sum(s.mp * least(greatest(s.pos1 + k.kp, 1), 5)) / sum(s.mp),
        sum(s.mp * least(greatest(s.role1 + k.kr, 1), 5)) / sum(s.mp)
        FROM st1 s JOIN kk k USING (gid) GROUP BY s.team"""
    ).fetchall()
    for _, pos, role in check:
        assert abs(pos - 3.0) < 1e-9 and abs(role - 3.0) < 1e-9
    # Possession shares sum to 5 per team.
    shares = db.execute("SELECT sum(share) FROM st1 GROUP BY team").fetchall()
    assert all(abs(s[0] - 5.0) < 1e-12 for s in shares)


# --- Independent hand reference ----------------------------------------------------------------


def _reference_pre_bpm(db: duckdb.DuckDBPyConnection, arm_team_lead: bool) -> dict[int, float]:
    """Spec 3.1-3.6 in plain Python loops (T-raw target), descriptive clock, no traded players."""
    bd = rows(db, "bd")
    tg = rows(db, "tg")
    roster = {r["player"]: r["pos"] for r in rows(db, "roster")}
    lead = rows(db, "lead")
    lg = 100 * sum(r["pts"] for r in tg) / sum(r["poss"] for r in tg)
    out: dict[int, float] = {}
    for team in TEAMS:
        trows = [r for r in tg if r["team"] == team]
        tm = {
            k: sum(r[k] for r in trows)
            for k in ("pts", "opp_pts", "poss", "opp_poss", "fga", "fta", "ast", "stl", "blk", "pf")
        }
        tm["trb"] = sum(r["oreb"] + r["dreb"] for r in trows)
        pptsa = tm["pts"] / (tm["fga"] + 0.44 * tm["fta"])
        plist: dict[int, dict[str, float]] = {}
        for r in bd:
            if r["team"] != team:
                continue
            p = plist.setdefault(r["player"], dict.fromkeys(("min", "poss", *STATS), 0.0))
            for k in p:
                p[k] += r[k]
        total_poss = sum(p["poss"] for p in plist.values())
        pos1, role1, mps, data = {}, {}, {}, {}
        for pid, p in plist.items():
            sh = 5 * p["poss"] / total_poss
            tsa = p["fga"] + 0.44 * p["fta"]
            thr = p["pts"] - tsa * (pptsa - 0.33)
            pct = lambda x, t: x / (t * sh)  # noqa: E731
            preg = (
                2.130
                + 8.668 * pct(p["oreb"] + p["dreb"], tm["trb"])
                - 2.486 * pct(p["stl"], tm["stl"])
                + 0.992 * pct(p["pf"], tm["pf"])
                - 3.536 * pct(p["ast"], tm["ast"])
                + 1.667 * pct(p["blk"], tm["blk"])
            )
            rreg = (
                6.0
                - 6.642 * pct(p["ast"], tm["ast"])
                - 8.544 * pct(thr, 0.33 * (tm["fga"] + 0.44 * tm["fta"]))
            )
            mp = p["min"]
            pos1[pid] = (mp * preg + 50 * roster[pid]) / (mp + 50)
            role1[pid] = (mp * rreg + 50 * 4.0) / (mp + 50)
            mps[pid] = mp
            data[pid] = (sh, tsa, p)

        def solve(vals: dict[int, float]) -> dict[int, float]:
            lo, hi = -50.0, 50.0
            for _ in range(200):
                mid = (lo + hi) / 2
                mean = sum(mps[i] * min(max(vals[i] + mid, 1), 5) for i in vals) / sum(mps.values())
                lo, hi = (mid, hi) if mean < 3 else (lo, mid)
            return {i: min(max(v + (lo + hi) / 2, 1), 5) for i, v in vals.items()}

        position, role = solve(pos1), solve(role1)
        raw = {}
        for pid, (sh, tsa, p) in data.items():
            f = 100 / p["poss"]
            per100 = {
                "adj_pts": f * (p["pts"] + tsa * (B_FIT - pptsa)),
                "fg3m": f * p["fg3m"],
                "ast": f * p["ast"],
                "tov": f * p["tov"],
                "oreb": f * p["oreb"],
                "dreb": f * p["dreb"],
                "stl": f * p["stl"],
                "blk": f * p["blk"],
                "pf": f * p["pf"],
                "fga": f * p["fga"],
                "fta": f * p["fta"],
            }
            raw[pid] = spec.raw_rating("bpm", per100, position[pid], role[pid])
        lsum = sum(r["lsum"] for r in lead if r["team"] == team)
        lbar = lsum / sum(r["n"] for r in lead if r["team"] == team)
        t = (100 * tm["pts"] / tm["poss"] - lg) + (lg - 100 * tm["opp_pts"] / tm["opp_poss"])
        t += 0.175 * lbar if arm_team_lead else 0.0
        sh_sum = sum(d[0] for d in data.values())
        c = (t - sum(data[i][0] * raw[i] for i in raw)) / sh_sum
        for pid in raw:
            out[pid] = raw[pid] + c
    return out


def test_matches_independent_reference() -> None:
    db = make_db(9, clock="season")
    arm = Arm("t_raw", team="raw")
    rating.prepare_clock(db, "season", B_FIT, 2019)
    rating.run_arm(db, arm, "season", B_FIT, 2019)
    got = {r["player"]: r["pre_bpm"] for r in rows(db, "arm_t_raw")}
    ref = _reference_pre_bpm(db, True)
    assert set(got) == set(ref)
    for pid, value in ref.items():
        assert got[pid] == pytest.approx(value, abs=1e-8)
    lead_off = Arm("lead_off_raw", team="raw", lead=False)
    rating.run_arm(db, lead_off, "season", B_FIT, 2019)
    got = {r["player"]: r["pre_bpm"] for r in rows(db, "arm_lead_off_raw")}
    for pid, value in _reference_pre_bpm(db, False).items():
        assert got[pid] == pytest.approx(value, abs=1e-8)


# --- Invariants --------------------------------------------------------------------------------


@pytest.mark.parametrize("clock", ["season", "asof"])
@pytest.mark.parametrize("traded", [False, True])
def test_team_invariants_and_dbpm_identity(clock: str, traded: bool) -> None:
    db = make_db(9, traded=traded, clock=clock)
    if clock == "asof":
        add_prior(db)
    rating.prepare_clock(db, clock, B_FIT, 2019)
    for arm in ARMS:
        violation = rating.run_arm(db, arm, clock, B_FIT, 2019)
        assert violation < 1e-6
        if arm.team != "off":
            groups = db.execute(
                "SELECT t, t_o, sum(sh * pre_b), sum(sh * pre_o), sum(sh) FROM sb "
                "GROUP BY cutoff, team, t, t_o"
            ).fetchall()
            assert groups
            for t, t_o, b, o, shares in groups:
                assert b == pytest.approx(t, abs=1e-6) and o == pytest.approx(t_o, abs=1e-6)
                assert shares == pytest.approx(5.0)
        for r in rows(db, f"arm_{arm.name}"):
            assert r["bpm"] == pytest.approx(r["obpm"] + r["dbpm"], abs=1e-9)
            if r["raw_bpm"] is not None:
                assert r["raw_dbpm"] == pytest.approx(r["raw_bpm"] - r["raw_obpm"])


def test_target_decomposition() -> None:
    """T_O is the offensive half: sum(s * DBPM) = T - T_O on the pre-regression values."""
    db = make_db(8, clock="season")
    rating.prepare_clock(db, "season", B_FIT, 2019)
    rating.run_arm(db, Arm("bpm2"), "season", B_FIT, 2019)
    for t, t_o, b, o in db.execute(
        "SELECT t, t_o, sum(sh * pre_b), sum(sh * pre_o) FROM sb GROUP BY cutoff, team, t, t_o"
    ).fetchall():
        assert b - o == pytest.approx(t - t_o, abs=1e-6)
    team = rows(db, "team")[0]
    tgt = [r for r in rows(db, "tgt") if r["team"] == team["team"]][0]
    t_o = team["box_o"] + team["sos_o"] + 0.0875 * team["lbar"]
    t = t_o + team["box_d"] + team["sos_d"] + 0.0875 * team["lbar"]
    assert tgt["t_o"] == pytest.approx(t_o) and tgt["t"] == pytest.approx(t)


# --- Traded players ----------------------------------------------------------------------------


def test_traded_player_stints() -> None:
    db = make_db(10, traded=True, clock="season")
    rating.prepare_clock(db, "season", B_FIT, 2019)
    rating.run_arm(db, Arm("bpm2"), "season", B_FIT, 2019)
    stints = [r for r in rows(db, "sb") if r["player"] == 107]
    assert sorted(r["team"] for r in stints) == [1, 2]
    for r in stints:
        team_total = db.execute("SELECT sum(poss) FROM st1 WHERE team = ?", [r["team"]]).fetchall()[
            0
        ][0]
        assert r["sh"] == pytest.approx(5 * r["poss"] / team_total)  # full team denominator
        assert r["sh"] < 5.0 * r["poss"] / team_total + 1e-12
    player = [r for r in rows(db, "arm_bpm2") if r["player"] == 107][0]
    w = [r["poss"] for r in stints]
    expected = sum(r["pre_b"] * r["poss"] for r in stints) / sum(w)
    assert player["pre_bpm"] == pytest.approx(expected)
    base = [r for r in rows(db, "base") if r["player"] == 107][0]
    assert base["mp"] == pytest.approx(sum(r["mp"] for r in stints))
    vorp = sum((r["pre_b"] + 2.0) * r["sh"] * r["tm_games"] / 82 for r in stints)
    assert player["vorp"] == pytest.approx(vorp)


# --- Leakage -----------------------------------------------------------------------------------


def _asof(days: int) -> dict[tuple[date, int], tuple[float, ...]]:
    db = make_db(days)
    add_prior(db)
    rating.run_clock(db, 2019, "asof", B_FIT)
    cols = ", ".join(
        f"{a.name}_{c}"
        for a in ARMS
        for c in ("raw_bpm", "pre_bpm", "pre_obpm", "bpm", "obpm", "dbpm", "team_c")
    )
    cur = db.execute(f"SELECT cutoff, player, {cols} FROM out_asof")
    return {(r[0], r[1]): tuple(r[2:]) for r in cur.fetchall()}


def test_no_leakage_from_later_games() -> None:
    short = _asof(8)
    longer = _asof(14)
    last = START + timedelta(days=7)
    compared = 0
    for key, values in short.items():
        if key[0] <= last:
            assert key in longer
            got = longer[key]
            for a, b in zip(values, got, strict=True):
                assert (a is None and b is None) or a == pytest.approx(b, abs=1e-9)
            compared += 1
    assert compared > 200


def test_cutoff_excludes_same_day_games() -> None:
    db = make_db(6)
    add_prior(db)
    rating.run_clock(db, 2019, "asof", B_FIT)
    first = START
    day1 = START + timedelta(days=1)
    n0 = db.execute("SELECT count(*) FROM out_asof WHERE cutoff = ? AND mp > 0", [first]).fetchall()
    assert n0[0][0] == 0
    mp = db.execute("SELECT max(mp) FROM out_asof WHERE cutoff = ?", [day1]).fetchall()[0][0]
    day_games = db.execute("SELECT max(min) FROM bd WHERE gdate = ?", [first]).fetchall()[0][0]
    assert mp == pytest.approx(day_games)  # only day-0 games count at the day-1 cutoff


# --- Low-minute regression and carry -----------------------------------------------------------


def test_low_minute_regression_and_carry() -> None:
    db = make_db(7)
    add_prior(db)
    # A rookie with a few minutes and no prior rating.
    db.execute(
        "INSERT INTO bd VALUES ('0021900099', ?, 1, 555, 3.0, 6.0, 2, 1, 0, 5, 0, 1, 0, 0, 0, 0, 1)",
        [START],
    )
    db.execute("INSERT INTO roster VALUES (555, 3.0)")
    rating.run_clock(db, 2019, "asof", B_FIT)
    cut = START + timedelta(days=3)
    for arm in ARMS:
        by = {r["player"]: r for r in rows(db, "out_asof") if r["cutoff"] == cut}
        # Retired player with a prior rating and zero minutes: BPM equals the target.
        ghost_b = by[999][f"{arm.name}_bpm"]
        est = -4.75
        if arm.carry:
            i = [a.name for a in ARMS].index(arm.name)
            assert ghost_b == pytest.approx(7.0 + i)
            assert by[999][f"{arm.name}_obpm"] == pytest.approx(3.0)
        else:
            assert ghost_b == pytest.approx(est)
            assert by[999][f"{arm.name}_obpm"] == pytest.approx(est * 1.7 / 2.0)
        assert by[999][f"{arm.name}_dbpm"] == pytest.approx(
            by[999][f"{arm.name}_bpm"] - by[999][f"{arm.name}_obpm"]
        )
        # Rookie: regress toward S8's Est with weight (450 - MP) / 3.
        rook = by[555]
        mp, g = rook["mp"], rook["g"]
        assert (mp, g) == (3.0, 1.0)
        target = -4.75 + 0.175 * mp / (g + 4)
        w = (450 - mp) / 3
        pre = rook[f"{arm.name}_pre_bpm"]
        assert rook[f"{arm.name}_bpm"] == pytest.approx((mp * pre + w * target) / (mp + w))
        # A prior-season player uses his own arm's carry target.
        veteran = by[101]
        if arm.carry:
            i = [a.name for a in ARMS].index(arm.name)
            target = 1.0 * i + 1 / 10
        else:
            target = -4.75 + 0.175 * veteran["mp"] / (veteran["g"] + 4)
        mp = veteran["mp"]
        w = max(0.0, (450 - mp) / 3)
        pre = veteran[f"{arm.name}_pre_bpm"]
        assert veteran[f"{arm.name}_bpm"] == pytest.approx((mp * pre + w * target) / (mp + w))
    # Players with neither minutes nor a prior rating have no row.
    assert 555 not in {r["player"] for r in rows(db, "out_asof") if r["cutoff"] == START}


def test_all_finite_including_tiny_samples() -> None:
    db = make_db(7)
    add_prior(db)
    db.execute(
        "INSERT INTO bd VALUES ('0021900098', ?, 2, 556, 0.5, 0.0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)",
        [START],
    )
    rating.run_clock(db, 2019, "asof", B_FIT)
    assert rating.check_complete(db, "asof") > 0
    cut = START + timedelta(days=2)
    row = [r for r in rows(db, "out_asof") if r["player"] == 556 and r["cutoff"] == cut][0]
    assert row["mp"] == 0.5 and np.isfinite(row["bpm2_bpm"])  # zero-possession stint is finite
    # Day 0 cutoff: no team games yet, so only carried players appear.
    first = [r for r in rows(db, "out_asof") if r["cutoff"] == START]
    assert first and all(r["mp"] == 0 and r["bpm2_raw_bpm"] is None for r in first)


# --- Arm switches ------------------------------------------------------------------------------


def _run(db: duckdb.DuckDBPyConnection, arm: Arm, clock: str) -> dict[int, dict[str, Any]]:
    rating.run_arm(db, arm, clock, B_FIT, 2019)
    return {r["player"]: r for r in rows(db, f"arm_{arm.name}")}


def test_arm_switches() -> None:
    db = make_db(9, clock="season")
    rating.prepare_clock(db, "season", B_FIT, 2019)
    primary = _run(db, ARMS[0], "season")
    arms = {a.name: _run(db, a, "season") for a in ARMS}
    # T-off: final equals raw, no constant.
    for r in arms["t_off"].values():
        assert r["team_c"] == 0 and r["bpm"] == pytest.approx(r["raw_bpm"])
        assert r["obpm"] == pytest.approx(r["raw_obpm"])
    # T-raw and lead-off change the team constants but not the raw values.
    for name in ("t_raw", "lead_off", "t_pad"):
        for pid, r in arms[name].items():
            assert r["raw_bpm"] == pytest.approx(primary[pid]["raw_bpm"])
    assert any(abs(arms["t_raw"][p]["team_c"] - primary[p]["team_c"]) > 1e-6 for p in primary)
    assert any(abs(arms["lead_off"][p]["team_c"] - primary[p]["team_c"]) > 1e-6 for p in primary)
    # Descriptive T-pad is the primary arm (padding is as-of only).
    for pid, r in arms["t_pad"].items():
        assert r["bpm"] == pytest.approx(primary[pid]["bpm"])
    # carry_none is identical on the descriptive clock.
    for pid, r in arms["carry_none"].items():
        assert r["bpm"] == pytest.approx(primary[pid]["bpm"])
    # pos3 and the points arms change raw values.
    for name in ("pos3", "pts_season", "pts_off"):
        assert any(abs(arms[name][p]["raw_bpm"] - primary[p]["raw_bpm"]) > 1e-6 for p in primary)
    # pts_off: raw uses unadjusted points; hand check on one stint.
    _run(db, ARMS[7], "season")
    stint = rows(db, "sb")[0]
    assert stint["adj_pts"] == pytest.approx(stint["pts100"])
    # pts_season uses the same-clock league PPTSA.
    _run(db, ARMS[6], "season")
    s = rows(db, "sb")[0]
    assert s["adj_pts"] == pytest.approx(s["pts100"] + s["tsa100"] * (s["lg_pptsa"] - s["pptsa"]))
    # pts_fit uses the fixed constant B.
    _run(db, ARMS[0], "season")
    s = rows(db, "sb")[0]
    assert s["adj_pts"] == pytest.approx(s["pts100"] + s["tsa100"] * (B_FIT - s["pptsa"]))
    # pos3: position = role = 3.0 means midpoint coefficients and zero constants.
    _run(db, ARMS[5], "season")
    s = rows(db, "sb")[0]
    assert s["position"] == 3.0 and s["role"] == 3.0
    per = {
        "adj_pts": s["adj_pts"],
        "fg3m": s["fg3m100"],
        "ast": s["ast100"],
        "tov": s["tov100"],
        "oreb": s["oreb100"],
        "dreb": s["dreb100"],
        "stl": s["stl100"],
        "blk": s["blk100"],
        "pf": s["pf100"],
        "fga": s["fga100"],
        "fta": s["fta100"],
    }
    assert s["raw_b"] == pytest.approx(spec.raw_rating("bpm", per, 3.0, 3.0))


def test_t_pad_weights_prior_target() -> None:
    db = make_db(8)
    add_prior(db)
    rating.prepare_clock(db, "asof", B_FIT, 2019)
    rating.run_arm(db, Arm("t_pad", team="pad"), "asof", B_FIT, 2019)
    padded = {(r["cutoff"], r["team"]): r for r in rows(db, "tgt")}
    rating.run_arm(db, Arm("bpm2"), "asof", B_FIT, 2019)
    plain = {(r["cutoff"], r["team"]): r for r in rows(db, "tgt")}
    team = {(r["cutoff"], r["team"]): r for r in rows(db, "team")}
    key = (START + timedelta(days=4), 3)
    poss = team[key]["tm_poss"]
    prior_t = 2.0 * 3 - 5
    assert padded[key]["t"] == pytest.approx(
        (plain[key]["t"] * poss + spec.X_TEAM * prior_t) / (poss + spec.X_TEAM)
    )
    assert padded[key]["t_o"] == pytest.approx(
        (plain[key]["t_o"] * poss + spec.X_TEAM * (3 - 2.5)) / (poss + spec.X_TEAM)
    )


def test_carry_target_is_regressed_with_s8_small_sample_rule() -> None:
    db = make_db(5)
    add_prior(db)
    for arm in ARMS:
        db.execute(
            "INSERT INTO desc_player VALUES (?, 2018, 998, 103.0, 80.0, 5.0, 2.0)", [arm.name]
        )
    rating.run_clock(db, 2019, "asof", B_FIT)
    cut = START + timedelta(days=2)
    by = {r["player"]: r for r in rows(db, "out_asof") if r["cutoff"] == cut}
    est = -4.75 + 0.175 * 5.0 / (2.0 + 4)
    w = (450 - 5.0) / 3
    for i, arm in enumerate(ARMS):
        cameo = by[998]
        if arm.carry:
            assert cameo[f"{arm.name}_bpm"] == pytest.approx((5 * 103.0 + w * est) / (5 + w))
            assert cameo[f"{arm.name}_obpm"] == pytest.approx(
                (5 * 80.0 + w * est * 1.7 / 2.0) / (5 + w)
            )
            assert abs(cameo[f"{arm.name}_bpm"] - est) < 4  # close to Est', not 103
        else:
            assert cameo[f"{arm.name}_bpm"] == pytest.approx(est * 0 + -4.75)
        # 2,000 minutes: w' = 0, so the target is his prior BPM exactly.
        assert by[999][f"{arm.name}_bpm"] == pytest.approx(7.0 + i if arm.carry else -4.75)


# --- L-bar from complete scoring, stint output, roster, baseline, fail-fast --------------------


def _lead_files(tmp_path: Any) -> list[Any]:
    tmp = duckdb.connect()
    tmp.execute(
        "CREATE TABLE possession (game_id VARCHAR, stream_revision INT, possession_seq INT, "
        "start_seq INT, offense_team_id VARCHAR, defense_team_id VARCHAR, status VARCHAR)"
    )
    for r in [
        ("0021900001", 1, 1, 1, "10", "20", "accepted"),
        ("0021900001", 1, 2, 5, "20", "10", "excluded"),  # all statuses count
        ("0021900001", 1, 3, 9, "10", "20", "accepted"),
        ("0021900001", 1, 4, 12, "20", "10", "unresolved"),
        ("0021900001", 2, 1, 1, "10", "20", "accepted"),  # non-canonical revision
        ("0041900001", 1, 1, 1, "10", "20", "accepted"),  # playoffs
    ]:
        tmp.execute("INSERT INTO possession VALUES (?, ?, ?, ?, ?, ?, ?)", list(r))
    tmp.execute(
        "CREATE TABLE score_allocation (game_id VARCHAR, stream_revision INT, seq INT, "
        "scoring_team_id VARCHAR, points_delta SMALLINT)"
    )
    for r in [
        ("0021900001", 1, 3, "10", 2),
        ("0021900001", 1, 7, "20", 3),
        ("0021900001", 1, 10, "10", 3),
        ("0021900001", 2, 2, "20", 9),
    ]:
        tmp.execute("INSERT INTO score_allocation VALUES (?, ?, ?, ?, ?)", list(r))
    tmp.execute("CREATE TABLE model_row AS SELECT '0021900001' AS game_id, 1 AS stream_revision")
    paths = []
    for name in ("possession", "score_allocation", "model_row"):
        path = tmp_path / f"{name}.parquet"
        tmp.execute(f"COPY {name} TO '{path}' (FORMAT parquet)")
        paths.append(path)
    return paths


def test_lead_from_complete_scoring_sql(tmp_path: Any) -> None:
    possession, score, model_row = _lead_files(tmp_path)
    db = duckdb.connect()
    db.execute("CREATE TABLE bd (g VARCHAR, gdate DATE)")
    db.execute("INSERT INTO bd VALUES ('0021900001', DATE '2019-10-22')")
    db.execute("INSERT INTO bd VALUES ('0021900001', DATE '2019-10-22')")
    rating.load_lead(db, possession, score, model_row)
    got = {r["team"]: r for r in rows(db, "lead")}
    # Offense margin at each possession start: team 10 sees 0 and -1; team 20 sees -2 and -2.
    # Each team also sees the negated margin on its defensive possessions (#414).
    assert got[10]["lsum"] == -1.0 + 4.0 and got[10]["n"] == 4.0
    assert got[20]["lsum"] == -4.0 + 1.0 and got[20]["n"] == 4.0
    assert sum(r["lsum"] for r in got.values()) == 0.0  # league mean L-bar is exactly 0
    assert len(got) == 2 and all(r["gdate"] == date(2019, 10, 22) for r in got.values())
    # Team-log points: team 10 scored 5, team 20 scored 3 in the canonical revision.
    db.execute("CREATE TABLE tg (g VARCHAR, team BIGINT, pts DOUBLE)")
    db.execute("INSERT INTO tg VALUES ('0021900001', 10, 5), ('0021900001', 20, 3)")
    assert rating.score_match(db, score, model_row) == (2, 2, 2)
    db.execute("INSERT INTO tg VALUES ('0021900002', 10, 90)")  # game absent from scoring
    assert rating.score_match(db, score, model_row) == (3, 2, 2)
    db.execute("UPDATE tg SET pts = 4 WHERE team = 20")
    assert rating.score_match(db, score, model_row) == (3, 2, 1)


def test_asof_cutoffs_include_the_day_after_the_season() -> None:
    db = make_db(6)
    cuts = [r[0] for r in db.execute("SELECT cutoff FROM cutoffs ORDER BY cutoff").fetchall()]
    last = START + timedelta(days=5)
    assert cuts[-1] == last + timedelta(days=1) and len(cuts) == 7
    add_prior(db)
    rating.run_clock(db, 2019, "asof", B_FIT)
    # The post-season cutoff sees every regular-season minute, including the final day's.
    final = db.execute(
        "SELECT sum(mp) FROM uni WHERE cutoff = ?", [last + timedelta(days=1)]
    ).fetchall()[0][0]
    total = db.execute("SELECT sum(min) FROM bd").fetchall()[0][0]
    before = db.execute("SELECT sum(mp) FROM uni WHERE cutoff = ?", [last]).fetchall()[0][0]
    assert final == pytest.approx(total) and before < total


def test_stint_output_audits_invariant() -> None:
    db = make_db(8)
    add_prior(db)
    rating.run_clock(db, 2019, "asof", B_FIT)
    arms = db.execute("SELECT count(DISTINCT arm) FROM stint_out").fetchall()[0][0]
    assert arms == len(ARMS)
    bad = db.execute(
        """SELECT max(abs(b - t)), max(abs(o - t_o)) FROM (
        SELECT arm, cutoff, team, any_value(team_target) t, any_value(team_target_o) t_o,
          sum(share * pre_bpm) b, sum(share * pre_obpm) o FROM stint_out
        WHERE arm <> 't_off' GROUP BY ALL)"""
    ).fetchall()[0]
    assert bad[0] < 1e-6 and bad[1] < 1e-6
    off = db.execute(
        "SELECT count(*) FROM stint_out WHERE arm = 't_off' AND team_target IS NOT NULL"
    )
    assert off.fetchall()[0][0] == 0
    # As-of VORP is not emitted (spec 2: VORP is descriptive only).
    cols = {d[0] for d in db.execute("SELECT * FROM out_asof").description}
    assert "bpm2_vorp" not in cols


def test_roster_year_mapping_and_loading(tmp_path: Any) -> None:
    assert rating.roster_path(tmp_path, 2018, "season").name == "rosters_2019.parquet"
    assert rating.roster_path(tmp_path, 2018, "asof").name == "rosters_2018.parquet"
    tmp = duckdb.connect()
    tmp.execute("CREATE TABLE r (player_id BIGINT, team_id BIGINT, position VARCHAR)")
    tmp.execute(
        "INSERT INTO r VALUES (1, 5, 'G'), (2, 5, 'F-C'), (3, 5, 'C'), (3, 4, 'F'), "
        "(4, 5, 'F-G'), (5, 5, NULL), (6, 5, 'G-F')"
    )
    path = tmp_path / "rosters_2019.parquet"
    tmp.execute(f"COPY r TO '{path}' (FORMAT parquet)")
    db = duckdb.connect()
    rating.load_roster(db, path)
    got = dict(db.execute("SELECT player, pos FROM roster").fetchall())
    assert got == {1: 1.5, 2: 4.5, 3: 3.5, 4: 2.5, 6: 2.5}  # player 3: first by team id (4 -> F)
    rating.load_roster(db, None)
    assert db.execute("SELECT count(*) FROM roster").fetchall()[0][0] == 0


def test_fit_baseline_uses_only_2003_to_2015(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    requested: list[int] = []

    def fake_paths(raw: Any, year: int) -> tuple[Any, Any]:
        requested.append(year)
        path = tmp_path / f"team_{year}.parquet"
        tmp = duckdb.connect()
        pts = 100.0 if year <= 2015 else 5000.0  # later seasons would move B a lot
        tmp.execute(
            f"COPY (SELECT '0021900001' AS game_id, {pts} AS pts, 80.0 AS fga, 25.0 AS fta "
            "UNION ALL SELECT '0041900001', 999.0, 1.0, 1.0) "
            f"TO '{path}' (FORMAT parquet)"
        )
        return path, path

    monkeypatch.setattr(rating, "_box_paths", fake_paths)
    digests: dict[str, str] = {}
    b = rating.fit_baseline(tmp_path, digests)
    assert requested == list(range(2003, 2016))
    assert b == pytest.approx(100.0 / (80.0 + 0.44 * 25.0))  # playoffs excluded
    assert len(digests) == 13


def test_subset_without_previous_season_fails_fast(tmp_path: Any) -> None:
    with pytest.raises(ValueError, match="needs season 2004"):
        rating.build(tmp_path, tmp_path / "out", seasons=[2005])
    assert not (tmp_path / "out.partial").exists()
