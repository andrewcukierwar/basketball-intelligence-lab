"""Season PULSE build (#359; specification §3.1 to §3.4 and §3.8).

Steps:
1. Load regular-season canonical rows (via #352's ``xpm-possessions-v2``, ``y_raw`` = unadjusted
   points per 100) and build one Gram per canonical season. The fixed columns are [home, intercept].
2. Fit the long-run target R(p) for every parent p in 2004..2023 (§3.2). Walk-forward parents use
   seasons < p weighted 0.5 ** ((p - 1 - k) / 2). The 2004 to 2006 parents use every canonical
   season up to 2022-23 except p (``in_sample_parent``). Penalties are 3,000 / 4,500, the home
   coefficient is shared and penalized at 300, and season intercepts are unpenalized.
3. Train the cross-fitted four-model prior per parent (§3.3, ``prior.py``). Rated seasons 2023
   onward use the 2023 parent.
4. Compute rookie means r_p from plain one-season RAPM, and the low-exposure blend
   (m / 250) * stack + (1 - m / 250) * r_p for players under 250 minutes.
5. Estimate REML penalties per arm (§3.4) on the three canonical seasons before each rated season.
   2004 to 2006 share one estimate on themselves, and 2023 onward use 2020 to 2022. Then fit the
   prior-informed season ridge.
6. Center (possession-weighted, per season and side), write the outputs and the manifest, and run
   the #359 falsification (pre-2023 inner-fold RMSE of prior variants against R(t + 1)).

Usage:
    python -m bil.models.pulse.season <data_root> <out>
"""

from __future__ import annotations

import argparse
import importlib
import json
import platform
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models.lebron.luck import _quote, _sha256
from bil.models.pulse import features as feat
from bil.models.pulse import prior as pr
from bil.models.pulse import ridge as rg
from bil.models.xpm import rapm as xrapm
from bil.models.xpm import stack_build as xsb

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

CONTRACT = "pulse-season-issue-476-v2"
POSSESSIONS_BUILD = "xpm-possessions-v2"
PLAIN = (3000.0, 4500.0)  # Inferred from C2 and C1 (spec §3.2)
HOME_PENALTY = 300.0
DEV_LAST = 2022  # last season fully before 2023-07-01
EVAL_PARENT = 2023
EARLY = (2004, 2005, 2006)
MIN_TRAIN_MINUTES = 100.0
WEIGHT_CAP = 10_000.0
MIN_TARGET_EXPOSURE = 1_000.0  # #475: E_i floor for training rows
LOW_EXPOSURE = 250.0
ARMS: dict[str, dict[str, float] | None] = {
    "pulse": pr.STACK,
    "prior-ridge": {"ridge": 1.0},
    "prior-lgbm": {"lgbm": 1.0},
    # Registered after the #359 falsification (ridge 0.4 + LightGBM 0.2, renormalized).
    "prior-ridge-lgbm": {"ridge": 0.4, "lgbm": 0.2},
    "prior-nocf": {f"nocf_{k}": v for k, v in pr.STACK.items()},
    "prior-zero": None,  # plain one-season RAPM, zero prior, fixed penalties
}
MODEL_IDS = {
    "pulse": "season_pulse_ahead",
    "prior-ridge": "season_pulse_ahead_prior_ridge",
    "prior-lgbm": "season_pulse_ahead_prior_lgbm",
    "prior-ridge-lgbm": "season_pulse_ahead_prior_ridge_lgbm",
    "prior-nocf": "season_pulse_ahead_prior_nocf",
    "prior-zero": "season_pulse_ahead_prior_zero",
}
FALSIFY = {
    "stack": pr.STACK,
    "ridge": {"ridge": 1.0},
    "lgbm": {"lgbm": 1.0},
    "ridge+lgbm": {"ridge": 0.4, "lgbm": 0.2},
    "xgb": {"xgb": 1.0},
    "cat": {"cat": 1.0},
}


# --- Parents and windows ---------------------------------------------------------------------


def parent_of(season: int) -> int:
    return min(season, EVAL_PARENT)


def target_parts(parent: int, canonical: Sequence[int]) -> list[tuple[int, float]]:
    """(season, weight) pairs of R(parent) (spec §3.2, amended at #475).

    The decay counts canonical seasons: the most recent canonical season before the parent has
    weight 1, the one before it 0.5 ** 0.5, and so on, so missing seasons remove no weight.
    """
    if parent in EARLY:
        return [(k, 1.0) for k in canonical if k != parent and k <= DEV_LAST]
    earlier = sorted(k for k in canonical if k < parent)
    n = len(earlier)
    return [(k, 0.5 ** ((n - 1 - j) / 2.0)) for j, k in enumerate(earlier)]


def recency(parent: int, season: int) -> float:
    """Training-row recency rho_k = 0.5 ** ((t - 1 - k) / 2); 1 for early parents (§3.2)."""
    if parent in EARLY:
        return 1.0
    return float(0.5 ** ((parent - 1 - season) / 2.0))


def training_seasons(parent: int, box_seasons: Sequence[int]) -> list[int]:
    if parent in EARLY:
        return [k for k in box_seasons if k != parent and k <= DEV_LAST]
    return [k for k in box_seasons if k < parent]


def reml_window(season: int, canonical: Sequence[int]) -> tuple[int, ...]:
    """The canonical seasons whose REML sets the penalty of ``season`` (spec §3.4)."""
    p = parent_of(season)
    if p in EARLY:
        return EARLY
    earlier = [k for k in canonical if k < p]
    return tuple(earlier[-3:])


# --- Data ------------------------------------------------------------------------------------


@dataclass(slots=True)
class Lineups:
    grams: dict[int, rg.Gram]  # canonical season -> Gram over its own players
    rows: dict[int, int]


def season_grams(rows: xrapm.XpmRows) -> Lineups:
    grams: dict[int, rg.Gram] = {}
    counts: dict[int, int] = {}
    regular = ~rows.playoff
    for season in np.unique(rows.season[regular]):
        m = regular & (rows.season == season)
        off, de = rows.offense[m], rows.defense[m]
        ids = np.unique(np.concatenate([off.ravel(), de.ravel()]))
        fixed = np.column_stack([rows.controls["offense_home"][m], np.ones(int(m.sum()))])
        y = rows.y["y_raw"][m]
        grams[int(season)] = rg.gram(off, de, fixed, y, np.ones(y.size), ids)
        counts[int(season)] = int(m.sum())
    return Lineups(grams, counts)


@dataclass(frozen=True, slots=True)
class Target:
    parent: int
    ids: IntArray
    o: FloatArray
    d: FloatArray
    exposure: FloatArray
    home: float
    seasons: tuple[int, ...]

    def lookup(self, players: IntArray) -> tuple[FloatArray, FloatArray, FloatArray]:
        pos = np.searchsorted(self.ids, players)
        pos = np.minimum(pos, self.ids.size - 1)
        hit = self.ids[pos] == players
        nan = np.full(players.size, np.nan)
        return (
            np.where(hit, self.o[pos], nan),
            np.where(hit, self.d[pos], nan),
            np.where(hit, self.exposure[pos], 0.0),
        )


def long_run_target(parent: int, lineups: Lineups) -> Target:
    canonical = sorted(lineups.grams)
    parts = [(w, lineups.grams[k]) for k, w in target_parts(parent, canonical)]
    seasons = tuple(k for k, _ in target_parts(parent, canonical))
    ids = np.unique(np.concatenate([g.ids for _, g in parts]))
    total = rg.add_grams(parts, ids, shared=1)
    penalty = np.r_[HOME_PENALTY, np.zeros(total.ff.shape[0] - 1)]
    sol = rg.solve(total, PLAIN[0], PLAIN[1], None, penalty)
    return Target(
        parent, ids, sol.offense, sol.defense, total.exposure, float(sol.fixed[0]), seasons
    )


def training(
    parent: int,
    target: Target,
    feats: Mapping[int, feat.SeasonFeatures],
) -> pr.Training:
    """Training rows of a parent (§3.2, amended at #475).

    Rows need >= 100 minutes and target exposure E_i >= 1,000. Each player has one weight
    budget min(E_i, 10,000), shared among his kept rows in proportion to recency(parent, k).
    """
    xs, players, seasons, budget, rho, targets = [], [], [], [], [], []
    for k in training_seasons(parent, sorted(feats)):
        f = feats[k]
        o, d, exposure = target.lookup(f.players)
        keep = (f.minutes >= MIN_TRAIN_MINUTES) & (exposure >= MIN_TARGET_EXPOSURE)
        xs.append(f.x[keep])
        players.append(f.players[keep])
        seasons.append(np.full(int(keep.sum()), k))
        budget.append(np.minimum(exposure[keep], WEIGHT_CAP))
        rho.append(np.full(int(keep.sum()), recency(parent, k)))
        targets.append(np.column_stack([o[keep], d[keep]]))
    pl = np.concatenate(players)
    r = np.concatenate(rho)
    _, inv = np.unique(pl, return_inverse=True)
    share = r / np.bincount(inv, r)[inv]
    return pr.Training(
        np.vstack(xs),
        pl,
        np.concatenate(seasons),
        np.concatenate(budget) * share,
        np.vstack(targets),
    )


def retired_share(tr: pr.Training, feats: Mapping[int, feat.SeasonFeatures], parent: int) -> float:
    """Share of training weight on players with no box minutes in the parent's last season."""
    last = parent - 1
    active = set(feats[last].players.tolist()) if last in feats else set()
    gone = np.array([int(p) not in active for p in tr.players])
    return float(tr.weight[gone].sum() / tr.weight.sum())


# --- Plain fits and rookie means ---------------------------------------------------------------


def plain_fit(g: rg.Gram) -> tuple[FloatArray, FloatArray]:
    sol = rg.solve(g, PLAIN[0], PLAIN[1])
    return sol.offense, sol.defense


def centered_plain(g: rg.Gram, fit: tuple[FloatArray, FloatArray]) -> tuple[FloatArray, FloatArray]:
    """A plain fit centered at its exposure-weighted zero (#475: rookie mean and R_season)."""
    w = g.exposure
    o, d = fit
    return o - float(np.sum(w * o) / w.sum()), d - float(np.sum(w * d) / w.sum())


def rookie_mean(
    parent: int,
    lineups: Lineups,
    plain: Mapping[int, tuple[FloatArray, FloatArray]],
    first: Mapping[int, int],
) -> tuple[float, float]:
    """Possession-weighted first-season plain RAPM of rookies in the parent's canonical seasons.

    ``plain`` holds each season's centered plain fit (#475), so the mean is on the same zero
    baseline as the centered stack prior.
    """
    num = np.zeros(2)
    den = 0.0
    for k in training_seasons(parent, sorted(lineups.grams)):
        if k < 2004:
            continue
        g = lineups.grams[k]
        rookie = np.array([first.get(int(p)) == k for p in g.ids])
        o, d = plain[k]
        num += [
            float(np.sum(g.exposure[rookie] * o[rookie])),
            float(np.sum(g.exposure[rookie] * d[rookie])),
        ]
        den += float(g.exposure[rookie].sum())
    return float(num[0] / den), float(num[1] / den)


def shrink(prior: FloatArray, minutes: FloatArray, rookie: float) -> FloatArray:
    """Low-exposure blend: (m / 250) prior + (1 - m / 250) r below 250 minutes (spec §3.3)."""
    a = np.clip(minutes / LOW_EXPOSURE, 0.0, 1.0)
    return a * prior + (1.0 - a) * rookie


# --- Arms --------------------------------------------------------------------------------------


@dataclass(slots=True)
class SeasonPrior:
    """One rated season's priors per arm, aligned to the season's feature players."""

    players: IntArray
    minutes: FloatArray
    poss: FloatArray
    components: dict[str, dict[str, FloatArray]]
    arms: dict[str, tuple[FloatArray, FloatArray]]
    rookie: tuple[float, float]


def wcenter(x: FloatArray, w: FloatArray) -> FloatArray:
    out: FloatArray = x - float(np.sum(w * x) / w.sum())
    return out


def season_prior(
    f: feat.SeasonFeatures, models: pr.ParentModels, rookie: tuple[float, float]
) -> SeasonPrior:
    """Priors per arm: the raw stack is centered (box possessions) before the low-exposure blend
    with the centered rookie mean (#475)."""
    comps = pr.predict_components(models, f.x, f.players)
    arms: dict[str, tuple[FloatArray, FloatArray]] = {}
    for arm, weights in ARMS.items():
        if weights is None:
            continue
        o = shrink(wcenter(pr.combine(comps["o"], weights), f.poss), f.minutes, rookie[0])
        d = shrink(wcenter(pr.combine(comps["d"], weights), f.poss), f.minutes, rookie[1])
        arms[arm] = (o, d)
    return SeasonPrior(f.players, f.minutes, f.poss, comps, arms, rookie)


def aligned_prior(sp: SeasonPrior, arm: str, ids: IntArray) -> FloatArray:
    """[p_O, p_D] over ``ids``; players without feature rows get the rookie mean."""
    pos = np.minimum(np.searchsorted(sp.players, ids), sp.players.size - 1)
    hit = sp.players[pos] == ids
    o, d = sp.arms[arm]
    out: FloatArray = np.concatenate(
        [np.where(hit, o[pos], sp.rookie[0]), np.where(hit, d[pos], sp.rookie[1])]
    )
    return out


@dataclass(frozen=True, slots=True)
class Rated:
    players: IntArray
    o_prior: FloatArray
    d_prior: FloatArray
    o: FloatArray
    d: FloatArray
    lam: tuple[float, float]
    prior_only: bool


def rate_season(
    season: int,
    arm: str,
    sp: SeasonPrior,
    lineups: Lineups,
    lam: tuple[float, float] | None,
) -> Rated:
    """Season PULSE (uncentered) for every feature player, and canonical players without one."""
    g = lineups.grams.get(season)
    if arm == "prior-zero":
        players = sp.players if g is None else np.union1d(sp.players, g.ids)
        zero = np.zeros(players.size)
        if g is None:
            return Rated(players, zero, zero, zero.copy(), zero.copy(), PLAIN, True)
        o_fit, d_fit = plain_fit(g)
        o = zero.copy()
        d = zero.copy()
        pos = np.searchsorted(players, g.ids)
        o[pos], d[pos] = o_fit, d_fit
        return Rated(players, zero, zero, o, d, PLAIN, False)
    if g is None:
        o, d = sp.arms[arm]
        return Rated(sp.players, o, d, o.copy(), d.copy(), (np.nan, np.nan), True)
    assert lam is not None
    players = np.union1d(sp.players, g.ids)
    full = aligned_prior(sp, arm, players)
    n = players.size
    o_prior, d_prior = full[:n], full[n:]
    p = aligned_prior(sp, arm, g.ids)
    sol = rg.solve(g, lam[0], lam[1], p)
    o, d = o_prior.copy(), d_prior.copy()
    pos = np.searchsorted(players, g.ids)
    o[pos], d[pos] = sol.offense, sol.defense
    return Rated(players, o_prior, d_prior, o, d, lam, False)


def center(r: Rated, sp: SeasonPrior) -> tuple[FloatArray, FloatArray, float, float]:
    """Possession-weighted centering per side over the season's box possessions (spec §3.4)."""
    pos = np.minimum(np.searchsorted(sp.players, r.players), sp.players.size - 1)
    w = np.where(sp.players[pos] == r.players, sp.poss[pos], 0.0)
    mo = float(np.sum(w * r.o) / w.sum())
    md = float(np.sum(w * r.d) / w.sum())
    return r.o - mo, r.d - md, mo, md


@dataclass(frozen=True, slots=True)
class Decomposition:
    """Centered rating = centered prior + on-court update, per side (spec §3.4, #475)."""

    o: FloatArray
    d: FloatArray
    o_prior_centered: FloatArray
    d_prior_centered: FloatArray
    o_update: FloatArray
    d_update: FloatArray
    center_o: float
    center_d: float


def decompose(r: Rated, sp: SeasonPrior) -> Decomposition:
    """The rating shift of ``center`` applied to the prior too, so o = o_prior_centered + o_update."""
    o, d, mo, md = center(r, sp)
    return Decomposition(o, d, r.o_prior - mo, r.d_prior - md, r.o - r.o_prior, r.d - r.d_prior,
                         mo, md)  # fmt: skip


# --- Falsification ---------------------------------------------------------------------------


def falsification_season(
    priors: Mapping[int, SeasonPrior],
    lineups: Lineups,
    plain: Mapping[int, tuple[FloatArray, FloatArray]],
) -> dict[str, Any]:
    """Weighted RMSE of centered prior variants against the centered one-season plain RAPM
    R_season(t), rated seasons 2008..2022 (#475). R_season(t) shares no stints with any parent
    target. Weights are min(season-t exposure, 10,000); rows need >= 100 minutes."""
    per_season: dict[str, dict[str, dict[str, float]]] = {}
    pooled: dict[str, dict[str, list[float]]] = {
        v: {"o": [0.0, 0.0], "d": [0.0, 0.0]} for v in FALSIFY
    }
    for t in range(2008, DEV_LAST + 1):
        if t not in priors or t not in lineups.grams:
            continue
        sp, g = priors[t], lineups.grams[t]
        o_t, d_t = plain[t]
        pos = np.minimum(np.searchsorted(g.ids, sp.players), g.ids.size - 1)
        hit = g.ids[pos] == sp.players
        keep = hit & (sp.minutes >= MIN_TRAIN_MINUTES)
        w = np.minimum(g.exposure[pos][keep], WEIGHT_CAP)
        truth = {"o": o_t[pos][keep], "d": d_t[pos][keep]}
        row: dict[str, dict[str, float]] = {}
        for name, weights in FALSIFY.items():
            row[name] = {}
            for side in ("o", "d"):
                pred = wcenter(pr.combine(sp.components[side], weights), sp.poss)[keep]
                sse = float(np.sum(w * (pred - truth[side]) ** 2))
                row[name][side] = float(np.sqrt(sse / w.sum()))
                pooled[name][side][0] += sse
                pooled[name][side][1] += float(w.sum())
        per_season[str(t)] = row
    summary = {
        name: {side: float(np.sqrt(v[0] / v[1])) for side, v in sides.items()}
        for name, sides in pooled.items()
    }
    return {"target": "R_season(t)", "seasons": sorted(per_season), "pooled_rmse": summary,
            "per_season_rmse": per_season}  # fmt: skip


def prior_spread(priors: Mapping[int, SeasonPrior]) -> dict[str, dict[str, float]]:
    """Per rated season, the sd of the primary blended prior for players with >= 250 minutes."""
    out: dict[str, dict[str, float]] = {}
    for s, sp in sorted(priors.items()):
        keep = sp.minutes >= LOW_EXPOSURE
        o, d = sp.arms["pulse"]
        out[str(s)] = {"o": float(np.std(o[keep])), "d": float(np.std(d[keep])),
                       "players": int(keep.sum())}  # fmt: skip
    return out


def falsification(
    priors: Mapping[int, SeasonPrior], targets: Mapping[int, Target]
) -> dict[str, Any]:
    """Weighted RMSE of raw prior variants on rated seasons 2008..2022 against R(t + 1)."""
    per_season: dict[str, dict[str, dict[str, float]]] = {}
    pooled: dict[str, dict[str, list[float]]] = {
        v: {"o": [0.0, 0.0], "d": [0.0, 0.0]} for v in FALSIFY
    }
    for t in range(2008, DEV_LAST + 1):
        if t not in priors or t + 1 not in targets:
            continue
        sp = priors[t]
        o, d, exposure = targets[t + 1].lookup(sp.players)
        keep = (sp.minutes >= MIN_TRAIN_MINUTES) & (exposure > 0)
        w = np.minimum(exposure[keep], WEIGHT_CAP)
        row: dict[str, dict[str, float]] = {}
        for name, weights in FALSIFY.items():
            row[name] = {}
            for side, truth in (("o", o), ("d", d)):
                pred = pr.combine(sp.components[side], weights)[keep]
                sse = float(np.sum(w * (pred - truth[keep]) ** 2))
                row[name][side] = float(np.sqrt(sse / w.sum()))
                pooled[name][side][0] += sse
                pooled[name][side][1] += float(w.sum())
        per_season[str(t)] = row
    summary = {
        name: {side: float(np.sqrt(v[0] / v[1])) for side, v in sides.items()}
        for name, sides in pooled.items()
    }
    return {"target": "R(t+1)", "seasons": sorted(per_season), "pooled_rmse": summary,
            "per_season_rmse": per_season}  # fmt: skip


# --- Outputs ---------------------------------------------------------------------------------


def write_daily(
    path: Path,
    model: str,
    config: str,
    ratings: Mapping[int, tuple[IntArray, FloatArray, FloatArray]],
    cal: Mapping[int, tuple[int, int]],
) -> int:
    """M11 canonical rows: season s+1's every day carries season s's centered ratings."""
    seasons, days, players, os_, ds = [], [], [], [], []
    for s, (ids, o, d) in ratings.items():
        nxt = s + 1
        if nxt not in cal:
            continue
        opener, last = cal[nxt]
        for day in range(opener, last + 1):
            seasons.append(np.full(ids.size, nxt))
            days.append(np.full(ids.size, day - feat.EPOCH_ORDINAL))
            players.append(ids)
            os_.append(o)
            ds.append(d)
    table = {
        "model_id": np.full(sum(a.size for a in players), model),
        "config_hash": np.full(sum(a.size for a in players), config),
        "season": np.concatenate(seasons).astype(np.int32),
        "day": np.concatenate(days).astype(np.int64),
        "player_id": np.concatenate(players).astype(np.int64),
        "o_impact": np.concatenate(os_),
        "d_impact": np.concatenate(ds),
    }
    db = duckdb.connect()
    db.register("raw", table)
    db.execute(
        f"""COPY (
            SELECT model_id, config_hash, 'pregame' AS clock_type, season,
                   CAST(DATE '1970-01-01' + CAST(day AS INTEGER) AS DATE) AS as_of_date,
                   CAST(DATE '1970-01-01' + CAST(day - 1 AS INTEGER) AS DATE) AS fit_through,
                   player_id, o_impact, d_impact, o_impact + d_impact AS total_impact
            FROM raw ORDER BY as_of_date, player_id
        ) TO {_quote(str(path))} (FORMAT parquet, COMPRESSION zstd)"""
    )
    return int(table["day"].size)


def config_hash(payload: Mapping[str, Any]) -> str:
    return sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def library_versions() -> dict[str, str]:
    out = {"python": platform.python_version(), "numpy": np.__version__}
    for name in ("scipy", "lightgbm", "xgboost", "catboost", "duckdb"):
        out[name] = str(getattr(importlib.import_module(name), "__version__", "?"))
    return out


def code_hashes() -> dict[str, str]:
    mods = [sys.modules[__name__], feat, pr, rg, xrapm]
    return {m.__name__: _sha256(Path(m.__file__ or "")) for m in mods}


# --- Driver ------------------------------------------------------------------------------------


def run(data_root: Path, out: Path, *, allow_dirty: bool = False) -> dict[str, Any]:
    start = time.time()
    tree = xsb.tree_state()
    if tree["dirty"] and not allow_dirty:
        raise SystemExit("src/ or tests/ has uncommitted changes; commit before building")
    if out.exists():
        raise SystemExit(f"{out} exists; use a new output directory")
    versions = library_versions()  # fails closed when a GBDT library is missing
    digests: dict[str, str] = {}
    poss_dir = data_root / "processed" / POSSESSIONS_BUILD
    digests[str(poss_dir / "manifest.json")] = _sha256(poss_dir / "manifest.json")
    rows = xrapm.load_rows(data_root, poss_dir, digests=digests)
    lineups = season_grams(rows)
    del rows
    canonical = sorted(lineups.grams)
    print(f"[pulse] canonical seasons {canonical}", flush=True)

    box = feat.load_box(data_root, digests)
    zones = feat.load_zones(data_root, digests)
    cal = feat.calendar(box)
    box_seasons = sorted(cal)
    feats = {s: feat.season_centered(feat.season_features(box, s, zones)) for s in box_seasons}
    first = feat.first_seasons(box)
    del box

    plain = {k: centered_plain(lineups.grams[k], plain_fit(lineups.grams[k])) for k in canonical}
    rated_seasons = [s for s in box_seasons if s >= 2004]
    parents = sorted(
        {parent_of(s) for s in rated_seasons} | {t + 1 for t in range(2008, DEV_LAST + 1)}
    )
    targets: dict[int, Target] = {}
    for p in parents:
        targets[p] = long_run_target(p, lineups)
    print(f"[pulse] targets {time.time() - start:.0f}s", flush=True)

    models: dict[int, pr.ParentModels] = {}
    rookies: dict[int, tuple[float, float]] = {}
    parent_info: dict[str, Any] = {}
    for p in sorted({parent_of(s) for s in rated_seasons}):
        tr = training(p, targets[p], feats)
        models[p] = pr.fit_parent(tr)
        rookies[p] = rookie_mean(p, lineups, plain, first)
        parent_info[str(p)] = {
            "in_sample_parent": p in EARLY,
            "target_seasons": list(targets[p].seasons),
            "training_rows": int(tr.x.shape[0]),
            "training_seasons": sorted({int(k) for k in tr.seasons}),
            "home_per_100": targets[p].home,
            "rookie_mean": {"o": rookies[p][0], "d": rookies[p][1]},
            "ridge_alpha": models[p].alphas,
            "ridge_alpha_at_grid_edge": {
                side: sum(a >= pr.RIDGE_ALPHAS[-1] for a in v)  # upper edge only
                for side, v in models[p].alphas.items()
            },
            "training_weight_retired_share": retired_share(tr, feats, p),
        }
        print(f"[pulse] parent {p}: {tr.x.shape[0]} rows, {time.time() - start:.0f}s", flush=True)

    priors = {
        s: season_prior(feats[s], models[parent_of(s)], rookies[parent_of(s)])
        for s in rated_seasons
    }

    lambdas: dict[str, dict[str, Any]] = {}
    rated: dict[str, dict[int, Rated]] = {}
    for arm, weights in ARMS.items():
        cache: dict[tuple[int, ...], rg.RemlFit] = {}
        rated[arm] = {}
        lambdas[arm] = {}
        for s in rated_seasons:
            lam: tuple[float, float] | None = None
            if weights is not None and s in lineups.grams:
                window = reml_window(s, canonical)
                if window not in cache:
                    grams = [lineups.grams[k] for k in window]
                    ps = [aligned_prior(priors[k], arm, lineups.grams[k].ids) for k in window]
                    cache[window] = rg.reml(grams, ps, PLAIN)
                fit = cache[window]
                lam = (fit.lam_o, fit.lam_d)
                lambdas[arm][str(s)] = {
                    "window": list(window), "lambda_o": fit.lam_o, "lambda_d": fit.lam_d,
                    "evaluations": fit.evaluations, "converged": fit.converged,
                }  # fmt: skip
            rated[arm][s] = rate_season(s, arm, priors[s], lineups, lam)
        print(f"[pulse] arm {arm} {time.time() - start:.0f}s", flush=True)

    falsify = falsification(priors, targets)
    falsify_season = falsification_season(priors, lineups, plain)
    spread = prior_spread(priors)

    out.mkdir(parents=True)
    cols: dict[str, list[Any]] = {k: [] for k in (
        "arm", "season", "player_id", "minutes", "poss", "parent", "in_sample_parent",
        "prior_only_season", "o_prior_centered", "d_prior_centered", "o", "d", "net",
        "o_update", "d_update",
        "lambda_o", "lambda_d", "center_o", "center_d")}  # fmt: skip
    daily_counts: dict[str, int] = {}
    centering: dict[str, dict[str, list[float]]] = {}
    for arm in ARMS:
        centered: dict[int, tuple[IntArray, FloatArray, FloatArray]] = {}
        centering[arm] = {}
        for s in rated_seasons:
            r = rated[arm][s]
            sp = priors[s]
            dec = decompose(r, sp)
            o, d, mo, md = dec.o, dec.d, dec.center_o, dec.center_d
            centered[s] = (r.players, o, d)
            centering[arm][str(s)] = [mo, md]
            pos = np.minimum(np.searchsorted(sp.players, r.players), sp.players.size - 1)
            hit = sp.players[pos] == r.players
            n = r.players.size
            cols["arm"].append(np.full(n, arm))
            cols["season"].append(np.full(n, s))
            cols["player_id"].append(r.players)
            cols["minutes"].append(np.where(hit, sp.minutes[pos], 0.0))
            cols["poss"].append(np.where(hit, sp.poss[pos], 0.0))
            cols["parent"].append(np.full(n, parent_of(s)))
            cols["in_sample_parent"].append(np.full(n, parent_of(s) in EARLY))
            cols["prior_only_season"].append(np.full(n, r.prior_only))
            cols["o_prior_centered"].append(dec.o_prior_centered)
            cols["d_prior_centered"].append(dec.d_prior_centered)
            cols["o"].append(o)
            cols["d"].append(d)
            cols["net"].append(o + d)
            cols["o_update"].append(dec.o_update)
            cols["d_update"].append(dec.d_update)
            cols["lambda_o"].append(np.full(n, r.lam[0]))
            cols["lambda_d"].append(np.full(n, r.lam[1]))
            cols["center_o"].append(np.full(n, mo))
            cols["center_d"].append(np.full(n, md))
        params = {"contract": CONTRACT, "arm": arm, "lambdas": lambdas[arm],
                  "parents": parent_info, "versions": versions}  # fmt: skip
        daily_counts[arm] = write_daily(
            out / f"{MODEL_IDS[arm]}.parquet", MODEL_IDS[arm], config_hash(params), centered, cal
        )
    xrapm.write_parquet(
        out / "season_ratings.parquet", {k: np.concatenate(v) for k, v in cols.items()}
    )

    comp: dict[str, list[Any]] = {"season": [], "player_id": [], "minutes": [], "group": []}
    for s in rated_seasons:
        sp = priors[s]
        comp["season"].append(np.full(sp.players.size, s))
        comp["player_id"].append(sp.players)
        comp["minutes"].append(sp.minutes)
        comp["group"].append(np.array([pr.player_group(int(p)) for p in sp.players]))
        for side in ("o", "d"):
            for name, values in sp.components[side].items():
                comp.setdefault(f"{side}_{name}", []).append(values)
    xrapm.write_parquet(out / "priors.parquet", {k: np.concatenate(v) for k, v in comp.items()})

    parameters = {
        "contract": CONTRACT,
        "arms": {a: (None if w is None else dict(w)) for a, w in ARMS.items()},
        "model_ids": MODEL_IDS,
        "plain_penalties": {"o": PLAIN[0], "d": PLAIN[1], "home": HOME_PENALTY},
        "parents": parent_info,
        "lambdas": lambdas,
        "centering": centering,
        "falsification": falsify,
        "falsification_season": falsify_season,
        "prior_spread": spread,
        "lineup_rows": {str(k): v for k, v in lineups.rows.items()},
        "versions": versions,
    }
    (out / "parameters.json").write_text(json.dumps(parameters, indent=1, sort_keys=True))
    outputs = {p.name: _sha256(p) for p in sorted(out.glob("*.parquet"))}
    manifest = {
        "contract": CONTRACT,
        "inputs_sha256": digests,
        "code_sha256": code_hashes(),
        "git_commit": tree["git_commit"],
        "tree_dirty": tree["dirty"],
        "outputs_sha256": outputs,
        "parameters_sha256": _sha256(out / "parameters.json"),
        "daily_rows": daily_counts,
        "runtime_seconds": round(time.time() - start, 1),
        "peak_rss_bytes": xrapm.peak_rss_bytes(),
        "versions": versions,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True))
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args()
    manifest = run(args.data_root, args.out, allow_dirty=args.allow_dirty)
    print(json.dumps({k: manifest[k] for k in ("runtime_seconds", "peak_rss_bytes")}))


if __name__ == "__main__":
    main()
