"""Season PULSE box-score features (specification §3.3, as amended for #359).

One row per regular-season player-season, built from the pinned box logs (``BOX_PINS``) and,
for shot location, the LEBRON roles build's descriptive table (#315). The 50 columns are:

- 14 rates per 100 possessions: pts, ast, tov, stl, blk, oreb, dreb, pf, fta, ftm, fg2a, fg2m,
  fg3a and fg3m. A player's possessions in a game are
  ``minutes / (team minutes / 5) * team possessions``, with team possessions equal to the sum
  of the players' box ``poss`` divided by 5 (handles overtime).
- 5 shot-zone shares: restricted area, paint, mid-range, corner 3 and above-the-break 3. These
  are the roles build's ``*_share`` columns, which pool regular season and playoffs. They are
  NaN where absent.
- usage per 100 possessions ``(fga + 0.44 fta + tov)``, the minutes share of team minutes in
  the games played, and ``log(1 + possessions)``.
- 28 context columns: the minutes-weighted mean of the season rates (first block) of the
  player's teammates and of his opponents in the games he played.

**Original amendments to §3.3, made before any fit.**
- Context uses box-log co-appearance (same game, minutes-weighted) in every season, not
  on-court canonical rows. This keeps canonical and box-only seasons on one definition.
- Usage is per 100 possessions, not per 36 minutes, to match the other rates.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models.lebron.luck import BOX_PINS, _box_paths, _quote, _sha256

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

EPOCH_ORDINAL = 719163  # date(1970, 1, 1).toordinal()
COUNTS = (
    "pts", "ast", "tov", "stl", "blk", "oreb", "dreb", "pf",
    "fta", "ftm", "fg2a", "fg2m", "fg3a", "fg3m",
)  # fmt: skip
ZONES = ("rim_share", "paint_share", "mid_share", "corner3_share", "ab3_share")
VOLUME = ("usage_per_100", "minutes_share", "log_poss")
COLUMNS = (
    *(f"{c}_per_100" for c in COUNTS),
    *ZONES,
    *VOLUME,
    *(f"tm_{c}" for c in COUNTS),
    *(f"op_{c}" for c in COUNTS),
)
assert len(COLUMNS) == 50
ROLES_BUILD = "lebron-roles-v4-aligned"


@dataclass(slots=True)
class Box:
    """Regular-season player-game rows of every pinned season, minutes > 0."""

    season: IntArray
    day: IntArray  # date ordinal
    player: IntArray
    team: NDArray[np.str_]
    game: NDArray[np.str_]
    minutes: FloatArray
    poss: FloatArray  # player possessions (team share of minutes times team possessions)
    team_minutes: FloatArray  # the team's minutes in that game
    counts: FloatArray  # (rows, len(COUNTS))

    def __len__(self) -> int:
        return int(self.day.size)


def load_box(data_root: Path, digests: dict[str, str]) -> Box:
    """Pinned box logs, regular season (game ids ``002…``), minutes > 0, in date order."""
    raw = data_root / "raw"
    parts: list[dict[str, Any]] = []
    with duckdb.connect() as db:
        for year in sorted(BOX_PINS):
            player, _ = _box_paths(raw, year)  # verifies the pinned digest
            digests[str(player)] = BOX_PINS[year][1]
            data = db.execute(
                f"""
                WITH p AS (
                  SELECT player_id::BIGINT AS player, lpad(game_id::VARCHAR, 10, '0') AS game,
                    datediff('day', DATE '1970-01-01', game_date::DATE)::BIGINT AS day,
                    team_id::VARCHAR AS team, min::DOUBLE AS minutes,
                    coalesce(poss, 0)::DOUBLE AS bposs,
                    (2 * (fgm - fg3m) + 3 * fg3m + ftm)::DOUBLE AS pts, ast::DOUBLE AS ast,
                    tov::DOUBLE AS tov, stl::DOUBLE AS stl, blk::DOUBLE AS blk,
                    oreb::DOUBLE AS oreb, dreb::DOUBLE AS dreb, pf::DOUBLE AS pf,
                    fta::DOUBLE AS fta, ftm::DOUBLE AS ftm, (fga - fg3a)::DOUBLE AS fg2a,
                    (fgm - fg3m)::DOUBLE AS fg2m, fg3a::DOUBLE AS fg3a, fg3m::DOUBLE AS fg3m
                  FROM read_parquet({_quote(str(player))})
                  WHERE substr(lpad(game_id::VARCHAR, 10, '0'), 1, 3) = '002'
                    AND coalesce(min, 0) > 0
                )
                SELECT *, sum(minutes) OVER w AS team_minutes,
                  sum(bposs) OVER w / 5.0 AS team_poss
                FROM p WINDOW w AS (PARTITION BY game, team)
                ORDER BY day, game, team, player
                """
            ).fetchnumpy()
            data["year"] = np.full(len(data["player"]), year)
            parts.append(data)
    cat = {k: np.concatenate([np.asarray(p[k]) for p in parts]) for k in parts[0]}
    minutes = cat["minutes"].astype(np.float64)
    team_minutes = cat["team_minutes"].astype(np.float64)
    poss = minutes / (team_minutes / 5.0) * cat["team_poss"].astype(np.float64)
    return Box(
        season=cat["year"].astype(np.int64),
        day=cat["day"].astype(np.int64) + EPOCH_ORDINAL,
        player=cat["player"].astype(np.int64),
        team=np.asarray(cat["team"]).astype(str),
        game=np.asarray(cat["game"]).astype(str),
        minutes=minutes,
        poss=poss,
        team_minutes=team_minutes,
        counts=np.column_stack([cat[c] for c in COUNTS]).astype(np.float64),
    )


def calendar(box: Box) -> dict[int, tuple[int, int]]:
    """(opener, last regular-season date) ordinals per season from the box logs."""
    out: dict[int, tuple[int, int]] = {}
    for season in np.unique(box.season):
        days = box.day[box.season == season]
        out[int(season)] = (int(days.min()), int(days.max()))
    return out


def load_zones(data_root: Path, digests: dict[str, str]) -> dict[tuple[int, int], FloatArray]:
    """(season, player) -> the five zone shares from the roles build's descriptive table."""
    path = data_root / "processed" / ROLES_BUILD / "descriptive.parquet"
    digests[str(path)] = _sha256(path)
    cols = ", ".join(ZONES)
    with duckdb.connect() as db:
        rows = db.execute(
            f"SELECT season_start_year, player_id, {cols} FROM read_parquet({_quote(str(path))})"
        ).fetchall()
    return {
        (int(r[0]), int(r[1])): np.array([np.nan if v is None else float(v) for v in r[2:]])
        for r in rows
    }


@dataclass(frozen=True, slots=True)
class SeasonFeatures:
    """Feature rows of one season: players, minutes, possessions and the (n, 50) matrix."""

    season: int
    players: IntArray
    minutes: FloatArray
    poss: FloatArray
    x: FloatArray


def _group_sum(keys: NDArray[Any], values: FloatArray) -> tuple[IntArray, FloatArray]:
    """Index of each row's group and the per-group column sums."""
    _, inverse = np.unique(keys, return_inverse=True)
    inverse = inverse.astype(np.int64)
    groups = int(np.max(inverse)) + 1 if inverse.size else 0
    if values.ndim == 1:
        return inverse, np.bincount(inverse, values, minlength=groups)
    out = np.column_stack(
        [np.bincount(inverse, values[:, j], minlength=groups) for j in range(values.shape[1])]
    )
    return inverse, out


def season_features(
    box: Box, season: int, zones: Mapping[tuple[int, int], FloatArray]
) -> SeasonFeatures:
    """The §3.3 feature matrix of every player with regular-season minutes in ``season``."""
    m = box.season == season
    player, minutes, poss = box.player[m], box.minutes[m], box.poss[m]
    counts, team_minutes = box.counts[m], box.team_minutes[m]
    game, team = box.game[m], box.team[m]
    ids, pidx = np.unique(player, return_inverse=True)
    pidx = pidx.astype(np.int64)
    n = ids.size
    p_min = np.bincount(pidx, minutes, minlength=n)
    p_poss = np.bincount(pidx, poss, minlength=n)
    p_counts = np.column_stack([np.bincount(pidx, counts[:, j], minlength=n) for j in range(14)])
    safe = np.where(p_poss > 0, p_poss, np.nan)
    rates = 100.0 * p_counts / safe[:, None]
    fga = p_counts[:, COUNTS.index("fg2a")] + p_counts[:, COUNTS.index("fg3a")]
    usage = 100.0 * (fga + 0.44 * p_counts[:, COUNTS.index("fta")] + p_counts[:, 2]) / safe
    share = p_min / np.bincount(pidx, team_minutes, minlength=n)
    log_poss = np.log1p(p_poss)
    zone = np.vstack([zones.get((season, int(i)), np.full(5, np.nan)) for i in ids])

    # Context: minutes-weighted season rates of teammates and opponents in each game played.
    r = np.nan_to_num(rates[pidx])
    weighted = minutes[:, None] * r
    tg_key = np.char.add(game, team)
    tg_idx, tg_sum = _group_sum(tg_key, weighted)
    _, tg_min = _group_sum(tg_key, minutes)
    mates = tg_sum[tg_idx] - weighted
    mates_min = tg_min[tg_idx] - minutes
    tm_ctx = np.where(mates_min[:, None] > 0, mates / np.maximum(mates_min, 1e-9)[:, None], np.nan)
    g_idx, g_sum = _group_sum(game, weighted)
    _, g_min = _group_sum(game, minutes)
    opp_sum = g_sum[g_idx] - tg_sum[tg_idx]
    opp_min = g_min[g_idx] - tg_min[tg_idx]
    op_ctx = np.where(opp_min[:, None] > 0, opp_sum / np.maximum(opp_min, 1e-9)[:, None], np.nan)

    def _player_mean(ctx: FloatArray) -> FloatArray:
        ok = np.isfinite(ctx).all(axis=1)
        w = np.where(ok, minutes, 0.0)
        num = np.column_stack(
            [np.bincount(pidx, w * np.nan_to_num(ctx[:, j]), minlength=n) for j in range(14)]
        )
        den = np.bincount(pidx, w, minlength=n)
        return num / np.where(den > 0, den, np.nan)[:, None]

    x = np.column_stack(
        [
            rates,
            zone,
            usage,
            share,
            log_poss,
            _player_mean(tm_ctx),
            _player_mean(op_ctx),
        ]
    )
    return SeasonFeatures(season, ids.astype(np.int64), p_min, p_poss, x)


#: Columns centered on the season's league mean (#475): all but minutes share and log possessions.
CENTERED = np.array([c not in ("minutes_share", "log_poss") for c in COLUMNS])


def league_means(x: FloatArray, weight: FloatArray) -> FloatArray:
    """Weighted mean of each column over rows with a finite value (NaN where none)."""
    ok = np.isfinite(x) & (weight[:, None] > 0)
    w = np.where(ok, weight[:, None], 0.0)
    den = w.sum(axis=0)
    num = np.sum(w * np.where(ok, x, 0.0), axis=0)
    out: FloatArray = np.where(den > 0, num / np.where(den > 0, den, 1.0), np.nan)
    return out


def center_columns(x: FloatArray, weight: FloatArray) -> FloatArray:
    """Subtract the possession-weighted league mean from every ``CENTERED`` column (§3.3)."""
    mean = league_means(x, weight)
    out = x.copy()
    out[:, CENTERED] -= mean[CENTERED][None, :]
    return out


def season_centered(f: SeasonFeatures) -> SeasonFeatures:
    """The season's features centered on its own possession-weighted league means (#475)."""
    return SeasonFeatures(f.season, f.players, f.minutes, f.poss, center_columns(f.x, f.poss))


def first_seasons(box: Box) -> dict[int, int]:
    """Each player's first season with regular-season minutes in the pinned box logs."""
    order = np.lexsort((box.season, box.player))
    player, season = box.player[order], box.season[order]
    first = np.r_[True, player[1:] != player[:-1]]
    return {int(p): int(s) for p, s in zip(player[first], season[first], strict=True)}
