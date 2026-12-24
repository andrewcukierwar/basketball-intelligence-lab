"""Past player-seasons for comparisons, player types and last season's play types (#797).

``python -m bil.site.library`` writes them once a season to ``DIR/library`` from the reviewed data
store. ``bil.site.build`` reads only that folder. Style describes how a player plays, not how
well: rates from box scores, compared with other players of the same season. **Original** method,
**Experimental** result. No outside rating is used.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.compute as pc  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file
from bil.evaluation.sub13_development import private_output
from bil.models import bil_xrapm_pure as pure

FloatArray = NDArray[np.float64]
Columns = dict[str, Any]
FIRST = 2001  # 2001-02, the first season of the roster files
MIN_MINUTES = 500
#: Season sums from which every style number is made
SUMS = (
    "minutes", "possessions", "fga", "fg3a", "fta", "tov", "stl", "blk", "pf",
    "used", "assisted", "offensive_boards", "defensive_boards",
)  # fmt: skip
STYLE = (
    "usage", "threes", "free_throws", "assists", "turnovers", "offensive_rebounds",
    "defensive_rebounds", "steals", "blocks", "fouls", "height",
)  # fmt: skip
#: The model's own rating at the end of a season. ``bil.site.profiles`` puts it on the shown scale
RATING = ("offense", "defense", "net", "offense_sd", "defense_sd", "net_sd")
ROSTERS = "raw/player-identity-2026-11-29"
PLAY_TYPES = "processed/synergy-673/v1/synergy_player_profile.parquet"
TYPES = Path(__file__).with_name("player_types.json")

#: One row per player and season from box-score rows. Shares are weighted by possessions.
SUM_SQL = """
    SELECT {season} AS season, CAST(player_id AS BIGINT) AS player_id, count(*) AS games,
      sum(min) AS minutes, sum(p) AS possessions, sum(fga) AS fga, sum(fg3a) AS fg3a,
      sum(fta) AS fta, sum(tov) AS tov, sum(stl) AS stl, sum(blk) AS blk, sum(pf) AS pf,
      arg_max(CAST(team_id AS BIGINT), game_date) AS team_id, sum(p * usg_pct) AS used, sum(p * ast_pct) AS assisted,
      sum(p * oreb_pct) AS offensive_boards, sum(p * dreb_pct) AS defensive_boards
    FROM (SELECT *, CASE WHEN poss >= 1 THEN poss ELSE min * 2.05 END AS p
          FROM read_parquet(?) WHERE CAST(game_id AS VARCHAR) LIKE '002%' AND min > 0 {where})
    GROUP BY ALL ORDER BY 2"""


def season_sums(path: Path, season: int, before: str | None = None) -> Columns:
    where = "AND game_date < ?" if before else ""
    with duckdb.connect() as db:
        found = db.execute(
            SUM_SQL.format(season=int(season), where=where),
            [str(path), before] if before else [str(path)],
        ).fetchnumpy()
    return {k: np.asarray(np.ma.filled(v, 0)) for k, v in found.items()}


def inches(height: str | None) -> float:
    feet, _, rest = (height or "").partition("-")
    return 12.0 * int(feet) + int(rest) if feet.isdigit() and rest.isdigit() else float("nan")


def style(sums: Mapping[str, Any], height: FloatArray) -> FloatArray:
    """One row per player, columns as in ``STYLE``. Unknown heights take the average."""
    s = {k: np.asarray(sums[k], dtype=np.float64) for k in SUMS}
    poss, shots = np.maximum(s["possessions"], 1.0), np.maximum(s["fga"], 1.0)
    per = {k: 75 * s[k] / poss for k in ("tov", "stl", "blk", "pf")}
    return np.column_stack([
        s["used"] / poss, s["fg3a"] / shots, s["fta"] / shots, s["assisted"] / poss, per["tov"],
        s["offensive_boards"] / poss, s["defensive_boards"] / poss, per["stl"], per["blk"],
        per["pf"], np.where(np.isnan(height), np.nanmean(height), height),
    ])  # fmt: skip


def standard(values: FloatArray, minutes: FloatArray) -> FloatArray:
    """Distance from the season's regular players, in their standard deviations."""
    regular = values[minutes >= MIN_MINUTES] if (minutes >= MIN_MINUTES).sum() >= 60 else values
    z = (values - regular.mean(0)) / np.maximum(regular.std(0), 1e-9)
    return np.asarray(np.clip(z, -4.0, 4.0))


def centres(z: FloatArray, groups: int, seed: int = 0) -> FloatArray:
    """Plain k-means from the best of 30 starts. Used once, to make ``player_types.json``."""
    rng = np.random.default_rng(seed)
    best, found = np.inf, z[:groups]
    for _ in range(30):
        c = z[rng.choice(len(z), groups, replace=False)]
        for _ in range(100):
            near = ((z[:, None] - c) ** 2).sum(2).argmin(1)
            new = np.array(
                [z[near == k].mean(0) if (near == k).any() else c[k] for k in range(groups)]
            )  # noqa: E501
            if np.allclose(new, c):
                break
            c = new
        spread = ((z[:, None] - c) ** 2).sum(2).min(1).sum()
        if spread < best:
            best, found = spread, c
    return found


def player_types(z: FloatArray) -> list[list[dict[str, Any]]]:
    """The two nearest types of each player, with shares that add to one."""
    saved = json.loads(TYPES.read_text())
    if saved["style"] != list(STYLE):
        raise ValueError("the player types were made with other style numbers")
    centre = np.array([t["centre"] for t in saved["types"]])
    near = ((z[:, None] - centre) ** 2).sum(2)
    out = []
    for row in near:
        first, second = np.argsort(row)[:2]
        share = 1 / (1 + float(np.exp((row[first] - row[second]) / 2)))
        out.append([
            {"name": saved["types"][first]["name"], "about": saved["types"][first]["about"], "share": round(share, 2)},  # noqa: E501
            {"name": saved["types"][second]["name"], "about": saved["types"][second]["about"], "share": round(1 - share, 2)},  # noqa: E501
        ])  # fmt: skip
    return out


def people(data: Path) -> tuple[dict[int, str], dict[int, float], dict[int, str]]:
    """Names, heights and birth dates (ISO) from the pinned roster files; the newest wins."""
    folder = data / ROSTERS
    pins = {
        a["path"]: a["sha256"] for a in json.loads((folder / "manifest.json").read_text())["assets"]
    }  # noqa: E501
    names: dict[int, str] = {}
    tall: dict[int, float] = {}
    born: dict[int, str] = {}
    with duckdb.connect() as db:
        for path in sorted((folder / "sportsdataverse-rosters").glob("rosters_*.parquet")):
            if pins.get(f"sportsdataverse-rosters/{path.name}") != sha256_file(path):
                raise ValueError(f"{path.name} does not match its pin")
            for i, name, height, birth in db.execute(
                "SELECT player_id, player, height, CAST(try_strptime(birth_date, '%b %d, %Y') AS DATE) "  # noqa: E501
                "FROM read_parquet(?)", [str(path)],
            ).fetchall():  # fmt: skip
                names[int(i)] = name
                tall[int(i)] = inches(height)
                if birth:
                    born[int(i)] = birth.isoformat()
    return names, tall, born


def past_seasons(data: Path, ratings: Path, last: int) -> Columns:
    """Every player-season of 500 minutes or more, with JALEN's rating at its end if it has one."""
    names, tall, born = people(data)
    with duckdb.connect() as db:
        last_day = ", ".join(f"last({k} ORDER BY d)" for k in RATING)
        final = {(int(p), int(y)): tuple(map(float, found)) for p, y, *found in db.execute(
            f"SELECT player_id, y, {last_day} FROM ("
            f"SELECT player_id, {', '.join(RATING)}, before_games_on AS d, "
            "year(before_games_on) - CAST(month(before_games_on) < 9 AS INTEGER) AS y "
            "FROM read_parquet(?)) GROUP BY ALL", [str(ratings)],
        ).fetchall()}  # fmt: skip
    parts: list[Columns] = []
    for season in range(FIRST, last + 1):
        relative, digest = pure.log_path(season)
        if sha256_file(data / relative) != digest:
            raise ValueError(f"{relative} does not match its pin")
        s = season_sums(data / relative, season)
        ids = s["player_id"].tolist()
        z = standard(style(s, np.array([tall.get(i, np.nan) for i in ids])), s["minutes"])
        keep = (s["minutes"] >= MIN_MINUTES) & np.array([i in names for i in ids])
        end = np.datetime64(f"{season + 1}-02-01")
        age = [
            (end - np.datetime64(born[i])).astype(float) / 365.25 if i in born else np.nan
            for i in ids
        ]
        rated = np.array([final.get((i, season), (np.nan,) * len(RATING)) for i in ids])
        s |= {f"z_{name}": z[:, k] for k, name in enumerate(STYLE)}
        s |= {"age": np.array(age)} | {k: rated[:, j] for j, k in enumerate(RATING)}
        s["name"] = np.array([names.get(i, "") for i in ids])
        s["height"] = np.array([tall.get(i, np.nan) for i in ids])
        parts.append({k: v[keep] for k, v in s.items()})
    return {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}


def build(data: Path, ratings: Path, root: Path, last: int) -> Path:
    target = root / "library"
    private_output(target)
    staging = root / ".library"
    staging.mkdir(parents=True)
    pq.write_table(pa.table(past_seasons(data, ratings, last)), staging / "seasons.parquet")
    every = pq.read_table(data / PLAY_TYPES)
    kinds = every.filter(pc.equal(every["season_end"], last + 1)).drop_columns(["season_end"])
    if not kinds.num_rows:
        raise ValueError(f"no play types for the season that began in {last}")
    pq.write_table(kinds, staging / "play_types.parquet")
    files = {p.name: sha256_file(p) for p in sorted(staging.glob("*.parquet"))}
    inputs = {"ratings": sha256_file(ratings), "play_types": sha256_file(data / PLAY_TYPES)}
    (staging / "manifest.json").write_text(
        json.dumps({"last_season": last, "files": files, "inputs": inputs}, indent=1) + "\n"
    )
    os.replace(staging, target)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True, help="the reviewed data store")
    parser.add_argument("--ratings", type=Path, required=True, help="a night's ratings.parquet")
    parser.add_argument("--live", type=Path, required=True, help="the nightly runner's output")
    parser.add_argument("--last", type=int, required=True, help="2025 for 2025-26")
    a = parser.parse_args()
    print(build(a.data, a.ratings, a.live, a.last))


if __name__ == "__main__":
    main()
