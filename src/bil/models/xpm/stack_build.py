"""xPM stack, centering and forecast build (#354). Orchestration over ``stack``/``forecast``.

Usage:
    python -m bil.models.xpm.stack_build <data_root> <out> [--npos box|canonical]

Reads the private #352/#353 builds (``xpm-possessions-v2``, ``xpm-rapm-v2``, ``xpm-prior-v3``,
``xpm-rolling-v2``), tunes every stack on target games dated before 2023-07-01 and writes
daily as-of ratings (M11 canonical interchange), team-game forecasts and a manifest to a new
output directory. No metric is computed on any outcome dated 2023-07-01 or later: the
tuning samples are asserted to stop before it, and the forecast tables carry no outcomes.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

import bil.models.team_outcomes as team_outcomes
import bil.models.xpm.features as features
import bil.models.xpm.forecast as fc
import bil.models.xpm.rapm as rapm
import bil.models.xpm.stack as st
import bil.models.xpm.stack_data as sd
from bil.models.lebron.luck import _sha256
from bil.models.xpm.features import COL, BoxTable

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

STACK_POSS = "stack-poss"
STATIC = "static"
MARGIN_ARMS = tuple(sd.SOURCES)
OUTPUT_ARMS = (*MARGIN_ARMS, STATIC, STACK_POSS)
EPOCH = date(1970, 1, 1).toordinal()
S_BAR_MIN_TEAM_GAMES = 60  # Original: before this many earlier team-games use last season's mean
MODEL_ID = {"xpm": "xpm"}


def model_id(arm: str) -> str:
    return MODEL_ID.get(arm, f"xpm-{arm}")


# --- Designs --------------------------------------------------------------------------------


def margin_design(
    npos: FloatArray,
    b2b_home: IntArray,
    b2b_away: IntArray,
    s_home: FloatArray,
    s_away: FloatArray,
    u_home: FloatArray,
    u_away: FloatArray,
    margin: FloatArray,
    neutral: NDArray[np.bool_] | None = None,
) -> tuple[FloatArray, FloatArray]:
    """Spec §3.6: margin = Npos/100 * [h + b dB2B + sum w dS] + replacement offset + error.

    Columns: h, b, then the O weights then the D weights (``stack.weight_names``). The
    replacement value of unrated minutes is a known offset, so it is moved to the target."""
    scale = npos / 100.0
    d = s_home - s_away  # (G, C, 2)
    x = np.column_stack(
        [
            scale * (1.0 if neutral is None else 1.0 - neutral),
            scale * (b2b_home - b2b_away),
            scale[:, None] * d[:, :, 0],
            scale[:, None] * d[:, :, 1],
        ]
    )
    y = margin - scale * fc.REPLACEMENT * (u_home - u_away)
    return x, y


def poss_design(
    offense: IntArray,
    defense: IntArray,
    day: IntArray,
    y: FloatArray,
    snap: fc.Snapshot,
) -> tuple[FloatArray, FloatArray]:
    """``stack-poss`` rows: level, then offense sums of O components and the negated defense
    sums of D components. Players without a readable rating contribute 0 (centered average)."""

    def side(players: IntArray, which: int) -> FloatArray:
        n, five = players.shape
        if len(snap.ids) == 0:
            return np.zeros((n, snap.comps.shape[1]))
        at = np.minimum(np.searchsorted(snap.ids, players.ravel()), len(snap.ids) - 1)
        found = (snap.ids[at] == players.ravel()) & (snap.as_of[at] <= np.repeat(day, five))
        comps = snap.comps[at][:, :, which] * found[:, None]
        return np.asarray(comps.reshape(n, five, -1).sum(axis=1), dtype=np.float64)

    x = np.column_stack([np.ones(len(y)), side(offense, 0), -side(defense, 1)])
    return x, y


# --- Overlap features -----------------------------------------------------------------------


def s_bar(
    season: IntArray, day: IntArray, s_total: FloatArray, minimum: int = S_BAR_MIN_TEAM_GAMES
) -> FloatArray:
    """League as-of mean of the cosine overlap S for each game (spec §3.8, Original).

    Mean over team-games of the same season dated strictly before the game; with fewer than
    ``minimum`` such team-games, the previous season's mean over all its team-games. ``s_total``
    is S_home + S_away per game, so there are two team-games per game."""
    out = np.zeros(len(day))
    season_mean: dict[int, float] = {}
    for s in np.unique(season):
        m = season == s
        season_mean[int(s)] = float(s_total[m].sum() / (2.0 * m.sum()))
    for s in np.unique(season):
        idx = np.flatnonzero(season == s)
        d = day[idx]
        order = np.argsort(d, kind="stable")
        idx, d = idx[order], d[order]
        cum = np.cumsum(s_total[idx])
        before = np.searchsorted(d, d, side="left")
        for j, i in enumerate(idx):
            k = int(before[j])
            n = 2 * k
            if n >= minimum:
                out[i] = cum[k - 1] / n
            elif int(s) - 1 in season_mean:
                out[i] = season_mean[int(s) - 1]
            elif n > 0:
                out[i] = cum[k - 1] / n
            # else: no earlier team-game and no earlier season: 0 (never the season's own mean)
    return out


@dataclass
class Penalties:
    """Arm-independent overlap features per game (home, away)."""

    rho_home: FloatArray
    rho_away: FloatArray
    load_home: FloatArray
    load_away: FloatArray
    cos_home: FloatArray  # S_t
    cos_away: FloatArray
    s_bar: FloatArray

    def cos_unit(self) -> tuple[FloatArray, FloatArray]:
        return (
            np.maximum(0.0, self.cos_home - self.s_bar),
            np.maximum(0.0, self.cos_away - self.s_bar),
        )


def _standardize(values: FloatArray, weight: FloatArray) -> FloatArray:
    live = weight > 0
    if not live.any():
        return np.zeros_like(values)
    w = weight[live] / weight[live].sum()
    mean = (values[live] * w[:, None]).sum(axis=0)
    std = np.sqrt((((values[live] - mean) ** 2) * w[:, None]).sum(axis=0))
    std = np.where(std > 1e-12, std, 1.0)
    return np.asarray((values - mean) / std, dtype=np.float64)


class RateBook:
    """Per-cutoff padded role rates and standardized 20-rate vectors from the box logs.

    A player's basis is his regular-season window [max(c-90, opener), c) of the season when he
    has minutes in it, else his previous regular season (spec §3.8). The league reference is
    the window's league totals unless fewer than ``RATE_LEAGUE_MIN_POSS`` player-possessions
    fall in it, then the previous season's. The weights of the league mean and of the
    standardization follow the same reference (#426): window minutes when the window is live,
    so an inactive player's full previous season never outweighs active players' short windows,
    else previous-season minutes."""

    def __init__(self, box: BoxTable) -> None:
        self.box = box
        self.pids, inverse = np.unique(box.player, return_inverse=True)
        self.pidx = inverse.astype(np.int64)
        self.season_sums: dict[int, FloatArray] = {}
        self.openers: dict[int, int] = {}
        for s in (int(v) for v in np.unique(box.season)):
            mask = (box.season == s) & box.regular
            if mask.any():
                self.season_sums[s] = features.window_sums(box, mask, self.pidx, len(self.pids))
                self.openers[s] = int(box.day[mask].min())

    def at(self, season: int, cutoff: int) -> tuple[FloatArray, FloatArray, FloatArray]:
        box = self.box
        start = max(cutoff - 90, self.openers[season])
        mask = (box.season == season) & box.regular & (box.day >= start) & (box.day < cutoff)
        win = features.window_sums(box, mask, self.pidx, len(self.pids))
        prior = self.season_sums[season - 1]
        league = win.sum(axis=0)
        live = league[COL["poss"]] >= sd.RATE_LEAGUE_MIN_POSS
        if not live:
            league = prior.sum(axis=0)
        has_window = win[:, COL["minutes"]] > 0
        basis = np.where(has_window[:, None], win, prior)
        weight = win[:, COL["minutes"]] if live else prior[:, COL["minutes"]]
        rates = fc.role_rates(basis, league)
        mu = fc.minute_weighted_mean(rates, weight)
        z = np.nan_to_num(features.padded_rates(basis, league))
        return rates, mu, _standardize(z, weight)


def penalty_features(
    games: sd.Games, proj: sd.Projections, rates: RateBook, first_season: int = 2004
) -> Penalties:
    n = len(games)
    out = {
        k: np.zeros((n, 4)) if k.startswith("rho") else np.zeros(n)
        for k in ("rho_home", "rho_away", "load_home", "load_away", "cos_home", "cos_away")
    }
    keys: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i in range(n):
        s = int(games.season[i])
        if s < first_season:
            continue
        d = int(games.day[i])
        c = d if s >= st.EVAL_START else rates.openers[s] + sd.WEEK * ((d - rates.openers[s]) // 7)
        keys[s, c].append(i)
    for (s, c), members in sorted(keys.items()):
        r_all, mu, z_all = rates.at(s, c)
        for i in members:
            for side, team in (("home", games.home[i]), ("away", games.away[i])):
                ids, mins = proj.get(s, str(team), int(games.day[i]))
                if len(ids) == 0:
                    continue
                at = np.searchsorted(rates.pids, ids)
                rho, unit = fc.load_excess(mins, r_all[at], mu)
                out[f"rho_{side}"][i] = rho
                out[f"load_{side}"][i] = unit
                out[f"cos_{side}"][i] = fc.cos_overlap(mins, z_all[at])
    bar = s_bar(games.season, games.day, out["cos_home"] + out["cos_away"])
    return Penalties(
        out["rho_home"],
        out["rho_away"],
        out["load_home"],
        out["load_away"],
        out["cos_home"],
        out["cos_away"],
        bar,
    )


# --- Team features --------------------------------------------------------------------------


@dataclass
class TeamFeatures:
    """S (G, C, 2) and unrated share U per team, for every game (zeros where not rated)."""

    s_home: FloatArray
    s_away: FloatArray
    u_home: FloatArray
    u_away: FloatArray
    rated: NDArray[np.bool_]  # a snapshot existed for the game


def team_features(
    games: sd.Games,
    proj: sd.Projections,
    snap_for: Any,
    n_components: int,
    mask: NDArray[np.bool_],
) -> TeamFeatures:
    n = len(games)
    s_home = np.zeros((n, n_components, 2))
    s_away = np.zeros((n, n_components, 2))
    u_home = np.zeros(n)
    u_away = np.zeros(n)
    rated = np.zeros(n, dtype=bool)
    for i in np.flatnonzero(mask):
        snap = snap_for(int(games.season[i]), int(games.day[i]))
        if snap is None:
            continue
        day, season = int(games.day[i]), int(games.season[i])
        ids, mins = proj.get(season, str(games.home[i]), day)
        s_home[i], u_home[i] = fc.team_sums(snap, ids, mins, day)
        ids, mins = proj.get(season, str(games.away[i]), day)
        s_away[i], u_away[i] = fc.team_sums(snap, ids, mins, day)
        rated[i] = True
    return TeamFeatures(s_home, s_away, u_home, u_away, rated)


def season_grams(
    games: sd.Games, feats: TeamFeatures, seasons: Sequence[int]
) -> dict[int, st.Gram]:
    """Margin Grams per target season. Refuses any game dated 2023-07-01 or later."""
    out: dict[int, st.Gram] = {}
    for s in seasons:
        m = (games.season == s) & feats.rated
        if not m.any():
            continue
        if (games.day[m] >= st.DEV_END.toordinal()).any():
            raise ValueError("tuning sample reaches 2023-07-01")
        x, y = margin_design(
            games.npos[m],
            games.b2b_home[m],
            games.b2b_away[m],
            feats.s_home[m],
            feats.s_away[m],
            feats.u_home[m],
            feats.u_away[m],
            games.margin[m],
            games.neutral[m],
        )
        out[s] = st.Gram.from_design(x, y, int(games.day[m].max()))
    return out


# --- Possession comparator ------------------------------------------------------------------


def poss_grams(
    rows: rapm.XpmRows,
    key: IntArray,
    seasons: Sequence[int],
    ahead: Mapping[int, fc.Snapshot],
    inseason: Mapping[tuple[int, int], fc.Snapshot],
    cutoffs: Mapping[int, IntArray],
    kind: str,
    n_components: int,
) -> dict[int, st.Gram]:
    """Possession Grams per target season for ``stack-poss`` (regular season, unadjusted points
    per 100). Season-ahead rows use the frozen opener snapshot; in-season rows use the snapshot
    of the latest weekly cutoff on or before the row's day."""
    out: dict[int, st.Gram] = {}
    for s in seasons:
        lo = int(np.searchsorted(key, s * 10_000_000))
        hi = int(np.searchsorted(key, (s + 1) * 10_000_000))
        if hi <= lo:
            continue
        gram = st.Gram.empty(1 + 2 * n_components)
        if kind == "ahead":
            if s not in ahead:
                continue
            chunks = [(lo, hi, ahead[s])]
        else:
            cs = cutoffs.get(s)
            if cs is None or len(cs) < 2:
                continue
            days = rows.day[lo:hi]
            edges = [lo + int(np.searchsorted(days, c)) for c in cs] + [hi]
            chunks = [
                (edges[i], edges[i + 1], inseason[s, int(cs[i])])
                for i in range(len(cs))
                if (s, int(cs[i])) in inseason
            ]
        for a, b, snap in chunks:
            keep = ~rows.playoff[a:b]
            if not keep.any():
                continue
            if (rows.day[a:b][keep] >= st.DEV_END.toordinal()).any():
                raise ValueError("tuning sample reaches 2023-07-01")
            x, y = poss_design(
                rows.offense[a:b][keep],
                rows.defense[a:b][keep],
                rows.day[a:b][keep],
                rows.y["y_raw"][a:b][keep],
                snap,
            )
            gram.add(x, y, int(np.max(rows.day[a:b][keep])))
        if gram.n:
            out[s] = gram
    return out


# --- Fits -----------------------------------------------------------------------------------


def total_gram(grams: Mapping[int, st.Gram], target: int) -> st.Gram:
    seasons = [s for s in grams if st.FIRST_TARGET <= s <= target]
    total = st.Gram.empty(len(grams[seasons[0]].q))
    for s in seasons:
        total = total + grams[s]
    return total


def fit_stack_family(
    grams: Mapping[int, st.Gram],
    n_free: int,
    openers: Mapping[int, int],
    flagged: bool,
) -> dict[str, Any]:
    """Unregularized parents, the stability verdict and, when ``flagged``, the ridge remedy."""
    plain = st.fit_parents(grams, n_free, openers)
    out: dict[str, Any] = {"plain": plain, "ridge": None, "kappa": 0.0, "selection": None}
    if st.LAST_TARGET in plain:
        out["stability"] = st.stability({t: f.weights for t, f in plain.items()})
    if flagged and st.LAST_TARGET in plain:
        anchors = st.lagged_anchors(plain)
        sel = st.select_ridge(grams, n_free, openers, anchors)
        out["selection"] = sel
        out["kappa"] = sel["kappa"]
        if sel["kappa"] > 0:
            out["ridge"] = st.fit_parents(grams, n_free, openers, sel["kappa"], anchors=anchors)
            out["stability_ridge"] = st.stability({t: f.weights for t, f in out["ridge"].items()})
    out["used"] = out["ridge"] if out["ridge"] is not None else plain
    return out


def residuals(
    games: sd.Games,
    feats: TeamFeatures,
    parents: Mapping[int, st.StackFit],
    mask: NDArray[np.bool_],
    b_source: Mapping[int, float] | None = None,
) -> tuple[IntArray, FloatArray, FloatArray]:
    """Game residuals margin - Npos/100 * (h + b dB2B + dCore) under each game's dated parent.

    Returns the game indices, the residuals and the parent's b-hat per game."""
    idx = np.flatnonzero(mask & feats.rated)
    res = np.zeros(len(idx))
    bhat = np.zeros(len(idx))
    for j, i in enumerate(idx):
        p = parents[st.parent_key(int(games.season[i]))]
        h, b = float(p.free[0]), float(p.free[1])
        core_home = fc.core_rating(feats.s_home[i], float(feats.u_home[i]), p.weights)
        core_away = fc.core_rating(feats.s_away[i], float(feats.u_away[i]), p.weights)
        db2b = games.b2b_home[i] - games.b2b_away[i]
        h *= 0.0 if games.neutral[i] else 1.0
        res[j] = games.margin[i] - games.npos[i] / 100.0 * (h + b * db2b + core_home - core_away)
        bhat[j] = b
    return idx, res, bhat


def fit_overlap(
    games: sd.Games,
    pen: Penalties,
    idx: IntArray,
    resid: FloatArray,
) -> tuple[float, float, float, float]:
    """(gamma, gamma', unconstrained gamma, unconstrained gamma') on the same residuals."""
    cos_h, cos_a = pen.cos_unit()
    npos = games.npos[idx]
    args_load = (resid, npos, pen.load_home[idx], pen.load_away[idx])
    args_cos = (resid, npos, cos_h[idx], cos_a[idx])
    return (
        fc.fit_gamma(*args_load),
        fc.fit_gamma(*args_cos),
        fc.fit_gamma(*args_load, constrained=False),
        fc.fit_gamma(*args_cos, constrained=False),
    )


# --- Forecast table -------------------------------------------------------------------------


FORECAST_FLOATS = (
    "core_home",
    "core_away",
    "load_home",
    "load_away",
    "cos_home",
    "cos_away",
    "gamma_load",
    "gamma_cos",
    "h_stack",
    "b_hat",
    "t_home",
    "t_away",
    "signal",
    "signal_overlap_off",
    "signal_overlap_cos",
    "signal_b2b_refit",
    "signal_b2b_off",
    "home_edge_points",
)


def forecast_rows(
    arm: str,
    games: sd.Games,
    feats: TeamFeatures,
    pen: Penalties,
    parents: Mapping[int, st.StackFit],
    gamma: float,
    gamma_cos: float,
    mask: NDArray[np.bool_],
    regime: str,
    out: dict[str, list[Any]],
    free_override: Mapping[int, tuple[float, float]] | None = None,
) -> None:
    """Append one row per game: components, penalties, B2B and the five registered signals."""
    cos_h, cos_a = pen.cos_unit()
    for i in np.flatnonzero(mask & feats.rated):
        s = int(games.season[i])
        p = parents[st.parent_key(s)]
        h, b_hat = (
            free_override[st.parent_key(s)]
            if free_override is not None
            else (float(p.free[0]), float(p.free[1]))
        )
        h_eff = 0.0 if games.neutral[i] else h
        core_home = fc.core_rating(feats.s_home[i], float(feats.u_home[i]), p.weights)
        core_away = fc.core_rating(feats.s_away[i], float(feats.u_away[i]), p.weights)
        b2b = (int(games.b2b_home[i]), int(games.b2b_away[i]))
        load = (float(pen.load_home[i]), float(pen.load_away[i]))
        cosine = (float(cos_h[i]), float(cos_a[i]))
        sig = fc.forecast_variants(core_home, core_away, load, cosine, b2b, gamma, gamma_cos, b_hat)
        t_home = fc.team_rating(core_home, load[0], gamma, fc.B2B_X2, b2b[0])
        t_away = fc.team_rating(core_away, load[1], gamma, fc.B2B_X2, b2b[1])
        row: dict[str, Any] = {
            "arm": arm,
            "season": s,
            "game_id": str(games.game[i]),
            "game_date": int(games.day[i]),
            "home_team": str(games.home[i]),
            "away_team": str(games.away[i]),
            "regime": regime,
            "parent_target": st.parent_key(s),
            "b2b_home": b2b[0],
            "b2b_away": b2b[1],
            "core_home": core_home,
            "core_away": core_away,
            "load_home": load[0],
            "load_away": load[1],
            "cos_home": cosine[0],
            "cos_away": cosine[1],
            "gamma_load": gamma,
            "gamma_cos": gamma_cos,
            "h_stack": h,
            "b_hat": b_hat,
            "t_home": t_home,
            "t_away": t_away,
            "signal": sig["xpm"],
            "signal_overlap_off": sig["overlap-off"],
            "signal_overlap_cos": sig["overlap-cos"],
            "signal_b2b_refit": sig["b2b-refit"],
            "signal_b2b_off": sig["b2b-off"],
            "neutral_site": bool(games.neutral[i]),
            "home_edge_points": fc.FROZEN_PACE / 100.0 * h_eff,
        }
        for k, v in row.items():
            out[k].append(v)


# --- Outputs --------------------------------------------------------------------------------


@dataclass
class RatingSink:
    """Rows of one arm's canonical (M11) rating artifact."""

    cols: dict[str, list[Any]] = field(
        default_factory=lambda: {
            k: [] for k in ("season", "as_of", "player_id", "o_impact", "d_impact")
        }
    )

    def add(self, season: int, cutoff: int, snap: fc.Snapshot, vec: FloatArray) -> None:
        readable = snap.as_of <= cutoff
        o, d = fc.ratings(snap.comps[readable], vec)
        n = int(readable.sum())
        self.cols["season"].append(np.full(n, season))
        self.cols["as_of"].append(np.full(n, cutoff))
        self.cols["player_id"].append(snap.ids[readable])
        self.cols["o_impact"].append(o)
        self.cols["d_impact"].append(d)

    def write(self, path: Path, model: str, config_hash: str) -> int:
        import duckdb

        arrays = {k: np.concatenate(v) for k, v in self.cols.items()}
        days = (arrays["as_of"] - EPOCH).astype(np.int64)
        table = {
            "model_id": np.full(len(days), model),
            "config_hash": np.full(len(days), config_hash),
            "season": arrays["season"].astype(np.int32),
            "day": days,
            "player_id": arrays["player_id"].astype(np.int64),
            "o_impact": arrays["o_impact"],
            "d_impact": arrays["d_impact"],
        }
        order = np.lexsort((table["player_id"], days))
        db = duckdb.connect()
        db.register("raw", {k: v[order] for k, v in table.items()})
        db.execute(
            f"""COPY (
                SELECT model_id, config_hash, 'pregame' AS clock_type, season,
                       CAST(DATE '1970-01-01' + CAST(day AS INTEGER) AS DATE) AS as_of_date,
                       CAST(DATE '1970-01-01' + CAST(day - 1 AS INTEGER) AS DATE) AS fit_through,
                       player_id, o_impact, d_impact, o_impact + d_impact AS total_impact
                FROM raw
            ) TO '{path}' (FORMAT parquet, COMPRESSION zstd)"""
        )
        return len(days)


def fit_json(fit: st.StackFit, components: Sequence[str]) -> dict[str, Any]:
    return {
        "weights": dict(zip(st.weight_names(components), map(float, fit.weights), strict=True)),
        "free": [float(v) for v in fit.free],
        "n": fit.n,
        "mse": fit.mse,
        "ridge_lambda": fit.ridge,
        "seasons": list(fit.seasons),
    }


def family_json(family: Mapping[str, Any], components: Sequence[str]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "kappa": family["kappa"],
        "selection": family["selection"],
        "stability": family.get("stability"),
        "stability_after_ridge": family.get("stability_ridge"),
        "plain": {str(t): fit_json(f, components) for t, f in sorted(family["plain"].items())},
    }
    if family["ridge"] is not None:
        out["ridge"] = {str(t): fit_json(f, components) for t, f in sorted(family["ridge"].items())}
    return out


def code_hashes() -> dict[str, str]:
    mods = [sys.modules[__name__], st, fc, sd, features, rapm, team_outcomes]
    out = {m.__name__: _sha256(Path(m.__file__ or "")) for m in mods}
    out["bil.models.xpm.stack_run"] = _sha256(Path(__file__).with_name("stack_run.py"))
    return out


def tree_state() -> dict[str, Any]:
    """The git commit and whether ``src`` or ``tests`` hold uncommitted changes."""
    root = Path(__file__).resolve().parents[4]
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", "src", "tests"],
        capture_output=True, text=True, check=False, cwd=root,
    ).stdout.strip()  # fmt: skip
    return {"git_commit": rapm._git_commit(), "dirty": bool(dirty)}


def output_days(opener: int, last: int) -> list[int]:
    """Every calendar day from the opener to the last regular-season date (M11 needs a pregame
    snapshot for each game day)."""
    return list(range(opener, last + 1))


def config_hash(params: Mapping[str, Any]) -> str:
    import hashlib

    return hashlib.sha256(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()
