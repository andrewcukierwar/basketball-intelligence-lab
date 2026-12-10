"""Current PULSE rolling three-season box prior (specification §3.5, rewritten at #475).

For every evaluation date d of season s, each player's §3.3 features are computed from his
regular-season box-log games in seasons s-2..s dated strictly before d, each weighted by
w_g = 0.5 ** ((d - date_g) / 365). All weighted sums are kept with a global anchor a0 as
2 ** ((date_g - a0) / 365) * x_g; the factor 2 ** ((a0 - d) / 365) cancels in every ratio and
is applied only where absolute weighted units matter (the possessions floor and the
low-exposure minutes). Per season the sums are prefix sums, and the window is the sum over its
three seasons, so the lower edge moves exactly at season boundaries.

- Box rates, usage and minutes share: ratios of weighted sums over the games played.
- Shot zones: per-game regular-season shot-detail attempts by ``SHOT_ZONE_BASIC``.
- Context: for each game g, c_g is the minutes-weighted mean, over teammates (opponents) in g,
  of their own rolling rates as of date_g; players without a rate are skipped and games without
  any rated teammate (opponent) are dropped from that block. The feature is the w * minutes
  weighted mean of c_g.
- log possessions: log(1 + 82 * sum w poss / max(T, 20)), T the average team's weighted games
  since the opener of max(s - 2, first season).
- Columns are centered as of d on the possession-weighted league mean over window players.

The stacked prior then goes through the dated parent's fold models, is centered (current-season
box possessions before d; previous season's at the opener), blended below 250 weighted minutes
with the parent's centered rookie mean, and centered again.

Evaluation dates: every regular-season game date of the season, plus ``post`` (the day after
the last regular-season date), which serves the season's playoff dates.
"""

from __future__ import annotations

import tarfile
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from bil.models.lebron.luck import BOX_PINS, _sha256
from bil.models.pulse import features as feat
from bil.models.pulse import prior as pr
from bil.models.pulse import season as ss

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

HALF_LIFE = 365.0
POSS_FLOOR = 20.0
ZONE_NAMES = ("Restricted Area", "In The Paint (Non-RA)", "Mid-Range", "Corner 3",
              "Above the Break 3")  # fmt: skip
COMPONENTS = ("ridge", "lgbm", "xgb", "cat")
CURRENT_ARMS: dict[str, dict[str, float]] = {
    "current_pulse": pr.STACK,
    "current-ridge": {"ridge": 1.0},
    "current-lgbm": {"lgbm": 1.0},
    "current-ridge-lgbm": {"ridge": 0.4, "lgbm": 0.2},
}
N_C = len(feat.COUNTS)


# --- Shot detail -------------------------------------------------------------------------------


def _shot_rows(path: Path) -> Iterator[tuple[str, int, str]]:
    import csv
    import io

    with tarfile.open(path, "r:xz") as archive:
        members = [m for m in archive if m.isfile() and m.name.endswith(".csv")]
        if len(members) != 1:
            raise ValueError(f"expected one CSV in {path.name}")
        handle = archive.extractfile(members[0])
        if handle is None:
            raise ValueError(f"unreadable CSV in {path.name}")
        for row in csv.DictReader(io.TextIOWrapper(handle, encoding="utf-8")):
            yield row["GAME_ID"].zfill(10), int(row["PLAYER_ID"]), row["SHOT_ZONE_BASIC"]


def load_game_zones(
    data_root: Path, seasons: Sequence[int], digests: dict[str, str]
) -> dict[tuple[str, int], FloatArray]:
    """(game, player) -> [attempts, rim, paint, mid, corner 3, above-the-break 3], regular season."""
    from bil.models.lebron.roles import _archive

    raw = data_root / "raw"
    out: dict[tuple[str, int], FloatArray] = {}
    for year in seasons:
        if year not in BOX_PINS:
            continue
        try:
            path = _archive(raw, year, f"shotdetail_{year}")
        except FileNotFoundError:
            continue
        digests[str(path)] = _sha256(path)
        for game, player, zone in _shot_rows(path):
            if not game.startswith("002"):
                continue
            v = out.get((game, player))
            if v is None:
                v = out[(game, player)] = np.zeros(6)
            v[0] += 1.0
            if zone == "Restricted Area":
                v[1] += 1.0
            elif zone == "In The Paint (Non-RA)":
                v[2] += 1.0
            elif zone == "Mid-Range":
                v[3] += 1.0
            elif zone in ("Left Corner 3", "Right Corner 3"):
                v[4] += 1.0
            elif zone == "Above the Break 3":
                v[5] += 1.0
    return out


# --- Accumulators ----------------------------------------------------------------------------

# Column layout of one accumulator row.
_CNT = slice(0, N_C)
_POSS = N_C
_MIN = N_C + 1
_TMIN = N_C + 2
_ZONE = slice(N_C + 3, N_C + 9)  # attempts, five zones
_TM = slice(N_C + 9, 2 * N_C + 9)
_TM_DEN = 2 * N_C + 9
_OP = slice(2 * N_C + 10, 3 * N_C + 10)
_OP_DEN = 3 * N_C + 10
WIDTH = 3 * N_C + 11


@dataclass(slots=True)
class DatePrior:
    """The prior of every window player on one evaluation date, per arm."""

    day: int  # evaluation date ordinal (``post`` for the playoff prior)
    season: int
    parent: int
    players: IntArray  # sorted
    o: dict[str, FloatArray]
    d: dict[str, FloatArray]
    rookie: dict[str, tuple[float, float]]  # value for a player with no window games
    weighted_minutes: FloatArray
    weights: FloatArray  # centering weights (current-season box possessions, or last season's)

    def lookup(self, arm: str, ids: IntArray) -> tuple[FloatArray, FloatArray]:
        pos = np.minimum(np.searchsorted(self.players, ids), max(self.players.size - 1, 0))
        hit = (self.players.size > 0) & (self.players[pos] == ids)
        ro, rd = self.rookie[arm]
        if self.players.size == 0:
            return np.full(ids.size, ro), np.full(ids.size, rd)
        return (np.where(hit, self.o[arm][pos], ro), np.where(hit, self.d[arm][pos], rd))


@dataclass(frozen=True, slots=True)
class Parents:
    models: Mapping[int, pr.ParentModels]
    rookies: Mapping[int, tuple[float, float]]  # centered rookie means per parent


def _scale(day: int, a0: int) -> float:
    return float(2.0 ** ((day - a0) / HALF_LIFE))


def rolling_priors(
    box: feat.Box,
    zones: Mapping[tuple[str, int], FloatArray],
    parents: Parents,
    seasons: Sequence[int],
    first: Mapping[int, int],
    *,
    arms: Mapping[str, Mapping[str, float]] = CURRENT_ARMS,
) -> dict[int, list[DatePrior]]:
    """Daily as-of priors for every season in ``seasons`` (each needs box logs of s-2..s).

    One DatePrior per calendar day from the season's first to its last regular-season game day,
    off-days included, then one ``post`` entry for the day after the last game."""
    ids, pidx = np.unique(box.player, return_inverse=True)
    pidx = pidx.astype(np.int64)
    n_players = ids.size
    a0 = int(np.min(box.day))
    first_arr = np.array([first[int(p)] for p in ids], dtype=np.int64)
    cal = feat.calendar(box)
    box_seasons = sorted(cal)
    # Per-row anchored weights and zone counts.
    wrow = 2.0 ** ((box.day - a0) / HALF_LIFE)
    zrow = np.vstack([zones.get((g, int(p)), np.zeros(6)) for g, p in
                      zip(box.game.tolist(), box.player.tolist(), strict=True)])  # fmt: skip
    has_zone = np.array([(g, int(p)) in zones for g, p in
                         zip(box.game.tolist(), box.player.tolist(), strict=True)])  # fmt: skip
    # Team-games per day and teams per season.
    tg_key = np.char.add(box.game, box.team)
    teams_per_season = {k: int(np.unique(box.team[box.season == k]).size) for k in box_seasons}

    out: dict[int, list[DatePrior]] = {}
    totals: dict[int, FloatArray] = {}  # completed season -> (players, WIDTH)
    raw_poss: dict[int, FloatArray] = {}  # completed season -> unweighted possessions
    team_w: dict[int, float] = {}  # completed season -> anchored weighted team-games / teams
    needed = sorted(set(seasons))
    for s in box_seasons:
        if s > needed[-1]:
            break
        m = np.flatnonzero(box.season == s)
        acc = np.zeros((n_players, WIDTH))
        poss_now = np.zeros(n_players)
        tw_now = 0.0
        evaluate = s in needed
        n_teams = teams_per_season.get(s - 1, teams_per_season[s])
        days = np.unique(box.day[m])
        win = [k for k in (s - 2, s - 1) if k in totals]
        fixed = sum((totals[k] for k in win), np.zeros((n_players, WIDTH)))
        fixed_tw = np.zeros(n_players)
        for k in win:
            fixed_tw += np.where(first_arr <= k, team_w[k], 0.0)
        prev_poss = raw_poss.get(s - 1, np.zeros(n_players))
        dates: list[DatePrior] = []
        rows_by_day = np.split(m, np.flatnonzero(np.diff(box.day[m])) + 1)
        nxt = int(days[0])  # first calendar day not yet evaluated
        for day, rows in zip(days.tolist(), rows_by_day, strict=True):
            window = fixed + acc
            tw = fixed_tw + np.where(first_arr <= s, tw_now, 0.0)
            rates = _rates(window)
            if evaluate:
                # Every calendar day up to this game day, off-days included: the same games
                # (all before the day), with the recency decay evaluated at the day itself.
                weights = poss_now if poss_now.sum() > 0 else prev_poss
                for e in range(nxt, day + 1):
                    dates.append(_evaluate(e, s, window, tw, rates, weights, ids, parents,
                                           a0, arms))  # fmt: skip
            nxt = day + 1
            # Add this day's games: context first (teammates' rates as of this date), then box.
            _add_day(acc, rows, box, pidx, wrow, zrow, has_zone, rates, tg_key)
            np.add.at(poss_now, pidx[rows], box.poss[rows])
            tw_now += float(np.unique(tg_key[rows]).size) * float(wrow[rows[0]]) / n_teams
        if evaluate:
            window = fixed + acc
            tw = fixed_tw + np.where(first_arr <= s, tw_now, 0.0)
            post = int(np.max(days)) + 1
            dates.append(_evaluate(post, s, window, tw, _rates(window), poss_now, ids, parents,
                                   a0, arms))  # fmt: skip
            out[s] = dates
        totals[s] = acc
        raw_poss[s] = poss_now
        team_w[s] = tw_now
        totals.pop(s - 3, None)
    return out


def _rates(window: FloatArray) -> FloatArray:
    poss = window[:, _POSS]
    safe = np.where(poss > 0, poss, np.nan)
    out: FloatArray = 100.0 * window[:, _CNT] / safe[:, None]
    return out


def _add_day(
    acc: FloatArray, rows: IntArray, box: feat.Box, pidx: IntArray, wrow: FloatArray,
    zrow: FloatArray, has_zone: NDArray[np.bool_], rates: FloatArray, tg_key: NDArray[np.str_],
) -> None:  # fmt: skip
    p = pidx[rows]
    w = wrow[rows]
    minutes = box.minutes[rows]
    r = rates[p]
    ok = np.isfinite(r).all(axis=1)
    wm = np.where(ok, minutes, 0.0)
    num = wm[:, None] * np.where(ok[:, None], r, 0.0)
    tg_idx, tg_num = feat._group_sum(tg_key[rows], num)
    _, tg_den = feat._group_sum(tg_key[rows], wm)
    g_idx, g_num = feat._group_sum(box.game[rows], num)
    _, g_den = feat._group_sum(box.game[rows], wm)
    mates_num = tg_num[tg_idx] - num
    mates_den = tg_den[tg_idx] - wm
    opp_num = g_num[g_idx] - tg_num[tg_idx]
    opp_den = g_den[g_idx] - tg_den[tg_idx]
    wmin = w * minutes
    block = np.zeros((rows.size, WIDTH))
    block[:, _CNT] = w[:, None] * box.counts[rows]
    block[:, _POSS] = w * box.poss[rows]
    block[:, _MIN] = wmin
    block[:, _TMIN] = w * box.team_minutes[rows]
    block[:, _ZONE] = np.where(has_zone[rows][:, None], w[:, None] * zrow[rows], 0.0)
    tm_ok = mates_den > 0
    op_ok = opp_den > 0
    block[:, _TM] = np.where(tm_ok[:, None], wmin[:, None] * mates_num
                             / np.where(tm_ok, mates_den, 1.0)[:, None], 0.0)  # fmt: skip
    block[:, _TM_DEN] = np.where(tm_ok, wmin, 0.0)
    block[:, _OP] = np.where(op_ok[:, None], wmin[:, None] * opp_num
                             / np.where(op_ok, opp_den, 1.0)[:, None], 0.0)  # fmt: skip
    block[:, _OP_DEN] = np.where(op_ok, wmin, 0.0)
    np.add.at(acc, p, block)


def features_at(
    window: FloatArray, tw: FloatArray, rates: FloatArray, day: int, a0: int
) -> tuple[NDArray[np.bool_], FloatArray, FloatArray]:
    """(window players, their 50 centered features, weighted minutes) as of ``day``."""
    keep = window[:, _POSS] > 0
    wnd = window[keep]
    f = 1.0 / _scale(day, a0)  # anchored -> actual weighted units
    poss = wnd[:, _POSS]
    cnt = wnd[:, _CNT]
    fga = cnt[:, feat.COUNTS.index("fg2a")] + cnt[:, feat.COUNTS.index("fg3a")]
    usage = 100.0 * (fga + 0.44 * cnt[:, feat.COUNTS.index("fta")] + cnt[:, 2]) / poss
    share = wnd[:, _MIN] / wnd[:, _TMIN]
    log_poss = np.log1p(82.0 * poss * f / np.maximum(tw[keep] * f, POSS_FLOOR))
    att = wnd[:, N_C + 3]
    zone = np.where(att[:, None] > 0, wnd[:, N_C + 4 : N_C + 9]
                    / np.where(att > 0, att, 1.0)[:, None], np.nan)  # fmt: skip
    tm = np.where(wnd[:, [_TM_DEN]] > 0, wnd[:, _TM] / np.where(wnd[:, [_TM_DEN]] > 0,
                  wnd[:, [_TM_DEN]], 1.0), np.nan)  # fmt: skip
    op = np.where(wnd[:, [_OP_DEN]] > 0, wnd[:, _OP] / np.where(wnd[:, [_OP_DEN]] > 0,
                  wnd[:, [_OP_DEN]], 1.0), np.nan)  # fmt: skip
    x = np.column_stack([rates[keep], zone, usage, share, log_poss, tm, op])
    x = feat.center_columns(x, poss)
    return keep, x, wnd[:, _MIN] * f


def _evaluate(
    day: int, season: int, window: FloatArray, tw: FloatArray, rates: FloatArray,
    weights: FloatArray, ids: IntArray, parents: Parents, a0: int,
    arms: Mapping[str, Mapping[str, float]],
) -> DatePrior:  # fmt: skip
    parent = ss.parent_of(season)
    models = parents.models[parent]
    rookie = parents.rookies[parent]
    keep, x, wmin = features_at(window, tw, rates, day, a0)
    players = ids[keep]
    w = weights[keep]
    comps = predict(models, x, players)
    o_out: dict[str, FloatArray] = {}
    d_out: dict[str, FloatArray] = {}
    rk: dict[str, tuple[float, float]] = {}
    for arm, mix in arms.items():
        vals = []
        for side, r in (("o", rookie[0]), ("d", rookie[1])):
            stack = pr.combine(comps[side], mix)
            if players.size == 0 or w.sum() <= 0:
                vals.append((stack, r))
                continue
            c1 = stack - float(np.sum(w * stack) / w.sum())
            blended = ss.shrink(c1, wmin, r)
            shift = float(np.sum(w * blended) / w.sum())
            vals.append((blended - shift, r - shift))
        o_out[arm], d_out[arm] = vals[0][0], vals[1][0]
        rk[arm] = (vals[0][1], vals[1][1])
    return DatePrior(day, season, parent, players, o_out, d_out, rk, wmin, w)


def predict(
    models: pr.ParentModels, x: FloatArray, players: IntArray
) -> dict[str, dict[str, FloatArray]]:
    """Cross-fitted predictions of the four components (fold g(i) for player i)."""
    groups = np.array([pr.player_group(int(p)) for p in players], dtype=np.int64)
    out: dict[str, dict[str, FloatArray]] = {}
    for side in ("o", "d"):
        cols: dict[str, FloatArray] = {}
        for name in COMPONENTS:
            pred = np.zeros(players.size)
            for f in range(pr.FOLDS):
                rows = groups == f
                if rows.any():
                    pred[rows] = models.folds[side][f][name].predict(x[rows])
            cols[name] = pred
        out[side] = cols
    return out
