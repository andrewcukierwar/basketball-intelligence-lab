"""Tests for PIPM ratings (#331): S5 arithmetic, team adjustment, carry, Wins Added, leakage."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import duckdb
import numpy as np
import pytest

from bil.models.pipm import rating
from bil.models.pipm.rating import Arm

CUT = date(2020, 3, 1)


def _db() -> duckdb.DuckDBPyConnection:
    db = duckdb.connect()
    rating._global(db)
    db.execute("CREATE TABLE lgr (season INT, cutoff DATE, lg_season DOUBLE)")
    return db


def _feat(db: duckdb.DuckDBPyConnection, player: int, mp: float, **values: float) -> None:
    cols = [c[0] for c in db.execute("DESCRIBE feat").fetchall()]
    row: dict[str, Any] = {c: 0.0 for c in cols}
    row.update(season=2019, clock="season", cutoff=CUT, player=player, mp=mp, bposs=mp * 2)
    row.update(ortg_on=110.0, drtg_on=108.0)
    row.update(values)
    db.execute(f"INSERT INTO feat VALUES ({', '.join('?' * len(cols))})", [row[c] for c in cols])


def _stint(db: duckdb.DuckDBPyConnection, team: int, player: int, mp: float) -> None:
    db.execute("INSERT INTO bstint VALUES (2019, 'season', ?, ?, ?, ?)", [CUT, team, player, mp])


def _trel(db: duckdb.DuckDBPyConnection, team: int, o: float, d: float) -> None:
    db.execute(
        "INSERT INTO trel VALUES (2019, 'season', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [CUT, team, o, d, o + 1, d + 1, o - 1, d - 1, o, d],
    )


def _arm(db: duckdb.DuckDBPyConnection, arm: Arm, clock: str = "season") -> dict[int, Any]:
    rating.run_arm(db, arm, clock)
    cur = db.execute(f"SELECT * FROM arm_{arm.name}_{clock}")
    names = [d[0] for d in cur.description]
    return {r[names.index("player")]: dict(zip(names, r, strict=True)) for r in cur.fetchall()}


def test_s5_combination_and_second_regression() -> None:
    db = _db()
    comps = dict(o_onoff_shrunk=3.0, o_avg_shrunk=2.0, d_onoff_shrunk=1.0, d_avg_shrunk=-0.5)
    _feat(db, 1, 1000.0, o_box=2.5, d_box=0.4, **comps)
    r = _arm(db, Arm("toff", team="off"))[1]
    o0 = 0.24714 * 3.0 + 0.47893 * 2.5 + 0.20545 * 2.0 - 0.29177
    d0 = 0.42754 * 1.0 + 0.50307 * 0.4 + 0.29603 * -0.5 + 0.00504
    assert r["o"] == pytest.approx((1000 * o0 + 350 * -1.7) / (1000 + 350))
    assert r["d"] == pytest.approx((1000 * d0 + 450 * -0.3) / (1000 + 450))
    assert r["team_o"] == 0 and r["team_d"] == 0


def test_ablation_terms() -> None:
    db = _db()
    _feat(db, 1, 500.0, o_box=2.0, o_onoff=4.0, o_onoff_shrunk=1.0, o_avg_shrunk=1.0)
    box = _arm(db, Arm("box", terms="box", team="off"))[1]
    assert box["o"] == pytest.approx((500 * 2.0 + 350 * -1.7) / 850)
    pm = _arm(db, Arm("pm", terms="pm", team="off"))[1]
    o0 = 0.24714 * 1.0 + 0.20545 * 1.0 - 0.29177
    assert pm["o"] == pytest.approx((500 * o0 + 350 * -1.7) / 850)
    raw = _arm(db, Arm("noshrink", shrink=False, team="off"))[1]
    o0 = 0.24714 * 4.0 + 0.47893 * 2.0 - 0.29177
    assert raw["o"] == pytest.approx((500 * o0 + 350 * -1.7) / 850)


def _two_teams(db: duckdb.DuckDBPyConnection) -> None:
    rng = np.random.default_rng(3)
    for team, players in ((10, range(1, 9)), (20, range(11, 19))):
        for p in players:
            mp = float(rng.uniform(100, 2500))
            _feat(db, p, mp, o_box=float(rng.normal()), d_box=float(rng.normal()))
            _stint(db, team, p, mp)
    _trel(db, 10, 3.0, -1.0)
    _trel(db, 20, -2.0, 0.5)


def test_team_adjustment_invariant() -> None:
    db = _db()
    _two_teams(db)
    for arm, (o10, d10) in (
        (Arm("traw"), (3.0, -1.0)),
        (Arm("tsos", team="sos"), (4.0, 0.0)),
        (Arm("tluck", team="luck"), (2.0, -2.0)),
    ):
        r = _arm(db, arm)
        team = [r[p] for p in range(1, 9)]
        mp = sum(x["mp"] for x in team)
        assert 5 * sum(x["mp"] * x["o"] for x in team) / mp == pytest.approx(o10)
        assert 5 * sum(x["mp"] * x["d"] for x in team) / mp == pytest.approx(d10)
        # The shift is equal within a team.
        assert len({round(x["team_o"], 9) for x in team}) == 1


def test_traded_player_gets_minute_weighted_shift() -> None:
    db = _db()
    _two_teams(db)
    _feat(db, 99, 900.0, o_box=1.0)
    _stint(db, 10, 99, 300.0)
    _stint(db, 20, 99, 600.0)
    r = _arm(db, Arm("traw"))
    shift_10 = r[1]["team_o"]
    shift_20 = r[11]["team_o"]
    assert r[99]["team_o"] == pytest.approx((300 * shift_10 + 600 * shift_20) / 900)


def test_final_centering_under_team_off() -> None:
    db = _db()
    _two_teams(db)
    r = _arm(db, Arm("c", team="off", final_center=True))
    mp = sum(x["mp"] for x in r.values())
    assert sum(x["mp"] * x["o"] for x in r.values()) / mp == pytest.approx(0, abs=1e-9)


def test_wins_added_formula() -> None:
    db = _db()
    _feat(db, 1, 2500.0, o_box=6.0, d_box=2.0, ortg_on=115.0, drtg_on=105.0)
    _feat(db, 2, 1.0, o_box=-30.0, ortg_on=0.0, drtg_on=0.0)  # degenerate tiny sample
    db.execute("INSERT INTO lgr VALUES (2019, ?, 108.0)", [CUT])
    r = _arm(db, Arm("toff", team="off"))
    p = r[1]["o"] + r[1]["d"]
    assert r[1]["wa"] == pytest.approx(rating.wins_added(p, 110.0, 2500.0))
    # Hand check of S5: rbar 110, PIPM 4 over 48 minutes.
    hi, lo = 112**13.98, 108**13.98
    assert rating.wins_added(4.0, 110.0, 48.0) == pytest.approx(hi / (hi + lo) - 0.426)
    assert np.isfinite(r[2]["wa"])  # falls back to the league rating


def test_asof_carry_and_low_minutes() -> None:
    db = _db()
    _feat(db, 1, 5.0, clock="asof", o_box=40.0, d_box=-40.0)  # wild box after 5 minutes
    _feat(db, 2, 5.0, clock="asof")
    db.execute("INSERT INTO carry VALUES ('carry', 2019, 1, 4.0, 1.0)")
    r = _arm(db, Arm("carry", team="off"), "asof")
    o0 = 0.47893 * 40.0 - 0.29177
    assert r[1]["o"] == pytest.approx((5 * o0 + 350 * 4.0) / 355)  # toward the carried 4.0
    assert r[2]["o"] == pytest.approx((5 * -0.29177 + 350 * -1.7) / 355)  # no carry row
    none = _arm(db, Arm("nocarry", team="off", carry=False), "asof")
    assert none[1]["o"] == pytest.approx((5 * o0 + 350 * -1.7) / 355)
    assert all(np.isfinite(x["o"]) and np.isfinite(x["d"]) for x in r.values())


def test_refit_recovers_known_weights() -> None:
    rng = np.random.default_rng(7)
    n_box = len(rating.BOX_INPUTS)
    keys = [(2018, p) for p in range(400)]
    feats = {k: rng.normal(size=n_box + 4) for k in keys}
    true_box = rng.normal(size=n_box)
    labels = {}
    for k in keys:
        x = feats[k]
        box = x[:n_box] @ true_box + 0.5
        off = 0.3 * x[n_box] + 0.6 * box + 0.2 * x[n_box + 1] - 0.1
        labels[k] = (off, off, 1000.0, 1000.0)
    fit = rating._fit_origin(labels, feats, n_box)
    # Stage 1 regresses the label on box inputs only, so it recovers 0.6 x the box weights;
    # stage 2 then recovers the plus-minus weights and a box weight of about 1.
    assert fit["off"]["box"][:n_box] == pytest.approx(list(0.6 * true_box), abs=0.1)
    c_onoff, c_box, c_avg, _ = fit["off"]["combine"]
    assert (c_onoff, c_box, c_avg) == pytest.approx((0.3, 1.0, 0.2), abs=0.1)
    assert rating._fit_origin({}, feats, n_box) == {"n": 0}


def _box_league(db: duckdb.DuckDBPyConnection, days: int) -> None:
    db.execute(
        "CREATE OR REPLACE TABLE bd (g VARCHAR, gdate DATE, team BIGINT, player BIGINT, "
        "min DOUBLE, poss DOUBLE, fg2m DOUBLE, fg2a DOUBLE, fg3m DOUBLE, fg3a DOUBLE, "
        "ftm DOUBLE, fta DOUBLE, ast DOUBLE, trb DOUBLE, stl DOUBLE, blk DOUBLE, tov DOUBLE, "
        "pf DOUBLE, started DOUBLE)"
    )
    db.execute(
        "CREATE OR REPLACE TABLE tg (gdate DATE, team BIGINT, opp BIGINT, pts DOUBLE, "
        "opp_pts DOUBLE, poss DOUBLE, opp_poss DOUBLE, fta DOUBLE, ftm DOUBLE, fg3a DOUBLE, "
        "fg3m DOUBLE, o_fta DOUBLE, o_ftm DOUBLE, o_fg3a DOUBLE, o_fg3m DOUBLE)"
    )
    for day in range(days):
        d = date(2020, 1, 1) + timedelta(days=day)
        for team, opp in ((10, 20), (20, 10)):
            pts = 100.0 + day * (3 if team == 10 else -2)
            db.execute(
                "INSERT INTO tg VALUES (?, ?, ?, ?, ?, 100, 100, 20, 15, 30, 11, 22, 17, 28, 10)",
                [d, team, opp, pts, 200.0 + day - pts],
            )
            for i in range(6):
                p = team + i
                db.execute(
                    "INSERT INTO bd VALUES (?, ?, ?, ?, 40, 80, 4, 8, 1, 3, 2, 3, 3, 5, 1, 1, "
                    "2, 2, ?)",
                    [f"g{day}", d, team, p, 1.0 if i < 5 else 0.0],
                )
    db.execute("CREATE OR REPLACE TABLE prior_team (team BIGINT, prior_o DOUBLE, prior_d DOUBLE)")
    db.execute("CREATE OR REPLACE TABLE cutoffs AS SELECT DISTINCT gdate AS cutoff FROM tg")


def test_box_features_have_zero_leakage() -> None:
    results = []
    for days in (5, 9):
        db = _db()
        _box_league(db, days)
        rating.features(db, 2019, "asof", None, None)
        feat = db.execute(
            "SELECT * FROM feat WHERE cutoff <= DATE '2020-01-05' ORDER BY cutoff, player"
        ).fetchall()
        trel = db.execute(
            "SELECT * FROM trel WHERE cutoff <= DATE '2020-01-05' ORDER BY cutoff, team"
        ).fetchall()
        results.append((feat, trel))
    assert results[0] == results[1]
    assert results[0][0]  # rows exist


def test_box_expression_matches_s5_by_hand() -> None:
    db = duckdb.connect()
    values = {
        "gs2": 0.81,
        "pts36": 22.0,
        "trb36": 7.0,
        "ast36": 5.0,
        "stl36": 1.2,
        "blk36": 0.6,
        "tov36": 2.5,
        "pf36": 2.8,
        "fta36": 5.5,
        "fg2a36": 10.0,
        "fg3a36": 6.0,
    }
    cols = ", ".join(f"{v} AS {k}" for k, v in values.items())
    o, d = db.execute(
        f"SELECT {rating._box_expr(0)}, {rating._box_expr(1)} FROM (SELECT {cols})"
    ).fetchall()[0]
    hand_o = (
        0.632 * 0.81
        + 1.144 * 22
        + 0.143 * 7
        + 0.705 * 5
        + 0.597 * 1.2
        - 0.013 * 0.6
        - 1.695 * 2.5
        - 0.059 * 2.8
        - 0.308 * 5.5
        - 0.910 * 10
        - 0.612 * 6
        - 5.621
    )
    hand_d = (
        1.924 * 0.81
        + 0.049 * 22
        + 0.259 * 7
        + 0.192 * 5
        + 1.694 * 1.2
        + 1.393 * 0.6
        - 0.874 * 2.5
        + 0.251 * 2.8
        + 0.055 * 5.5
        - 0.191 * 10
        - 0.138 * 6
        - 3.521
    )
    assert o == pytest.approx(hand_o) and d == pytest.approx(hand_d)


def test_fill_carry_same_arm_fallback_and_skips() -> None:
    db = _db()
    for arm in ("a", "b"):
        db.execute(
            f"CREATE TABLE arm_{arm}_season AS SELECT 2019 AS season, 1::BIGINT AS player, "
            f"{1.0 if arm == 'a' else 2.0} AS o, 0.5 AS d"
        )
    db.execute("INSERT INTO fallback VALUES ('a', 2017, 1, 7.0, 0.1), ('b', 2017, 1, 8.0, 0.2)")
    rating.fill_carry(db, Arm("a"), [2018, 2019, 2020])
    rating.fill_carry(db, Arm("b"), [2018, 2019, 2020])
    rating.fill_carry(db, Arm("n", carry=False), [2018, 2019, 2020])
    got = sorted(db.execute("SELECT arm, season, o FROM carry").fetchall())
    # 2020 carries 2019's same-arm rating; 2018 carries the arm's own box-log fallback (2017).
    assert got == [("a", 2018, 7.0), ("a", 2020, 1.0), ("b", 2018, 8.0), ("b", 2020, 2.0)]


def test_fallback_arm_keeps_team_rule_and_coefficients() -> None:
    arm = rating.fallback_arm(Arm("x", team="sos", coef="refit", box_center=True))
    assert (arm.terms, arm.carry, arm.team, arm.coef, arm.box_center) == (
        "box",
        False,
        "sos",
        "refit",
        True,
    )


def test_refit_arm_uses_dated_parent_coefficients() -> None:
    db = _db()
    _feat(db, 1, 1000.0, gs2=0.5, pts36=20.0, o_onoff_shrunk=2.0, o_avg_shrunk=1.0)
    box_o = [0.1] * len(rating.BOX_INPUTS) + [-1.0]
    db.execute(
        f"INSERT INTO parents VALUES (2019, 'off', 'o', {', '.join(map(str, box_o))}, "
        "0.5, 0.4, 0.3, 0.2)"
    )
    db.execute(
        f"INSERT INTO parents VALUES (2019, 'def', 'o', {', '.join(['0.0'] * len(box_o))}, "
        "0.0, 0.0, 0.0, 0.0)"
    )
    r = _arm(db, Arm("refit", coef="refit", team="off"))[1]
    box = 0.1 * 0.5 + 0.1 * 20.0 - 1.0
    o0 = 0.5 * 2.0 + 0.4 * box + 0.3 * 1.0 + 0.2
    assert r["o_box_arm"] == pytest.approx(box)
    assert r["o"] == pytest.approx((1000 * o0 + 350 * -1.7) / 1350)


def test_tluck_uses_box_possessions_when_ledgers_differ(tmp_path: Any) -> None:
    db = _db()
    _box_league(db, 4)
    db.execute("UPDATE tg SET fg3m = 14 WHERE team = 10")  # team 10 shoots luckily from three
    stint = tmp_path / "stint.parquet"
    # The canonical ledger keeps only half the box possessions.
    db.execute(
        "COPY (SELECT c.cutoff, t.team, 0.5 * sum(t.poss) AS t_poss, 0.5 * sum(t.opp_poss) "
        "AS t_dposs, 0.5 * sum(t.pts) AS t_pts, 0.5 * sum(t.opp_pts) AS t_dpts, 100.0 AS lg_rtg "
        "FROM cutoffs c JOIN tg t ON t.gdate < c.cutoff GROUP BY ALL) "
        f"TO '{stint}' (FORMAT parquet)"
    )
    rating.features(db, 2019, "asof", None, f"'{stint}'")
    rows = db.execute(
        "SELECT r.luck_o - r.raw_o, 100 * b.luck_own / b.poss, r.raw_d - r.luck_d, "
        "100 * b.luck_opp / b.opp_poss FROM trel r JOIN tbox b USING (cutoff, team)"
    ).fetchall()
    assert rows and any(abs(r[1]) > 1e-6 for r in rows)
    for got_o, want_o, got_d, want_d in rows:
        assert got_o == pytest.approx(want_o) and got_d == pytest.approx(want_d)


def test_check_complete_rejects_null_and_missing() -> None:
    db = _db()
    _two_teams(db)
    for arm in rating.ARMS:
        for clock in ("season", "asof"):
            db.execute(
                f"CREATE OR REPLACE TABLE arm_{arm.name}_{clock} AS "
                f"SELECT season, cutoff, player, 1.0 AS o, 1.0 AS d FROM feat "
                f"WHERE clock = '{clock}'"
            )
    parents = {2019: {}}
    assert rating.check_complete(db, [2019], parents)["classic:season"] == 0
    db.execute("UPDATE arm_classic_season SET o = NULL WHERE player = 1")
    with pytest.raises(ValueError, match="classic season"):
        rating.check_complete(db, [2019], parents)
    db.execute("UPDATE arm_classic_season SET o = 1.0")
    db.execute("DELETE FROM arm_refit_season WHERE player = 2")
    with pytest.raises(ValueError, match="refit season"):
        rating.check_complete(db, [2019], parents)
    # Without a parent, refit rows are absent by design and only counted.
    assert rating.check_complete(db, [2019], {})["refit:season"] == 1


def test_refit_parents_never_use_labels_after_2022() -> None:
    db = _db()
    _feat(db, 1, 1000.0)
    closes = {"extended@2023-06-13": 2022, "extended@2024-06-20": 2023}
    labels = {(2019, 1): (1.0, 0.5, 1000.0, 1000.0)}
    parents = rating.fit_parents(db, {o: labels for o in closes}, closes, [2024, 2025], [2019])
    assert {p["origin"] for p in parents.values()} == {"extended@2023-06-13"}
