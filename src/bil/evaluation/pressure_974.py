"""Offline replay for #974, with no external forecasts. See pressure-974-protocol.md."""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.evaluation import m12_frontier as fr
from bil.evaluation.pick_incentive_939 import compare
from bil.evaluation.sub13_development import digest
from bil.models import pressure_974 as model
from bil.models.bil_joint_context import shift_probability
from bil.models.m12_direct_margin_v2 import GameExampleV2 as Game

END = date(2026, 12, 23)
SIZES = {
    2018: 1230,
    2019: 1059,
    2020: 1080,
    2021: 1230,
    2022: 1230,
    2023: 1230,
    2024: 1225,
    2025: 1225,
    2026: 451,
}


def load_history(
    shots: Path, box: Path, hustle: Path, end: int
) -> dict[tuple[int, str], model.Side]:
    """Keep the team clock separate from player minutes: missing hustle is not a DNP."""
    with duckdb.connect() as db:
        counts = db.execute(
            """
            SELECT game_id::INT, team_id, countif(shot_clock <= 7),
                   countif(three AND made) - .36 * countif(three)
            FROM read_parquet(?) WHERE game_id LIKE '002%' AND season_end BETWEEN 2019 AND ?
            GROUP BY 1, 2
        """,
            [str(shots), end + 1],
        ).fetchall()
        players = db.execute(
            """
            SELECT b.game_id::INT, b.team_id, b.player_id, b.played_ms / 60000,
                   coalesce(h.hus_screen_assists,0)
            FROM read_parquet(?) b LEFT JOIN read_parquet(?) h
            ON b.game_id=h.game_id AND b.player_id=h.person_id
            WHERE b.game_id LIKE '002%' AND b.season_end BETWEEN 2019 AND ? AND b.played_ms>0
            ORDER BY 1, 2, 3
        """,
            [str(box), str(hustle), end + 1],
        ).fetchall()
    played: dict[tuple[int, str], dict[int, tuple[float, int]]] = defaultdict(dict)
    for game, team, pid, m, s in players:
        side = played[game, str(team)]
        if pid in side:
            raise ValueError("duplicate player-game")
        side[pid] = (m, int(s))
    return {
        (i, str(t)): model.Side(n, float(v), played[i, str(t)])
        for i, t, n, v in counts
        if (i, str(t)) in played
    }


def cohort(pool: Sequence[Game], schedule: Path, end: int) -> list[Game]:
    games = sorted(
        (g for g in pool if 2018 <= g.season <= end and g.day <= END),
        key=lambda g: (g.day, g.game_id),
    )
    if len({g.game_id for g in games}) != len(games) or any(
        sum(g.season == s for g in games) != SIZES[s] for s in range(2018, end + 1)
    ):
        raise ValueError("not the locked replay cohort")
    if end == 2026:
        with duckdb.connect() as db:
            rows = db.execute(
                """SELECT game_id::INT, game_date::DATE, home_team_id, away_team_id,
                    home_pts - away_pts FROM read_parquet(?) WHERE game_id LIKE '002%'
                    AND game_date::DATE <= ? AND home_pts IS NOT NULL AND away_pts IS NOT NULL""",
                [str(schedule), END],
            ).fetchall()
        actual = {i: (d, str(h), str(a), m) for i, d, h, a, m in rows}
        if len(actual) != len(rows):
            raise ValueError("duplicate final")
        for i, g in enumerate(games):
            # The runner's incomplete box for the last date said 82-93. Use the
            # official final only for grading; 2026 labels never enter a fit.
            if g.game_id == 22600432 and g.day == END and g.margin == -11:
                games[i] = g = replace(g, margin=-8.0)
            if g.season == 2026 and actual.get(g.game_id) != (
                g.day,
                g.home_team,
                g.away_team,
                g.margin,
            ):
                raise ValueError("unfinished or mismatched current game")
    return games


def metrics(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    week = np.array([(date.fromisoformat(r["day"]).toordinal() - 1) // 7 for r in rows])
    y = np.array([r["margin"] for r in rows])
    ref = y - np.array([r["v1"][0] for r in rows])
    out: dict[str, Any] = {"games": len(rows)}
    for name in ("v1", "pressure", "shots", "rotation"):
        margin, p = np.array([r[name] for r in rows]).T
        e = y - margin
        out[name] = compare(e, ref, week) | {
            "mae": float(np.abs(e).mean()),
            "log_loss": float(-np.log(np.where(y > 0, p, 1 - p)).mean()),
        }
    return out


def run(folder: Path, data: Path, output: Path, end: int) -> None:
    paths = {
        "shared": folder / "shared.pkl",
        "predictions": folder / "joint.json",
        "shots": data / "processed/shot-clock-946-v1/shots.parquet",
        "box": data / "raw/stats-mirror-936-v2/box.parquet",
        "hustle": data / "processed/boxscore-tracking-672/mirror-v3/player_game.parquet",
    }
    if end == 2026:
        paths["schedule"] = folder / "schedule.parquet"
    hashes = {name: digest(path) for name, path in paths.items()}
    # Only use a trusted private runner cache, never a downloaded pickle.
    if not paths["shared"].is_file():
        raise FileNotFoundError(paths["shared"])
    shared = fr.load_shared(*[paths["shared"]] * 4)
    games = cohort(shared.pool, folder / "schedule.parquet", end)
    base = json.loads(paths["predictions"].read_text())["joint_context"]
    old = [base[str(g.game_id)] for g in games]
    if not all(math.isfinite(m) and 0 < p < 1 for m, p in old):
        raise ValueError("invalid incumbent")
    history = load_history(paths["shots"], paths["box"], paths["hustle"], end)
    x = model.features(games, shared.minutes, history)
    seasons = np.array([g.season for g in games])
    residuals = np.array([g.margin for g in games]) - np.array(old)[:, 0]
    changes = {
        name: model.corrections(inputs, seasons, residuals)
        for name, inputs in [("pressure", x), ("shots", x[:, :2]), ("rotation", x[:, 2:])]
    }
    rows = []
    for i, g in enumerate(games):
        if g.season < 2020:
            continue
        m, p = old[i]
        rows.append(
            {
                "id": g.game_id,
                "day": str(g.day),
                "home": g.home_team,
                "away": g.away_team,
                "season": g.season,
                "margin": g.margin,
                "v1": old[i],
                **{
                    k: [m + float(z[i]), shift_probability(p, float(z[i]))]
                    for k, z in changes.items()
                },
            }
        )
    output.mkdir(mode=0o700)
    file = output / "private.json"
    file.write_text(json.dumps(rows, allow_nan=False) + "\n")
    report: dict[str, Any] = {
        "input_sha256": hashes,
        "predictions_sha256": digest(file),
        "development": metrics([r for r in rows if r["season"] <= 2024]),
    }
    if end == 2026:
        for year in (2025, 2026):
            report[str(year)] = metrics([r for r in rows if r["season"] == year])
        report["later"] = metrics([r for r in rows if r["season"] >= 2025])
        later = report["later"]
        report["recommend_shadow"] = (
            all(report[str(y)]["pressure"]["delta"] < 0 for y in (2025, 2026))
            and later["pressure"]["ci95"][1] < 0
            and later["pressure"]["log_loss"] <= later["v1"]["log_loss"]
        )
    (output / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    for name, card in report.items():
        if isinstance(card, dict) and "pressure" in card:
            print(name, card["games"], card["pressure"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="trusted replay inputs")
    parser.add_argument("output", type=Path, help="new private folder")
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--later", action="store_true")
    a = parser.parse_args()
    run(a.folder, a.data, a.output, 2026 if a.later else 2024)


if __name__ == "__main__":
    main()
