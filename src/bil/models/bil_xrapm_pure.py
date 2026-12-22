"""BIL xRAPM-Pure's second rating: a weekly possession Kalman filter with its own box prior (#859).

Protocol: docs/research/m12-xrapm-pure-protocol.md. It takes the place of the outside
``sdv_current_impact`` ratings in v10. Everything here comes from this project's possession
panel and box scores. Nothing dated on or after a week's Monday reaches that week's box prior,
and nothing dated on or after a snapshot's cutoff reaches that snapshot.

A player's offense or defense is ``shrink * box prior + state``. The box prior is a ridge fit of
possession results on box statistics, refitted each week. The filter tracks the states of all
players and teams together, with their full covariance.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import chain, groupby
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray
from scipy import sparse  # type: ignore[import-untyped]
from scipy.linalg import solve_triangular  # type: ignore[import-untyped]
from scipy.linalg.blas import dsyrk  # type: ignore[import-untyped]

from bil.evaluation.sub13_shotquality import PANEL_CACHE_MANIFEST_SHA256, _verify_sha256
from bil.models import sub13_xrapm as xr

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

FIRST_BOX_SEASON = 1996
FIRST_PRIOR_SEASON = 2003  # the box prior starts learning from possessions
FIRST_FILTER_SEASON = 2005
CONTEXT = 9  # intercept and the panel's eight game-state columns
TEAMS = 30
FIRST_TEAM_ID = 1610612737
FIXED = CONTEXT + 2 * TEAMS  # states ahead of the players

EARLY_LOGS: dict[int, tuple[str, str]] = {
    1996: ("issue-491-v1", "72f975032294693a75c75319ed664765e591010038b64cfc300f6ad02f91054f"),
    1997: ("issue-491-v1", "bffc2f5c0e5da60028b23455d8c69dc466062d338b95b4c07390763f8a7bb1a6"),
    1998: ("issue-491-v1", "265856517815fc03e8d8e22f7358ec636b73acab10030afc56217f8b7145be37"),
    1999: ("issue-491-v1", "dfb4fd4072244befeb9effa9629e70bbdb955b36513bf0757ebbb98f2e1e82db"),
    2000: ("issue-491-v1", "50c4a7f4c0caba794363d21703aa09d1cdd6bda1fd39f784a7425d16719f7f4b"),
    2001: ("batch4-v1", "62d57e9ce5af53922449ccd152f523bdb703a5be2216e70819414a373b0d7d94"),
    2002: ("issue-105-v1", "4df5091b79d4940433bb349650a6dc03f5d92d76a9c1930fc93603d6dbd53965"),
    2003: ("batch4-v1", "7a460750008ca8f7be62634f43572ab9c8cf8101f2b24451827b4fb1da9652b0"),
    2004: ("issue-97-v1", "83662facc36fef3525acbc1b17096658d764a67a88aafb48947d044419d9db79"),
    2005: ("issue-97-v1", "315c603c625f5a2b6123a48ac32605442dc3ae2ad3c92266310f9c080a9eacad"),
    2006: ("issue-97-v1", "bf594dbe485a0ee29e529199e46316ab85f96ce1644c638bd423262f43d43b4b"),
    2007: ("issue-97-v1", "dc2f4393e6342f822649e37c06ecfd469c1e7df3369146d4ded4bc1e8b95b022"),
    2008: ("issue-111-v1", "89b6f3175fd3949f47cc630ef92c5483911b17461bc5edf3f3e9a92c9dd27b3e"),
    2009: ("issue-111-v1", "2fa6eb61cf0c46a5f80e565cece0a240d3de31a50b1fcd1734a1743f22a3ade1"),
    2010: ("issue-90-v1", "4bdfd03b37236c054a7282c2e9fa5685e8df4368abb69645657c39ede897416d"),
    2011: ("issue-111-v1", "e4e5effe3a2eaa16327b7f3bfd373c70934b52d4f477386f0b38cf5155d53734"),
    2012: ("issue-98-v1", "aac022ae62eb7413d84d5be2766834ac2b71b14207eec01d4e57226db98b5401"),
    2013: ("issue-98-v1", "988bfdf665893ea87aa7d72af02373255ae9af1b414870bda799ba5d539b9673"),
}


@dataclass(frozen=True)
class Settings:
    """Variances in squared points per 100 possessions, chosen on 2008-09 to 2017-18 possessions."""

    noise: float = 10550.0  # one possession
    entry_offense: float = 0.608
    entry_defense: float = 2.18
    entry_team: float = 0.153
    season_offense: float = 0.098  # added each off-season
    season_defense: float = 0.156
    season_team: float = 0.424
    day_offense: float = 2.0e-4
    day_defense: float = 1.76e-4
    day_team: float = 4.65e-4
    trade_offense: float = 0.0067  # added when a player appears for a new team
    trade_defense: float = 0.020
    keep_player: float = 0.913  # share of a state kept over the off-season
    keep_team: float = 0.452
    shrink: float = 0.936  # weight on the box prior
    forget_days: int = 450
    ridge_offense: float = 15_000.0  # box prior
    ridge_defense: float = 35_000.0


SETTINGS = Settings()


def monday(day: Any) -> Any:
    """Ordinal of the Monday starting ``day``'s week."""
    return day - (day - 1) % 7


def daily(day: Any) -> Any:
    """The step for daily updating (#862): each day stands alone."""
    return day


# --- Box statistics ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class BoxLogs:
    player: IntArray
    day: IntArray
    values: FloatArray  # one row per appearance, columns as in ``_COLUMNS``


_COLUMNS = (
    "poss min pts ast tov stl blk oreb dreb pf fga fg3a fta fg2a fg2m fg3m ftm plus_minus "
    "usage assists games pie net on_off"
).split()
_C = {name: i for i, name in enumerate(_COLUMNS)}


def log_path(season: int) -> tuple[str, str]:
    if season in EARLY_LOGS:
        folder, digest = EARLY_LOGS[season]
        label = f"{season}-{str(season + 1)[-2:]}"
        return f"raw/{label}/{folder}/player_game_logs.parquet", digest
    return xr.PLAYER_LOG_PATHS[season], xr.PLAYER_LOG_SHA256[season]


def load_box_logs(data_root: Path, last_season: int) -> BoxLogs:
    """Regular-season and playoff player box scores from 1996-97 on."""
    query = """
        WITH g AS (
            SELECT CAST(game_id AS BIGINT) gid, CAST(player_id AS BIGINT) pid,
                   CAST(team_id AS BIGINT) tid, CAST(game_date AS DATE) AS played, *
            FROM read_parquet(?)
            WHERE min > 0 AND substr(lpad(CAST(game_id AS VARCHAR), 10, '0'), 1, 3)
                  IN ('002', '004')
        ), score AS (SELECT gid, tid, sum(pts) pts FROM g GROUP BY ALL),
        margin AS (
            SELECT a.gid, a.tid, a.pts - b.pts AS m
            FROM score a JOIN score b ON a.gid = b.gid AND a.tid <> b.tid
        )
        SELECT g.pid, date_diff('day', DATE '1970-01-01', g.played) AS day, g.poss, g.min, g.pts,
               g.ast, g.tov, g.stl, g.blk, g.oreb, g.dreb, g.pf, g.fga, g.fg3a, g.fta, g.fgm,
               g.fg3m, g.ftm, g.plus_minus, g.usg_pct, g.ast_pct, g.pie, g.e_net_rating, m.m
        FROM g LEFT JOIN margin m ON g.gid = m.gid AND g.tid = m.tid
        ORDER BY g.played, g.gid, g.pid
    """
    parts: list[dict[str, FloatArray]] = []
    with duckdb.connect() as db:
        for season in range(FIRST_BOX_SEASON, last_season + 1):
            relative, digest = log_path(season)
            path = data_root / relative
            _verify_sha256(path, digest, relative)
            got = db.execute(query, [str(path)]).fetchnumpy()
            parts.append(
                {
                    k: np.ma.filled(np.ma.asarray(v).astype(np.float64), np.nan)
                    for k, v in got.items()
                }
            )
    raw = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    epoch = 719163  # ordinal of 1970-01-01
    return BoxLogs(raw["pid"].astype(np.int64), raw["day"].astype(np.int64) + epoch, _values(raw))


def _values(raw: Mapping[str, FloatArray]) -> FloatArray:
    def have(name: str, missing: float = 0.0) -> FloatArray:
        return np.where(np.isnan(raw[name]), missing, raw[name])

    minutes = have("min")
    poss = np.where(have("poss") < 1, np.maximum(minutes * 2.05, 1), have("poss"))
    columns = {
        "poss": poss,
        "min": minutes,
        **{k: have(k) for k in "pts ast tov stl blk oreb dreb pf fga fg3a fta".split()},
        "fg2a": np.maximum(0, have("fga") - have("fg3a")),
        "fg2m": np.maximum(0, have("fgm") - have("fg3m")),
        "fg3m": have("fg3m"),
        "ftm": have("ftm"),
        "plus_minus": have("plus_minus"),
        "usage": have("usg_pct", 0.2) * poss,
        "assists": have("ast_pct", 0.1) * poss,
        "games": np.ones(poss.size),
        "pie": have("pie", 0.08) * poss,
        "net": have("e_net_rating") * poss,
        "on_off": have("plus_minus") - have("m") * minutes / 48,
    }
    return np.column_stack([columns[name] for name in _COLUMNS])


def _rates(total: FloatArray, scale: float, seen: NDArray[np.bool_]) -> list[FloatArray]:
    """28 shrunken rates against the league's, from decayed totals."""
    t = {name: total[:, i] for name, i in _C.items()}
    poss = t["poss"]
    league = seen & (poss > 150 * scale)

    def rate(
        top: str, pad: float, times: float = 100.0, under: FloatArray | None = None
    ) -> FloatArray:
        base = poss if under is None else under
        mean = t[top][league].sum() * times / max(base[league].sum(), 1e-9)
        out: FloatArray = (t[top] * times + pad * scale * mean) / (base + pad * scale) - mean
        return out

    shots = t["fga"] + 0.44 * t["fta"]
    mean = t["pts"][league].sum() / max(2 * shots[league].sum(), 1e-9)
    shooting = (t["pts"] + 500 * scale * mean) / (2 * shots + 500 * scale) - mean
    minutes = (t["min"] + 96 * scale) / (t["games"] + 8 * scale) - 20
    out = [
        rate("pts", 350) / 10,
        rate("ast", 300) / 5,
        rate("tov", 300) / 3,
        rate("stl", 450) / 2,
        rate("blk", 450) / 2,
        rate("oreb", 350) / 3,
        rate("dreb", 300) / 5,
        rate("pf", 350) / 3,
        rate("fga", 300) / 10,
        rate("fg3a", 250) / 5,
        rate("fta", 300) / 5,
        rate("plus_minus", 600) / 10,
        rate("usage", 250, 1.0) * 5,
        rate("assists", 250, 1.0) * 5,
        shooting * 10,
        rate("fg3m", 250, 1.0, t["fg3a"]) * 5,
        rate("ftm", 120, 1.0, t["fta"]) * 5,
        rate("fg2m", 250, 1.0, t["fg2a"]) * 5,
        minutes / 10,
        rate("pie", 350, 10.0),
        rate("net", 600, 1.0) / 10,
        rate("on_off", 600) / 10,
    ]
    pairs = ((0, 14), (12, 13), (1, 4), (3, 5), (6, 1), (12, 14))
    return out + [out[a] * out[b] for a, b in pairs]


_TRENDS = (0, 1, 2, 9, 11, 12, 14, 18, 19, 21)  # recent form minus long form
LIVES = (450.0, 110.0)  # half-lives in days, long and recent
FEATURES = 1 + 28 + len(_TRENDS) + 5


def box_features(
    logs: BoxLogs,
    players: IntArray,
    weeks: Sequence[tuple[int, int]],
    birth: Mapping[int, int],
    draft: Mapping[int, tuple[int, int]],
) -> dict[int, NDArray[np.float32]]:
    """Every player's features on each ``(season, Monday)``, from strictly earlier days."""
    return {week: x for _, week, x in stream_box_features(logs, players, weeks, birth, draft)}


def stream_box_features(
    logs: BoxLogs,
    players: IntArray,
    weeks: Sequence[tuple[int, int]],
    birth: Mapping[int, int],
    draft: Mapping[int, tuple[int, int]],
) -> Iterator[tuple[int, int, NDArray[np.float32]]]:
    """``box_features`` one date at a time, for the thousands of dates in a daily build."""
    if (np.diff(logs.day) < 0).any():
        raise ValueError("box logs are not in date order")
    who = np.searchsorted(players, logs.player)
    if not np.array_equal(players[who], logs.player):
        raise ValueError("a box log names a player missing from the index")
    day, values = logs.day, logs.values
    n = players.size
    born = np.array([birth.get(p, 0) for p in players.tolist()])
    drafted = np.array([draft[p][0] if p in draft else 9999 for p in players.tolist()])
    pick = np.array([draft[p][1] if p in draft else 0 for p in players.tolist()])
    totals = [np.zeros((n, values.shape[1])) for _ in LIVES]
    career = np.zeros(n)
    at, used = int(day[0]), 0
    for season, week in sorted(weeks, key=lambda w: w[1]):
        end = int(np.searchsorted(day, week))  # strictly earlier days
        for total, life in zip(totals, LIVES, strict=True):
            total *= 2.0 ** (-(week - at) / life)
            age = 2.0 ** (-(week - day[used:end]) / life)
            np.add.at(total, who[used:end], values[used:end] * age[:, None])
        career += np.bincount(who[used:end], values[used:end, 0], n)
        at, used = week, end
        seen = career > 0
        long, recent = _rates(totals[0], 1.0, seen), _rates(totals[1], 0.5, seen)
        years = np.where(born > 0, (week - born) / 365.25, 25.5)
        age_term = np.clip(years - 26, -8, 12) / 5
        rookie = 1 / (1 + career / 2500)
        x: NDArray[np.float32] = np.column_stack(
            [
                np.ones(n),
                *long,
                *(recent[i] - long[i] for i in _TRENDS),
                age_term,
                age_term**2 - 1,
                np.log1p(career / 1000) - 1.5,
                np.where(drafted <= season + 1, np.exp(-pick / 14) * rookie, 0.0),
                rookie,
            ]
        ).astype(np.float32)
        yield season, week, x


# --- Possessions ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Block:
    """One week of regular-season or playoff possessions, reduced to sums."""

    season: int
    week: int  # Monday
    last_day: int
    players: IntArray  # positions in the player index
    gram: FloatArray  # context | team offense | team defense | offense | defense
    moment: FloatArray  # against half actual, half luck-adjusted points, or against given targets
    team_of: dict[int, int]  # position -> team last played for
    regular: bool = True
    noise: float | None = None  # one possession's variance, if not the setting's


def panel_seasons(panel: Path, last_season: int) -> tuple[IntArray, dict[int, dict[str, Any]]]:
    """Digest-checked panel arrays and every player in them."""
    manifest_path = panel / "manifest.json"
    _verify_sha256(manifest_path, PANEL_CACHE_MANIFEST_SHA256, "panel manifest")
    entries = json.loads(manifest_path.read_text())["seasons"]
    seasons = {}
    ids: set[int] = set()
    for season in range(FIRST_PRIOR_SEASON, last_season + 1):
        path = panel / entries[str(season)]["file"]
        _verify_sha256(path, entries[str(season)]["sha256"], path.name)
        with np.load(path, allow_pickle=False) as z:
            seasons[season] = {k: z[k] for k in _PANEL}
        for side in ("seg_offense", "seg_defense"):
            ids.update(np.unique(seasons[season][side]).tolist())
    return np.array(sorted(ids - {0}), dtype=np.int64), seasons


_PANEL = (
    "known_ord context regular y_pp100 y_luck_pp100 offense_team defense_team "
    "seg_possession seg_share seg_offense seg_defense game_code possession_seq"
).split()


def season_blocks(
    season: int,
    z: Mapping[str, Any],
    players: IntArray,
    step: Callable[[Any], Any] = monday,
    targets: FloatArray | None = None,
    weight: FloatArray | None = None,
) -> list[Block]:
    """Sums for each ``step`` of days, a week unless told otherwise.

    Possessions count equally unless given a ``weight``. ``targets`` has one column per target and
    takes the place of the half-and-half points.
    """
    day = z["known_ord"].astype(np.int64)  # the game's own date
    size = day.size
    y = 0.5 * z["y_pp100"].astype(np.float64) + 0.5 * z["y_luck_pp100"].astype(np.float64)
    if targets is not None:
        y = targets
    teams = [z[k].astype(np.int64) - FIRST_TEAM_ID for k in ("offense_team", "defense_team")]
    if min(t.min() for t in teams) < 0 or max(t.max() for t in teams) >= TEAMS:
        raise ValueError(f"unknown team in {season}")
    segment = z["seg_possession"]
    share = z["seg_share"].astype(np.float64)
    every = np.arange(size)
    fixed = sparse.csr_matrix(
        (
            np.r_[np.ones(size), z["context"].astype(np.float64).ravel(), np.repeat([1.0, -1.0], size)],
            (
                np.r_[every, np.repeat(every, CONTEXT - 1), every, every],
                np.r_[
                    np.zeros(size, dtype=np.int64),
                    np.tile(np.arange(1, CONTEXT), size),
                    CONTEXT + teams[0],
                    CONTEXT + TEAMS + teams[1],
                ],
            ),
        ),
        shape=(size, FIXED),
    )  # fmt: skip
    sides = []
    for key, sign in (("seg_offense", 1.0), ("seg_defense", -1.0)):
        ids = z[key]
        on = ids > 0
        rows = np.broadcast_to(segment[:, None], ids.shape)[on]
        weights = sign * np.broadcast_to(share[:, None], ids.shape)[on]
        columns = np.searchsorted(players, ids[on])
        sides.append(sparse.csr_matrix((weights, (rows, columns)), shape=(size, players.size)))
    regular = z["regular"].astype(bool)
    week = step(day)
    out = []
    for start in np.unique(week).tolist():
        for kind in (True, False):
            rows = np.flatnonzero((week == start) & (regular == kind))
            if not rows.size:
                continue
            offense, defense = (s[rows] for s in sides)
            present = np.unique(np.r_[offense.indices, defense.indices]).astype(np.int64)
            x = sparse.hstack([fixed[rows], offense[:, present], defense[:, present]]).tocsr()
            weighted = x if weight is None else x.multiply(weight[rows][:, None]).tocsr()
            chosen = np.zeros(size, dtype=bool)
            chosen[rows] = True
            mine = np.flatnonzero(chosen[segment])
            # Both sides, in game order, so a player seen only on defense still counts as moved.
            who = np.hstack([z["seg_offense"][mine], z["seg_defense"][mine]])
            whose = np.repeat(np.column_stack([t[segment[mine]] for t in teams]), 5, axis=1)
            pairs = zip(who.ravel().tolist(), whose.ravel().tolist(), strict=True)
            last = {p: t for p, t in pairs if p > 0}
            at = np.searchsorted(players, np.array(list(last), dtype=np.int64))
            out.append(
                Block(
                    season,
                    int(start),
                    int(day[rows].max()),
                    present,
                    (weighted.T @ x).toarray(),
                    np.asarray(weighted.T @ y[rows]).reshape(-1, *y.shape[1:]),
                    dict(zip(at.tolist(), last.values(), strict=True)),
                    kind,
                )
            )
    return out


# --- Box prior --------------------------------------------------------------------------------------


def _without_intercept(gram: FloatArray, moment: FloatArray) -> tuple[FloatArray, FloatArray]:
    """Give each season its own free intercept by projecting it out."""
    if gram[0, 0] <= 0:
        return gram[1:, 1:], moment[1:]
    lean = gram[1:, 0] / gram[0, 0]
    return gram[1:, 1:] - np.outer(lean, gram[0, 1:]), moment[1:] - np.multiply.outer(
        lean, moment[0]
    )


def _solve(matrix: FloatArray, right: FloatArray) -> FloatArray:
    lower = np.linalg.cholesky(matrix)
    out: FloatArray = solve_triangular(lower.T, solve_triangular(lower, right, lower=True))
    return out


Prior = dict[int, tuple[FloatArray, FloatArray]]


def box_prior(
    blocks: Sequence[Block],
    features: Mapping[int, NDArray[np.float32]],
    weeks: Sequence[tuple[int, int]],
    s: Settings = SETTINGS,
) -> Prior:
    """Each week's offense and defense for every player, fitted to strictly earlier weeks."""
    ordered = sorted(weeks, key=lambda w: w[1])
    return stream_box_prior(blocks, ((y, w, features[w]) for y, w in ordered), s)


def stream_box_prior(
    blocks: Sequence[Block],
    features: Iterable[tuple[int, int, NDArray[np.float32]]],
    s: Settings = SETTINGS,
) -> Prior:
    """``box_prior`` from features that arrive in date order."""
    features = iter(features)
    first = next(features)
    k = first[2].shape[1]
    size = CONTEXT + 2 * k
    penalty = np.r_[
        np.full(CONTEXT - 1, 10.0), np.full(k, s.ridge_offense), np.full(k, s.ridge_defense)
    ]
    penalty[[CONTEXT - 1, CONTEXT - 1 + k]] = 1e6  # the constant feature
    by_week = {w: list(b) for w, b in groupby(sorted(blocks, key=_order), key=lambda b: b.week)}
    shape = blocks[0].moment.shape[1:]  # empty for one target
    done = np.zeros((size - 1, size - 1)), np.zeros((size - 1, *shape))
    gram, moment = np.zeros((size, size)), np.zeros((size, *shape))
    current = None
    out: Prior = {}
    for season, week, table in chain([first], features):
        if season != current:
            part = _without_intercept(gram, moment)
            done = done[0] + part[0], done[1] + part[1]
            gram, moment = np.zeros((size, size)), np.zeros((size, *shape))
            current = season
        x = table.astype(np.float64)
        part = _without_intercept(gram, moment)
        beta = _solve(done[0] + part[0] + np.diag(penalty), done[1] + part[1])[CONTEXT - 1 :]
        out[week] = x @ beta[:k], x @ beta[k:]
        for b in by_week.get(week, []):
            f = x[b.players]
            m = b.players.size
            to = np.zeros((CONTEXT + 2 * m, size))
            to[:CONTEXT, :CONTEXT] = np.eye(CONTEXT)
            to[CONTEXT : CONTEXT + m, CONTEXT : CONTEXT + k] = f
            to[CONTEXT + m :, CONTEXT + k :] = f
            keep = np.r_[np.arange(CONTEXT), np.arange(FIXED, FIXED + 2 * m)]
            gram += to.T @ (b.gram[np.ix_(keep, keep)] @ to)
            moment += to.T @ b.moment[keep]
    return out


def _order(b: Block) -> tuple[int, int]:
    return b.week, b.last_day


# --- Filter -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Snapshot:
    """Ratings known before ``cutoff``. Offense and defense average zero over ``players``."""

    cutoff: int
    evidence_day: int  # latest possession used
    players: IntArray  # NBA ids, sorted
    offense: FloatArray
    defense: FloatArray
    team_offense: FloatArray  # in NBA team id order
    team_defense: FloatArray
    # Each player's variance of offense, of defense, and their covariance.
    spread: FloatArray = field(default_factory=lambda: np.zeros((0, 3)))


@dataclass
class _State:
    players: IntArray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    mean: FloatArray = field(default_factory=lambda: np.zeros(FIXED))
    cov: FloatArray = field(default_factory=lambda: np.zeros((FIXED, FIXED)))


def _new_season(state: _State, week: int, last_seen: IntArray, s: Settings) -> _State:
    k = state.players.size
    stay = np.flatnonzero(week - last_seen[state.players] <= s.forget_days)
    keep = np.r_[np.arange(FIXED), FIXED + stay, FIXED + k + stay]
    m = stay.size
    fade = np.r_[
        0.0, np.ones(CONTEXT - 1), np.full(2 * TEAMS, s.keep_team), np.full(2 * m, s.keep_player)
    ]
    added = np.r_[
        25.0, np.ones(CONTEXT - 1), np.full(2 * TEAMS, s.season_team),
        np.full(m, s.season_offense), np.full(m, s.season_defense),
    ]  # fmt: skip
    mean = state.mean[keep] * np.r_[1.0, fade[1:]]  # the league average carries over
    cov = state.cov[np.ix_(keep, keep)] * fade[:, None] * fade
    cov[np.diag_indices_from(cov)] += added
    return _State(state.players[stay], mean, cov)


def _drift(state: _State, days: int, s: Settings) -> None:
    k = state.players.size
    added = np.r_[
        0.05, np.zeros(CONTEXT - 1), np.full(2 * TEAMS, s.day_team * days),
        np.full(k, s.day_offense * days), np.full(k, s.day_defense * days),
    ]  # fmt: skip
    state.cov[np.diag_indices_from(state.cov)] += added


def _enter(state: _State, present: IntArray, s: Settings) -> _State:
    new = np.setdiff1d(present, state.players)
    if not new.size:
        return state
    k, m = state.players.size, new.size
    old = np.r_[np.arange(FIXED + k), np.arange(FIXED + k + m, FIXED + 2 * k + m)]
    mean = np.zeros(FIXED + 2 * (k + m))
    mean[old] = state.mean
    cov = np.zeros((mean.size, mean.size))
    cov[np.ix_(old, old)] = state.cov
    for start, variance in ((FIXED + k, s.entry_offense), (FIXED + 2 * k + m, s.entry_defense)):
        at = np.arange(start, start + m)
        cov[at, at] = variance
    return _State(np.r_[state.players, new], mean, cov)


def _absorb(state: _State, b: Block, prior: tuple[FloatArray, FloatArray], s: Settings) -> None:
    """Exact Gaussian update from one block's sums."""
    where = np.full(prior[0].size, -1)
    where[state.players] = np.arange(state.players.size)
    at = where[b.players]
    k, m = state.players.size, b.players.size
    cols = np.r_[np.arange(FIXED), FIXED + at, FIXED + k + at]
    now = state.mean[cols].copy()
    now[FIXED : FIXED + m] += prior[0][b.players]
    now[FIXED + m :] += prior[1][b.players]
    noise = s.noise if b.noise is None else b.noise
    slope = (b.moment - b.gram @ now) / noise
    part = state.cov[:, cols]
    root = np.linalg.cholesky(part[cols] + 1e-9 * np.eye(cols.size))
    inner = root.T @ (b.gram @ root) / noise
    inner[np.diag_indices_from(inner)] += 1.0
    lower = np.linalg.cholesky(inner)
    u = solve_triangular(root, part.T, lower=True, check_finite=False)
    v = solve_triangular(lower, u, lower=True, check_finite=False)
    z = solve_triangular(lower, root.T @ slope, lower=True, check_finite=False)
    state.mean = state.mean + v.T @ z
    cov = dsyrk(-1.0, u, beta=1.0, c=np.asfortranarray(state.cov), trans=1, lower=1)
    cov = np.tril(dsyrk(1.0, v, beta=1.0, c=cov, trans=1, lower=1))
    state.cov = cov + np.tril(cov, -1).T


def filter_ratings(
    blocks: Sequence[Block],
    prior: Mapping[int, tuple[FloatArray, FloatArray]],
    players: IntArray,
    cutoffs: Iterable[tuple[int, int]],
    s: Settings = SETTINGS,
    step: Callable[[Any], Any] = monday,
) -> dict[int, Snapshot]:
    """Ratings before each ``(season, cutoff day)``.

    A week's possessions (or a day's, if ``step`` is ``daily``) are absorbed together. A cutoff inside a week therefore gets nothing
    from that week, whichever day its first game falls on.
    """
    wanted: dict[int, list[int]] = {}
    season_of = {}
    for season, cutoff in cutoffs:
        wanted.setdefault(step(cutoff), []).append(cutoff)
        season_of[step(cutoff)] = season
    by_week: dict[int, list[Block]] = {}
    for b in sorted(blocks, key=_order):
        if b.season >= FIRST_FILTER_SEASON:
            by_week.setdefault(b.week, []).append(b)
            season_of[b.week] = b.season
    state = _State()
    state.cov = np.diag(np.r_[1e4, np.full(CONTEXT - 1, 100.0), np.full(2 * TEAMS, s.entry_team)])
    last_seen = np.zeros(players.size, dtype=np.int64)
    team = np.full(players.size, -1)
    previous: int | None = None
    current: int | None = None
    evidence = 0
    out = {}
    for week in sorted(season_of):
        season = season_of[week]
        if current is not None and season != current:
            state = _new_season(state, week, last_seen, s)
        elif previous is not None:
            _drift(state, week - previous, s)
        previous, current = week, season
        o, d = (s.shrink * p for p in prior[week])
        for cutoff in wanted.get(week, []):
            if evidence >= cutoff:
                raise ValueError("a snapshot would include its own or later days")
            out[cutoff] = _snapshot(state, players, (o, d), cutoff, evidence)
        for b in by_week.get(week, []):
            state = _enter(state, b.players, s)
            k = state.players.size
            for i, p in enumerate(state.players.tolist()):
                t = b.team_of.get(p)
                if t is None:
                    continue
                if team[p] >= 0 and team[p] != t:
                    state.cov[FIXED + i, FIXED + i] += s.trade_offense
                    state.cov[FIXED + k + i, FIXED + k + i] += s.trade_defense
                team[p] = t
            last_seen[b.players] = b.last_day
            _absorb(state, b, (o, d), s)
            evidence = max(evidence, b.last_day)
    return out


def _snapshot(
    state: _State, players: IntArray, prior: tuple[FloatArray, FloatArray], cutoff: int, seen: int
) -> Snapshot:
    if not state.players.size:
        raise ValueError("no possessions before the first cutoff")
    k = state.players.size
    order = np.argsort(state.players)
    at = state.players[order]
    offense = prior[0][at] + state.mean[FIXED : FIXED + k][order]
    defense = prior[1][at] + state.mean[FIXED + k :][order]
    teams = state.mean[CONTEXT:FIXED]
    o, d = FIXED + order, FIXED + k + order
    return Snapshot(
        cutoff,
        seen,
        players[at],
        offense - offense.mean(),
        defense - defense.mean(),
        teams[:TEAMS].copy(),
        teams[TEAMS:].copy(),
        np.column_stack([state.cov[o, o], state.cov[d, d], state.cov[o, d]]),
    )


def build_ratings(
    data_root: Path,
    panel: Path,
    cutoffs: Sequence[tuple[int, int]],
    last_season: int,
    step: Callable[[Any], Any] = monday,
) -> dict[int, Snapshot]:
    """The whole path from pinned files to ratings, refreshed every ``step``."""
    listed, seasons = panel_seasons(panel, last_season)
    logs = load_box_logs(data_root, last_season)
    players = np.union1d(listed, logs.player)
    blocks = [
        b for year in sorted(seasons) for b in season_blocks(year, seasons.pop(year), players, step)
    ]
    weeks = sorted(
        {(b.season, b.week) for b in blocks} | {(year, step(c)) for year, c in cutoffs},
        key=lambda w: w[1],
    )
    if len({w for _, w in weeks}) != len(weeks):
        raise ValueError("one week belongs to two seasons")
    birth, draft, *_ = xr._load_auxiliary_priors(data_root, last_season)
    prior = stream_box_prior(blocks, stream_box_features(logs, players, weeks, birth, draft))
    return filter_ratings(blocks, prior, players, cutoffs, step=step)


# --- Games ------------------------------------------------------------------------------------------

Sides = tuple[float, float, float, float]  # home offense, home defense, away offense, away defense


def project(snapshot: Snapshot, minutes: Mapping[int, float], team_id: int) -> tuple[float, float]:
    """A team's offense and defense on projected minutes. Unrated players sit at the 15th percentile."""
    values = np.column_stack([snapshot.offense, snapshot.defense])
    cold = np.percentile(values, 15, axis=0)
    team = team_id - FIRST_TEAM_ID
    out = np.array([snapshot.team_offense[team], snapshot.team_defense[team]])
    for player, played in minutes.items():
        i = int(np.searchsorted(snapshot.players, player))
        rated = i < snapshot.players.size and snapshot.players[i] == player
        out = out + played / 48.0 * (values[i] if rated else cold)
    return float(out[0]), float(out[1])


def blend(
    xrapm: Mapping[int, Sides], kalman: Mapping[int, Sides], weight: float
) -> dict[int, Sides]:
    """``weight`` on the Kalman side ratings, the rest on xRAPM's."""
    if xrapm.keys() != kalman.keys():
        raise ValueError("the two ratings cover different games")
    out = {}
    for game, a in xrapm.items():
        ho, hd, ao, ad = (
            (1 - weight) * x + weight * y for x, y in zip(a, kalman[game], strict=True)
        )
        out[game] = (ho, hd, ao, ad)
    return out


def side_features(
    sides: Mapping[int, Sides],
) -> tuple[dict[int, float], dict[int, float], dict[int, float]]:
    """v10's three rating features: net, offense minus defense, and offense times opposing defense."""
    net = {g: ho + hd - ao - ad for g, (ho, hd, ao, ad) in sides.items()}
    tilt = {g: (ho - ao) - (hd - ad) for g, (ho, hd, ao, ad) in sides.items()}
    product = {g: (ho * -ad - ao * -hd) / 10.0 for g, (ho, hd, ao, ad) in sides.items()}
    return net, tilt, product
