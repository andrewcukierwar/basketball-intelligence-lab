"""Re-solve v10's xRAPM with other settings, quickly, and score the whole of v10 (#831).

Protocol: docs/research/m12-strength-protocol.md. ``capture`` runs v10's frozen feature build once and
stops before its weekly solves. ``solve`` repeats those solves from cached season sums. With v10's own
settings it must reproduce v10.
"""

from __future__ import annotations

import inspect
import multiprocessing
import pickle
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy import sparse  # type: ignore[import-untyped]

from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_pure_families as pure
from bil.evaluation import sub13_baseline as baseline
from bil.evaluation.sub13_baseline import STRESS
from bil.models import m12_direct_margin_v2 as v2
from bil.models import sub13_consensus as cons
from bil.models import sub13_v8 as v8
from bil.models import sub13_v10 as v10
from bil.models import sub13_xrapm as xr
from bil.models.sub13_v6 import V6_AVAIL_FIRST_SEASON
from bil.models.sub13_v9 import load_causal_player_bio
from bil.models.team_outcomes import BoxIndex

FloatArray = NDArray[np.float64]
_STOP = "    for (season, _wk), idxs in sorted_wks:\n        cutoff = "
KEYS = ("v3_xrapm_luck", "v3_xrapm_actual", "v3_xrapm_blend50")


@dataclass(frozen=True)
class Settings:
    """v10's rating settings."""

    day: float = xr.XRAPM_DAY_HL  # half-life of evidence from this season, days
    past_day: float = xr.XRAPM_DAY_HL  # the same for earlier seasons
    season: float = xr.XRAPM_SEASON_DECAY  # extra weight lost per season
    offense: float = xr.XRAPM_LAM_O
    defense: float = xr.XRAPM_LAM_D
    team: float = v8.V8_TEAM_LAM
    playoff: float = v8.V8_PLAYOFF_WEIGHT


@dataclass(frozen=True)
class Week:
    season: int
    cutoff: int
    games: tuple[int, ...]
    active: NDArray[np.int64]
    priors: tuple[tuple[FloatArray, FloatArray], ...]  # luck, actual, blend


@dataclass(frozen=True)
class Inputs:
    pids: NDArray[np.int64]
    teams: tuple[str, ...]
    regular: tuple[Any, ...]
    team_blocks: tuple[Any, ...]
    playoff: tuple[Any, ...]
    weeks: tuple[Week, ...]
    minutes: dict[tuple[int, str], dict[int, float]]
    sides: dict[int, tuple[str, str]]
    ci: dict[int, tuple[float, float, float, float]]


def _until_weeks(captured: dict[str, Any], more: Sequence[str] = ()) -> Any:
    """v10's solver recompiled to hand over its locals and stop before the weekly solves."""
    source = inspect.getsource(v10.compute_v10_xrapm_suite)
    if source.count(_STOP) != 1:
        raise ValueError("v10 solver source no longer matches the capture point")
    head = source[: source.index(_STOP)]
    names = "all_pids all_teams sorted_reg sorted_hier sorted_po sorted_wks pool_warm feat_snaps spm_l spm_a spm_b warm_p39_cache".split()  # noqa: E501, SIM905  # fmt: skip
    body = "".join(f"    _CAPTURE[{n!r}] = {n}\n" for n in (*names, *more))
    namespace = dict(vars(v10))
    namespace["_CAPTURE"] = captured
    exec("from __future__ import annotations\n" + head + body, namespace)  # noqa: S102
    return namespace["compute_v10_xrapm_suite"]


def capture(shared: fr.Shared, data: Path, ratings: Path, panel: Path) -> Inputs:
    pool, _ = baseline.load_pool(data, ratings, STRESS[-1])
    recent = [g for g in pool if g.season >= V6_AVAIL_FIRST_SEASON]
    _, logs, _ = v2.load_extended_games_and_logs(
        data, list(range(fr.INDEX_FIRST_SEASON, STRESS[-1] + 1))
    )
    index = BoxIndex.build(logs)
    del logs
    last = max(g.season for g in pool)
    days, by_date, _ = v10.load_causal_sdv_current_impact(data, last)
    _, _, _, ci, _ = v10.compute_sdv_ci_slot_and_od(
        pool, shared.avail, recent, shared.minutes, index, days, by_date
    )
    got: dict[str, Any] = {}
    bio = load_causal_player_bio(data, last)
    _until_weeks(got)(pool, recent, shared.minutes, index, data, panel, bio, ci)
    warm = got["pool_warm"]
    weeks = []
    for (season, _), at in got["sorted_wks"]:
        cutoff = min(warm[i].day.toordinal() for i in at)
        features, mask = got["feat_snaps"][season, cutoff]
        active = np.flatnonzero(mask)
        priors = []
        for spm in (got["spm_l"], got["spm_a"], got["spm_b"]):
            o, d = (features[active] @ spm[season][k] for k in (0, 1))
            priors.append((o - np.mean(o), d - np.mean(d)))
        weeks.append(Week(season, cutoff, tuple(warm[i].game_id for i in at), active, tuple(priors)))  # noqa: E501  # fmt: skip
    minutes = {k: dict(m) for k, m in {**got["warm_p39_cache"], **shared.minutes}.items()}
    return Inputs(
        np.array(got["all_pids"]), tuple(got["all_teams"]), tuple(got["sorted_reg"]),
        tuple(got["sorted_hier"]), tuple(got["sorted_po"]), tuple(weeks), minutes,
        {g.game_id: (g.home_team, g.away_team) for g in warm}, dict(ci),
    )  # fmt: skip


Sums = tuple[Any, FloatArray]  # information matrix and the three right-hand sides


def _total(blocks: Sequence[Any], end: int, life: float, size: int) -> Sums:
    """Blocks weighted by age before ``end``. A later cutoff only rescales the result."""
    g: Any = sparse.csr_matrix((size, size))
    h = np.zeros((size, 3))
    for block, *sides, last in blocks:
        w = 2.0 ** (-(end - last) / life)
        g = g + w * block
        h += w * np.column_stack(sides)
    return g.tocsr(), h


def _two_solves(lhs: FloatArray, rhs: FloatArray) -> FloatArray:
    lower = np.linalg.cholesky(lhs)
    return np.linalg.solve(lower.T, np.linalg.solve(lower, rhs))


def _season(d: Inputs, s: Settings, season: int, solve: Callable[[FloatArray, FloatArray], FloatArray] = _two_solves) -> list[tuple[int, Any]]:  # noqa: E501  # fmt: skip
    """One season's weekly player and team ratings, offence and defence, averaged like v10."""
    n, t = d.pids.size, 2 * len(d.teams)
    full = 9 + t + 2 * n
    place = np.r_[np.arange(9), np.arange(9 + t, full)]  # player-only columns within the full set
    spread = sparse.csr_matrix((np.ones(place.size), (place, np.arange(place.size))), shape=(full, place.size))  # noqa: E501  # fmt: skip
    old_g: Any = sparse.csr_matrix((full, full))
    old_h = np.zeros((full, 3))
    start = min(w.cutoff for w in d.weeks if w.season == season)
    for year in range(season - xr.XRAPM_MAX_SEASON_AGE, season):
        fade = s.season ** (season - year)
        for blocks, weight in (
            ([b for (y, _), b in d.regular if y == year], fade),
            ([b for y, b in d.playoff if y == year], fade * s.playoff),
        ):
            if not blocks or weight == 0:
                continue
            if max(b[-1] for b in blocks) > start:
                raise ValueError("an earlier season reaches past this season's first week")
            g, h = _total(blocks, start, s.past_day, place.size)
            old_g = old_g + weight * (spread @ g @ spread.T)
            old_h += weight * (spread @ h)
    current = [b for (y, _), b in d.team_blocks if y == season]
    out = []
    now_g: Any = sparse.csr_matrix((full, full))
    now_h = np.zeros((full, 3))
    at = start
    used: set[int] = set()
    for week in sorted((w for w in d.weeks if w.season == season), key=lambda w: w.cutoff):
        new = [i for i, b in enumerate(current) if i not in used and b[-1] <= week.cutoff]
        used.update(new)
        g, h = _total([current[i] for i in new], week.cutoff, s.day, full)
        fade = 2.0 ** (-(week.cutoff - at) / s.day)
        now_g, now_h, at = fade * now_g + g, fade * now_h + h, week.cutoff
        back = 2.0 ** (-(week.cutoff - start) / s.past_day)
        a = week.active
        keep = np.r_[np.arange(9 + t), 9 + t + a, 9 + t + n + a]
        lhs = (back * old_g + now_g).tocsr()[keep][:, keep].toarray()
        rhs = (back * old_h + now_h)[keep]
        penalty = np.r_[np.full(9, 10.0), np.full(t, s.team), np.full(a.size, s.offense), np.full(a.size, s.defense)]  # noqa: E501  # fmt: skip
        penalty[0] = 1e-6
        lhs[np.diag_indices_from(lhs)] += penalty
        for k, (o, dfn) in enumerate(week.priors):
            rhs[9 + t :, k] += np.r_[s.offense * o, s.defense * dfn]
        x = solve(lhs, rhs)
        parts = np.split(x[9:], [t // 2, t, t + a.size])  # team o, team d, player o, player d
        out.append((week.cutoff, [p - p.mean(0) for p in parts]))
    return out


def _team(minutes: Mapping[int, float], where: Mapping[int, int], values: FloatArray, cold: FloatArray) -> FloatArray:  # noqa: E501  # fmt: skip
    total = np.zeros(values.shape[1])
    for p, m in minutes.items():
        total += m / 48.0 * (values[where[p]] if p in where else cold)
    return total


class Solver:
    """Weekly solves spread over fresh processes. Forked ones hang inside Apple's BLAS."""

    def __init__(self, path: Path, workers: int = 5) -> None:
        self.inputs = load(path)
        self.seasons = sorted({w.season for w in self.inputs.weeks})
        self.pool = multiprocessing.get_context("spawn").Pool(workers, _hold, (path,))

    def ratings(self, s: Settings) -> dict[int, list[tuple[int, Any]]]:
        jobs = [(s, season) for season in reversed(self.seasons)]
        done = self.pool.starmap(_held_season, jobs, chunksize=1)
        return {season: r for (_, season), r in zip(jobs, done, strict=True)}

    def close(self) -> None:
        self.pool.close()
        self.pool.join()


_HELD: list[Inputs] = []


def _hold(path: Path) -> None:
    _HELD.append(load(path))


def _held_season(s: Settings, season: int) -> list[tuple[int, Any]]:
    return _season(_HELD[0], s, season)


def rebuild(d: Inputs, made: Mapping[int, list[tuple[int, Any]]], suite: pure.Suite, avail: Sequence[Any]) -> pure.Suite:  # noqa: E501  # fmt: skip
    """v10's suite with its xRAPM outputs replaced by ``made``. Everything else stays v10's."""
    team_at = {name: i for i, name in enumerate(d.teams)}
    slot: dict[str, dict[int, float]] = {k: {} for k in KEYS}
    net, od, product = {}, {}, {}
    share = v10.V10_CI_OD_WEIGHT
    for week in d.weeks:
        team_o, team_d, o, dfn = next(r for c, r in made[week.season] if c == week.cutoff)
        where = {int(d.pids[p]): i for i, p in enumerate(week.active)}
        # Three arms, then v10's average offence and defence.
        columns = np.column_stack([o + dfn, o.mean(1), dfn.mean(1)])
        cold = np.percentile(columns, 15, axis=0)
        teams = np.column_stack([team_o + team_d, team_o.mean(1), team_d.mean(1)])
        for game in week.games:
            home, away = (
                _team(d.minutes[game, name], where, columns, cold) + teams[team_at[name]]
                for name in d.sides[game]
            )
            for k, key in enumerate(KEYS):
                slot[key][game] = float(home[k] - away[k])
            (ho, hd), (ao, ad) = home[3:], away[3:]
            net[game] = float((ho + hd) - (ao + ad))
            od[game] = float((ho - ao) - (hd - ad))
            if game in d.ci:
                ho, hd, ao, ad = ((1 - share) * x + share * y for x, y in zip((ho, hd, ao, ad), d.ci[game], strict=True))  # noqa: E501  # fmt: skip
            product[game] = float((ho * -ad - ao * -hd) / 10.0)
    slots = {k: np.array([slot[k][g.game_id] for g in avail]) for k in KEYS}
    return replace(suite, slots={**suite.slots, **slots}, warm_net=net, warm_od=od, od_prod=product)


def save(d: Inputs, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        pickle.dump(d, stream, protocol=5)


def load(path: Path) -> Inputs:
    """Read this module's own private cache."""
    with path.open("rb") as stream:
        made = pickle.load(stream)  # noqa: S301
    if not isinstance(made, Inputs):
        raise ValueError("unexpected cache contents")
    return made


# --- v10's margin head with a few extra options ---------------------------------------------------

CHOOSE = (2018, 2019, 2020, 2021, 2022)
_HEAD_STOP = "    pred1 = np.empty(n, dtype=np.float64)\n"


@dataclass(frozen=True)
class Head:
    recency: float | None = None  # half-life of training games, seasons
    clip: float | None = None  # largest training margin
    ridge: float = 1.0  # multiplies every penalty after the constant and the rating


@dataclass(frozen=True)
class Design:
    x: FloatArray
    z: FloatArray
    penalty: FloatArray
    lc: FloatArray
    margin: FloatArray
    known: NDArray[np.int64]
    day: NDArray[np.int64]
    season: NDArray[np.int64]
    week: NDArray[np.int64]


def _head_design() -> Any:
    """v10's head recompiled to return its design matrix, variance inputs and penalties."""
    source = inspect.getsource(v10.fit_v10_consensus_head)
    if source.count(_HEAD_STOP) != 1:
        raise ValueError("v10 head source no longer matches the capture point")
    code = source[: source.index(_HEAD_STOP)] + "    return x_rows, z_var, np.diag(pen)\n"
    namespace = dict(vars(v10))
    exec("from __future__ import annotations\n" + code, namespace)  # noqa: S102
    return namespace["fit_v10_consensus_head"]


def signal(shared: fr.Shared, suite: pure.Suite, core: Mapping[str, FloatArray]) -> dict[int, float]:  # noqa: E501  # fmt: skip
    arms = {**core, **{k: suite.slots[k] for k in pure.FAMILY_ARMS["xrapm"]}, v10.V10_SDV_CI_ARM: suite.ci_slots}  # noqa: E501  # fmt: skip
    return pure.net(shared, arms, tuple(pure.FAMILY_ARMS))


def design(shared: fr.Shared, suite: pure.Suite, core: Mapping[str, FloatArray]) -> Design:
    net, od = v10.blend_warm_v10_with_ci(
        suite.warm_net, suite.warm_od, suite.ci_warm_net, suite.ci_warm_od, ci_weight=v10.V10_CI_OD_WEIGHT  # noqa: E501
    )  # fmt: skip
    x, z, penalty = _head_design()(
        shared.pool, shared.panel, signal(shared, suite, core), shared.lc_xortg_net,
        warm_v10_net=net, warm_v10_od_asym=od, od_prod_diff=suite.od_prod,
        lt_out_diff=shared.lt_out_diff, new_tm_diff=shared.new_tm_diff, gnum_map=shared.gnum_map,
        dens34_diff=shared.dens34_diff, m3p_diff=shared.m3p_diff,
    )  # fmt: skip
    pool = shared.pool
    return Design(
        x, z, penalty, np.array([shared.lc_xortg_net[g.game_id] for g in pool]),
        np.array([g.margin for g in pool], dtype=np.float64),
        np.array([g.known_ord for g in pool]), np.array([g.day.toordinal() for g in pool]),
        np.array([g.season for g in pool]), np.array([g.week_monday_ord for g in pool]),
    )  # fmt: skip


def weeks(d: Design) -> list[tuple[int, int, NDArray[np.int64]]]:
    """Season, first game day and rows of each week, as v10 groups them."""
    key = d.season * 10_000_000 + d.week
    return [(int(d.season[r[0]]), int(np.min(d.day[r])), r) for r in (np.flatnonzero(key == k) for k in np.unique(key))]  # noqa: E501  # fmt: skip


def margins(d: Design, h: Head, extra: FloatArray | None = None, penalty: float = 100.0) -> FloatArray:  # noqa: E501  # fmt: skip
    """v10's two-stage weekly ridge. ``extra`` columns must already be known before each game."""
    x = d.x if extra is None else np.column_stack([d.x, extra])
    p = np.r_[d.penalty[:2], d.penalty[2:] * h.ridge, np.full(x.shape[1] - d.x.shape[1], penalty)]
    y = d.margin if h.clip is None else np.clip(d.margin, -h.clip, h.clip)
    first = np.empty(y.size)
    for season, cutoff, now in weeks(d):
        train = (d.season <= season) & (d.known < cutoff)
        if train.sum() < v2.MIN_TRAIN_GAMES:
            first[now] = d.x[now, 1] * 0.99 + 2.0 * d.x[now, 2]
            continue
        a, b = x[train], y[train]
        w = np.ones(b.size) if h.recency is None else 0.5 ** ((cutoff - d.day[train]) / 365.25 / h.recency)  # noqa: E501  # fmt: skip
        beta = np.linalg.solve(a.T @ (a * w[:, None]) + np.diag(p), a.T @ (w * b))
        first[now] = x[now] @ beta
    out = first.copy()
    for season, cutoff, now in weeks(d):
        train = (d.season >= 2013) & (d.season <= season) & (d.known < cutoff)
        if season < 2013 or train.sum() < 50:
            continue
        lc = d.lc[train]
        out[now] += lc @ (y[train] - first[train]) / (lc @ lc + cons.PENALTY_LC_XORTG) * d.lc[now]
    return out


def probabilities(d: Design, margin: FloatArray) -> FloatArray:
    """v10's win chance fit, unchanged."""
    out = np.empty(margin.size)
    wins = (d.margin > 0).astype(np.float64)
    fits: dict[int, Any] = {}
    for season, cutoff, now in weeks(d):
        past = (d.season < season) & (d.known < cutoff)
        if past.sum() < v2.MIN_CALIBRATION_GAMES:
            out[now] = v2.win_prob_phi(margin[now], v2.FALLBACK_SIGMA)
            continue
        if season not in fits:  # the fit reads finished seasons only
            fits[season] = v8.fit_het_platt_multi(margin[past], wins[past], d.z[past])
        out[now] = v8.apply_het_platt_multi(margin[now], d.z[now], fits[season])
    return out


def form(shared: fr.Shared, error: FloatArray, life: float) -> FloatArray:
    """Home minus away average past error, newest games weighted most, shrunk by ten games."""
    games = shared.pool
    past: dict[tuple[int, str], list[tuple[int, float]]] = {}
    out = np.zeros(len(games))
    for i in sorted(range(len(games)), key=lambda i: (games[i].day, games[i].game_id)):
        g = games[i]
        sides = []
        for team in (g.home_team, g.away_team):
            seen = [e for known, e in past.get((g.season, team), []) if known < g.day.toordinal()]
            w = 0.5 ** (np.arange(len(seen))[::-1] / life)
            sides.append(float(w @ np.array(seen) / (w.sum() + 10.0)) if seen else 0.0)
        out[i] = sides[0] - sides[1]
        for team, sign in ((g.home_team, 1.0), (g.away_team, -1.0)):
            past.setdefault((g.season, team), []).append((g.known_ord, sign * float(error[i])))
    return out
