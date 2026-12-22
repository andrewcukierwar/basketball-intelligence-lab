"""Daily ratings and past-only blend weights for BIL xRAPM-Pure (#862).

Protocol: docs/research/m12-xrapm-daily-protocol.md. A rating used for a game may hold evidence
through the day before it. #859 refreshed on each week's first game day instead. Nothing here
edits v10. Its feature build and season-long fits are reused, and only their dates change.
"""

from __future__ import annotations

import inspect
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation import bil_xrapm_pure_run as weekly
from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_strength as st
from bil.evaluation.sub13_baseline import Forecast
from bil.models import bil_xrapm_pure as model
from bil.models import sub13_v4 as v4
from bil.models import sub13_v7 as v7
from bil.models import sub13_v8 as v8
from bil.models import sub13_v9 as v9
from bil.models import sub13_v10 as v10
from bil.models import sub13_xrapm as xr
from bil.models.sub13_v9 import load_causal_player_bio

FloatArray = NDArray[np.float64]

_LOCALS = (
    "pid_to_idx first_seen events m_full pg_map birth_ord draft_info ncaa_by_pid syn_by_pid_yr "
    "xpts_by_yr seasons"
).split()
_WEEK = "        wk_ord = ko - ((ko - 1) % 7)\n"


def _daily_blocks() -> Any:
    """v8's block loader recompiled to sum possessions by game day instead of by week."""
    source = inspect.getsource(v8._load_panel_blocks_v8)
    if source.count(_WEEK) != 1:
        raise ValueError("v8 block source no longer matches")
    namespace = dict(vars(v8))
    exec(  # noqa: S102 - recompiles this repository's own function
        "from __future__ import annotations\n" + source.replace(_WEEK, "        wk_ord = ko\n"),
        namespace,
    )
    return namespace["_load_panel_blocks_v8"]


def capture(
    shared: fr.Shared, data: Path, ratings: Path, panel: Path, got: dict[str, Any] | None = None
) -> tuple[st.Inputs, st.Inputs]:
    """#859's weekly inputs, and the same with one entry per game day.

    ``got`` receives the solver's locals, for the joint model (#863).
    """
    got = {} if got is None else got
    base = weekly.capture(shared, data, ratings, panel, got, _LOCALS)
    bio = load_causal_player_bio(data, max(w.season for w in base.weeks))
    got["events"] = known_events(got["events"], got["first_seen"])
    days: dict[tuple[int, int], list[int]] = {}
    for g in got["pool_warm"]:
        days.setdefault((g.season, g.day.toordinal()), []).append(g.game_id)
    seasons = sorted({y for y, _ in days})
    fits = _box_fits(got, seasons, bio)
    weeks = []
    for season in seasons:
        cutoffs = sorted(k for k in days if k[0] == season)
        table = _features(got, cutoffs, bio)
        for key in cutoffs:
            features, mask = table[key]
            active = np.flatnonzero(mask)
            priors = []
            for fit in fits[season]:
                o, d = (features[active] @ beta for beta in fit)
                priors.append((o - np.mean(o), d - np.mean(d)))
            weeks.append(st.Week(season, key[1], tuple(days[key]), active, tuple(priors)))
    blocks = _daily_blocks()(panel, got["xpts_by_yr"], got["seasons"], got["all_teams"])[4]
    return base, replace(base, team_blocks=tuple(sorted(blocks.items())), weeks=tuple(weeks))


def known_events(events: Sequence[Any], first_seen: Mapping[int, int]) -> list[Any]:
    """Box scores of players already seen in the possession panel by that date.

    v10 indexes every player in any loaded season, so a box score can count years before the
    player's first possession there, because of a season not yet played. #859 keeps that quirk to
    match v10. The daily arms leave those box scores out for good.
    """
    return [e for e in events if first_seen.get(e[3], e[1] + 1) <= e[1]]


def _box_fits(got: Mapping[str, Any], seasons: Sequence[int], bio: Any) -> dict[int, list[Any]]:
    """v10's box-prior coefficients for luck-adjusted, actual and blended points, refitted."""
    first = xr.XRAPM_SPM_FIRST_TRAIN
    starts = [(y, date(y, 10, 1).toordinal()) for y in range(first, seasons[-1])]
    table = _features(got, starts, bio)
    n = len(got["all_pids"])
    gram: dict[int, Any] = {}
    moments: list[dict[int, FloatArray]] = [{}, {}, {}]
    for y, _ in starts:
        blocks = [b for (year, _), b in got["sorted_reg"] if year == y]
        gram[y] = sum((b[0] for b in blocks[1:]), blocks[0][0]).tocsr()
        for k, held in enumerate(moments):
            held[y] = np.sum([b[1 + k] for b in blocks], axis=0)
    return {
        y: [v10._fit_xspm_weights_asym(y, table, gram, held, 9, 9 + n) for held in moments]
        for y in seasons
    }


def _features(got: Mapping[str, Any], cutoffs: Sequence[tuple[int, int]], bio: Any) -> Any:
    """v10's 82 features on each date, through its own functions."""
    pids, at, events = got["all_pids"], got["pid_to_idx"], got["events"]
    base = xr._build_causal_feature_snapshots(
        pids, at, got["first_seen"], events, cutoffs, got["birth_ord"], got["draft_info"],
        got["ncaa_by_pid"], got["syn_by_pid_yr"],
    )  # fmt: skip
    table = v4._append_unit_matchups_11(pids, at, base, events, cutoffs, got["m_full"])
    table = v7._append_audited_pg_5(pids, at, table, events, cutoffs, got["pg_map"])
    table = v9._append_bpm2_anthropometrics_12(pids, table, got["birth_ord"], bio)
    return v10._scale_v10_bpm2_interactions(table)


def solve_season(d: st.Inputs, season: int, s: st.Settings | None = None) -> list[tuple[int, Any]]:
    """``m12_strength._season`` for many cutoffs.

    A player with no possessions in the window has only a prior, so that prior is the answer and
    the player can be left out of the solve.
    """
    s = s or st.Settings()
    n, t = d.pids.size, 2 * len(d.teams)
    weeks = sorted((w for w in d.weeks if w.season == season), key=lambda w: w.cutoff)
    start = weeks[0].cutoff
    place = np.r_[np.arange(9), np.arange(9 + t, 9 + t + 2 * n)]
    past: Any = np.zeros((place.size, place.size))
    past_h = np.zeros((place.size, 3))
    for year in range(season - xr.XRAPM_MAX_SEASON_AGE, season):
        fade = s.season ** (season - year)
        regular = [b for (y, _), b in d.regular if y == year]
        playoff = [b for y, b in d.playoff if y == year]
        for blocks, weight in ((regular, fade), (playoff, fade * s.playoff)):
            if not blocks:
                continue
            if max(b[-1] for b in blocks) > start:
                raise ValueError("an earlier season reaches past this season's first day")
            g, h = st._total(blocks, start, s.past_day, place.size)
            past += weight * g.toarray()
            past_h += weight * h
    old_g = np.zeros((9 + t + 2 * n,) * 2)
    old_g[np.ix_(place, place)] = past
    old_h = np.zeros((9 + t + 2 * n, 3))
    old_h[place] = past_h
    del past
    current = sorted((b for (y, _), b in d.team_blocks if y == season), key=lambda b: b[-1])
    now_g, now_h, at, used = np.zeros_like(old_g), np.zeros_like(old_h), start, 0
    out = []
    for week in weeks:
        end = used
        while end < len(current) and current[end][-1] <= week.cutoff:
            end += 1
        fade = 2.0 ** (-(week.cutoff - at) / s.day)
        now_g *= fade
        now_h *= fade
        if end > used:
            g, h = st._total(current[used:end], week.cutoff, s.day, old_h.shape[0])
            g = g.tocoo()
            np.add.at(now_g, (g.row, g.col), g.data)
            now_h += h
        at, used = week.cutoff, end
        back = 2.0 ** (-(week.cutoff - start) / s.past_day)
        a = week.active
        seen = back * old_g.diagonal() + now_g.diagonal()
        played = np.flatnonzero(seen[9 + t + a] + seen[9 + t + n + a] > 0)
        p = a[played]
        keep = np.r_[np.arange(9 + t), 9 + t + p, 9 + t + n + p]
        lhs = back * old_g[np.ix_(keep, keep)] + now_g[np.ix_(keep, keep)]
        rhs = back * old_h[keep] + now_h[keep]
        lhs[np.diag_indices_from(lhs)] += np.r_[
            1e-6, np.full(8, 10.0), np.full(t, s.team), np.full(p.size, s.offense),
            np.full(p.size, s.defense),
        ]  # fmt: skip
        offense = np.column_stack([o for o, _ in week.priors])
        defense = np.column_stack([q for _, q in week.priors])
        rhs[9 + t :] += np.r_[s.offense * offense[played], s.defense * defense[played]]
        x = v4._cho_solve_691(lhs, rhs)
        offense[played], defense[played] = x[9 + t : 9 + t + p.size], x[9 + t + p.size :]
        parts = [x[9 : 9 + t // 2], x[9 + t // 2 : 9 + t], offense, defense]
        out.append((week.cutoff, [q - q.mean(0) for q in parts]))
    return out


# --- Blend weights ----------------------------------------------------------------------------------

NEUTRAL = 0.5
PRIOR_GAMES = 2000  # games of evidence the neutral weight is worth
MIN_GAMES = 200


def past_weights(
    games: Sequence[Any], xrapm: Mapping[int, Any], kalman: Mapping[int, Any], first: int = 2016
) -> dict[int, float]:
    """The Kalman's share in each game, from both ratings' errors in games known before that week.

    A week starts on its first game day, as in v10's head, which need not be a Monday.

    ``xrapm`` and ``kalman`` are walk-forward forecasts that use one rating alone. The share that
    minimizes past squared error is averaged with ``NEUTRAL`` by number of games, then cut to 0-1.
    """
    season = np.array([g.season for g in games])
    week = np.array([g.week_monday_ord for g in games])
    day = np.array([g.day.toordinal() for g in games])
    known = np.array([g.known_ord for g in games])
    margin = np.array([g.margin for g in games], dtype=np.float64)
    a = np.array([xrapm[g.game_id].margin for g in games]) - margin
    b = np.array([kalman[g.game_id].margin for g in games]) - margin
    out: dict[int, float] = {}
    for y, w in sorted(set(zip(season.tolist(), week.tolist(), strict=True))):
        if y < first:
            continue
        now = (season == y) & (week == w)
        past = (season >= first) & (known < day[now].min())
        n = int(past.sum())
        share = NEUTRAL
        if n >= MIN_GAMES:
            gap = (a - b)[past]
            spread = float(gap @ gap)
            best = float(a[past] @ gap) / spread if spread > 0 else NEUTRAL
            share = min(1.0, max(0.0, (n * best + PRIOR_GAMES * NEUTRAL) / (n + PRIOR_GAMES)))
        out.update({games[i].game_id: share for i in np.flatnonzero(now).tolist()})
    return out


def weighted_forecast(
    shared: fr.Shared,
    arms: Mapping[str, Mapping[int, float]],
    xrapm: Mapping[int, model.Sides],
    kalman: Mapping[int, model.Sides],
    share: Mapping[int, float],
) -> dict[int, Forecast]:
    """#859's forecast with its own Kalman share in every game."""
    names = (*weekly.XRAPM, weekly.KALMAN)
    scaled = {
        k: weekly.scale(shared, {k: arms[k]}, {k: 1.0}) for k in names
    }  # one arm at a time; scale matching treats arms separately
    net = {}
    for g in shared.pool:
        i = g.game_id
        w = share.get(i, 0.0)
        mean = sum(scaled[k][i] for k in weekly.XRAPM) / len(weekly.XRAPM)
        net[i] = (1 - w) * mean + w * scaled[weekly.KALMAN][i]
    if xrapm.keys() != kalman.keys() or xrapm.keys() != share.keys():
        raise ValueError("the ratings and weights cover different games")
    sides = {
        i: model.blend({i: xrapm[i]}, {i: kalman[i]}, share[i])[i] for i in xrapm
    }  # the same share in the side features
    return weekly.fit_head(shared, net, sides)
