"""The website's data builder (#873) on a small invented season."""

import json
import math
import pickle
import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import numpy as np
import pytest
from test_scenario import invented

from bil.data import sdv_live
from bil.data.pilot_sources import sha256_file
from bil.live import export, outlook
from bil.site import (
    build,
    explore,
    fantasy,
    games,
    library,
    movers,
    profiles,
    record,
    roster,
    scale,
    scenario,
    source,
    styles,
    teams,
)
from bil.site import season as season_page

TODAY = date(2026, 10, 24)
OPENING = date(2026, 10, 20)
TEAMS = list(range(1610612737, 1610612767))


def final(n: int, day: date, margin: float, season: int = 2026, **more: Any) -> record.Final:
    return record.Final(str(n), season, day, "A", "B", more.get("neutral", False), margin)


PAST = [final(1000 + n, date(2025, 11, 1) + timedelta(days=n), 3.0, 2025) for n in range(4)]


def test_baselines_know_only_the_past() -> None:
    games = [*PAST, *(final(n, OPENING + timedelta(days=n), 5.0) for n in range(5))]
    changed = [*games[:-2], *(final(n, OPENING + timedelta(days=n), -30.0) for n in (3, 4))]
    a, b = record.elo(games, 2026), record.elo(changed, 2026)
    assert [a[str(n)] == b[str(n)] for n in range(5)] == [True, True, True, True, False]
    assert record.home_edge(games, 2026) == record.home_edge(changed, 2026)
    assert record.home_edge(games, 2026)["0"] == (3.0, 1.0)


def test_elo_treats_a_day_as_one_moment() -> None:
    games = [final(1, OPENING, 20.0), final(2, OPENING, 20.0), final(3, TODAY, 1.0)]
    made = record.elo(games, 2026)
    assert made["1"] == made["2"] and made["3"][0] > made["1"][0]
    assert made["1"][0] == pytest.approx(100 / 28)


def test_defense_joins_role_parts_and_its_bars_add_up() -> None:
    star = {"minutes": 1.23, "scoring": -1.31, "threes": -0.22, "playmaking": 0.15,
            "rebounding": -0.16, "on_court": 0.09}  # fmt: skip
    made = profiles.defense_parts(star, -0.22)
    assert set(made) == {"role", "rebounding", "on_court"}
    assert made["role"] == pytest.approx(-0.15, abs=0.1)
    rng = np.random.default_rng(888)
    for _ in range(500):
        names = (*profiles.ROLE, "rebounding", "defensive_plays", "other", "on_court")
        raw = dict(zip(names, rng.normal(0, 1.5, len(names)).tolist(), strict=True))
        shown = round(sum(raw.values()), 2)
        made = profiles.defense_parts(raw, shown)
        assert round(10 * sum(made.values())) == profiles.tenth(shown)
        assert all(abs(made[k] - raw[k]) < 0.1 for k in made if k != "role")
        assert abs(made["role"] - sum(raw[k] for k in profiles.ROLE)) < 0.1
    # As the browser's toFixed(1) shows them: exact halves go up, away from zero
    for shown, tenths in ((0.25, 3), (-0.25, -3), (0.15, 1), (-0.04, 0), (5.18, 52)):
        made = profiles.defense_parts({"other": shown / 2, "on_court": shown / 2}, shown)
        assert round(10 * sum(made.values())) == profiles.tenth(shown) == tenths
    with pytest.raises(source.SourceError):
        profiles.defense_parts(star, 0.5)


def test_wins_so_far_come_from_exact_numbers() -> None:
    p = {"id": 7, "minutes": 48.0, "share": 1.0, "net": [0.0], "sd": [1.0]}
    held = {"spare": -1.5, "win_per_point": 0.03, "players": [p]}
    people: dict[int, Any] = {7: {"happened": {"points": -0.7, "possessions": 146}}}
    row = {"player_id": "7", "postgame_possessions": 145.6, "postgame_raw_points": -0.744,
           "postgame_adjusted_points": -0.7}  # fmt: skip
    build.wins(held, [{"id": 7}], people, [row])
    assert people[7]["happened"]["war"]["raw"] == pytest.approx(
        (-0.744 + 1.5 * 1.456) * 0.03, abs=1e-4
    )


def test_both_wars_use_one_replacement_player() -> None:
    p = {"minutes": 24.0, "share": 0.5, "sd": [1.0]}
    held = {"spare": -1.5, "win_per_point": 0.03,
            "players": [{**p, "net": [4.0]}, {**p, "net": [0.0]}]}  # fmt: skip
    assert roster.average(held) == 3.5  # the average minute is a 2
    # 41 games of 24 minutes at 100 possessions a game: 2050 possessions, 2 a game above average
    assert roster.so_far(2.0 * 20.5, 2050, held) == pytest.approx(roster.worth(held["players"][0], held)[0]["wins"], abs=0.01)  # noqa: E501  # fmt: skip
    assert roster.so_far(-3.5 * 20.5, 2050, held) == pytest.approx(0)  # a replacement


def test_the_shown_scale_changes_ratings_but_no_trade() -> None:
    flat = {"minutes": 30.0, "share": 0.8, "experience": 1, "sd": [1.0] * 6}
    net = {"offense": [2.0] * 6, "defense": [1.0] * 6, "net": [3.0] * 6}
    held = {
        "day": "2026-10-24", "spare": -1.5, "move": 0.66, "move_sd": 0.22, "win_per_point": 0.03,
        "teams": ["T0", "T1"], "picks": {"points": {"1": [2.0]}, "from": 2010},
        "games": [{"date": "2026-10-25", "home": 0, "away": 1, "edge": 2.0, "spread": 12.0}],
        "players": [{"id": 7, "name": "Vet", "team": 0, **flat, **net}],
    }  # fmt: skip
    shown = scale.roster(held)
    assert held["players"][0]["net"][0] == 3.0  # the file itself stays
    assert shown["players"][0]["net"][0] == pytest.approx(2 * 0.93 + 0.85)
    assert shown["picks"] == {"points": {"1": [2 * scale.EVEN]}, "from": 2010}
    assert roster.trade(shown, {7: "T1"}) == roster.trade(held, {7: "T1"})
    wins = [roster.worth(h["players"][0], h)[0]["wins"] for h in (held, shown)]
    assert wins[1] / wins[0] == pytest.approx((2.71 + 1.5 * scale.EVEN) / 4.5, abs=0.01)
    # a player typed in at a shown rating is the same player as one typed in at the model's own
    typed = roster.trade(shown, {}, [("T1", 2 * scale.EVEN, 30.0)])
    assert typed == roster.trade(held, {}, [("T1", 2.0, 30.0)])
    assert roster.rest(shown, 7, 1) == roster.rest(held, 7, 1)


def test_the_shown_range_follows_both_sides() -> None:
    row = {"offense": 2.0, "defense": 1.0, "net": 3.0, "offense_sd": 0.8, "defense_sd": 0.6}
    alone = scale.shown({**row, "net_sd": 1.0})  # sides that move apart: 0.8² + 0.6² = 1²
    assert alone["net"] == pytest.approx(alone["offense"] + alone["defense"])
    assert alone["net_sd"] == pytest.approx(((0.93 * 0.8) ** 2 + (0.85 * 0.6) ** 2) ** 0.5)
    both = scale.shown({**row, "net_sd": 1.4})  # sides that move as one
    assert both["net_sd"] == pytest.approx(0.93 * 0.8 + 0.85 * 0.6)
    assert scale.shown({"name": "New", "offense": None, "defense": None})["offense"] is None


def test_joint_uses_its_own_saved_forecast_or_no_row(tmp_path: Path) -> None:
    (tmp_path / "joint.json").write_text(json.dumps({"joint": {"1": [3.0, 0.6], "2": [1.0, 0.5]}}))
    e: Any = SimpleNamespace(manifest={"model": "joint_context"}, file=lambda s, n: tmp_path / n)
    games = [final(i, date(2026, 12, 1), 4.0) for i in (1, 2)]
    sealed = {"2": {"shadow_joint_margin": -2.0, "shadow_joint_home_win_probability": 0.4}}
    assert build._joint(e, games, sealed) == {"1": (3.0, 0.6), "2": (-2.0, 0.4)}
    assert build._joint(e, [*games, final(3, date(2026, 12, 1), 4.0)], sealed) is None
    for lost in sealed["2"]:  # a saved forecast is never replaced by a rebuilt one
        partial = {"2": {k: v for k, v in sealed["2"].items() if k != lost}}
        assert build._joint(e, games, partial) is None
    e.manifest["model"] = "joint"
    assert build._joint(e, games, sealed) is None


def test_windows_end_on_the_last_game_day() -> None:
    games = [final(i, date(2026, 11, 1) + timedelta(i), 5.0) for i in range(40)]
    made = record.windows(games, {"a": {g.game: (5.0, 0.9 if i % 2 else 0.1) for i, g in enumerate(games)}})  # noqa: E501  # fmt: skip
    assert [w["games"] for w in made.values()] == [7, 30, 40]
    assert made["week"]["first"] == "2026-12-04" and made["week"]["last"] == "2026-12-10"
    assert made["week"]["rows"][0]["right"] == 4 and made["season"]["rows"][0]["right"] == 20
    assert record.windows([], {"a": {}})["week"] == {"games": 0, "first": None, "last": None, "rows": []}  # noqa: E501  # fmt: skip


def test_record_prefers_sealed_forecasts_and_counts_them() -> None:
    games = [*PAST, final(1, OPENING, 6.0), final(2, TODAY, -4.0)]
    made = record.track_record(games, 2026, {"1": (6.0, 0.7), "2": (0.0, 0.5)}, {"2": (-4.0, 0.3)}, 3)  # fmt: skip  # noqa: E501
    assert (made["games"], made["played"], made["sealed"]) == (2, 3, 1)
    assert made["rows"][0]["key"] == "jalen" and made["rows"][0]["rmse"] == 0.0
    assert made["sealed_rows"][0]["log_loss"] == pytest.approx(-math.log(0.7), abs=1e-4)  # noqa: E501
    assert [g["sealed"] for g in made["log"]] == [True, False]
    assert [r["games"] for r in made["running"]] == [1, 2]
    assert sum(b["games"] for b in made["calibration"]) == 2
    with pytest.raises(ValueError, match="without a forecast"):
        record.track_record(games, 2026, {"1": (6.0, 0.7)}, {}, 2)


def _parquet(path: Path, sql: str) -> None:
    duckdb.execute(f"COPY ({sql}) TO '{path}' (FORMAT parquet)")


def _panel(folder: Path) -> None:
    """Two possessions for each side: T1's five (with player 7) scores 1 point on each."""
    cache = folder / "panel-cache-v2"
    cache.mkdir(parents=True)
    ours, theirs = [7, 11, 12, 13, 14], [21, 22, 23, 24, 25]
    a, b = str(TEAMS[1]), str(TEAMS[0])
    np.savez(
        cache / "s2026.npz",
        seg_possession=np.arange(4), seg_share=np.ones(4), regular=np.ones(4, bool),
        y_pp100=np.array([100.0, 0.0, 100.0, 0.0]), game_code=np.zeros(4, int),
        offense_team=np.array([a, b, a, b]), defense_team=np.array([b, a, b, a]),
        seg_offense=np.array([ours, theirs] * 2), seg_defense=np.array([theirs, ours] * 2),
    )  # fmt: skip
    digest = sha256_file(cache / "s2026.npz")
    (cache / "manifest.json").write_text(
        json.dumps({"seasons": {"2026": {"file": "s2026.npz", "sha256": digest}}})
    )
    (folder / "extension.json").write_text(
        json.dumps({"panel_manifest_sha256": sha256_file(cache / "manifest.json")})
    )


def _library(folder: Path) -> None:
    folder.mkdir()
    zeros = ", ".join(f"(0.1 * n)::DOUBLE AS z_{k}" for k in library.STYLE)
    sums = ", ".join(f"1000.0::DOUBLE AS {k}" for k in library.SUMS)
    _parquet(folder / "seasons.parquet",
             f"SELECT 2025 - CAST(n AS INTEGER) AS season, 50 + n AS player_id, 'Past ' || n AS name, "  # noqa: E501
             f"25.0::DOUBLE AS age, 0.6::DOUBLE AS offense, 0.4::DOUBLE AS defense, 1.0::DOUBLE AS net, 0.8::DOUBLE AS offense_sd, 0.6::DOUBLE AS defense_sd, 1.0::DOUBLE AS net_sd, 1 AS team_id, 78.0::DOUBLE + n AS height, {zeros}, {sums} FROM range(6) t(n)")  # fmt: skip
    _parquet(folder / "play_types.parquet",
             "SELECT 7 AS player_id, 300 AS off_poss_listed, 200 AS off_isolation_poss, "
             "210 AS off_isolation_pts, 0.67 AS off_isolation_share")  # fmt: skip
    files = {p.name: sha256_file(p) for p in folder.glob("*.parquet")}
    (folder / "manifest.json").write_text(json.dumps({"last_season": 2025, "files": files}))


def _live(root: Path, *, early: bool = False, clock_given: bool = False) -> Path:
    """One finished nightly run and its export, as ``bil.live.run`` leaves them."""
    run = root / "runs/2026-10-24/nightly-20261024T160000Z"
    capture = run / "capture"
    (run / "steps").mkdir(parents=True)
    capture.mkdir()
    for name in sdv_live.ASSETS:
        _parquet(capture / f"{name}.parquet", "SELECT 1 AS nothing")
    teams = ", ".join(f"({i}, {t})" for i, t in enumerate(TEAMS))
    _parquet(
        capture / "schedule.parquet",
        f"""
        SELECT '00226000' || lpad(CAST(i AS VARCHAR), 2, '0') AS game_id, 2027 AS season,
          CAST(DATE '2026-10-20' + CAST(i AS INTEGER) AS VARCHAR) AS game_date,
          t AS home_team_id, lead(t, 1, 1610612737) OVER (ORDER BY i) AS away_team_id, 'T' || i AS home_team_abbreviation, 'Team ' || i AS home_team_name,
          CASE WHEN i < 4 THEN 105 END AS home_pts, CASE WHEN i < 4 THEN 100 END AS away_pts
        FROM (VALUES {teams}) v(i, t)
        UNION ALL SELECT '0022601201', 2027, '2026-12-08', 0, 0, NULL, NULL, NULL, NULL""",
    )  # the last game waits for the Cup's group stage
    _parquet(capture / "rosters.parquet", "SELECT * FROM (VALUES (7, 'G', 25.0, '6-3', '4'), "
             "(8, 'C', 20.0, '7-0', 'R')) v(player_id, position, age, height, exp)")  # fmt: skip
    _parquet(
        capture / "espn_schedule.parquet",
        """
        SELECT * FROM (VALUES ('2026-12-30', '2026-12-31T00:30Z', 'NY', 'UTAH', true),
          ('2026-12-31', '2026-12-31T20:00Z', 'BOS', 'GS', false),
          ('2026-10-01', '2026-10-01T23:00Z', 'BOS', 'GS', true))
          v(game_date, date, home_abbreviation, away_abbreviation, time_valid)""",
    )
    _parquet(
        capture / "player_logs.parquet",
        """
        SELECT *, 60.0 AS poss, 20 AS pts, 15 AS fga, 5 AS fg3a, 2 AS fg3m, 4 AS fta, 2 AS tov,
          1 AS stl, 0 AS blk, 3 AS pf, 0.2 AS usg_pct, 0.1 AS ast_pct, 0.05 AS oreb_pct,
          0.15 AS dreb_pct, 1 AS oreb, 4 AS reb
        FROM (VALUES (7, 1610612738, '0022600000', '2026-10-20', 60.0),
          (7, 1610612738, '0022600001', '2026-10-21', 61.0),
          (7, 1610612738, '0022600004', '2026-10-24', 40.0),
          (7, 1610612738, '0012600001', '2026-10-05', 9.0),
          (8, 1610612739, '0022600002', '2026-10-22', 5.0))
          v(player_id, team_id, game_id, game_date, min)""",
    )
    _parquet(capture / "matchups.parquet", "SELECT * FROM (VALUES "
             "('0022600000', 7, 8, 60.0::DOUBLE, 120.0::DOUBLE, 30), ('0022600004', 7, 9, 60.0, 900.0, 30)) "
             "v(game_id, def_person_id, off_person_id, matchup_minutes_sort, "
             "partial_possessions, player_points)")  # fmt: skip
    (capture / "capture.json").write_text(json.dumps(
        {n: {"sha256": sha256_file(capture / f"{n}.parquet")} for n in sdv_live.ASSETS}
    ))  # fmt: skip
    _parquet(
        run / "ratings.parquet",
        """
        SELECT DATE '2026-10-20' + CAST(d AS INTEGER) AS before_games_on, p AS player_id,
          (1.0 + d)::DOUBLE AS offense, 0.5::DOUBLE AS defense,
          (1.5 + d)::DOUBLE AS net, 0.8::DOUBLE AS offense_sd,
          0.6::DOUBLE AS defense_sd, 1.0::DOUBLE AS net_sd
        FROM range(-3, 5) t(d), (VALUES (7), (8)) v(p) WHERE p = 7 OR d >= 3""",
    )
    _parquet(run / "parts.parquet", "SELECT * FROM (VALUES (7, 'offense', 'scoring', 5.0::DOUBLE), "
             "(7, 'defense', 'on_court', 0.5), (8, 'offense', 'scoring', 5.0::DOUBLE), "
             "(8, 'defense', 'on_court', 0.5)) v(player_id, side, part, points)")  # fmt: skip
    debut = date(2026, 10, 22).toordinal()
    _parquet(run / "debuts.parquet",
             f"SELECT 8 AS player_id, {debut} AS day, 1.0::DOUBLE AS offense, -0.5::DOUBLE AS defense")  # fmt: skip
    values = ", ".join(f"1.5::DOUBLE AS postgame_{m}_{k}" for m in ("points", "wpa")
                       for k in ("total", *profiles.COMPONENTS))  # fmt: skip
    _parquet(run / "attribution.parquet",
             f"SELECT 7 AS player_id, '0022600001' AS game_id, {values}")  # fmt: skip
    slate: Any = invented.slate()
    page = slate["games/0022600500"]
    kernel = page["whatif"] | {"games": [page["whatif"]["game"] | {"game_id": 22600003}]}
    kernel["games"][0]["forecast"] = {"margin": 9.0, "home_win_probability": 0.8, "total": 220.0}
    (run / "whatif.json").write_text(json.dumps(kernel))
    stats = (*outlook.study.COUNTS, *outlook.study.SHOTS)
    row = {"minutes": 30.0, "share": 0.9, "team_games_left": 50, "team_games_week": 3,
           "missed_in_a_row": 0, "rates": dict.fromkeys(stats, 3.6)}  # fmt: skip
    (run / "outlook.json").write_text(json.dumps({"day": "2026-10-24", "players": [
        {"player_id": 7, "team_id": TEAMS[0], **row}, {"player_id": 8, "team_id": None, **row},
    ]}))  # fmt: skip
    (run / "usage.json").write_text(
        json.dumps(
            {"players": [{"game_id": "0022600003", "player_id": 101, "pts": 1.3, "ast": 0.2}]}
        )
    )
    record = {0: (1, 0), 4: (0, 1), **{n: (1, 1) for n in (1, 2, 3)}}
    ending = {"conference": "East", "win_spread": {"from": 41, "chances": [0.5, 0.5]},
              "seeds": [0.0667] * 15, "reached": [round(16 / 2**r / 30, 4) for r in range(5)],
              "picks": [0.0333] * 16}  # fmt: skip
    (run / "playout.json").write_text(json.dumps({
        "day": "2026-10-24", "draws": 10000, "games_left": 1226,
        "teams": [{"team_id": t, "won": record.get(n, (0, 0))[0], "lost": record.get(n, (0, 0))[1],
                   "wins": {"mean": 60.0 - n}, **ending} for n, t in enumerate(TEAMS)],
        "awards": {"mvp": [{"player_id": i, "chance": 0.3, "games": 2, "eligible": 0.9}
                           for i in (7, 9)]},
    }))  # fmt: skip
    flat = {"minutes": 30.0, "share": 0.8, "experience": 1, "offense": [1.0] * 6, "defense": [0.5] * 6,
            "net": [1.5] * 6, "sd": [1.0] * 6}  # fmt: skip
    (run / "roster.json").write_text(json.dumps({
        "day": "2026-10-24", "spare": -1.5, "move": 0.66, "move_sd": 0.22, "win_per_point": 0.03,
        "picks": {}, "games": [], "players": [{"id": 7, "team": 1, **flat}, {"id": 999, "team": 0, **flat}],
    }))  # fmt: skip
    ends = [[0.0, 0, 0, 0.6, 3.0, 220.0], [2880.0, 105, 100, 1.0, 5.0, 205.0]]
    (run / "inplay.json").write_text(json.dumps({
        "games": {"0022600000": {"points": ends, "low": 0.6, "swings": 0.4}}, "check": {}, "skipped": {},
    }))  # fmt: skip
    (run / "props.pkl").write_bytes(
        pickle.dumps(
            {"0022600003": {"players": [7], "draws": 1000, "data": bytes(2000) + bytes([3]) * 8000}}
        )
    )
    _panel(run / "season")
    _library(root / "library")
    pool = [SimpleNamespace(game_id=22500001 + n, season=2025, day=date(2025, 11, 1 + n),
                            home_team=str(TEAMS[0]), away_team=str(TEAMS[1]), neutral=False,
                            margin=4.0) for n in range(3)]  # fmt: skip
    pool += [SimpleNamespace(game_id=22600000 + n, season=2026, day=OPENING + timedelta(days=n),
                             home_team=str(TEAMS[n]), away_team=str(TEAMS[n + 1]), neutral=False,
                             margin=5.0 if n < 4 else -99.0) for n in range(5)]  # fmt: skip
    (run / "shared.pkl").write_bytes(pickle.dumps(SimpleNamespace(pool=pool)))
    made = {str(g.game_id): [2.0, 0.6] for g in pool}
    (run / "joint.json").write_text(json.dumps({"joint_context": made}))
    for step, *listed in (("prepare", "ratings.parquet", "parts.parquet", "debuts.parquet"), ("shared", "shared.pkl"), ("joint", "joint.json"),
                       ("attribution", "attribution.parquet"), ("whatif", "whatif.json"),
                       ("outlook", "outlook.json"), ("downstream", "usage.json"),
                       ("props", "props.pkl"), ("replays", "inplay.json"), ("playout", "playout.json", "roster.json")):  # fmt: skip
        (run / f"steps/{step}.json").write_text(
            json.dumps({"files": {f: sha256_file(run / f) for f in listed}})
        )
    (run / "steps/season.json").write_text(json.dumps(
        {"files": {"season/extension.json": sha256_file(run / "season/extension.json")}, "checks": {"capture_sha256": sha256_file(capture / "capture.json")}}
    ))  # fmt: skip
    folder = root / "exports/2026-10-24/20261024T160000Z-nightly"
    folder.mkdir(parents=True)
    rating = {
        "offense": 5.0,
        "defense": 0.5,
        "net": 5.5,
        "offense_sd": 0.8,
        "defense_sd": 0.6,
        "net_sd": 1.0,
        "rated": True,
    }
    files = export.save(folder, {
        "games": [{
            "game_id": "0022600003", "margin": 9.0, "home_win_probability": 0.8, "total": 220.0,
            "model": "joint_context", "tip_utc": "2026-10-25T00:00:00+00:00", "home": "T3",
            "away": "T4", "home_team_id": TEAMS[3], "away_team_id": TEAMS[4], "neutral": False, "home_points": 114.5,
            "away_points": 105.5, "blowout_probability": 0.2, "pace": 99.0,
            "report_published_utc": None, "report_cutoff_utc": "2026-10-24T23:30:00+00:00",
            "home_report_in": True, "away_report_in": True, "reports_current": False,
            **{f"{k}_{q}": 1.0 for k in ("margin", "total", "home_points", "away_points")
               for q in games.LEVELS},
        }],
        "simulation_games": [{"game_id": "0022600003", "overtime_probability": 0.06}],
        "simulation_players": [{"game_id": "0022600003", "player_id": 7, "stat": "pra",
                                "sum_mean": 30.0, "sum_p50": 29.0}],
        "players": [{
            "game_id": "0022600003", "player_id": 7, "player": "Vet", "team_id": TEAMS[3],
            "report_status": None, "minutes": 30.0, "minutes_if_active": 31.0,
            "active_probability": 1.0,
            **{f"{s}_{q}": 2.0 for s in games.STATS for q in ("mean", "p10", "p50", "p90")},
        }],
        "availability": [{"game_id": "0022600003", "player_id": 9, "player": "Unrated",
                          "team_id": TEAMS[4], "status": "out"}],
        "ratings": [{"player_id": 7, "player": "Vet", "team_id": TEAMS[0], **rating},
                    {"player_id": 8, "player": "Rookie", "team_id": None, **rating},
                    {"player_id": 9, "player": "Unrated", "team_id": TEAMS[0], **rating,
                     "rated": False}],
        "impact": [{"player_id": 7, "postgame_possessions": 99.6, "postgame_sd_net": 2.0,
                    "postgame_raw_points": 5.0, "postgame_adjusted_points": 4.0,
                    **{f"postgame_{k}_{s}": 1.0 for k in ("raw", "adjusted", "luck")
                       for s in ("off", "def", "net")}}],
    })  # fmt: skip
    (folder / "manifest.json").write_text(json.dumps({
        "schema": "1.0", "day": "2026-10-24", "as_of": "2026-10-24T16:00:00+00:00",
        "written_at": "2026-10-24T16:10:00+00:00", "data_through": "2026-10-23",
        "clock_given": clock_given, "label": "Experimental", "model": "joint_context",
        "source_tree": "0123456789", "nightly": run.name, "nightly_steps": None, "files": files,
        "made_before_tip": {"0022600003": early},
        "steps": {p.stem: sha256_file(p) for p in (run / "steps").glob("*.json")},
    }))  # fmt: skip
    digest = sha256_file(folder / "manifest.json")
    (run / "done.json").write_text(json.dumps(
        {"export": {"folder": str(folder), "manifest_sha256": digest}, "no_games": False}
    ))  # fmt: skip
    export.point(root, folder, digest)
    return run


def _page(folder: Path, name: str) -> Any:
    return json.loads((folder / f"{name}.json").read_text())


def test_fantasy_page(tmp_path: Path) -> None:
    run = _live(tmp_path)
    held = json.loads((run / "whatif.json").read_text())
    held["games"][0]["home"]["players"][0]["status"] = "out"
    (run / "whatif.json").write_text(json.dumps(held))
    e = source.Edition.open(tmp_path)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(source.Edition, "file", lambda _, step, name: run / name)
        listed = [
            {"id": 7, "name": "Vet", "position": "G"},
            {"id": 8, "name": "R", "position": "C"},
        ]
        [one] = fantasy.rows(e, listed, {TEAMS[0]: "T0"}, {7: 0.25})  # the rookie is on no team
        assert (one["team"], one["left"], one["rates"]["pts"]) == ("T0", 50, 3.6)
        assert one["rates"]["oreb"] == 0.9
        assert one["today"]["minutes"] == 30.0 and one["today"]["pts"] == 2.0
        [alert] = fantasy.alerts(e, [])
    assert alert["team"] == "T3" and alert["out"][0]["id"] == 100
    assert 100 not in [g["id"] for g in alert["gains"]]
    # A star's 34 minutes all go to teammates, and small gains are not listed.
    assert 0 < sum(g["more"] for g in alert["gains"]) <= 40
    assert all(g["more"] >= fantasy.GAIN or g["id"] == 101 for g in alert["gains"])
    assert next(g for g in alert["gains"] if g["id"] == 101)["role"] == {"pts": 1.3, "ast": 0.2}


def test_todays_game_is_not_counted_twice(tmp_path: Path) -> None:
    _live(tmp_path)
    e = source.Edition.open(tmp_path)
    listed = [{"id": 7, "name": "Vet", "position": "G"}, {"id": 9, "name": "U", "position": "C"}]
    row = {"minutes": 30.0, "share": 0.5, "team_games_left": 50, "team_games_week": 3,
           "missed_in_a_row": 0, "rates": {}}  # fmt: skip
    held = tmp_path / "outlook.json"
    names = {TEAMS[3]: "T3", TEAMS[4]: "T4", TEAMS[0]: "T0"}
    with pytest.MonkeyPatch.context() as m:
        m.setattr(source.Edition, "file", lambda *_: held)
        for player, team, left in ((7, TEAMS[3], 49), (9, TEAMS[4], 49), (9, TEAMS[0], 50),
                                   (9, TEAMS[3], 49)):  # fmt: skip
            held.write_text(
                json.dumps({"players": [{"player_id": player, "team_id": team, **row}]})
            )
            [one] = fantasy.rows(e, listed, names, {})
            assert one["left"] == left, (player, team)
            assert (one["today"] is None) == (player == 9)  # listed out, so nothing today


#: ratings of 1 to 5 on offense and 0.5 on defense, as the site shows them
SHOWN = [round(scale.net(1.0 + d, 0.5), 2) for d in range(5)]


def test_build(tmp_path: Path) -> None:
    _live(tmp_path)
    made = build.build(tmp_path, datetime(2026, 10, 24, 17, tzinfo=UTC))
    assert _page(tmp_path / "site", "latest") == {"folder": made.name}
    assert _page(made, "edition")["season"] == "2026-27"
    assert _page(made, "edition")["files_sha256"] == sha256_file(made / "files.json")
    kept = {str(p.relative_to(made)): sha256_file(p) for p in made.rglob("*.*")}
    assert _page(made, "files") == {
        k: v for k, v in kept.items() if k not in ("edition.json", "files.json")
    }  # noqa: E501
    tip = {"day": "2026-12-30", "tip": "2026-12-31T00:30Z", "home": "NYK", "away": "UTA"}
    assert _page(made, "schedule") == {"games": [tip]}  # not the old game or the one without a time
    page = _page(made, "players")
    vet, rookie = page["players"]
    assert page["days"] == [f"2026-10-{d}" for d in range(20, 25)]
    assert (vet["games"], vet["minutes"], vet["team"]) == (2, 121, "T0")  # not preseason or today
    assert vet["projection"] == 1.35 and vet["spark"] == SHOWN
    assert (rookie["projection"], rookie["debut"], vet["debut"]) == (0.51, "2026-10-22", None)
    assert rookie["spark"] == [None, None, None, *SHOWN[3:]]
    assert rookie["team"] is None
    assert len(_page(made, "players/8")["history"]) == 2
    d = _page(made, "players/7")
    assert d["parts"] == {"offense": {"scoring": 4.65}, "defense": {"on_court": 0.4}}  # as shown
    assert {r["name"]: r["value"] for r in d["skills"]}["Points per 75"] == 25.0
    assert d["types"][0]["name"] == vet["type"] and rookie["type"] is None  # 5 minutes
    assert [r["season"] for r in d["similar"]][:1] and len(d["similar"]) == profiles.COMPARED
    assert d["play_types"]["offense"][0]["points"] == 1.05
    assert d["matchups"]["possessions"] == 120  # today's game is not counted
    assert d["matchups"]["positions"]["C"] == 1.0
    game = d["happened"]["credit"]["log"][0]
    assert (game["where"], game["opponent"], game["margin"]) == ("home", "T2", 5)
    assert _page(made, "games")["games"][0]["made"] == "before"
    live = _page(made, "inplay")
    assert [r["id"] for r in live["replays"]] == ["0022600000"] and live["played"] == 4
    assert live["games"][0]["id"] == "0022600003"
    assert _page(made, "replays/0022600000")["points"][-1][1:3] == [105, 100]
    today = _page(made, "games/0022600003")
    assert (today["players"][0]["team"], today["reports"][0]["team"]) == ("home", "away")
    assert today["players"][0]["combined"]["pra"] == {"mean": 30.0, "p50": 29.0}
    squads = _page(made, "teams")
    assert (squads["games"], squads["possession_games"]) == (4, 1)
    one = next(t for t in squads["teams"] if t["abbreviation"] == "T1")
    assert (one["wins"], one["losses"], one["margin"]) == (1, 1, 0.0)
    assert one["lineups"] == []  # two possessions are far under the floor
    [chance] = _page(made, "props/0022600003")["players"]
    assert (chance["side"], chance["linked"], chance["pra"]["p50"]) == ("home", True, 9)
    assert (made / "props/0022600003.bin").stat().st_size == 10000
    ending = _page(made, "season")
    assert [(t["id"], t["won"], t["lost"]) for t in ending["teams"][:2]] == [
        ("T0", 1, 0),
        ("T1", 1, 1),
    ]
    assert [(p["id"], p["team"]) for p in ending["awards"]["mvp"]] == [(7, "T0")]  # 9 is unrated
    stands_out = _page(made, "movers")
    assert stands_out["day"] == "2026-10-24" and set(stands_out["moves"]) == {"14", "30"}
    assert stands_out["swings"]["games"] == 1
    chart = _page(made, "styles")
    held = chart["rows"]
    assert (held["id"][-1], held["season"][-1], held["team"][-1]) == (7, 2026, "T0")
    assert len(held["id"]) == 7 and all(len(v) == 7 for k, v in held.items() if k != "z")
    assert [len(c) for c in held["z"]] == [7] * len(library.STYLE) == [7] * len(chart["style"])
    assert held["team"][0] is None and held["net"] == [round(0.6 * 0.93 + 0.4 * 0.85, 2)] * 6 + [
        vet["net"]
    ]  # no team 1
    assert chart["types"][held["type"][-1]]["name"] == vet["type"]
    style = np.array(held["z"]).T / 100 - chart["middle"]
    for axis, at in zip(chart["axes"], ("x", "y"), strict=True):  # the build places every player
        np.testing.assert_allclose(held[at], style @ axis["weights"], atol=0.03)
    trades = _page(made, "roster")
    assert (trades["teams"][:2], len(trades["teams"])) == (["T0", "T1"], 30)
    assert [(p["id"], p["name"]) for p in trades["players"]] == [(7, "Vet")]  # 999 is unknown
    full = roster.worth(trades["players"][0], trades)[0]  # the trade page's own number
    assert (
        vet["war"]
        == d["war"]["wins"]
        == full["wins"]
        == round((0.93 + 0.5 * 0.85 + 1.5 * scale.EVEN) * 30 / 48 * 0.8 * 82 * 0.03, 2)
    )
    assert d["war"]["low"] == full["low"] and rookie["war"] is None  # no playing time expected
    for t in _page(made, "explore")["tables"]:
        held = _page(made, f"explore/{t['name']}")
        assert held["columns"] == [c["name"] for c in t["columns"]]
        assert {len(v) for v in held["values"]} == {t["rows"]} and t["rows"] >= 1, t["name"]
        kinds = {"text": str, "number": (int, float), "date": str}
        for c, values in zip(t["columns"], held["values"], strict=True):
            assert c["about"] and all(v is None or isinstance(v, kinds[c["type"]]) for v in values)
        assert t["sample"] == [list(r) for r in zip(*held["values"], strict=True)][:3]
        assert t["hindsight"] == (t["name"] == "hindsight")
    flat = _page(made, "explore/players")
    row = {c: v[0] for c, v in zip(flat["columns"], flat["values"], strict=True)}
    assert (row["name"], row["impact"], row["war"]) == ("Vet", vet["net"], vet["war"])
    assert (row["on_court"], row["box_prior"]) == (0.42, 4.66)
    assert row["change_14"] is None and row["position_group"] == "G"  # no rating 14 days ago
    log = _page(made, "record")
    assert (log["games"], log["played"], log["sealed"]) == (4, 4, 0)  # today's game is not scored
    assert log["rows"][0]["rmse"] == 3.0


def test_a_debut_the_model_saw_late_is_no_projection(tmp_path: Path) -> None:
    run = _live(tmp_path)
    logs = run / "capture/player_logs.parquet"
    earlier = tmp_path / "logs.parquet"
    _parquet(earlier, f"SELECT * FROM read_parquet('{logs}') UNION ALL SELECT * REPLACE "
             f"('0022600001' AS game_id, '2026-10-21' AS game_date) FROM read_parquet('{logs}') "
             "WHERE player_id = 8")  # fmt: skip
    earlier.replace(logs)
    capture = run / "capture/capture.json"
    listed = json.loads(capture.read_text()) | {"player_logs": {"sha256": sha256_file(logs)}}
    capture.write_text(json.dumps(listed))
    e = build.Edition.open(tmp_path)
    made, _, _ = build.players(e, build.season(run / "capture", e.day), run / "capture")
    assert [p["projection"] for p in made] == [1.35, None]


@pytest.mark.parametrize("clock_given", [False, True])
def test_only_forecasts_written_before_tip_are_sealed(tmp_path: Path, clock_given: bool) -> None:
    _live(tmp_path, early=True, clock_given=clock_given)
    made = build.build(tmp_path, datetime(2026, 10, 24, 17, tzinfo=UTC))
    log = _page(made, "record")
    assert log["sealed"] == (0 if clock_given else 1)
    assert log["log"][0]["margin"] == (2.0 if clock_given else 9.0)


@pytest.mark.parametrize(
    ("file", "message"),
    [
        ("ratings.parquet", "changed after"), ("shared.pkl", "changed after"),
        ("joint.json", "changed after"), ("steps/joint.json", "receipt changed"),
        ("parts.parquet", "changed after"), ("attribution.parquet", "changed after"),
        ("season/panel-cache-v2/s2026.npz", "changed after"),
        ("season/panel-cache-v2/manifest.json", "possession tables changed"),
        ("../../../library/seasons.parquet", "after the library"),
        ("capture/rosters.parquet", "changed after"), ("capture/capture.json", "download changed"),
    ],
)  # fmt: skip
def test_refuses_changed_files(tmp_path: Path, file: str, message: str) -> None:
    with (_live(tmp_path) / file).open("ab") as stream:
        stream.write(b" ")
    with pytest.raises(ValueError, match=message):
        build.build(tmp_path, datetime(2026, 10, 24, 17, tzinfo=UTC))
    assert not (tmp_path / "site").exists()


def _refresh(root: Path, night: Path) -> Path:
    """A pre-game refresh of ``night``. As in a real one, its export lists only four of its steps."""
    run = night.with_name("refresh-20261024T210000Z")
    (run / "steps").mkdir(parents=True)
    [(first, sealed)] = [(f, d) for r, f, d in source.runs(root) if r == night]
    assert sha256_file(first / "manifest.json") == sealed
    made = json.loads((first / "manifest.json").read_text())
    for step in ("shared", "joint", "props", "whatif", "downstream"):
        receipt = night / f"steps/{step}.json"
        if receipt.exists():
            (run / f"steps/{step}.json").write_bytes(receipt.read_bytes())
            for name in json.loads(receipt.read_text())["files"]:
                (run / name).write_bytes((night / name).read_bytes())
    folder = first.with_name("20261024T210000Z-refresh")
    shutil.copytree(first, folder)
    shared = {k: made["steps"][k] for k in ("season", "ratings", "prepare", "impact")
              if k in made["steps"]}  # fmt: skip
    (folder / "manifest.json").write_text(json.dumps(made | {
        "as_of": "2026-10-24T21:00:00+00:00", "written_at": "2026-10-24T21:10:00+00:00",
        "nightly_steps": shared, "kind": "refresh",
        "steps": {p.stem: sha256_file(p) for p in (run / "steps").glob("*.json")},
    }))  # fmt: skip
    digest = sha256_file(folder / "manifest.json")
    (run / "done.json").write_text(json.dumps(
        {"export": {"folder": str(folder), "manifest_sha256": digest}, "no_games": False}
    ))  # fmt: skip
    export.point(root, folder, digest)
    return run


def test_builds_from_a_refresh(tmp_path: Path) -> None:
    """The first real refresh left the site with the morning's forecasts (#905)."""
    night = _live(tmp_path)
    run = _refresh(tmp_path, night)
    e = source.Edition.open(tmp_path)
    assert (e.run, e.night) == (run, night)
    assert e.file("shared", "shared.pkl").parent == run  # its own forecasts first
    for step, name in (("attribution", "attribution.parquet"), ("playout", "playout.json"),
                       ("outlook", "outlook.json"), ("replays", "inplay.json")):  # fmt: skip
        assert e.file(step, name).parent == night
    made = build.build(tmp_path, datetime(2026, 10, 24, 22, tzinfo=UTC))
    assert _page(made, "edition")["as_of"] == "2026-10-24T21:00:00+00:00"


@pytest.mark.parametrize(
    ("change", "message"),
    [("attribution.parquet", "changed after"), ("steps/playout.json", "receipt changed"),
     ("export", "nightly build's export changed"), ("done.json", "did not finish"),
     ("other", "different receipts")],
)  # fmt: skip
def test_a_refresh_still_checks_its_night(tmp_path: Path, change: str, message: str) -> None:
    night = _live(tmp_path)
    run = _refresh(tmp_path, night)
    [(first, _)] = [(f, d) for r, f, d in source.runs(tmp_path) if r == night]
    if change == "done.json":
        (night / change).unlink()
    elif change == "other":
        target = tmp_path / json.loads((tmp_path / "latest.json").read_text())["folder"]
        made = json.loads((target / "manifest.json").read_text())
        made["nightly_steps"]["prepare"] = "0" * 64
        (target / "manifest.json").write_text(json.dumps(made))
        digest = sha256_file(target / "manifest.json")
        done = json.loads((run / "done.json").read_text())
        done["export"]["manifest_sha256"] = digest
        (run / "done.json").write_text(json.dumps(done))
        export.point(tmp_path, target, digest)
    else:
        with (first / "manifest.json" if change == "export" else night / change).open("ab") as f:
            f.write(b" ")
    with pytest.raises(source.SourceError, match=message):
        build.build(tmp_path, datetime(2026, 10, 24, 22, tzinfo=UTC))
    assert not (tmp_path / "site").exists()


def test_a_signature_counts_only_from_before_tip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    _live(tmp_path, early=True)
    folder = next((tmp_path / "exports").glob("*/*"))
    now = datetime(2026, 10, 24, 17, tzinfo=UTC)
    made = build.build(tmp_path, now)
    assert _page(made, "record")["signed"] == 0
    assert (_page(made, "edition")["signed"], _page(made, "edition")["receipt_sha256"]) == (
        None,
    ) * 2
    (folder / "manifest.tsr").write_bytes(b"junk")  # not signed by anyone we know
    made = build.build(tmp_path, now + timedelta(minutes=1))
    assert _page(made, "record")["signed"] == 0 and _page(made, "edition")["signed"] is None
    assert _page(made, "edition")["receipt_sha256"] == sha256_file(folder / "manifest.tsr")
    tip = datetime.fromisoformat(json.loads((folder / "games.json").read_text())[0]["tip_utc"])
    for minutes, count in ((-1, 1), (0, 0)):
        at = tip + timedelta(minutes=minutes)
        monkeypatch.setattr(
            source.rfc3161_receipts, "verify_receipt", lambda *_, at=at: (at, "freetsa")
        )
        made = build.build(tmp_path, now + timedelta(minutes=5 + minutes))
        log = _page(made, "record")
        assert (log["sealed"], log["signed"], log["log"][0]["signed"]) == (1, count, bool(count))
        assert _page(made, "edition")["signed"] == {"at": at.isoformat(), "by": "FreeTSA"}


def test_a_copy_reads_only_itself(tmp_path: Path) -> None:
    _live(tmp_path / "a", early=True)
    (tmp_path / "a").rename(tmp_path / "b")
    made = build.build(tmp_path / "b", datetime(2026, 10, 24, 17, tzinfo=UTC))
    assert _page(made, "record")["sealed"] == 1


def test_another_models_later_forecast_does_not_hide_the_saved_one(tmp_path: Path) -> None:
    run = _live(tmp_path, early=True)
    other = tmp_path / "exports/2026-10-24/20261024T170000Z-refresh"
    shutil.copytree(tmp_path / "exports/2026-10-24/20261024T160000Z-nightly", other)
    manifest = json.loads((other / "manifest.json").read_text())
    later = {"model": "v10", "written_at": "2026-10-24T17:10:00+00:00"}
    (other / "manifest.json").write_text(json.dumps(manifest | later))
    refresh = run.with_name("refresh-20261024T170000Z")
    refresh.mkdir()
    (refresh / "done.json").write_text(json.dumps({"no_games": False, "export": {
        "folder": str(other), "manifest_sha256": sha256_file(other / "manifest.json"),
    }}))  # fmt: skip
    assert source.sealed_forecasts(tmp_path, "joint_context").keys() == {"0022600003"}
    assert source.sealed_forecasts(tmp_path, "v10").keys() == {"0022600003"}
    assert source.sealed_forecasts(tmp_path, "joint") == {}


def test_refuses_a_what_if_file_for_another_forecast(tmp_path: Path) -> None:
    run = _live(tmp_path)
    held = json.loads((run / "whatif.json").read_text())
    held["games"][0]["forecast"]["margin"] = 8.9
    edition = source.Edition.open(tmp_path)
    (run / "whatif.json").write_text(json.dumps(held))
    with pytest.MonkeyPatch.context() as m:
        m.setattr(source.Edition, "file", lambda *_: run / "whatif.json")
        with pytest.raises(source.SourceError, match="does not match the export"):
            games.forecasts(edition)


def test_refuses_an_export_no_run_made(tmp_path: Path) -> None:
    with pytest.raises(source.SourceError, match="no export"):
        source.Edition.open(tmp_path)
    (_live(tmp_path) / "done.json").write_text('{"export": null, "no_games": false}')
    with pytest.raises(source.SourceError, match="no finished run"):
        source.Edition.open(tmp_path)


def test_refuses_two_different_scores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _live(tmp_path)
    monkeypatch.setattr(build, "rows", lambda sql, *p: [{"game_id": "0022600000", "margin": 1.0}]
                        if sql.startswith("SELECT game_id, home_pts") else source.rows(sql, *p))  # fmt: skip
    with pytest.raises(source.SourceError, match="different scores"):
        build.build(tmp_path, datetime(2026, 10, 24, 17, tzinfo=UTC))


@pytest.mark.parametrize("minutes", [238.7, 240.0])
def test_the_final_score_counts_where_the_box_score_stopped_early(
    minutes: float,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _live(tmp_path)

    def rows(sql: str, *p: Any) -> list[dict[str, Any]]:
        if sql.startswith("SELECT game_id FROM"):
            return [{"game_id": "0022600000"}] if minutes < 239.9 else []
        made = source.rows(sql, *p)
        if sql.startswith("SELECT game_id, home_pts - away_pts"):
            for r in made:
                r["margin"] += 3 * (r["game_id"] == "0022600000")
        return made

    monkeypatch.setattr(build, "rows", rows)
    now = datetime(2026, 10, 24, 17, tzinfo=UTC)
    if minutes == 240.0:
        with pytest.raises(source.SourceError, match="different scores"):
            build.build(tmp_path, now)
        return
    build.build(tmp_path, now)
    assert "0022600000: the box score is unfinished" in capsys.readouterr().out


def test_a_credited_player_may_have_no_minutes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _live(tmp_path)
    gone: list[tuple[int, str]] = []

    def rows(sql: str, *p: Any) -> list[dict[str, Any]]:
        made = source.rows(sql, *p)
        if "AS day, CAST(min AS DOUBLE)" in sql:  # a few seconds are 0.0 minutes in the log
            credit = {(r["player_id"], r["game_id"]) for r in source.rows(
                "SELECT player_id, game_id FROM read_parquet(?)",
                next(tmp_path.rglob("attribution.parquet")),
            )}  # fmt: skip
            who = next(r for r in made if (int(r["player_id"]), r["game_id"]) in credit)
            gone.append((int(who["player_id"]), who["game_id"]))
            made.remove(who)
        return made

    monkeypatch.setattr(build, "rows", rows)
    out = build.build(tmp_path, datetime(2026, 10, 24, 17, tzinfo=UTC))
    [(player, game)] = gone
    log = json.loads((out / f"players/{player}.json").read_text())["happened"]["credit"]["log"]
    assert game in {r["game_id"] for r in log}


def test_lineups_count_points_for_and_against(tmp_path: Path) -> None:
    _panel(tmp_path / "season")
    with np.load(tmp_path / "season/panel-cache-v2/s2026.npz") as z:
        panel = {k: z[k] for k in z.files}
    five = (7, 11, 12, 13, 14)
    made = teams.lineups(panel)[str(TEAMS[1])]
    assert made == {five: [2.0, 2.0, 0.0, 2.0]}
    shown = teams.lineup_rows({five: [120.0, 100.0, 99.0, 90.0]}, dict.fromkeys(five, 2.0), 7.0)
    assert (shown[0]["net"], shown[0]["expected"]) == (10.0, 3.0)
    assert teams.lineup_rows({five: [120.0, 100.0, 9.0, 59.0]}, {}, 0.0) == []


def test_order_cost_is_zero_only_when_the_best_play_most() -> None:
    assert teams.order_cost([36, 24, 12], [5, 1, -2], 48) == 0
    assert teams.order_cost([12, 24], [4, 2], 53) == pytest.approx(12 * 2 / 53)  # overtime


def test_rotations_judge_a_game_with_the_ratings_before_it() -> None:
    logs = [{"game_id": g, "team_id": t, "player_id": p, "day": d, "minutes": m}
            for g, d in (("1", "a"), ("2", "b"))
            for t, p, m in ((1, 10, 30.0), (1, 11, 9.0), (2, 20, 24.0))]  # fmt: skip
    before = {(10, "a"): 1.0, (11, "a"): 3.0, (10, "b"): 3.0, (11, "b"): 1.0}
    made, average = teams.rotations(logs, before, {10: 3.0, 11: 1.0, 20: -1.0})
    assert made[1]["order_cost"] == round(21 * 2 / (39 / 5) / 2, 2)  # only the first game
    assert made[1]["rotation"] == 1.0
    assert made[1]["strength"] == -made[2]["strength"]  # compared with the average team
    assert average == pytest.approx((5 * (30 * 3 + 9) / 39 - 5) / 2)


def test_comparisons_leave_out_the_player_and_repeat_no_one(tmp_path: Path) -> None:
    _library(tmp_path / "library")
    shelf = profiles.Library.open(tmp_path, 2026)
    shelf.seasons["player_id"][:] = [7, 50, 50, 51, 52, 53]
    made = profiles.comparisons(7, np.zeros(len(library.STYLE)), 25.0, shelf)
    assert [r["id"] for r in made] == [50, 51, 52, 53]
    assert made[0]["similarity"] > made[1]["similarity"]
    with pytest.raises(source.SourceError, match="last season"):
        profiles.Library.open(tmp_path, 2027)


def test_percentile_counts_ties_as_half() -> None:
    assert profiles.percentile(2.0, np.array([1.0, 2.0, 2.0, 3.0])) == 50


def test_player_types_are_shares() -> None:
    kinds = library.player_types(np.zeros((1, len(library.STYLE))))[0]
    assert kinds[0]["share"] >= kinds[1]["share"] > 0
    assert kinds[0]["share"] + kinds[1]["share"] == pytest.approx(1)


@pytest.mark.parametrize("wrong", ["record", "short", "title", "pick"])
def test_refuses_a_season_that_does_not_add_up(tmp_path: Path, wrong: str) -> None:
    run = _live(tmp_path)
    held = json.loads((run / "playout.json").read_text())
    if wrong == "record":
        held["teams"][0]["won"] = 9
    if wrong == "short":
        held["teams"].pop()
    if wrong == "title":
        held["teams"][0]["reached"][4] = 0.0
    if wrong == "pick":
        held["teams"][5]["picks"][0] = 0.2
    e = source.Edition.open(tmp_path)
    changed = tmp_path / "playout.json"
    changed.write_text(json.dumps(held))
    names = {t: {"abbreviation": f"T{n}", "name": f"Team {n}"} for n, t in enumerate(TEAMS)}
    with pytest.MonkeyPatch.context() as m:
        m.setattr(source.Edition, "file", lambda *_: changed)
        with pytest.raises(source.SourceError):
            season_page.page(e, [], names, {TEAMS[0]: {"wins": 1, "losses": 0}})


def test_style_map_is_the_same_every_time_and_taller_goes_right() -> None:
    draw = np.random.default_rng(1)
    z = draw.normal(size=(300, len(library.STYLE)))
    height, usage = library.STYLE.index("height"), library.STYLE.index("usage")
    z[:, usage] *= 2.5
    z[:, height] *= 4
    middle, two, share = styles.axes(z)
    assert two[0, height] > 0.9 and two[1, usage] > 0.9
    flipped = styles.axes(z[::-1])  # another order gives the same map
    np.testing.assert_allclose(flipped[1], two, atol=1e-9)
    np.testing.assert_allclose(two @ two.T, np.eye(2), atol=1e-9)
    assert 0 < share[1] < share[0] < 1
    np.testing.assert_allclose(middle, z.mean(0))
    listed = {name for held in styles.FAMILIES.values() for name in held}
    assert listed == {t["name"] for t in json.loads(library.TYPES.read_text())["types"]}
    assert [n[0] for n in styles.NUMBERS] == list(library.STYLE)


def test_an_old_library_is_refused(tmp_path: Path) -> None:
    folder = tmp_path / "library"
    _library(folder)
    _parquet(folder / "seasons.parquet", "SELECT 2025 AS season")
    held = json.loads((folder / "manifest.json").read_text())
    held["files"]["seasons.parquet"] = sha256_file(folder / "seasons.parquet")
    (folder / "manifest.json").write_text(json.dumps(held))
    with pytest.raises(source.SourceError, match="make it again"):
        profiles.Library.open(tmp_path, 2026)


def test_movers_leave_out_noise_and_keep_hindsight_apart() -> None:
    def listed(i: int, net: float, minutes: int = 500, sd: float = 1.5) -> dict[str, Any]:
        return {
            "id": i,
            "name": f"P{i}",
            "team": "T0",
            "minutes": minutes,
            "net": net,
            "net_sd": sd,
        }  # noqa: E501

    def person(then: float, on_court: float, luck: float | None) -> dict[str, Any]:
        h = None if luck is None else {
            "raw": {"net": 5.0}, "luck": {"net": luck}, "adjusted": {"net": 5.0 - luck}, "sd": 3.0,
        }  # fmt: skip
        return {"regular_minutes": 300, "on_court": on_court, "happened": h,
                "history": [{"day": "2026-12-08", "net": then}]}  # fmt: skip

    rows = [listed(1, 3.0), listed(2, 1.0), listed(3, 9.0, minutes=299), listed(4, 9.0, sd=1.9),
            listed(5, 2.0), listed(6, 2.0)]  # fmt: skip
    people = {1: person(1.0, 1.0, 0.5), 2: person(2.5, -1.0, -0.5), 3: person(0.0, 9.0, 9.0),
              4: person(0.0, 9.0, 9.0), 5: person(0.0, 0.0, None), 6: person(0.0, 0.0, None)}  # fmt: skip
    made = movers.page(rows, people, {}, "2026-12-22")
    assert made == movers.page(rows[::-1], people, {}, "2026-12-22")  # the order does not matter
    assert made["players"] == 4  # 3 played too little, and 4 is too uncertain
    fortnight = made["moves"]["14"]
    assert [(r["id"], r["change"]) for r in fortnight["up"]] == [(1, 2.0), (5, 2.0), (6, 2.0)]
    assert [(r["id"], r["change"]) for r in fortnight["down"]] == [(2, -1.5)]
    assert made["moves"]["30"] == {"since": "2026-11-22", "players": 0, "up": [], "down": []}
    assert [(r["id"], r["box"]) for r in made["box"]["above"]] == [(1, 2.0)]
    assert [r["id"] for r in made["box"]["below"]] == [2]
    assert [r["id"] for r in made["hindsight"]["lucky"]] == [1]
    assert [r["id"] for r in made["hindsight"]["unlucky"]] == [2]
    assert (made["typical"], made["hindsight"]["typical"]) == (2.9, 5.9)
    for d in people.values():  # other hindsight changes nothing outside its own part
        d["happened"] = None
    other = movers.page(rows, people, {}, "2026-12-22")
    assert other.pop("hindsight") == {"lucky": [], "unlucky": [], "typical": None}
    assert other == {k: v for k, v in made.items() if k != "hindsight"}
    assert movers.page([], {}, {}, "2026-12-22")["swings"] == {
        "games": 0,
        "most": [],
        "undecided": [],
    }  # noqa: E501


def test_a_change_from_a_day_without_games_uses_the_next_game_day() -> None:
    def person(*days: str) -> dict[str, Any]:
        return {"history": [{"day": d, "net": float(d[-2:])} for d in days]}

    # Nobody played on December 9. The second player's first rating is from the 12th.
    people = {1: person("2026-12-08", "2026-12-10", "2026-12-12"), 2: person("2026-12-12")}
    then = explore.day_ago(people, "2026-12-23", 14)
    assert then == "2026-12-10"
    assert [explore.rating_on(d["history"], then) for d in people.values()] == [10.0, None]
    assert explore.day_ago(people, "2026-12-22", 14) == "2026-12-08"
    # Before the season's first ratings there is nothing to compare with.
    assert explore.day_ago(people, "2026-12-23", 30) == "2026-11-23"
    assert explore.day_ago({}, "2026-12-23", 14) == "2026-12-09"


def test_swings_are_the_what_if_tools_own_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    margins = {(1, "available"): 4.0, (1, "out"): 1.0, (2, "available"): 0.0, (2, "out"): 5.0,
               (3, "available"): 2.0, (3, "out"): 2.0}  # fmt: skip

    def forecast(game: Any, errors: Any, changes: dict[int, dict[str, str]]) -> dict[str, float]:
        [(who, change)] = changes.items()
        if who == 4:
            raise scenario.Impossible("too few")
        margin = margins[who, change["status"]]
        return {"margin": margin, "home_win_probability": 0.5 + margin / 100}

    monkeypatch.setattr(movers.scenario, "forecast", forecast)

    def squad(*players: tuple[int, str]) -> dict[str, Any]:
        return {"players": [{"id": i, "name": f"P{i}", "status": s} for i, s in players]}

    game = {"home": "AAA", "away": "BBB", "made": "before", "report": {"home_in": True, "away_in": False}, "whatif": {"margin_errors": [], "game": {
        "home": squad((1, "none"), (4, "none")), "away": squad((2, "questionable"), (3, "doubtful")),
    }}}  # fmt: skip
    most, undecided = movers.swings({"1": game}, {1, 2})
    # The away player's team is 5 points better with them, though the home margin falls.
    assert [(r["id"], r["team"], r["margin"], r["chance"]) for r in most] == [
        (2, "BBB", 5.0, 0.05), (1, "AAA", 3.0, 0.03), (3, "BBB", 0.0, 0.0),
    ]  # fmt: skip
    assert [(r["profile"], r["reported"]) for r in most] == [
        (True, False), (True, True), (False, False),
    ]  # fmt: skip
    assert [r["id"] for r in undecided] == [2]  # 3 would change nothing
