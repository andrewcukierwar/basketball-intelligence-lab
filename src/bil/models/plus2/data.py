"""Inputs for the estimator-native Plus v2 refits. No modelling choice lives here.

Possessions are the hash-pinned ``panel-cache-v2`` that xRAPM v10 reads, with its stored
context columns and both stored responses. Which seasons, context, response and weights to
use is each family's decision. Seasons come from the game ID, not the calendar, because the
2019-20 season ran into October 2020.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.sub13_shotquality import PANEL_CACHE_MANIFEST_SHA256
from bil.models.lebron.luck import BOX_PINS
from bil.models.plus2.pins import INPUTS
from bil.models.sub13_v4 import _verify_sha256
from bil.models.sub13_xrapm import (
    DRAFT_SHA256,
    MATCHUPS_PATHS,
    MATCHUPS_SHA256,
    PLAYER_AGE_REL,
    PLAYER_AGE_SHA256,
    PRE_NBA_REL,
    PRE_NBA_SHA256,
    SYNERGY_REL,
    SYNERGY_SHA256,
)

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]

LAST_SEASON = 2025
FIRST_BOX_SEASON = 1996
#: 2002-03 rows are regular-season history only, never a label season (ADR-0045)
FIRST_PANEL_SEASON = 2002
FIRST_LABEL_SEASON = 2003
#: 1996-2001 play-by-play is bronze (ADR-0068) and is not in this panel; box scores are used
CONTEXT = (
    "offense_home", "margin_clipped", "period_2", "period_3",
    "period_4", "overtime", "end_of_period", "final_two_minutes",
)  # fmt: skip
TRACKING = "processed/boxscore-tracking-672/mirror-v2/player_game.parquet"
DRIBBLE = "processed/dribble-splits-673/v3/dribble_player_season.parquet"
DEFENDER = "processed/closest-defender-673/v2/closest_defender_player_season.parquet"
APPEARANCES = "processed/appearance-670/v2/appearances.parquet"
ROSTERS = "raw/player-identity-2026-11-29/sportsdataverse-rosters"

#: snapshots of the seasons before ``BOX_PINS`` starts
EARLY_BOX_PINS = {
    1996: ("snapshot-v1", "72f975032294693a75c75319ed664765e591010038b64cfc300f6ad02f91054f"),
    1997: ("snapshot-v1", "bffc2f5c0e5da60028b23455d8c69dc466062d338b95b4c07390763f8a7bb1a6"),
    1998: ("snapshot-v1", "265856517815fc03e8d8e22f7358ec636b73acab10030afc56217f8b7145be37"),
    1999: ("snapshot-v1", "dfb4fd4072244befeb9effa9629e70bbdb955b36513bf0757ebbb98f2e1e82db"),
    2000: ("snapshot-v1", "50c4a7f4c0caba794363d21703aa09d1cdd6bda1fd39f784a7425d16719f7f4b"),
    2001: ("batch4-v1", "62d57e9ce5af53922449ccd152f523bdb703a5be2216e70819414a373b0d7d94"),
    2002: ("issue-105-v1", "4df5091b79d4940433bb349650a6dc03f5d92d76a9c1930fc93603d6dbd53965"),
}
BOX = (
    "min", "poss", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb",
    "ast", "tov", "stl", "blk", "pf", "pfd", "pts", "plus_minus",
)  # fmt: skip
TRACK = (
    "trk_seconds", "trk_speed", "trk_distance", "trk_rebound_chances_offensive",
    "trk_rebound_chances_defensive", "trk_touches", "trk_secondary_assists",
    "trk_free_throw_assists", "trk_passes", "trk_contested_field_goals_made",
    "trk_contested_field_goals_attempted", "trk_uncontested_field_goals_made",
    "trk_uncontested_field_goals_attempted", "trk_defended_at_rim_field_goals_made",
    "trk_defended_at_rim_field_goals_attempted",
)  # fmt: skip
#: season totals only; the per-game mirror has no hustle rows, so these are lagged a season
HUSTLE = (
    "min", "contested_shots_2_pt", "contested_shots_3_pt", "deflections", "charges_drawn",
    "screen_assists", "off_loose_balls_recovered", "def_loose_balls_recovered",
    "off_boxouts", "def_boxouts",
)  # fmt: skip
HUSTLE_SEASONS = range(2015, LAST_SEASON + 1)
#: matchup counts; ``partial_possessions`` is their exposure. The files' ``*_pp`` columns are
#: denominators, not rates. ``switches`` and ``help_*`` are zero throughout and are not read.
MATCHUP = (
    "partial_possessions", "usage_weighted", "usage_pp", "two_fga", "two_fgm", "three_fga",
    "three_fgm", "assists", "fouls", "fta", "tov", "guard_pp", "forward_pp", "center_pp",
)  # fmt: skip


def season_of_game(game_id: str) -> int:
    """Start year from the ID: ``0022100001`` is 2021-22."""
    year = int(game_id[3:5])
    return 1900 + year if year >= 46 else 2000 + year


@dataclass(frozen=True)
class Possessions:
    """One row per possession in date order, with its lineup segments."""

    day: IntArray
    season: IntArray
    playoff: BoolArray
    game: IntArray
    context: FloatArray  # ``CONTEXT`` columns, known before the possession
    y: FloatArray  # points per 100
    y_luck: FloatArray  # the panel's as-of shooter-expected response
    offense_team: IntArray
    defense_team: IntArray
    start: IntArray  # segments of possession i are start[i]:start[i + 1]
    share: FloatArray
    offense: IntArray  # segment x 5, index into ``players``
    defense: IntArray
    players: IntArray
    teams: int
    row: IntArray  # position in the panel's season files, laid end to end

    def rows(self, first_day: int, stop_day: int) -> tuple[int, int]:
        lo, hi = np.searchsorted(self.day, [first_day, stop_day], side="left")
        return int(lo), int(hi)


def load_possessions(panel: Path) -> Possessions:
    manifest = panel / "manifest.json"
    _verify_sha256(manifest, PANEL_CACHE_MANIFEST_SHA256)
    seasons = json.loads(manifest.read_text(encoding="utf-8"))["seasons"]
    names = {
        "day": "known_ord", "game": "game_code", "context": "context", "y": "y_pp100",
        "y_luck": "y_luck_pp100", "ot": "offense_team", "dt": "defense_team",
    }  # fmt: skip
    parts: dict[str, list[Any]] = {
        k: [] for k in (*names, "season", "playoff", "seg", "share", "off", "def")
    }
    offset = 0
    for year in range(FIRST_PANEL_SEASON, LAST_SEASON + 1):
        entry = seasons[str(year)]
        path = panel / str(entry["file"])
        _verify_sha256(path, str(entry["sha256"]))
        with np.load(path, allow_pickle=False) as z:
            n = z["y_pp100"].size
            for key, column in names.items():
                parts[key].append(z[column])
            parts["season"].append(np.full(n, year))
            parts["playoff"].append(~z["regular"].astype(bool))
            parts["seg"].append(z["seg_possession"] + offset)
            parts["share"].append(z["seg_share"])
            parts["off"].append(z["seg_offense"])
            parts["def"].append(z["seg_defense"])
            offset += n
    data = {k: np.concatenate(v) for k, v in parts.items()}
    order = np.argsort(data["day"], kind="stable")
    rank = np.empty(order.size, dtype=np.int64)
    rank[order] = np.arange(order.size)
    owner = rank[data["seg"]]
    by_owner = np.argsort(owner, kind="stable")
    n_segments = by_owner.size
    players, index = np.unique(np.r_[data["off"], data["def"]], return_inverse=True)
    index = index.reshape(-1, 5)
    teams, team = np.unique(np.r_[data["ot"], data["dt"]], return_inverse=True)
    return Possessions(
        day=data["day"][order].astype(np.int64),
        season=data["season"][order].astype(np.int64),
        playoff=data["playoff"][order],
        game=data["game"][order].astype(np.int64),
        context=data["context"][order].astype(np.float64),
        y=data["y"][order].astype(np.float64),
        y_luck=data["y_luck"][order].astype(np.float64),
        offense_team=team[: order.size][order],
        defense_team=team[order.size :][order],
        start=np.searchsorted(owner[by_owner], np.arange(order.size + 1)),
        share=data["share"][by_owner].astype(np.float64),
        offense=index[:n_segments][by_owner],
        defense=index[n_segments:][by_owner],
        players=players.astype(np.int64),
        teams=teams.size,
        row=order.astype(np.int64),
    )


def season_over(season: int) -> int:
    """First day a finished season's totals may be read: 1 August, or 1 November 2020 for
    2019-20, whose finals ended on 11 October."""
    return date(season + 1, 11 if season == 2019 else 8, 1).toordinal()


def calendar_origins(poss: Possessions, seasons: Sequence[int], step: int) -> list[tuple[int, int]]:
    """(season, day) every ``step`` calendar days, for blocks that hold a possession.

    The blocks ``[day, day + step)`` cover each season's rows exactly once.
    """
    out = []
    for season in seasons:
        days = poss.day[poss.season == season]
        block = np.unique((days - days.min()) // step)
        out += [(season, int(days.min() + step * b)) for b in block]
    return out


def one_season(poss: Possessions, season: int) -> tuple[Possessions, IntArray]:
    """One season's rows with only its players, and their columns in the full panel."""
    lo, hi = np.searchsorted(poss.season, [season, season + 1])
    a, b = int(poss.start[lo]), int(poss.start[hi])
    keep, index = np.unique(np.r_[poss.offense[a:b], poss.defense[a:b]], return_inverse=True)
    index = index.reshape(-1, 5)
    rows = {
        name: getattr(poss, name)[lo:hi]
        for name in ("day", "season", "playoff", "game", "context", "y", "y_luck",
                     "offense_team", "defense_team", "row")
    }  # fmt: skip
    small = Possessions(
        **rows,
        start=poss.start[lo : hi + 1] - a,
        share=poss.share[a:b],
        offense=index[: b - a],
        defense=index[b - a :],
        players=poss.players[keep],
        teams=poss.teams,
    )
    return small, keep.astype(np.int64)


@dataclass(frozen=True)
class GameRows:
    """Player-game values in date order; ``player`` indexes ``Players.ids``."""

    player: IntArray
    season: IntArray
    day: IntArray
    playoff: BoolArray
    game: IntArray
    team: IntArray
    values: FloatArray
    names: tuple[str, ...]

    def column(self, name: str) -> FloatArray:
        return np.asarray(self.values[:, self.names.index(name)])


def _ordinal(value: Any) -> int:
    day = value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
    return day.toordinal()


def _sorted(
    rows: Sequence[Sequence[Any]], index: dict[int, int], names: tuple[str, ...]
) -> GameRows:
    """Rows are (game_id, player_id, team_id, date, values...); NBA games only."""
    kept = [r for r in rows if str(r[0])[:3] in ("002", "004", "005") and int(r[1]) in index]
    kept.sort(key=lambda r: (_ordinal(r[3]), str(r[0]), int(r[1])))
    return GameRows(
        np.array([index[int(r[1])] for r in kept], dtype=np.int64),
        np.array([season_of_game(str(r[0])) for r in kept], dtype=np.int64),
        np.array([_ordinal(r[3]) for r in kept], dtype=np.int64),
        np.array([str(r[0])[:3] != "002" for r in kept]),
        np.array([int(r[0]) for r in kept], dtype=np.int64),
        np.array([int(r[2]) for r in kept], dtype=np.int64),
        np.array([[float(v or 0) for v in r[4:]] for r in kept], dtype=np.float64),
        names,
    )


class Players:
    """Every player source, indexed by one player axis (``ids``)."""

    def __init__(self, data: Path, poss: Possessions) -> None:
        import duckdb

        self.root = data
        self.hashes: dict[str, str] = {}
        with duckdb.connect() as db:

            def query(sql: str, *paths: Path) -> list[Any]:
                return db.execute(sql, [str(p) for p in paths]).fetchall()

            box: list[Any] = []
            for year in range(FIRST_BOX_SEASON, LAST_SEASON + 1):
                path = self._box_path(data, year)
                box += query(
                    f"SELECT game_id, player_id, team_id, game_date, {', '.join(BOX)} "  # noqa: S608
                    "FROM read_parquet(?) WHERE min > 0",
                    path,
                )
            self.draft: dict[int, tuple[int, int]] = {}
            for year, digest in DRAFT_SHA256.items():
                path = data / f"raw/nba-draft-2026-12-07/draft_{year}.parquet"
                _verify_sha256(path, digest)
                for pid, season, pick in query(
                    "SELECT person_id, season, overall_pick FROM read_parquet(?) "
                    "WHERE person_id IS NOT NULL AND overall_pick IS NOT NULL",
                    path,
                ):
                    self.draft[int(pid)] = (int(season), int(pick))
            ids = {int(r[1]) for r in box} | set(poss.players.tolist()) | set(self.draft)
            self.ids = np.array(sorted(ids), dtype=np.int64)
            self.index = {int(p): i for i, p in enumerate(self.ids)}
            self.box = _sorted(box, self.index, BOX)
            #: panel player column -> player axis
            self.of_panel = np.array([self.index[int(p)] for p in poss.players], dtype=np.int64)

            _verify_sha256(data / PLAYER_AGE_REL, PLAYER_AGE_SHA256)
            self.birth = np.full(self.ids.size, np.nan)
            for pid, born in query(
                "SELECT player_id, birth_date FROM read_parquet(?) WHERE birth_date IS NOT NULL",
                data / PLAYER_AGE_REL,
            ):
                if int(pid) in self.index:
                    self.birth[self.index[int(pid)]] = _ordinal(born)

            #: inches from the earliest roster that lists it (NaN if none does), and the start
            #: year of that roster; read through ``height_at``
            self.height = np.full(self.ids.size, np.nan)
            self.height_season = np.full(self.ids.size, 9999)
            for path in sorted((data / ROSTERS).glob("rosters_*.parquet")):
                for pid, text in query(
                    "SELECT player_id, height FROM read_parquet(?) WHERE player_id IS NOT NULL",
                    self._record(path),
                ):
                    at, feet = self.index.get(int(pid)), str(text or "").strip().split("-")
                    if at is not None and len(feet) == 2 and np.isnan(self.height[at]):
                        self.height[at] = 12 * int(feet[0]) + int(feet[1])
                        self.height_season[at] = int(path.stem.split("_")[1]) - 1

            path = self._record(data / TRACKING)
            self.track = _sorted(
                query(
                    f"SELECT game_id, person_id, team_id, game_date, {', '.join(TRACK)} "  # noqa: S608
                    "FROM read_parquet(?)",
                    path,
                ),
                self.index,
                TRACK,
            )
            matchups: list[Any] = []
            for year, relative in MATCHUPS_PATHS.items():
                _verify_sha256(data / relative, MATCHUPS_SHA256[year])
                matchups += query(
                    f"SELECT game_id, player_id, team_id, game_date, {', '.join(MATCHUP)} "  # noqa: S608
                    "FROM read_parquet(?) WHERE partial_possessions > 0",
                    data / relative,
                )
            self.matchup = _sorted(matchups, self.index, MATCHUP)
            self.started = {
                (int(g), int(p))
                for g, p in query(
                    "SELECT game_id, player_id FROM read_parquet(?) WHERE started",
                    self._record(data / APPEARANCES),
                )
            }
            #: (game, player) the coach left on the bench
            self.benched = {
                (int(g), int(p))
                for g, p in query(
                    "SELECT game_id, player_id FROM read_parquet(?) WHERE status = 'dnp_cd'",
                    data / APPEARANCES,
                )
            }
            #: (player, start year) -> ``HUSTLE`` regular-season totals
            self.hustle: dict[tuple[int, int], FloatArray] = {}
            for year in HUSTLE_SEASONS:
                name = f"leaguehustlestatsplayer_regular-season_totals_{year + 1}.parquet"
                path = data / "raw/m12-sdv" / name
                for pid, *values in query(
                    f"SELECT player_id, {', '.join(HUSTLE)} FROM read_parquet(?)",  # noqa: S608
                    self._record(path),
                ):
                    self.hustle[int(pid), year] = np.array([float(v or 0) for v in values])
            _verify_sha256(data / PRE_NBA_REL, PRE_NBA_SHA256)
            #: player -> (season_end, [o_poss, pts, orb, drb, ast, stl, blk, tov, fgm, fga,
            #: tpm, tpa, ftm, fta]) of the last college season
            self.ncaa: dict[int, tuple[int, FloatArray]] = {}
            for pid, end, *values in query(
                "SELECT player_id, ncaa_season_end, o_poss, pts, orb, drb, ast, stl, blk, tov, "
                "fgm, fga, tpm, tpa, ftm, fta FROM read_parquet(?) ORDER BY ncaa_season_end",
                data / PRE_NBA_REL,
            ):
                self.ncaa[int(pid)] = (int(end), np.array([float(v or 0) for v in values]))
            _verify_sha256(data / SYNERGY_REL, SYNERGY_SHA256)
            cursor = db.execute("SELECT * FROM read_parquet(?)", [str(data / SYNERGY_REL)])
            columns = [c[0] for c in cursor.description]
            #: (player, season_end) -> play-type record
            self.synergy: dict[tuple[int, int], dict[str, float]] = {}
            for row in cursor.fetchall():
                record = dict(zip(columns, row, strict=True))
                key = int(record["player_id"]), int(record["season_end"])
                self.synergy[key] = {k: float(v or 0) for k, v in record.items()}
            self.splits: dict[tuple[int, int], dict[str, FloatArray]] = {}
            for relative, dimension in ((DRIBBLE, "dribbles"), (DEFENDER, "close_def")):
                for pid, end, name, *shots in query(
                    "SELECT player_id, season_end, range_value, sum(fga), "  # noqa: S608
                    "sum(fgm + 0.5 * fg3m) FROM read_parquet(?) "
                    f"WHERE dimension = '{dimension}' AND season_type ILIKE 'regular%' "
                    "GROUP BY ALL",
                    self._record(data / relative),
                ):
                    self.splits.setdefault((int(pid), int(end)), {})[str(name)] = np.array(
                        [float(v or 0) for v in shots]
                    )

    def _record(self, path: Path) -> Path:
        _verify_sha256(path, INPUTS[path.name])
        self.hashes[path.name] = INPUTS[path.name]
        return path

    def _box_path(self, data: Path, year: int) -> Path:
        directory = data / "raw" / f"{year}-{(year + 1) % 100:02d}"
        snapshot, digest = BOX_PINS[year][:2] if year in BOX_PINS else EARLY_BOX_PINS[year]
        path = directory / snapshot / "player_game_logs.parquet"
        _verify_sha256(path, digest)
        return path

    def height_at(self, season: Any) -> FloatArray:
        """Inches listed on a roster of ``season`` (one year, or one per player) or earlier."""
        return np.where(self.height_season <= season, self.height, np.nan)

    def age(self, day: int) -> FloatArray:
        """Years at ``day``; unknown births are NaN."""
        return np.asarray((day - self.birth) / 365.25)
