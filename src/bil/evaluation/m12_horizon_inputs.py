"""One private input file for the multi-year, rookie, rest and playoff forecasts (#793)."""

from __future__ import annotations

import argparse
import pickle
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.sub13_development import digest
from bil.models.plus2.data import (
    BOX,
    FIRST_PANEL_SEASON,
    LAST_SEASON,
    Players,
    Possessions,
    load_possessions,
    one_season,
)

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
PINS = {
    "processed/appearance-670/v2/appearances.parquet": "e2213616d2c378ebd6af53a49f3f470fa69d0c63662cb5804534456f937b3647",  # noqa: E501
    "processed/injury-ledger-669/full-v6/players.parquet": "c06982e88d4c2b2caf567c20b156fc083da378cad8b08830990660b330919137",
    "processed/gleague-espn-674/v1/gleague_espn_player_game.parquet": "158f133cb4561965b098b9c80eeeb53b828b668f59aa4bfe464f46cffad8a9fe",
}
COMBINE = ("weight", "wingspan", "standing_reach", "max_vertical_leap", "three_quarter_sprint", "height_wo_shoes")  # noqa: E501  # fmt: skip
GLEAGUE = ("minutes", "fga", "fg3a", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf", "fgm", "fg3m", "ftm")  # noqa: E501  # fmt: skip


@dataclass(frozen=True)
class Season:
    """One regular season reduced to what a player-level regression needs.

    Columns are the season's players on offence, then on defence with the sign flipped, so a
    positive value is good for the player's team on both sides. The intercept and home edge are
    already taken out of ``gram``, ``moment`` and ``square``.
    """

    season: int
    players: IntArray  # index on the player axis
    gram: FloatArray
    moment: FloatArray  # luck-adjusted response
    square: float
    rows: int
    possessions: FloatArray  # offence then defence, per player
    level: tuple[float, float]  # raw points per 100, and the home edge
    margin: FloatArray  # raw possession margin per game, home minus away
    lineup: FloatArray  # games x columns: possessions / 100 behind each rating
    tilt: FloatArray  # games x (extra home possessions, all possessions) / 100
    week: IntArray


@dataclass(frozen=True)
class Inputs:
    ids: IntArray
    birth: FloatArray
    height: FloatArray
    draft: dict[int, tuple[int, int]]
    combine: dict[int, tuple[int, list[float]]]
    college: dict[int, tuple[int, FloatArray]]
    gleague: dict[tuple[int, int], FloatArray]  # player, season -> ``GLEAGUE`` sums
    box: dict[str, NDArray[Any]]  # player, season, day, playoff, game, team, values
    seasons: dict[int, Season]
    appearances: list[tuple[Any, ...]]  # season, day, game, team, player, status, minutes, type
    reports: list[tuple[Any, ...]]  # player, day of game, status, severity, publication day
    hashes: dict[str, str]


def reduce_season(poss: Possessions, season: int, of_panel: IntArray) -> Season:
    from scipy.sparse import csr_matrix  # type: ignore[import-untyped]

    p, keep = one_season(poss, season)
    use = ~p.playoff
    owner = np.repeat(np.arange(p.y.size), np.diff(p.start))
    n = p.players.size
    row = np.repeat(owner, 10)
    column = np.hstack([p.offense, p.defense + n]).ravel()
    value = np.hstack([np.repeat(p.share[:, None], 5, 1), -np.repeat(p.share[:, None], 5, 1)])
    b = csr_matrix((value.ravel(), (row, column)), shape=(p.y.size, 2 * n))[use]
    home = np.where(p.context[use, 0] > 0, 1.0, np.where(p.context[use, 0] < 0, -1.0, 0.0))
    base = np.column_stack([np.ones(home.size), home])
    y = p.y_luck[use]
    inner = np.linalg.inv(base.T @ base)
    cross = np.asarray(b.T @ base)
    share = base.T @ y
    gram = np.asarray((b.T @ b).todense()) - cross @ inner @ cross.T
    moment = np.asarray(b.T @ y) - cross @ inner @ share
    raw = inner @ (base.T @ p.y[use])
    # The panel names teams, not sites; the first row at home gives each game's home team.
    games, game = np.unique(p.game[use], return_inverse=True)
    side = _home_sign(game, games.size, p.offense_team[use], home)
    signed = csr_matrix((side / 100, (game, np.arange(side.size))), shape=(games.size, side.size))
    monday = p.day[use] - (p.day[use] - 1) % 7
    week = np.zeros(games.size, dtype=np.int64)
    week[game] = monday
    return Season(
        season, of_panel[keep], gram, moment, float(y @ y - share @ inner @ share), int(use.sum()),
        np.abs(np.asarray(b.sum(0))).ravel(), (float(raw[0]), float(raw[1])),
        np.asarray(signed @ p.y[use]), np.asarray((signed @ b).todense()),
        np.column_stack([np.bincount(game, side), np.bincount(game, side * home)]) / 100, week,
    )  # fmt: skip


def _home_sign(game: IntArray, count: int, team: IntArray, home: FloatArray) -> FloatArray:
    """+1 when the home team has the ball. Neutral games take the lower team number as home."""
    host = np.full(count, -1)
    at = home > 0
    host[game[at]] = team[at]
    low = np.full(count, 10**9)
    np.minimum.at(low, game, team)
    host = np.where(host < 0, low, host)
    return np.where(team == host[game], 1.0, -1.0)


def build(data: Path, panel: Path, output: Path) -> None:
    import duckdb

    if output.exists():
        raise FileExistsError(output)
    hashes = {name: digest(data / name) for name in PINS}
    for name, pin in PINS.items():
        if hashes[name] != pin:
            raise ValueError(f"{name} does not match its pin")
    poss = load_possessions(panel)
    players = Players(data, poss)
    index = players.index
    b = players.box
    box = {"player": b.player, "season": b.season, "day": b.day, "playoff": b.playoff, "game": b.game, "team": b.team, "values": b.values}  # noqa: E501  # fmt: skip
    with duckdb.connect() as db:

        def query(sql: str, name: str) -> list[Any]:
            return db.execute(sql, [str(data / name)]).fetchall()

        combine: dict[int, tuple[int, list[float]]] = {}
        for path in sorted((data / "raw/m12-sdv").glob("draftcombinestats_*.parquet")):
            hashes[path.name] = digest(path)
            year = int(path.stem.split("_")[1]) - 1  # files are named for the season's end
            for pid, *values in query(f"SELECT player_id, {', '.join(COMBINE)} FROM read_parquet(?)", str(path.relative_to(data))):  # noqa: E501, S608  # fmt: skip
                if pid is not None and int(pid) in index:
                    combine[index[int(pid)]] = (year, [float(v) if v not in (None, "") else np.nan for v in values])  # noqa: E501  # fmt: skip
        gleague = {
            (index[int(pid)], int(end) - 1): np.array([float(v or 0) for v in values])
            for pid, end, *values in query(
                f"SELECT nba_player_id, season_end, {', '.join(f'sum({c})' for c in GLEAGUE)} "  # noqa: S608
                "FROM read_parquet(?) WHERE nba_player_id IS NOT NULL GROUP BY 1, 2",
                "processed/gleague-espn-674/v1/gleague_espn_player_game.parquet",
            )
            if int(pid) in index
        }
        appearances = [
            (int(end) - 1, day.toordinal(), int(game), int(team), index.get(int(pid), -1), status,
             float(minutes or 0), kind)
            for end, day, game, team, pid, status, minutes, kind in query(
                "SELECT season_end, game_date, game_id, team_id, player_id, status, minutes, "
                "season_type FROM read_parquet(?) WHERE status <> 'not_on_roster' "
                # Guessed rows, made where a game has no inactive list, are not listings.
                "AND listing <> 'absent_unverified' "
                "ORDER BY game_date, game_id, team_id, player_id",
                "processed/appearance-670/v2/appearances.parquet",
            )
        ]  # fmt: skip
        reports = [
            (index[int(pid)], date.fromisoformat(day).toordinal(), int(game or 0), status, severity,
             published.toordinal())
            for pid, day, game, status, severity, published in query(
                # The last word on each game from each Eastern calendar day.
                "SELECT player_id, game_date, game_id, arg_max(status, publication_utc), "
                "arg_max(severity, publication_utc), day FROM (SELECT *, CAST(timezone("
                "'America/New_York', CAST(publication_utc AS TIMESTAMPTZ)) AS DATE) AS day "
                "FROM read_parquet(?) WHERE player_id IS NOT NULL AND player_id <> '') "
                "GROUP BY player_id, game_date, game_id, day ORDER BY day, player_id, game_date",
                "processed/injury-ledger-669/full-v6/players.parquet",
            )
            if int(pid) in index
        ]  # fmt: skip
    made = Inputs(
        players.ids, players.birth, players.height,
        {index[p]: v for p, v in players.draft.items() if p in index}, combine,
        {index[p]: v for p, v in players.ncaa.items() if p in index}, gleague, box,
        {s: reduce_season(poss, s, players.of_panel) for s in range(FIRST_PANEL_SEASON, LAST_SEASON + 1)},  # noqa: E501
        appearances, reports, {**players.hashes, **hashes},
    )  # fmt: skip
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as stream:
        pickle.dump(made, stream, protocol=5)
    print(len(made.ids), len(combine), len(gleague), len(appearances), len(reports), BOX)


class _Reader(pickle.Unpickler):
    """Reads this module's own private file and nothing else."""

    def find_class(self, module: str, name: str) -> Any:
        if module == "__main__" and name in ("Inputs", "Season"):
            return globals()[name]
        if module == __name__ or module.split(".")[0] == "numpy":
            return super().find_class(module, name)
        raise pickle.UnpicklingError(f"unexpected {module}.{name}")


def load(path: Path) -> Inputs:
    with path.open("rb") as stream:
        made = _Reader(stream).load()
    if not isinstance(made, Inputs):
        raise ValueError("unexpected contents")
    return made


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("data", "panel", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    a = parser.parse_args(argv)
    build(a.data, a.panel, a.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
