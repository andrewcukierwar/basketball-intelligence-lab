from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from bil.market_aware import contract as c
from bil.market_aware import corrections as k
from bil.market_aware import study

TEAMS = [str(i) for i in range(8)]


def _world(lean: dict[str, float], taste: dict[str, float], days: int = 90) -> tuple[Any, Any]:
    """v10 misses by ``lean``; the market sees lean and adds its own ``taste``."""
    rng = np.random.default_rng(3)
    games, lines = [], []
    for s in (2021, 2023):
        for i in range(days):
            day = date(s, 11, 1) + timedelta(days=i)
            order = [str(t) for t in rng.permutation(TEAMS)]
            for j in range(0, 8, 2):
                h, a = order[j], order[j + 1]
                tip = datetime(day.year, day.month, day.day, 19, 40, tzinfo=c.ET)
                v10 = float(rng.normal(2, 5))
                real = v10 + lean.get(h, 0.0) - lean.get(a, 0.0)
                gid = f"{s}{i:03d}{j}"
                games.append(
                    {
                        "game_id": gid, "season": s, "game_date": day.isoformat(),
                        "ordinal": day.toordinal(), "tip_at": tip.isoformat(),
                        "origin": (tip - timedelta(minutes=40)).isoformat(),
                        "final_at": (tip + timedelta(hours=2, minutes=20)).isoformat(),
                        "home": h, "away": a, "home_court": 1.0, "news": 0.0,
                        "home_new": 0.0, "away_new": 0.0,
                        "margin": float(round(real + rng.normal(0, 12))) or 1.0,
                        "forecasts": {"v10": [v10, 0.5 + 0.02 * float(np.clip(v10, -20, 20))]},
                    }
                )  # fmt: skip
                seen = real + taste.get(h, 0.0) - taste.get(a, 0.0) + rng.normal(0, 1.5)
                lines.append(
                    c.Line(
                        gid, float(np.clip(-seen, -24, 24)), "synthetic", "close",
                        tip - timedelta(minutes=5), datetime(2030, 1, 1, tzinfo=UTC), "a" * 64,
                    )
                )  # fmt: skip
    return games, lines


def _dense(bank: k.Bank, i: int) -> tuple[np.ndarray, np.ndarray]:
    return bank.mean[i], bank.cov[i]


def test_correlated_pair_update_matches_the_textbook_formula() -> None:
    assume = k.Assumptions(shared=0.3)
    bank = k.Bank(TEAMS, [(1.5, 30.0, 0.5)], assume)
    game = {"home": "1", "away": "4", "home_court": 1.0, "news": 2.0, "home_new": 0.0, "away_new": 0.0}  # noqa: E501  # fmt: skip
    h = np.stack(bank._rows(game))
    p = bank.cov[0].copy()
    off = assume.shared * assume.result_sd * assume.line_sd
    r = np.array([[assume.result_sd**2, off], [off, assume.line_sd**2]])
    gain = p @ h.T @ np.linalg.inv(h @ p @ h.T + r)
    bank.learn(game, 7.0, -2.0)
    mean, cov = _dense(bank, 0)
    assert mean == pytest.approx(gain @ np.array([7.0, -2.0]))
    assert cov == pytest.approx(p - gain @ h @ p, abs=1e-9)


def test_values_fade_reset_each_season_and_with_new_players() -> None:
    bank = k.Bank(TEAMS, [(1.0, 10.0, 1.0)], k.Assumptions())
    bank.advance(0, 2021)
    bank.mean[0, 0], bank.cov[0, 0, 0] = 2.0, 0.2
    bank.cov[0, 0, 1] = bank.cov[0, 1, 0] = 0.1
    bank.cov[0, 0, 16] = bank.cov[0, 16, 0] = 0.08  # with the home bias, which never fades
    bank.advance(10, 2021)
    assert bank.mean[0, 0] == pytest.approx(1.0)
    assert bank.cov[0, 0, 0] == pytest.approx(0.25 * 0.2 + 0.75)
    game = {"home": "0", "away": "1", "home_new": 0.4, "away_new": 0.0}
    bank.roster(game)
    assert bank.mean[0, 0] == pytest.approx(0.6)
    assert bank.cov[0, 0, 1] == pytest.approx(0.1 * 0.25 * 0.6)
    assert bank.cov[0, 16, 0] == pytest.approx(0.08 * 0.5 * 0.6)
    bank.advance(300, 2022)
    assert bank.mean[0, 0] == 0.0 and bank.cov[0, 0, 0] == pytest.approx(1.0)
    assert bank.cov[0, 0, 1] == bank.cov[0, 0, 16] == 0.0


def test_the_joint_filter_separates_a_real_miss_from_a_market_habit() -> None:
    games, lines = _world({"0": 5.0}, {"7": 5.0}, days=160)
    bank = k.Bank(TEAMS, [(3.0, 900.0, 1.0)], k.Assumptions())
    quotes = {x.game_id: -x.home_spread for x in lines}
    for g in games[: len(games) // 2]:
        bank.advance(g["ordinal"], g["season"])
        v10 = g["forecasts"]["v10"][0]
        bank.learn(g, g["margin"] - v10, quotes[g["game_id"]] - v10)
    lean, taste = bank.mean[0, :8] - bank.mean[0, :8].mean(), bank.mean[0, 8:16]
    assert lean[0] == pytest.approx(5.0 * 7 / 8, abs=2.0) and lean[0] == max(lean)
    assert taste[7] == max(taste) and taste[7] > 2.0 > abs(lean[7])


def test_lines_help_when_the_market_sees_what_v10_misses(tmp_path: Path) -> None:
    lean = {t: 2.0 * i - 7.0 for i, t in enumerate(TEAMS)}
    games, lines = _world(lean, {})
    path = tmp_path / "pure.json"
    pure = c.load_pure(path, c.seal_pure(path, study.pure_rows(games), model=c.SYNTHETIC))
    record = k.run(games, lines, pure, tmp_path / "market-aware")
    paired = record["scores"]["deciding"]["paired"]
    assert paired["joint - v10"]["ci95"][1] < 0
    assert paired["joint - results"]["delta_rmse"] < 0
    assert record["tests"]["joint_improves_v10"]["passes"] is True
    assert record["prospective_claim"] is False
    assert set(record["sensitivity"]) == {*k.SENSITIVITY, "one_in_five_lines_missing"}


def test_no_correction_moves_with_its_own_or_later_games() -> None:
    games, lines = _world({t: 2.0 * i - 7.0 for i, t in enumerate(TEAMS)}, {}, days=80)
    cut = games[500]["game_date"]  # long after weekly choices begin
    day = {g["game_id"]: g["game_date"] for g in games}
    other = [{**g, "margin": -g["margin"] - 30} if g["game_date"] >= cut else g for g in games]
    moved = [replace(x, home_spread=9.0) if day[x.game_id] >= cut else x for x in lines]
    for arm in k.ARMS:
        base = k.correct(games, lines, arm, k.Assumptions())
        again = k.correct(other, moved, arm, k.Assumptions())
        assert all(again[i] == base[i] for i in base if day[i] <= cut)
        assert again[games[-1]["game_id"]] != base[games[-1]["game_id"]]
        picks = {}
        for g in games:
            picks.setdefault((g["ordinal"] - 1) // 7, set()).add(base[g["game_id"]][2])
        assert all(len(p) == 1 for p in picks.values())  # one choice a week
        assert len({next(iter(p)) for p in picks.values()}) > 1  # and it does move


def test_each_arm_reads_only_its_own_evidence_and_joint_without_lines_is_results() -> None:
    games, lines = _world({"0": 3.0}, {}, days=30)
    plain = k.Assumptions()
    assert k.correct(games, [], "results", plain) == k.correct(games, lines, "results", plain)
    none = k.correct(games, [], "market", plain)
    assert all(v[0] == 0.0 for v in none.values())
    long, _ = _world({"0": 4.0}, {}, days=80)
    assert k.correct(long, [], "joint", plain) == k.correct(long, [], "results", plain)
    assert len(set(k.GRID)) == 24 and k.GRID[k.START][:2] == (0.25, 30.0)


def test_probability_moves_with_the_margin() -> None:
    games = [{"game_id": "a", "forecasts": {"v10": [0.0, 0.5]}}]
    up = k.shifted(games, {"a": (13.0, 1.0, 0)})["a"]
    assert up == [13.0, pytest.approx(0.8413, abs=1e-4)]
    assert k.shifted(games, {"a": (0.0, 1.0, 0)})["a"] == [0.0, 0.5]


@pytest.mark.parametrize(
    ("upper", "loss", "passes"),
    [(-0.00001, 0.6, True), (0.0, 0.6, False), (-0.1, 0.600001, False)],
)
def test_verdict_is_strict_and_unrounded(upper: float, loss: float, passes: bool) -> None:
    scored = {
        "arms": {"a": {"log_loss": loss}, "b": {"log_loss": 0.6}},
        "paired": {"a - b": {"delta_rmse": -0.2, "ci95": [-0.3, upper]}},
    }
    assert k.verdict(scored, "a", "b")["passes"] is passes
