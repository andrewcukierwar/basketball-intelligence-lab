"""Each regular player's expected box score for the rest of the season (#799).

``bil.evaluation.m13_outlook`` chose the method and fitted ``outlook.json`` on finished seasons.
This runs it for today. Rates are DARKO+'s, as for the day's stat lines.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.data import season_extension as extension
from bil.evaluation import m13_outlook as study
from bil.live import heads

SETTINGS = Path(__file__).with_name("outlook.json")
WEEK = 7  # days, today included
Rows = list[dict[str, Any]]


def schedule(capture: Path, day: date) -> tuple[dict[int, int], dict[int, int]]:
    """Each team's games from today on, and in the next seven days."""
    with duckdb.connect() as db:
        found = db.execute(
            "SELECT CAST(team AS BIGINT), count(*), count(*) FILTER (d < ?) FROM ("
            "SELECT unnest([home_team_id, away_team_id]) AS team, CAST(game_date AS DATE) AS d "
            "FROM read_parquet(?) WHERE game_id LIKE '002%' AND CAST(game_date AS DATE) >= ?) "
            "WHERE team > 0 GROUP BY 1",
            [day + timedelta(days=WEEK), str(capture / "schedule.parquet"), day],
        ).fetchall()
    return {int(t): int(n) for t, n, _ in found}, {int(t): int(n) for t, _, n in found}


def teams(capture: Path) -> dict[int, int]:
    """Today's team of everyone on exactly one roster."""
    with duckdb.connect() as db:
        return {int(p): int(t) for p, t in db.execute(
            "SELECT player_id, any_value(team_id) FROM read_parquet(?) GROUP BY 1 "
            "HAVING count(DISTINCT team_id) = 1", [str(capture / "rosters.parquet")],
        ).fetchall()}  # fmt: skip


def build(season: Path, capture: Path, darko: Path, day: date) -> Rows:
    settings: Mapping[str, Any] = json.loads(SETTINGS.read_text())
    if settings["columns"] != {"minutes": list(study.MINUTES), "share": list(study.SHARE)}:
        raise ValueError("outlook.json was fitted on other columns")
    beta = {k: np.array(v) for k, v in settings["coefficients"].items()}
    db = study.load(season / "data", extension.YEAR, extension.YEAR - 1)
    f = study.facts(db, extension.YEAR, day)
    keep = (f["season"] >= study.REGULAR) | (f["last8"] >= study.REGULAR)
    f = {k: v[keep] for k, v in f.items()}
    x = study.inputs(f)
    minutes, share = study.clip(x[0] @ beta["minutes"], x[1] @ beta["share"])
    ids = f["player_id"].astype(int).tolist()
    rate = study.rates(
        heads.day_skills(season / "data", season / extension.PANEL_CACHE, darko, day,
                         extension.YEAR, ids)
    )  # fmt: skip
    left, week = schedule(capture, day)
    now = teams(capture)
    return [
        {
            "player_id": p, "team_id": now.get(p), "minutes": float(minutes[i]),
            "share": float(share[i]), "team_games_left": left.get(now.get(p, 0), 0),
            "team_games_week": week.get(now.get(p, 0), 0), "missed_in_a_row": int(f["streak"][i]),
            "rates": {k: float(v[i]) for k, v in rate.items()},
        }
        for i, p in enumerate(ids)
    ]  # fmt: skip
