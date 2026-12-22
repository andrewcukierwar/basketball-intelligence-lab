from __future__ import annotations

import json
import math
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from bil.market_aware import contract as c
from bil.market_aware import importer, monitor, study
from bil.market_aware.ratings import CONTEXT, Filter, Settings

TEAMS = [str(i) for i in range(8)]
TRUTH = {t: 2.0 * i - 7.0 for i, t in enumerate(TEAMS)}
SETTINGS = {"market": Settings(0.1, 5.0, 1.0), "results": Settings(0.1, 5.0, 12.0)}


def _games(per_season: int = 60, seasons: tuple[int, ...] = (2020, 2021, 2023)) -> list[dict]:
    rng = np.random.default_rng(1)
    out: list[dict[str, Any]] = []
    for s in seasons:
        for i in range(per_season):
            day = date(s, 11, 1) + timedelta(days=i)
            order = rng.permutation(TEAMS)
            for j in range(0, 8, 2):
                home, away = str(order[j]), str(order[j + 1])
                tip = datetime(day.year, day.month, day.day, 19, 40 + j, tzinfo=c.ET)
                gap = TRUTH[home] - TRUTH[away] + 2.5
                game = {
                    "game_id": f"{s}{i:03d}{j}", "event_id": f"e{s}{i:03d}{j}", "season": s,
                    "game_date": day.isoformat(), "ordinal": day.toordinal(),
                    "origin": (tip - timedelta(minutes=40)).isoformat(),
                    "tip_at": tip.isoformat(),
                    "final_at": (tip + timedelta(hours=2, minutes=20)).isoformat(),
                    "home": home, "away": away, "margin": float(round(gap + rng.normal(0, 12))) or 1.0,
                    **dict.fromkeys(CONTEXT, 0.0), "home_court": 1.0,
                    "home_new": 0.0, "away_new": 0.0, "forecasts": {},
                }  # fmt: skip
                if s > 2020:
                    game["forecasts"] = {"v10": [gap + 1.0, 0.6]}
                out.append(game)
    return out


def _lines(games: list[dict]) -> list[c.Line]:
    rng = np.random.default_rng(2)
    return [
        c.Line(
            g["game_id"], -(TRUTH[g["home"]] - TRUTH[g["away"]] + 2.5 + rng.normal(0, 1.0)),
            "synthetic", "close", datetime.fromisoformat(g["tip_at"]) - timedelta(minutes=5),
            datetime(2030, 1, 1, tzinfo=UTC), "a" * 64,
        )
        for g in games
    ]  # fmt: skip


def test_lines_recover_known_ratings_with_a_zero_sum_and_honest_error() -> None:
    games = _games(seasons=(2020,))
    state = Filter(TEAMS, SETTINGS["market"])
    start = state.ratings()["0"][1]
    for g, line in zip(games, _lines(games), strict=True):
        state.advance(g["ordinal"], g["season"])
        state.update(g, -line.home_spread)
    found = state.ratings()
    assert sum(m for m, _ in found.values()) == pytest.approx(0.0, abs=1e-8)
    assert all(abs(found[t][0] - TRUTH[t]) < 4 * found[t][1] for t in TEAMS)
    assert max(sd for _, sd in found.values()) < start / 5
    assert state.effects()["home_court"][0] == pytest.approx(2.5, abs=0.4)
    # Only differences are identified: a common shift of every rating has no variance.
    ones = np.concatenate([np.ones(len(TEAMS)), np.zeros(len(CONTEXT))])
    assert float(ones @ state.cov @ ones) == pytest.approx(0.0, abs=1e-8)


def test_season_change_and_new_players_widen_uncertainty() -> None:
    games = _games(seasons=(2020,))
    state = Filter(TEAMS, SETTINGS["market"])
    for g, line in zip(games, _lines(games), strict=True):
        state.advance(g["ordinal"], g["season"])
        state.update(g, -line.home_spread)
    g = games[-1]
    plain, wide = state.predict(g), state.predict({**g, "home_new": 0.4})
    assert wide[0] == plain[0] and wide[1] > plain[1]
    held = state.ratings()["7"][1]
    state.update({**g, "home": "7", "away": "6", "home_new": 0.4}, None)  # no line that night
    assert state.ratings()["7"][1] > held
    before = state.ratings()
    state.advance(g["ordinal"] + 200, 2021)
    after = state.ratings()
    assert after["7"][1] > before["7"][1]
    assert after["7"][0] == pytest.approx(0.6 * before["7"][0])


def test_no_forecast_moves_with_its_own_or_later_lines_and_results() -> None:
    games = _games(20)
    lines = _lines(games)
    cut = games[100]["game_date"]
    base = study.replay(games, lines, SETTINGS)["forecasts"]
    changed = [{**g, "margin": -g["margin"] - 40} if g["game_date"] >= cut else g for g in games]
    dates = {g["game_id"]: g["game_date"] for g in games}
    moved = [replace(x, home_spread=9.0) if dates[x.game_id] >= cut else x for x in lines]
    again = study.replay(changed, moved, SETTINGS)["forecasts"]
    for g in games:
        if g["game_date"] <= cut:
            assert again[g["game_id"]] == base[g["game_id"]]
    last = games[-1]["game_id"]
    assert again[last]["market"] != base[last]["market"]
    assert again[last]["results"] != base[last]["results"]


def test_a_game_unfinished_at_the_next_refresh_stops_the_replay() -> None:
    games = _games(5, (2020,))
    late = datetime.fromisoformat(games[3]["tip_at"]) + timedelta(hours=11)
    games[3]["final_at"] = late.isoformat()
    lines = [x for x in _lines(games) if x.game_id != games[3]["game_id"]]
    with pytest.raises(c.ContractError, match="not final"):
        study.replay(games, lines, SETTINGS)


def test_results_only_arm_never_reads_a_line() -> None:
    games = _games(20)
    base = study.replay(games, _lines(games), SETTINGS)["forecasts"]
    bare = study.replay(games, [], SETTINGS)["forecasts"]
    assert all(bare[k]["results"] == base[k]["results"] for k in base)


def test_study_runs_end_to_end_and_splits_each_gap_exactly(tmp_path: Path) -> None:
    games = _games()
    path = tmp_path / "pure.json"
    pure = c.load_pure(path, c.seal_pure(path, study.pure_rows(games), model=c.SYNTHETIC))
    root = tmp_path / "market-aware"
    record = study.run(games, _lines(games), pure, {}, root)
    assert record["prospective_claim"] is False and record["lineage"] == c.MARKET
    assert record["scores"]["deciding"]["games"] == 240
    assert set(record["scores"]["deciding"]["arms"]) == {"v10", "market", "results"}
    # Pure sits one point high on the home team here, which is not a team-level lean.
    assert abs(np.mean([r["gap"] for r in record["team_seasons"]])) < 0.5
    assert (root / "forecasts.json").exists() and (root / "monitor.csv").exists()
    assert (root / "monitor.csv").stat().st_mode & 0o077 == 0
    assert (root / "forecasts.json").stat().st_mode & 0o077 == 0
    saved = json.loads((root / "forecasts.json").read_text())["rows"]
    assert {r["game_id"][:4] for r in saved} == {"2021", "2023"}  # no warm-up rows
    with pytest.raises(FileExistsError):
        study.run(games, _lines(games), pure, {}, root)
    games[-1]["forecasts"]["v10"][0] += 1.0
    with pytest.raises(c.ContractError, match="disagree"):
        study.run(games, _lines(games), pure, {}, tmp_path / "again" / "market-aware")


def test_missing_or_mis_signed_lines_stop_the_study(tmp_path: Path) -> None:
    games = _games()
    path = tmp_path / "pure.json"
    pure = c.load_pure(path, c.seal_pure(path, study.pure_rows(games), model=c.SYNTHETIC))
    with pytest.raises(c.ContractError, match="too few"):
        study.run(games, _lines(games)[::2], pure, {}, tmp_path / "market-aware")
    flipped = [replace(x, home_spread=-x.home_spread) for x in _lines(games)]
    with pytest.raises(c.ContractError, match="mis-signed"):
        study.run(games, flipped, pure, {}, tmp_path / "market-aware")


def _row(i: int, gap: float, standing: float, pure: float, market: float) -> dict[str, Any]:
    return {
        "game_id": str(i), "game_date": f"2021-11-{i:02d}", "season": 2021, "home": "A",
        "away": "B", "gap": gap, "standing": standing, "news": gap - standing,
        "pure_error": pure, "market_error": market,
    }  # fmt: skip


def test_windows_are_signed_from_each_team_and_use_only_past_games() -> None:
    rows = [_row(1, 4.0, 3.0, -10.0, -6.0), _row(2, -1.0, 1.0, 2.0, 1.0), _row(3, 3.0, 2.0, -5.0, -2.0)]  # noqa: E501  # fmt: skip
    games = monitor.team_games(rows)
    a, b = monitor.spans(games[2021, "A"]), monitor.spans(games[2021, "B"])
    assert "last_5" not in a and a["last_1"]["gap"] == 3.0
    assert a["last_3"]["gap"] == pytest.approx(2.0) == a["season"]["gap"]
    assert b["season"]["gap"] == pytest.approx(-2.0)
    assert a["season"]["same_direction"] == pytest.approx(2 / 3)
    assert a["season"]["pure_minus_market_abs_error"] == pytest.approx((4 + 1 + 3) / 3)
    w = np.array([0.5**0.2, 0.5**0.1, 1.0])
    assert a["decayed"]["gap"] == pytest.approx(float(w @ [4.0, -1.0, 3.0] / w.sum()))
    assert monitor.misses([_row(1, 4.0, 0, -12.0, -11.0), _row(2, 0.5, 0, 12.0, -11.0)]) == {
        "games": 2, "both_miss_by_10": 0.5,
        "gap_0_to_1": {"games": 1, "pure_closer": 0.0, "pure_minus_market_mae": 1.0},
        "gap_4_to_inf": {"games": 1, "pure_closer": 0.0, "pure_minus_market_mae": 1.0},
    }  # fmt: skip


def test_importer_keeps_only_exact_known_events_and_the_quote_clock() -> None:
    at = datetime(2026, 12, 22, tzinfo=UTC)
    rows = [
        ("1", -3.5, "2022-01-05T00:05:00Z", "exact"),
        ("2", -3.5, "2022-01-05T00:05:00Z", "flipped"),
        ("3", None, "2022-01-05T00:05:00Z", "exact"),
        ("4", 2.0, None, "exact"),
        ("9", 2.0, "2022-01-05T00:05:00Z", "exact"),
    ]
    lines, dropped = importer.parse_rows(rows, {str(i): f"g{i}" for i in range(1, 5)}, at)
    assert [(x.game_id, x.home_spread) for x in lines] == [("g1", -3.5), ("g4", 2.0)]
    assert lines[0].quoted_at == datetime(2022, 1, 5, 0, 5, tzinfo=UTC)
    assert lines[1].quoted_at is None  # the contract rejects it
    assert dropped == {"not_an_exact_match": 1, "no_spread": 1, "other_event": 1}


def test_pin_refuses_any_other_file(tmp_path: Path) -> None:
    other = tmp_path / "x.parquet"
    other.write_bytes(b"not it")
    with pytest.raises(c.ContractError, match="approved"):
        importer.pin(other, tmp_path)


def test_paired_difference_matches_the_plain_rmse_gap() -> None:
    y = np.array([1.0, 2.0, 3.0, 4.0])
    out = study.paired(y + 2.0, y + 1.0, y, np.array([1, 1, 2, 2]))
    assert out == {"delta_rmse": 1.0, "ci95": [1.0, 1.0]}
    assert math.isclose(study.metrics(y + 2.0, np.full(4, 0.5), y)["rmse"], 2.0)
