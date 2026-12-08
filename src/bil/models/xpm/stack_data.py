"""Input layer of the xPM stack build (#354): games, projected minutes, cutoff tables, snapshots.

Loads only data that exists before it is used: team logs (margins, home flag, B2B), the dated
parents' R, M60, P and B90 tables, and the #352 possession rows (for centering weights and
the ``stack-poss`` comparator). Expected minutes come from ``team_outcomes.project_minutes``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models.lebron.luck import BOX_PINS, _box_paths, _quote, _sha256
from bil.models.team_outcomes import BoxIndex, project_minutes
from bil.models.xpm.features import BoxTable
from bil.models.xpm.forecast import Snapshot, center, centering_weights
from bil.models.xpm.rapm import XpmRows
from bil.models.xpm.stack import DEV_END

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

OFFICIAL_PREFIXES = ("002", "004", "005", "006")  # B2B counts any official game (spec §3.8)
RATE_LEAGUE_MIN_POSS = 5000.0  # Original: about five game nights of pooled player possessions
WEEK = 7

# Arm -> (RAPM arm for R and M60, prior variant for P and B90).
SOURCES: dict[str, tuple[str, str]] = {
    "xpm": ("xpm", "demo"),
    "w2-0": ("w2-0", "demo"),
    "w2-50": ("w2-50", "demo"),
    "raw": ("raw", "demo"),
    "ctx-base": ("ctx-base", "demo"),
    "prior-box": ("xpm", "box"),
}


# --- Games ----------------------------------------------------------------------------------


@dataclass
class Games:
    """Regular-season games with a single home team, sorted by (day, game id)."""

    season: IntArray
    day: IntArray  # ordinal
    game: NDArray[np.str_]
    home: NDArray[np.str_]
    away: NDArray[np.str_]
    margin: FloatArray  # home minus away
    npos: FloatArray  # mean of the two teams' possessions (canonical rows, else box log)
    npos_box: FloatArray
    b2b_home: IntArray
    b2b_away: IntArray
    neutral: NDArray[np.bool_]  # canonical rows code the game neutral-site (h = 0)
    neutral_skipped: int = 0

    def __len__(self) -> int:
        return int(self.day.size)


def load_games(
    data_root: Path,
    digests: dict[str, str],
    canonical_npos: Mapping[str, float] | None = None,
    neutral_games: Iterable[str] = (),
) -> Games:
    """Team logs of every pinned season. Margins are read for every season, but tuning code
    refuses games dated 2023-07-01 or later (``stack_fit``)."""
    raw = data_root / "raw"
    paths: list[str] = []
    for year in sorted(BOX_PINS):
        _, team = _box_paths(raw, year)
        paths.append(str(team))
        digests[str(team)] = BOX_PINS[year][2]
    files = "[" + ", ".join(_quote(p) for p in paths) + "]"
    rows = (
        duckdb.connect()
        .execute(
            f"""
        SELECT lpad(game_id::VARCHAR, 10, '0') AS game, team_id::VARCHAR AS team,
               datediff('day', DATE '1970-01-01', game_date::DATE)::BIGINT AS day,
               home, pts, coalesce(poss, 0) AS poss, season
        FROM read_parquet({files})
        ORDER BY 3, 1, 2
        """
        )
        .fetchall()
    )
    epoch = date(1970, 1, 1).toordinal()
    played: set[tuple[str, int]] = set()
    pairs: dict[str, list[tuple[Any, ...]]] = {}
    for game, team, day, home, pts, poss, season in rows:
        if game[:3] in OFFICIAL_PREFIXES:
            played.add((team, day))
        if game[:3] == "002":
            pairs.setdefault(game, []).append((team, day, home, pts, poss, season))
    neutral_set = set(neutral_games)
    out: dict[str, list[Any]] = {
        k: [] for k in Games.__dataclass_fields__ if k != "neutral_skipped"
    }
    skipped = 0
    for game, pair in pairs.items():
        if len(pair) != 2 or pair[0][1] != pair[1][1] or any(r[3] is None for r in pair):
            skipped += 1
            continue
        flags = [r[2] for r in pair]
        if None in flags or flags[0] == flags[1]:
            skipped += 1
            continue
        h = 0 if flags[0] else 1
        home, away = pair[h], pair[1 - h]
        day = int(home[1])
        out["season"].append(int(home[5]) - 1)  # logs carry the end year; pins use the start year
        out["day"].append(day + epoch)
        out["game"].append(game)
        out["home"].append(home[0])
        out["away"].append(away[0])
        out["margin"].append(float(home[3] - away[3]))
        box_poss = (float(home[4]) + float(away[4])) / 2.0
        out["npos_box"].append(box_poss)
        npos = None if canonical_npos is None else canonical_npos.get(game)
        out["npos"].append(box_poss if npos is None else float(npos))
        out["b2b_home"].append(int((home[0], day - 1) in played))
        out["b2b_away"].append(int((away[0], day - 1) in played))
        out["neutral"].append(game in neutral_set)
    order = np.lexsort((np.asarray(out["game"]), np.asarray(out["day"])))
    arrays: dict[str, Any] = {}
    for k, v in out.items():
        a = np.asarray(v)
        arrays[k] = a[order]
    return Games(
        season=arrays["season"].astype(np.int64),
        day=arrays["day"].astype(np.int64),
        game=arrays["game"].astype(str),
        home=arrays["home"].astype(str),
        away=arrays["away"].astype(str),
        margin=arrays["margin"].astype(np.float64),
        npos=arrays["npos"].astype(np.float64),
        npos_box=arrays["npos_box"].astype(np.float64),
        b2b_home=arrays["b2b_home"].astype(np.int64),
        b2b_away=arrays["b2b_away"].astype(np.int64),
        neutral=arrays["neutral"].astype(bool),
        neutral_skipped=skipped,
    )


def canonical_possession_counts(possessions_dir: Path, digests: dict[str, str]) -> dict[str, float]:
    """Mean of the two teams' canonical possession rows per game (spec §3.6's Npos)."""
    manifest = json.loads((possessions_dir / "manifest.json").read_bytes())
    out: dict[str, float] = {}
    db = duckdb.connect()
    for entry in manifest["seasons"]:
        table = possessions_dir / entry["output"]
        digest = _sha256(table)
        if digest != entry["output_sha256"]:
            raise ValueError(f"{table} does not match its manifest digest")
        digests[str(table)] = digest
        for game, count in db.execute(
            f"SELECT game_id, count(*) FROM read_parquet({_quote(str(table))}) GROUP BY 1"
        ).fetchall():
            out[str(game)] = count / 2.0
    return out


def neutral_site_games(possessions_dir: Path) -> set[str]:
    """Games whose canonical possession rows all carry ``offense_home == 0``: the neutral-site
    coding M11's context sign uses (+1 home offense, -1 away, 0 neutral). Seasons without
    canonical rows cannot be checked and have none."""
    manifest = json.loads((possessions_dir / "manifest.json").read_bytes())
    out: set[str] = set()
    db = duckdb.connect()
    for entry in manifest["seasons"]:
        table = possessions_dir / entry["output"]
        for (game,) in db.execute(
            f"SELECT game_id FROM read_parquet({_quote(str(table))}) "
            "GROUP BY 1 HAVING max(abs(offense_home)) = 0"
        ).fetchall():
            out.add(str(game))
    return out


# --- Projected minutes ----------------------------------------------------------------------


def build_box_index(box: BoxTable) -> BoxIndex:
    """#39's ``BoxIndex`` from the pinned player logs (positive-minute lines of 002 and 004)."""
    index = BoxIndex()
    games: dict[tuple[int, str], set[tuple[date, str]]] = {}
    minutes: dict[tuple[str, str], dict[int, float]] = {}
    lines: dict[int, list[tuple[date, str]]] = {}
    epoch_days = box.day
    for i in range(len(box)):
        day = date.fromordinal(int(epoch_days[i]))
        team, game, player = str(box.team[i]), str(box.game[i]), int(box.player[i])
        games.setdefault((int(box.season[i]), team), set()).add((day, game))
        minutes.setdefault((game, team), {})[player] = float(box.values[i, 0])
        lines.setdefault(player, []).append((day, team))
    index.team_games = {k: sorted(v) for k, v in games.items()}
    index.minutes = minutes
    for player, values in lines.items():
        values.sort()
        index.player_days[player] = [d for d, _ in values]
        index.player_teams[player] = [t for _, t in values]
    return index


@dataclass
class Projections:
    """Memoized #39 projected minutes per (season, team, day): ids and minutes (sum 240)."""

    index: BoxIndex
    cache: dict[tuple[int, str, int], tuple[IntArray, FloatArray]] = field(default_factory=dict)

    def get(self, season: int, team: str, day: int) -> tuple[IntArray, FloatArray]:
        key = (season, team, day)
        hit = self.cache.get(key)
        if hit is None:
            proj = project_minutes(self.index, season, team, date.fromordinal(day))
            ids = np.fromiter(proj.minutes.keys(), dtype=np.int64, count=len(proj.minutes))
            mins = np.fromiter(proj.minutes.values(), dtype=np.float64, count=len(proj.minutes))
            order = np.argsort(ids)
            hit = (ids[order], mins[order])
            self.cache[key] = hit
        return hit


# --- Cutoff tables --------------------------------------------------------------------------


@dataclass
class CutoffTable:
    """Rows grouped by cutoff (ordinal) and sorted by player inside each cutoff."""

    cutoffs: IntArray
    bounds: IntArray
    player: IntArray
    values: FloatArray  # (rows, k)

    @classmethod
    def build(cls, cutoff: IntArray, player: IntArray, values: FloatArray) -> CutoffTable:
        order = np.lexsort((player, cutoff))
        cutoff, player, values = cutoff[order], player[order], values[order]
        uniq, start = np.unique(cutoff, return_index=True)
        return cls(uniq, np.r_[start, len(cutoff)], player, values)

    def at(self, cutoff: int) -> tuple[IntArray, FloatArray] | None:
        i = int(np.searchsorted(self.cutoffs, cutoff))
        if i >= len(self.cutoffs) or self.cutoffs[i] != cutoff:
            return None
        return self.player[self.bounds[i] : self.bounds[i + 1]], self.values[
            self.bounds[i] : self.bounds[i + 1]
        ]

    def latest(self, cutoff: int) -> tuple[int, IntArray, FloatArray] | None:
        i = int(np.searchsorted(self.cutoffs, cutoff, side="right")) - 1
        if i < 0:
            return None
        sl = slice(self.bounds[i], self.bounds[i + 1])
        return int(self.cutoffs[i]), self.player[sl], self.values[sl]


def by_season(table: Mapping[str, Any], value_columns: Sequence[str]) -> dict[int, CutoffTable]:
    season = np.asarray(table["season"], dtype=np.int64)
    out: dict[int, CutoffTable] = {}
    values = np.column_stack([np.asarray(table[c], dtype=np.float64) for c in value_columns])
    cutoff = np.asarray(table["cutoff"], dtype=np.int64)
    player = np.asarray(table["player_id"], dtype=np.int64)
    for s in np.unique(season):
        m = season == s
        out[int(s)] = CutoffTable.build(cutoff[m], player[m], values[m])
    return out


def read_columns(path: Path, columns: Sequence[str]) -> dict[str, Any]:
    cols = ", ".join(columns)
    data = duckdb.connect().execute(f"SELECT {cols} FROM read_parquet({_quote(str(path))})")
    return data.fetchnumpy()


# --- Possession counts for centering --------------------------------------------------------


class PossessionCounts:
    """Per-player offensive and defensive possession counts from the #352 rows, by season prefix."""

    def __init__(self, rows: XpmRows) -> None:
        self.pids = np.unique(np.concatenate([rows.offense.ravel(), rows.defense.ravel()]))
        self.off = np.searchsorted(self.pids, rows.offense).astype(np.int32)
        self.dfn = np.searchsorted(self.pids, rows.defense).astype(np.int32)
        self.season = rows.season
        self.day = rows.day
        self.key = rows.season * 10_000_000 + rows.day
        self._whole: dict[int, FloatArray] = {}

    def _count(self, lo: int, hi: int) -> FloatArray:
        n = len(self.pids)
        out = np.zeros((n, 2))
        if hi > lo:
            out[:, 0] = np.bincount(self.off[lo:hi].ravel(), minlength=n)
            out[:, 1] = np.bincount(self.dfn[lo:hi].ravel(), minlength=n)
        return out

    def before(self, season: int, cutoff: int) -> FloatArray:
        """Possessions of ``season`` on days strictly before ``cutoff``."""
        lo = int(np.searchsorted(self.key, season * 10_000_000))
        hi = int(np.searchsorted(self.key, season * 10_000_000 + cutoff))
        return self._count(lo, hi)

    def whole(self, season: int) -> FloatArray:
        if season not in self._whole:
            lo = int(np.searchsorted(self.key, season * 10_000_000))
            hi = int(np.searchsorted(self.key, (season + 1) * 10_000_000))
            self._whole[season] = self._count(lo, hi)
        return self._whole[season]

    def omega(self, ids: IntArray, season: int, cutoff: int) -> FloatArray:
        """(n, 2) centering weights for ``ids`` at ``cutoff`` (spec §3.7)."""
        at = np.minimum(np.searchsorted(self.pids, ids), len(self.pids) - 1)
        present = self.pids[at] == ids
        cur = np.where(present[:, None], self.before(season, cutoff)[at], 0.0)
        prev = np.where(present[:, None], self.whole(season - 1)[at], 0.0)
        return centering_weights(cur, prev)


# --- Snapshots ------------------------------------------------------------------------------


def _align(ids: IntArray, source: IntArray, values: FloatArray) -> FloatArray:
    """Values of ``source`` rows placed on ``ids`` (zeros where absent)."""
    out = np.zeros((len(ids), values.shape[1]))
    if len(source) == 0 or len(ids) == 0:
        return out
    at = np.minimum(np.searchsorted(source, ids), len(source) - 1)
    hit = source[at] == ids
    out[hit] = values[at[hit]]
    return out


@dataclass
class ArmTables:
    """One arm's dated tables: R and M60 per season, rolling P and B90, and season-ahead P."""

    r: dict[int, CutoffTable]
    m60: dict[int, CutoffTable]
    roll: dict[int, CutoffTable]  # columns p_off, p_def, b90_off, b90_def
    ahead: dict[int, tuple[IntArray, FloatArray, IntArray]]  # ids, (n,2) P, as_of_day


def inseason_snapshot(
    arm: ArmTables, season: int, cutoff: int, omega: Callable[[IntArray, int, int], FloatArray]
) -> Snapshot | None:
    """P, R, B90, M60 at ``cutoff`` for the rolling universe, centered per side."""
    rolling = arm.roll.get(season)
    entry = rolling.at(cutoff) if rolling is not None else None
    if entry is None:
        return None
    ids, vals = entry
    comps = np.zeros((len(ids), 4, 2))
    comps[:, 0, :] = vals[:, 0:2]
    comps[:, 2, :] = vals[:, 2:4]
    r = arm.r[season].latest(cutoff) if season in arm.r else None
    if r is not None:
        comps[:, 1, :] = _align(ids, r[1], r[2])
    m = arm.m60[season].at(cutoff) if season in arm.m60 else None
    if m is not None:
        comps[:, 3, :] = _align(ids, m[0], m[1])
    comps = center(comps, omega(ids, season, cutoff))
    return Snapshot(cutoff, ids, comps, np.zeros(len(ids), dtype=np.int64))


def ahead_snapshot(
    arm: ArmTables,
    season: int,
    omega: Callable[[IntArray, int, int], FloatArray],
    cutoff: int | None = None,
) -> Snapshot | None:
    """P (rows dated by ``as_of_day``) and R at the opener, centered at ``cutoff`` (default the
    opener) with that cutoff's possession weights (spec §3.7, per cutoff).

    Rookies enter at their debut date, with zero weight (they have no earlier possessions)."""
    if season not in arm.ahead or season not in arm.r:
        return None
    ids, p, as_of = arm.ahead[season]
    opener = int(arm.r[season].cutoffs[0])
    r = arm.r[season].latest(opener)
    comps = np.zeros((len(ids), 2, 2))
    comps[:, 0, :] = p
    if r is not None:
        comps[:, 1, :] = _align(ids, r[1], r[2])
    comps = center(comps, omega(ids, season, opener if cutoff is None else cutoff))
    return Snapshot(opener if cutoff is None else cutoff, ids, comps, as_of)


def load_arm_tables(
    rapm_dir: Path,
    rolling_dir: Path,
    prior_dir: Path,
    rapm_arm: str,
    variant: str,
    cache: dict[str, Any],
) -> ArmTables:
    """Read an arm's tables once; ``cache`` shares the prior and rolling files across arms."""
    r = cache.setdefault(
        f"r_{rapm_arm}",
        by_season(
            read_columns(
                rapm_dir / f"r_{rapm_arm}.parquet",
                ("season", "cutoff", "player_id", "offense", "defense"),
            ),
            ("offense", "defense"),
        ),
    )
    m60 = cache.setdefault(
        f"m60_{rapm_arm}",
        by_season(
            read_columns(
                rolling_dir / f"m60_{rapm_arm}.parquet",
                ("season", "cutoff", "player_id", "offense", "defense"),
            ),
            ("offense", "defense"),
        ),
    )
    tag = "" if variant == "demo" else "box_"
    roll = cache.setdefault(
        f"roll_{variant}",
        by_season(
            read_columns(
                rolling_dir / "box_rolling.parquet",
                (
                    "season",
                    "cutoff",
                    "player_id",
                    f"{tag}p_off",
                    f"{tag}p_def",
                    f"{tag}b90_off",
                    f"{tag}b90_def",
                ),
            ),
            (f"{tag}p_off", f"{tag}p_def", f"{tag}b90_off", f"{tag}b90_def"),
        ),
    )
    ahead = cache.setdefault(f"ahead_{variant}", _ahead_rows(prior_dir, tag))
    return ArmTables(r, m60, roll, ahead)


def _ahead_rows(prior_dir: Path, tag: str) -> dict[int, tuple[IntArray, FloatArray, IntArray]]:
    data = read_columns(
        prior_dir / "prior_ahead.parquet",
        ("season", "player_id", f"{tag}p_off", f"{tag}p_def", "as_of_day"),
    )
    season = np.asarray(data["season"], dtype=np.int64)
    out: dict[int, tuple[IntArray, FloatArray, IntArray]] = {}
    for s in np.unique(season):
        m = season == s
        ids = np.asarray(data["player_id"], dtype=np.int64)[m]
        order = np.argsort(ids)
        p = np.column_stack([data[f"{tag}p_off"][m], data[f"{tag}p_def"][m]])[order]
        out[int(s)] = (ids[order], p.astype(np.float64), np.asarray(data["as_of_day"])[m][order])
    return out


def rating_cutoff(cutoffs: IntArray, day: int) -> int | None:
    """The latest schedule cutoff on or before ``day`` (a game dated ``day`` is rated at it)."""
    i = int(np.searchsorted(cutoffs, day, side="right")) - 1
    return int(cutoffs[i]) if i >= 0 else None


def weekly_schedule(opener: int, last: int) -> IntArray:
    return np.arange(opener, last + 1, WEEK, dtype=np.int64)


def pre_dev(day: IntArray | int) -> Any:
    return np.asarray(day) < DEV_END.toordinal()


def sha_of(paths: Iterable[Path]) -> dict[str, str]:
    return {str(p): _sha256(p) for p in paths}
