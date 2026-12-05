"""Tests for LEBRON chronological validation (#318; v2 in #392)."""

from __future__ import annotations

import json
from dataclasses import fields
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from bil.models.lebron import rapm
from bil.models.lebron import validation as val
from bil.models.rapm.multiseason import build_matrix

START = date(2020, 10, 20).toordinal()


def _rows(n_days: int, per_day: int = 30, seed: int = 0) -> rapm.Rows:
    rng = np.random.default_rng(seed)
    n = n_days * per_day
    draws = np.array([rng.permutation(np.arange(1, 13))[:10] for _ in range(n)], dtype=np.int64)
    offense, defense = np.sort(draws[:, :5], axis=1), np.sort(draws[:, 5:], axis=1)
    points = 100.0 + 3.0 * (offense == 2).any(axis=1) + rng.normal(0, 30, n)
    return rapm.Rows(
        season=np.full(n, 2020, dtype=np.int64),
        day=np.repeat(np.arange(START, START + n_days), per_day).astype(np.int64),
        y={f"{t}:{c}": points.copy() for t in rapm.TARGETS for c in ("season", "asof")},
        design=build_matrix(offense, defense),
    )


ALPHAS = {c: 50.0 for c in rapm.CONFIGS}
LEVELS = {"classic": "recent:30", "2026": "recent:90"}


def _priors(rows: rapm.Rows, columns: list[str]) -> rapm.BoxPriors:
    """Two as-of rows for design player 0 (days 0 and 2) and a descriptive value for player 1."""
    p = object.__new__(rapm.BoxPriors)
    p.size = rows.design.size
    p.desc_season = np.array([2019], dtype=np.int64)
    p.desc_pos = np.array([1], dtype=np.int64)
    p.desc = {c: np.array([0.7]) for c in columns}
    p.season = np.array([2020, 2020], dtype=np.int64)
    p.day = np.array([START, START + 2], dtype=np.int64)
    p.pos = np.array([0, 0], dtype=np.int64)
    p.values = {c: np.array([1.0, 2.0]) for c in columns}
    p._base = {}
    return p


def test_each_ablation_changes_one_element_of_its_primary() -> None:
    all_arms = {a.name: a for a in val.arms()}
    assert set(val.PRIMARY) <= set(all_arms)
    assert len(all_arms) == 2 * 17
    for arm in all_arms.values():
        if arm.name in val.PRIMARY:
            continue
        if arm.name in val.V1_ARMS:  # v1 as a whole: p̂, penalty and level
            assert (arm.off_target, arm.penalty, arm.level) == ("shooter", "v1", "v1")
            continue
        primary = all_arms[f"{arm.config}_A"]
        changed = {
            f.name
            for f in fields(val.Arm)
            if f.name != "name" and getattr(arm, f.name) != getattr(primary, f.name)
        }
        if (
            arm.name.endswith("_luck_B")
            or arm.name.endswith("_luck_C")
            or arm.name.endswith("_luck_N")
        ):
            assert changed <= {"off_target", "def_target"}
        else:
            assert len(changed) == 1, (arm.name, changed)


def test_priors_take_the_latest_pre_game_row_else_earlier_descriptive() -> None:
    rows = _rows(3)
    priors = _priors(rows, ["x"])
    value, known = priors.at(START + 1, 2020, "x")
    assert value[0] == 1.0 and value[1] == 0.7 and known[:2].all() and not known[2:].any()
    value, _ = priors.at(START + 2, 2020, "x")  # a game-day row is pre-game
    assert value[0] == 2.0
    value, known = priors.at(START - 1, 2020, "x")
    assert value[0] == 0.0 and not known[0]


def test_rater_box_only_opening_day_and_window_strictness() -> None:
    rows = _rows(4)
    priors = {"main": _priors(rows, ["o", "d"])}
    rater = val.Rater(rows, priors, ALPHAS, LEVELS)
    box = val.Arm("b", "classic", "season", "modelrow", "team", ("main", "o", "d"), box_only=True)
    fit = val.Arm("f", "classic", "season", "modelrow", "team", ("main", "o", "d"))
    # Opening day: no earlier season rows; the level falls back, the rating is the prior.
    r = rater.rate(fit, START, 2020)
    assert r.offense[0] == 1.0 and r.defense[1] == 0.7 and np.isnan(r.level)
    # Later: exposure-weighted centering on the window, strictly before the cutoff.
    r = rater.rate(box, START + 2, 2020)
    normal = rater.normal("season", START + 2, 2020)
    index, weights = normal.index, normal.weights
    assert rows.day[index].max() == START + 1
    exposure = np.asarray(weights @ rows.design.on_court[index]).ravel()[: rows.design.size]
    assert float((r.offense * exposure).sum()) == pytest.approx(0.0, abs=1e-9)
    # v2 level: the recent (30-day) decayed mean; v1 level: the window mean.
    w = 0.5 ** ((START + 2 - rows.day[index]) / 30.0)
    expected = float(np.average(rows.y["none:asof"][index], weights=w))
    assert r.level == pytest.approx(expected)
    v1 = val.Arm("v", "classic", "season", "shooter", "team", ("main", "o", "d"), level="v1")
    assert rater.rate(v1, START + 2, 2020).level == pytest.approx(
        float(rows.y["none:asof"][index].mean())
    )


def test_opening_day_level_uses_the_earlier_history() -> None:
    rows = _rows(4)
    rows.season[rows.day >= START + 2] = 2021
    rater = val.Rater(rows, {"main": _priors(rows, ["o", "d"])}, ALPHAS, LEVELS)
    arm = val.Arm("z", "classic", "season", "shooter", "team", None, box_only=True, level="v1")
    r = rater.rate(arm, START + 2, 2021)
    early = rows.day < START + 2
    weights = 0.5 ** ((START + 2 - rows.day[early]) / rapm.FALLBACK_HALF_LIFE)
    assert r.level == pytest.approx(float(np.average(rows.y["none:asof"][early], weights=weights)))


def test_team_snapshot_rates_only_known_players() -> None:
    rows = _rows(2)
    m = rows.design.size
    known = np.zeros(m, dtype=bool)
    known[:3] = True
    rating = val.Rating(np.arange(m, dtype=float), np.ones(m), 100.0, known)
    snap = val.team_snapshot(rows.design, rating, date(2021, 1, 1), "t")
    assert set(snap.total) == set(rows.design.player_ids[:3])
    assert snap.cold == rapm.REPLACEMENT


def test_untracked_freeze_record_is_not_committed(tmp_path: Path) -> None:
    assert not val._committed(tmp_path / "freeze.json")


def test_missing_prior_values_fall_back_to_the_earlier_value() -> None:
    rows = _rows(3)
    priors = _priors(rows, ["x"])
    priors.values["x"] = np.array([np.nan, 2.0])
    priors.desc_pos = np.array([0], dtype=np.int64)
    value, known = priors.at(START + 1, 2020, "x")
    assert value[0] == 0.7 and known[0]  # NaN first-game row: earlier descriptive value
    value, _ = priors.at(START + 2, 2020, "x")
    assert value[0] == 2.0


def test_each_arm_uses_its_window_s_alpha_and_level() -> None:
    rows = _rows(2)
    alphas = {"classic": 3000.0, "2026": 1000.0}
    zero = {"classic": 300.0, "2026": 100.0}
    rater = val.Rater(rows, {}, alphas, LEVELS, zero)
    by_name = {a.name: a for a in val.arms()}
    assert rater.alpha(by_name["classic_zero_prior"], 1e5) == 300.0
    assert rater.alpha(by_name["classic_A"], 1e5) == 3000.0
    assert rater.alpha(by_name["classic_window_decay"], 1e5) == 1000.0
    assert rater.alpha(by_name["2026_window_season"], 1e5) == 3000.0
    # v1's penalty: α = λ·Σw/2 with #317's λ.
    assert rater.alpha(by_name["classic_v1"], 1e5) == pytest.approx(0.1 * 1e5 / 2)
    assert rater.alpha(by_name["2026_scaled_penalty"], 1e5) == pytest.approx(0.025 * 1e5 / 2)


def _write(path: Path, columns: dict[str, list[object]]) -> None:
    import duckdb

    names = list(columns)
    values = ", ".join(
        "(" + ", ".join(repr(columns[n][i]) for n in names) + ")"
        for i in range(len(columns[names[0]]))
    )
    duckdb.sql(
        f"COPY (SELECT * FROM (VALUES {values}) t({', '.join(names)})) TO '{path}' (FORMAT parquet)"
    )


def test_stability_skips_seasons_without_asof_rows(tmp_path: Path) -> None:
    cols = ["classic_A_total", "2026_A_total", "classic_N_total", "2026_N_total"]
    desc: dict[str, list[object]] = {
        "season_start_year": [],
        "player_id": [],
        "poss_off": [],
        "poss_def": [],
        **{f'"{c}"': [] for c in cols},
    }
    for season in (2004, 2005, 2006):
        for p in range(1, 6):
            desc["season_start_year"].append(season)
            desc["player_id"].append(p)
            desc["poss_off"].append(1500.0)
            desc["poss_def"].append(1500.0)
            for c in cols:
                desc[f'"{c}"'].append(float(p + season % 2))
    _write(tmp_path / "descriptive.parquet", desc)
    for season in (2005, 2006):
        asof: dict[str, list[object]] = {
            "season_start_year": [],
            "player_id": [],
            "game_date": [],
            "game_id": [],
            **{f'"{c}"': [] for c in cols},
        }
        for p in range(1, 6):
            asof["season_start_year"].append(season)
            asof["player_id"].append(p)
            asof["game_date"].append(f"{season + 1}-01-01")
            asof["game_id"].append("g")
            for c in cols:
                asof[f'"{c}"'].append(float(p * (1 if season == 2005 else -1)))
        _write(tmp_path / f"asof-{season}.parquet", asof)
    out = val.stability(tmp_path)
    assert list(out) == ["2005->2006"]  # 2004 has no as-of rows
    assert out["2005->2006"]["descriptive:classic_A_total"] == pytest.approx(1.0)
    assert out["2005->2006"]["asof_season_end:classic_A_total"] == pytest.approx(-1.0)
    assert out["2005->2006"]["asof_season_end:players"] == 5
    assert val.stability(tmp_path, last_season=2005) == {}


def test_check_freeze_refuses_any_drift() -> None:
    ctx = object.__new__(val.Context)
    ctx.inputs = {"a": "1"}
    ctx.rater = val.Rater(_rows(1), {}, ALPHAS, LEVELS, {c: 30.0 for c in rapm.CONFIGS})
    frozen = {
        "version": val.VERSION,
        "code_sha256": val.dependency_hashes(),
        "inputs_sha256": {"a": "1"},
        "selection": {
            "alphas": dict(ALPHAS),
            "levels": dict(LEVELS),
            "zero_prior_alphas": {c: 30.0 for c in rapm.CONFIGS},
        },
        "arms": val._arm_table(),
        "constants": json.loads(json.dumps(val._constants())),
    }
    val.check_freeze(frozen, ctx)
    frozen["selection"]["levels"]["2026"] = "window"
    with pytest.raises(ValueError, match="levels"):
        val.check_freeze(frozen, ctx)
    frozen["selection"]["levels"]["2026"] = LEVELS["2026"]
    frozen["constants"]["label_lambda"] = 0.5
    with pytest.raises(ValueError, match="constants"):
        val.check_freeze(frozen, ctx)


def test_evaluate_period_scores_a_matched_fake_capture() -> None:
    from bil.models.team_outcomes import BoxIndex, Game

    rows = _rows(6, per_day=20)
    n = rows.day.size
    game_id = np.array([f"g{d}-{i // 10}" for d, i in zip(rows.day, range(n), strict=True)])
    keyed = rapm.KeyedRows(rows, game_id, np.arange(n, dtype=np.int64), np.zeros(n, dtype=bool))
    priors = {"main": _priors(rows, ["o", "d"]), "hard": _priors(rows, ["o", "d"])}
    rows.season[rows.day < START + 1] = 2019  # history for the recent level
    rater = val.Rater(rows, priors, ALPHAS, LEVELS, {c: 30.0 for c in rapm.CONFIGS})
    # Every arm's prior columns resolve to the two synthetic columns.
    original = val.arms

    def arms() -> list[val.Arm]:
        out = []
        for a in original():
            prior = None if a.prior is None else (a.prior[0], "o", "d")
            out.append(
                val.Arm(
                    a.name,
                    a.config,
                    a.window,
                    a.off_target,
                    a.def_target,
                    prior,
                    a.box_only,
                    a.penalty,
                    a.level,
                )
            )
        return out

    scored = np.flatnonzero(rows.day >= START + 3)
    games = [
        Game(f"x{d}", 2020, date.fromordinal(int(d)), False, "H", "A", ("H", "A"), 3.0)
        for d in np.unique(rows.day[scored])
    ]
    k = len(games)
    capture = {
        "game_id": game_id[scored],
        "possession_seq": scored,
        "y": rows.y["none:asof"][scored],
        "pred": {
            c: np.full(scored.size, 100.0) for c in ("ei_daily", "darko_dpm_daily", "darko_box_dpm")
        },
        "games": [g.game_id for g in games],
        "margin": np.full(k, 3.0),
        "calibrated": {c: (np.full(k, 2.0), np.full(k, 0.55)) for c in val.COMPARATORS},
    }
    ctx = val.Context(
        keyed=keyed,
        rater=rater,
        games=games,
        index=BoxIndex.build({}),
        pace=100.0,
        ei_calib={"ei": {"a": 2.0, "b": 1.0, "sigma": 13.0}},
        inputs={},
        selection={},
        rapm_dir=Path("."),
    )
    heads = {p: {"a": 2.0, "b": 1.0, "sigma": 13.0} for p in val.HEADED}
    import unittest.mock

    with unittest.mock.patch.object(val, "arms", arms):
        result = val.evaluate_period(ctx, "outer_gold_2023_25", (2020,), capture, heads)
    json.dumps(result)
    assert result["possession"]["possessions"] == scored.size
    assert set(result["possession"]["ablations"]) == {a.name for a in arms()} - set(val.PRIMARY)
    assert result["team"]["games"] == k
    assert "classic_A:own_vs_hca" in result["team"]["contrasts"]
    assert "classic_A:own_vs_classic_v1:own" in result["team"]["contrasts"]
    changes = result["possession"]["v2_changes"]
    assert "2026_A_minus_2026_box_phat|modelrow_phat" in changes
    assert set(result["possession"]["v2_minus_v1_days_0_14"]) == set(rapm.CONFIGS)


def test_rater_cache_never_shares_fits_across_priors_or_dates() -> None:
    rows = _rows(6)
    priors = {"main": _priors(rows, ["o", "d", "o2", "d2"])}
    priors["main"].values["o2"] = np.array([-3.0, -4.0])
    zero = {c: 5.0 for c in rapm.CONFIGS}
    arms = [
        val.Arm("p1", "classic", "season", "modelrow", "team", ("main", "o", "d")),
        val.Arm("p2", "classic", "season", "modelrow", "team", ("main", "o2", "d2")),
        val.Arm("z", "classic", "season", "modelrow", "team", None),
        val.Arm("v", "classic", "season", "shooter", "team", ("main", "o", "d"), penalty="v1"),
    ]
    shared = val.Rater(rows, priors, ALPHAS, LEVELS, zero)
    for cutoff in (START + 3, START + 5):
        for arm in arms:
            fresh = val.Rater(rows, priors, ALPHAS, LEVELS, zero).rate(arm, cutoff, 2020)
            got = shared.rate(arm, cutoff, 2020)
            np.testing.assert_array_equal(got.offense, fresh.offense)
            np.testing.assert_array_equal(got.defense, fresh.defense)
    a = shared.rate(arms[0], START + 5, 2020)
    b = shared.rate(arms[1], START + 5, 2020)
    assert not np.allclose(a.offense, b.offense)


def test_zero_prior_label_is_centered_and_recovers_the_signal() -> None:
    rows = _rows(80, per_day=40, seed=6)
    o, d, wo, wd = val.zero_prior_label(rows, 2020)
    ids = list(rows.design.player_ids)
    assert float((o * wo).sum()) == pytest.approx(0.0, abs=1e-6)
    assert float((d * wd).sum()) == pytest.approx(0.0, abs=1e-6)
    assert o[ids.index(2)] == max(o)  # player 2 adds 3 points on offense


def test_next_season_scores_only_rated_players_with_enough_label_possessions() -> None:
    from types import SimpleNamespace

    rows = _rows(120, per_day=40, seed=7)
    rows.season[rows.day >= START + 60] = 2021
    lo, ld, wo, wd = val.zero_prior_label(rows, 2021)
    m = rows.design.size
    calls: list[tuple[str, int, int]] = []

    class StubRater:
        def rate(self, arm: val.Arm, cutoff: int, season: int) -> val.Rating:
            calls.append((arm.name, cutoff, season))
            known = np.ones(m, dtype=bool)
            known[0] = False  # one player unrated at the end of season s
            if arm.name == "2026_A":
                return val.Rating(lo.copy(), ld.copy(), 100.0, known)
            rng = np.random.default_rng(len(arm.name))
            return val.Rating(rng.normal(size=m), rng.normal(size=m), 100.0, known)

    ctx = SimpleNamespace(keyed=SimpleNamespace(rows=rows), rater=StubRater())
    out = val.next_season(ctx, [(2020, 2021)])  # type: ignore[arg-type]
    entry = out["2020->2021"]
    eligible = (wo >= val.LABEL_MIN_POSSESSIONS) & (wd >= val.LABEL_MIN_POSSESSIONS)
    assert entry["players"] == int(eligible[1:].sum())
    assert entry["unrated"] == int(eligible[0])
    assert entry["2026_A"]["r_total"] == pytest.approx(1.0)
    assert entry["2026_A"]["weighted_rmse_total"] == pytest.approx(0.0, abs=1e-9)
    end = int(rows.day[rows.season == 2020].max()) + 1
    assert {(c, s) for _, c, s in calls} == {(end, 2020)}  # rated at the end of season s only


def test_early_season_health_reads_movement_from_the_centered_prior(tmp_path: Path) -> None:
    rows: dict[str, list[object]] = {
        "game_date": [],
        "classic_A_total": [],
        "classic_prior_centered_off": [],
        "classic_prior_centered_def": [],
        "classic_window_poss": [],
    }
    start = date(2023, 10, 24)
    for day in range(0, 160):
        for player in range(4):
            move = (0.1 + day / 100.0) * (1 if player % 2 else -1)
            rows["game_date"].append(date.fromordinal(start.toordinal() + day).isoformat())
            rows["classic_A_total"].append(1.0 + move)
            rows["classic_prior_centered_off"].append(0.6)
            rows["classic_prior_centered_def"].append(0.4)
            rows["classic_window_poss"].append(0.0 if day == 0 else 100.0)
    _write(tmp_path / "asof-2023-24.parquet", rows)
    out = val.early_season_health(tmp_path, [2023])
    season = out["seasons"]["2023"]
    assert season["days_1_7_max_abs"] == pytest.approx(0.17)
    assert season["rms"]["3"]["rms"] == pytest.approx(0.13)
    assert season["rms"]["150"]["rms"] == pytest.approx(1.6)
    assert out["passed"] and season["passed"]
