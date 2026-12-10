"""Current PULSE build (#360; specification §3.5 to §3.8, amended at #475).

Stages:
- ``fit``: exact block-filter MLE of theta on the pinned window. The filter starts cold at the
  2018-19 opener (burn-in). The likelihood counts regular-season directed stints of 2019-20 to
  2022-23 (dates before 2023-07-01). The primary theta and the ``drift-season`` theta (q = 0)
  are each fit from two starts. A runtime guard stops the fit if one window pass exceeds 120 s.
- ``build``: one full-history pass per Kalman arm from the 2004-05 opener with the frozen theta.
  Writes daily M11 parquets (carried forward on dates without games), a descriptive table with
  prior, deviation and posterior uncertainty, and a manifest.

Stints (§3.1): a maximal run of consecutive possession rows on one date with the same ten
players gives two directed observations, one per offense, with n possessions and y points.
Their order within a stint is home offense first; within a date the order does not affect
the posterior or the counted likelihood (§3.6).

Usage:
    python -m bil.models.pulse.current fit <data_root> <out.json>
    python -m bil.models.pulse.current build <data_root> <out_dir> --theta <fit.json>
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import time
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models.lebron.luck import _quote, _sha256
from bil.models.pulse import features as feat
from bil.models.pulse import kalman as K
from bil.models.pulse import prior as pr
from bil.models.pulse import rolling as rl
from bil.models.pulse import season as ss
from bil.models.xpm import rapm as xrapm
from bil.models.xpm import stack_build as xsb

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

CONTRACT = "pulse-current-issue-360-v1"
CUTOFF = date(2023, 7, 1).toordinal()
MLE_BURN_IN = 2018
MLE_FIRST = 2019
MLE_LAST = 2022
THETA_SOURCE = "block-mle-2019-2022"
GUARD_SECONDS = 120.0
LEVEL_DAYS = 30
FIRST_LEVEL = 105.0  # Original: mu for 2004-05 dates before any earlier row (burn-in only)
WINDOW = 250
EVICT_EVERY = 28
MODEL_IDS = {
    "current_pulse": "current_pulse",
    "current-ridge": "current_pulse_current_ridge",
    "current-lgbm": "current_pulse_current_lgbm",
    "current-ridge-lgbm": "current_pulse_current_ridge_lgbm",
    "kalman-off": "current_pulse_kalman_off",
    "kalman-diag": "current_pulse_kalman_diag",
    "drift-season": "current_pulse_drift_season",
}
PRIOR_OF = {  # Kalman arm -> rolling prior arm
    "current_pulse": "current_pulse",
    "current-ridge": "current-ridge",
    "current-lgbm": "current-lgbm",
    "current-ridge-lgbm": "current-ridge-lgbm",
    "kalman-off": "current_pulse",
    "kalman-diag": "current_pulse",
    "drift-season": "current_pulse",
}


# --- Stints ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Directed:
    """Directed stint observations in processing order."""

    day: IntArray
    season: IntArray
    playoff: NDArray[np.bool_]
    offense: IntArray  # (m, 5) player ids
    defense: IntArray
    n: FloatArray
    points: FloatArray
    home: FloatArray  # offense_home: +1, -1 or 0

    def __len__(self) -> int:
        return int(self.day.size)

    def subset(self, mask: NDArray[np.bool_]) -> Directed:
        return Directed(*(getattr(self, f.name)[mask] for f in dataclasses.fields(self)))


def directed_stints(rows: xrapm.XpmRows) -> Directed:
    """Aggregate possession rows into directed stint observations (spec §3.1)."""
    ten = np.sort(np.concatenate([rows.offense, rows.defense], axis=1), axis=1)
    change = np.r_[True, (np.diff(rows.day) != 0) | np.any(np.diff(ten, axis=0) != 0, axis=1)]
    stint = np.cumsum(change) - 1
    off_key = rows.offense.min(axis=1)
    order = np.lexsort((off_key, stint))
    st, ok = stint[order], off_key[order]
    start = np.r_[True, (np.diff(st) != 0) | (np.diff(ok) != 0)]
    group = np.cumsum(start) - 1
    first = order[start]
    n = np.bincount(group).astype(np.float64)
    points = np.bincount(group, rows.y["y_raw"][order] / 100.0)
    home = rows.controls["offense_home"][first]
    # Home offense first within each stint.
    obs_order = np.lexsort((-home, stint[first]))
    first = first[obs_order]
    return Directed(
        rows.day[first], rows.season[first], rows.playoff[first],
        rows.offense[first], rows.defense[first], n[obs_order], points[obs_order],
        home[obs_order],
    )  # fmt: skip


def level(obs: Directed) -> dict[int, float]:
    """mu_d (§3.6): 100 * points / possessions over observations in the 30 days before d within
    the season; early in a season the window extends into the end of the latest earlier season's
    regular season (its playoff rows are excluded from the carryover; #360 review). Keyed by
    every processed date."""
    days = np.unique(obs.day)
    pts = np.bincount(np.searchsorted(days, obs.day), obs.points)
    nn = np.bincount(np.searchsorted(days, obs.day), obs.n)
    playoff_day = np.zeros(days.size, dtype=bool)
    playoff_day[np.searchsorted(days, obs.day[obs.playoff])] = True
    season_of = {int(d): int(s) for d, s in zip(obs.day, obs.season, strict=True)}
    by_season: dict[int, list[int]] = {}
    for k, d in enumerate(days.tolist()):
        by_season.setdefault(season_of[d], []).append(k)
    seasons = sorted(by_season)
    out: dict[int, float] = {}
    for si, s in enumerate(seasons):
        idx = np.array(by_season[s])
        sd = days[idx]
        opener = int(sd[0])
        prev = [k for k in by_season[seasons[si - 1]] if not playoff_day[k]] if si > 0 else []
        prev_last = int(days[prev[-1]]) if prev else None
        for d in sd.tolist():
            sel = idx[(sd >= d - LEVEL_DAYS) & (sd < d)]
            num, den = float(pts[sel].sum()), float(nn[sel].sum())
            elapsed = d - opener
            if elapsed < LEVEL_DAYS and prev_last is not None:
                pdays = days[prev]
                psel = np.array(prev)[pdays > prev_last - (LEVEL_DAYS - elapsed)]
                num += float(pts[psel].sum())
                den += float(nn[psel].sum())
            out[d] = 100.0 * num / den if den > 0 else FIRST_LEVEL
    return out


# --- Panel -------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Context:
    obs: Directed
    priors: Mapping[int, list[rl.DatePrior]]
    homes: Mapping[int, float]  # parent -> home coefficient of R(parent)
    mu: Mapping[int, float]
    ids: IntArray  # Kalman player index -> player id


def _prior_at(
    dates: Sequence[rl.DatePrior], days: Sequence[int], day: int, playoff: bool
) -> rl.DatePrior:
    if playoff:
        return dates[-1]
    k = bisect_left(days, day)
    return dates[min(k, len(dates) - 2)] if len(dates) > 1 else dates[-1]


def panel(ctx: Context, arm: str, include: NDArray[np.bool_] | None) -> K.Panel:
    """The Kalman panel with z for one prior arm (§3.6)."""
    obs = ctx.obs
    z = 100.0 * obs.points / obs.n
    pidx_o = np.searchsorted(ctx.ids, obs.offense)
    pidx_d = np.searchsorted(ctx.ids, obs.defense)
    cuts = np.flatnonzero(np.diff(obs.day) != 0) + 1
    for rows in np.split(np.arange(len(obs)), cuts):
        if rows.size == 0:
            continue
        day, po = int(obs.day[rows[0]]), bool(obs.playoff[rows[0]])
        s = int(obs.season[rows[0]])
        dates = ctx.priors[s]
        dp = _prior_at(dates, [d.day for d in dates], day, po)
        po_o, _ = dp.lookup(arm, obs.offense[rows].ravel())
        _, pd_d = dp.lookup(arm, obs.defense[rows].ravel())
        h = ctx.homes[ss.parent_of(s)]
        z[rows] -= ctx.mu[day] + h * obs.home[rows]
        z[rows] -= po_o.reshape(-1, 5).sum(axis=1)
        z[rows] += pd_d.reshape(-1, 5).sum(axis=1)
    return K.Panel(obs.day, obs.season, obs.day, pidx_o, pidx_d, z, obs.n, ctx.ids.size, include)


# --- Inputs ------------------------------------------------------------------------------------


@dataclass(slots=True)
class Inputs:
    obs: Directed
    box: feat.Box
    zones: dict[tuple[str, int], FloatArray]
    parents: rl.Parents
    homes: dict[int, float]
    first: dict[int, int]
    digests: dict[str, str]
    parent_info: dict[str, Any]


def load_inputs(data_root: Path, rated: Sequence[int]) -> Inputs:
    """Rows, box logs, shot zones and the Season PULSE v4 parents needed by ``rated`` seasons.

    Parents are refit with the Season PULSE code, which is deterministic (single-thread GBDTs,
    fixed seeds), so they equal the ``pulse-season-v4`` parents.
    """
    digests: dict[str, str] = {}
    poss_dir = data_root / "processed" / ss.POSSESSIONS_BUILD
    digests[str(poss_dir / "manifest.json")] = _sha256(poss_dir / "manifest.json")
    rows = xrapm.load_rows(data_root, poss_dir, digests=digests)
    lineups = ss.season_grams(rows)
    obs = directed_stints(rows)
    del rows
    box = feat.load_box(data_root, digests)
    zones_tbl = feat.load_zones(data_root, digests)
    box_seasons = sorted(feat.calendar(box))
    feats = {s: feat.season_centered(feat.season_features(box, s, zones_tbl)) for s in box_seasons}
    first = feat.first_seasons(box)
    canonical = sorted(lineups.grams)
    plain = {
        k: ss.centered_plain(lineups.grams[k], ss.plain_fit(lineups.grams[k])) for k in canonical
    }
    models: dict[int, pr.ParentModels] = {}
    rookies: dict[int, tuple[float, float]] = {}
    homes: dict[int, float] = {}
    info: dict[str, Any] = {}
    for p in sorted({ss.parent_of(s) for s in rated}):
        target = ss.long_run_target(p, lineups)
        tr = ss.training(p, target, feats)
        models[p] = pr.fit_parent(tr, pr.MODELS)
        rookies[p] = ss.rookie_mean(p, lineups, plain, first)
        homes[p] = target.home
        info[str(p)] = {"home_per_100": target.home, "rookie_mean": list(rookies[p]),
                        "ridge_alpha": models[p].alphas, "training_rows": int(tr.x.shape[0]),
                        "in_sample_parent": p in ss.EARLY}  # fmt: skip
        print(f"[current] parent {p}", flush=True)
    zones = rl.load_game_zones(data_root, box_seasons, digests)
    return Inputs(obs, box, zones, rl.Parents(models, rookies), homes, first, digests, info)


def context(inp: Inputs, seasons: Sequence[int]) -> Context:
    obs = inp.obs.subset(np.isin(inp.obs.season, seasons))
    priors = rl.rolling_priors(inp.box, inp.zones, inp.parents, seasons, inp.first)
    ids = np.unique(np.r_[obs.offense.ravel(), obs.defense.ravel()])
    # The level reads all rows (strictly before each date), so a season's first days can use
    # the end of the latest earlier season even when that season is outside ``seasons``.
    return Context(obs, priors, inp.homes, level(inp.obs), ids)


# --- Fit ---------------------------------------------------------------------------------------


def start_theta(obs: Directed) -> K.Theta:
    """§3.6 starting values; sigma2 = Var(points per possession) over the window's regular
    season, computed from the stints' per-possession means (an approximation, start only)."""
    reg = ~obs.playoff
    ppp = obs.points[reg] / obs.n[reg]
    var = float(np.average((ppp - np.average(ppp, weights=obs.n[reg])) ** 2, weights=obs.n[reg]))
    var *= float(np.average(obs.n[reg]))  # per-possession variance from per-stint means
    return K.Theta(var, 1.0 / 365.0, 1.0 / 365.0, 1.0, 1.0, 4.0, 4.0)


def _fit_json(f: K.ThetaFit) -> dict[str, Any]:
    return {"loglik": f.loglik, "observations": f.observations, "iterations": f.iterations,
            "evaluations": f.evaluations, "converged": f.converged, "message": f.message,
            "seconds": round(f.seconds, 1), "theta": dataclasses.asdict(f.theta)}  # fmt: skip


def _fit_load(d: Mapping[str, Any]) -> K.ThetaFit:
    return K.ThetaFit(K.Theta(**d["theta"]), d["loglik"], d["observations"], d["iterations"],
                      d["evaluations"], d["converged"], d["message"], d["seconds"])  # fmt: skip


def fit(data_root: Path, out: Path, workers: int) -> dict[str, Any]:
    t0 = time.time()
    tree = xsb.tree_state()
    if tree["dirty"]:
        raise SystemExit("src/ or tests/ has uncommitted changes; commit before fitting")
    seasons = list(range(MLE_BURN_IN, MLE_LAST + 1))
    inp = load_inputs(data_root, seasons)
    ctx = context(inp, seasons)
    obs = ctx.obs
    include = (~obs.playoff) & (obs.season >= MLE_FIRST) & (obs.day < CUTOFF)
    p = panel(ctx, "current_pulse", include)
    start = start_theta(obs.subset(include))
    kw: dict[str, Any] = {"window": WINDOW, "evict_every": EVICT_EVERY, "capacity": K.CAPACITY}
    t = time.time()
    probe = K.block_filter(p, start, **kw)
    seconds = time.time() - t
    print(f"[current] window pass {seconds:.1f}s, max cohort {probe.max_cohort}", flush=True)
    result: dict[str, Any] = {
        "contract": CONTRACT, "theta_source": THETA_SOURCE, "git_commit": tree["git_commit"],
        "window": {"burn_in": MLE_BURN_IN, "loglik_seasons": [MLE_FIRST, MLE_LAST],
                   "observations": int(include.sum()), "directed_total": len(obs),
                   "last_date": str(date.fromordinal(int(np.max(obs.day[include]))))},
        "pass_seconds": round(seconds, 1), "max_cohort_window": probe.max_cohort,
        "start": dataclasses.asdict(start), "parents": inp.parent_info,
    }  # fmt: skip
    if seconds > GUARD_SECONDS:
        result["guard"] = "fired: stopped before fitting"
        out.write_text(json.dumps(result, indent=1, sort_keys=True))
        raise SystemExit(f"window pass took {seconds:.0f}s > {GUARD_SECONDS:.0f}s; stopped")
    fits: dict[str, Any] = {}
    # Checkpoint: every completed start is saved, and a rerun with the same output resumes
    # (only for the same commit and window; otherwise the checkpoint is ignored).
    ck_path = out.with_suffix(".partial.json")
    key = {"git_commit": tree["git_commit"], "observations": int(include.sum())}
    ck: dict[str, Any] = {"key": key}
    if ck_path.exists():
        old = json.loads(ck_path.read_text())
        if old.get("key") == key:
            ck = old

    def log(msg: str) -> None:
        print(time.strftime("%H:%M:%S"), msg, flush=True)

    with ProcessPoolExecutor(workers, initializer=K.init_worker, initargs=(p,)) as pool:
        for name, drift in (("primary", True), ("drift-season", False)):
            saved = ck.setdefault(name, [])

            def keep(f: K.ThetaFit, saved: list[dict[str, Any]] = saved, name: str = name) -> None:
                saved.append(_fit_json(f))
                ck_path.write_text(json.dumps(ck, indent=1, sort_keys=True))
                log(f"[current] {name} start done {saved[-1]}")

            ms = K.fit_multistart(p, start, pool=pool, filter_kw=kw, drift=drift,
                                  done=[_fit_load(d) for d in saved], on_fit=keep,
                                  log=log)  # fmt: skip
            fits[name] = {
                "theta": dataclasses.asdict(ms.best.theta),
                "loglik": ms.best.loglik,
                "starts_agree": ms.agree,
                "fits": [_fit_json(f) for f in ms.fits],
            }
            print(f"[current] {name}: {fits[name]['theta']} agree={ms.agree}", flush=True)
    result["fits"] = fits
    result["runtime_seconds"] = round(time.time() - t0, 1)
    result["peak_rss_bytes"] = xrapm.peak_rss_bytes()
    out.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
    if not all(f["starts_agree"] for f in fits.values()):
        raise SystemExit("multi-start disagreement; stopping before the build (spec §3.6)")
    return result


# --- Build -------------------------------------------------------------------------------------


@dataclass(slots=True)
class States:
    """Post-update filter states, one per processed date (the state through that date)."""

    players: int
    q: FloatArray  # (2,) daily drift used by the arm (0 for drift-season)
    qoff: FloatArray  # (2,) offseason jump
    days: list[int] = dataclasses.field(default_factory=list)
    seasons: list[int] = dataclasses.field(default_factory=list)
    delta: list[FloatArray] = dataclasses.field(default_factory=list)
    var: list[FloatArray] = dataclasses.field(default_factory=list)

    def at(self, day: int, season: int) -> tuple[FloatArray, FloatArray]:
        """The as-of state for ``day`` (pregame): the state through the last processed date
        strictly before ``day``, with the drift model carried forward to ``day``. It depends on
        no processed date at or after ``day`` (#360 review: no future drift or debuts)."""
        k = bisect_left(self.days, day) - 1
        if k < 0:
            return np.zeros((2, self.players)), np.full((2, self.players), np.nan)
        add = self.q * (day - self.days[k]) + self.qoff * (season - self.seasons[k])
        return self.delta[k].astype(np.float64), self.var[k] + add[:, None]


def run_filter(p: K.Panel, arm: str, theta: K.Theta, *, diag: bool = False
               ) -> tuple[States, K.FilterResult]:  # fmt: skip
    drift = arm != "drift-season"
    st = States(p.players, np.array([theta.q_o, theta.q_d]) if drift else np.zeros(2),
                np.array([theta.qoff_o, theta.qoff_d]))  # fmt: skip

    def snap(d: int, s: int, de: FloatArray, v: FloatArray, se: NDArray[np.bool_]) -> None:
        st.days.append(d)
        st.seasons.append(s)
        st.delta.append(de.astype(np.float32))
        st.var.append(v.astype(np.float32))

    if arm == "kalman-diag" or diag:
        res = K.diag_filter(p, theta, snapshot=snap, drift=drift, snapshot_after=True)
    else:
        res = K.block_filter(p, theta, window=WINDOW, evict_every=EVICT_EVERY,
                             capacity=K.CAPACITY, snapshot=snap, drift=drift,
                             snapshot_after=True)  # fmt: skip
    return st, res


def build(data_root: Path, out: Path, theta_path: Path) -> dict[str, Any]:
    t0 = time.time()
    tree = xsb.tree_state()
    if tree["dirty"]:
        raise SystemExit("src/ or tests/ has uncommitted changes; commit before building")
    if out.exists():
        raise SystemExit(f"{out} exists; use a new output directory")
    fitted = json.loads(theta_path.read_text())
    thetas = {
        arm: K.Theta(
            **fitted["fits"]["drift-season" if arm == "drift-season" else "primary"]["theta"]
        )
        for arm in MODEL_IDS
    }
    inp = load_inputs(data_root, list(range(2004, 2026)))
    cal = feat.calendar(inp.box)
    seasons = [s for s in sorted(cal) if s >= 2004]
    ctx = context(inp, seasons)
    out.mkdir(parents=True)
    t = time.time()
    first_two = np.isin(ctx.obs.season, seasons[:2])
    K.block_filter(panel(ctx, "current_pulse", None).head(int(first_two.sum())), thetas["current_pulse"],
                   window=WINDOW, evict_every=EVICT_EVERY, capacity=K.CAPACITY)  # fmt: skip
    projected = (time.time() - t) * len(ctx.obs) / max(int(first_two.sum()), 1)
    print(f"[current] projected full pass {projected:.0f}s", flush=True)
    # §3.7 runtime guard (preregistered): beyond 3 h, current_pulse and drift-season use the
    # diagonal filter, the manifest records filter = "diag", and kalman-diag (then identical) is
    # dropped. The 120 s MLE-window guard is enforced separately by ``fit``.
    fallback = projected > 3 * 3600
    filter_used = "diag" if fallback else "block"
    print(f"[current] filter {filter_used}", flush=True)
    summary: dict[str, Any] = {"projected_full_pass_seconds": round(projected, 1),
                               "filter": filter_used}  # fmt: skip
    daily_rows: dict[str, int] = {}
    desc: dict[str, list[Any]] = {k: [] for k in (
        "arm", "season", "as_of_date", "player_id", "o_prior", "d_prior", "o_delta", "d_delta",
        "o_delta_centered", "d_delta_centered", "o_std", "d_std", "o", "d")}  # fmt: skip
    for arm, model_id in MODEL_IDS.items():
        if fallback and arm == "kalman-diag":
            continue
        p = panel(ctx, PRIOR_OF[arm], None)
        if arm == "kalman-off":
            st = States(ctx.ids.size, np.zeros(2), np.zeros(2))
            res = None
        else:
            st, res = run_filter(p, arm, thetas[arm], diag=fallback)
        if res is not None:
            summary[arm] = {"max_cohort": res.max_cohort, "evictions": res.evictions,
                            "reentries": res.reentries, "loglik_all": res.loglik,
                            "max_final_var": float(np.nanmax(res.var)), **res.extra}  # fmt: skip
        daily_rows[arm] = write_arm(out / f"{model_id}.parquet", model_id, arm, ctx, st, cal,
                                    seasons, desc if arm == "current_pulse" else None,
                                    config_hash={"theta": dataclasses.asdict(thetas[arm]),
                                                 "arm": arm, "contract": CONTRACT})  # fmt: skip
        print(f"[current] {arm} {time.time() - t0:.0f}s", flush=True)
    xrapm.write_parquet(out / "current_ratings.parquet",
                        {k: np.concatenate(v) for k, v in desc.items()})  # fmt: skip
    parameters = {"contract": CONTRACT, "thetas": {a: dataclasses.asdict(t) for a, t in thetas.items()},
                  "theta_fit": fitted, "parents": inp.parent_info, "summary": summary,
                  "model_ids": MODEL_IDS, "prior_of": PRIOR_OF,
                  "versions": ss.library_versions()}  # fmt: skip
    (out / "parameters.json").write_text(
        json.dumps(parameters, indent=1, sort_keys=True, default=str)
    )
    manifest = {
        "contract": CONTRACT,
        "inputs_sha256": inp.digests,
        "theta_sha256": _sha256(theta_path),
        "code_sha256": {m.__name__: _sha256(Path(m.__file__ or "")) for m in (K, rl, ss, feat, pr)}
        | {__name__: _sha256(Path(__file__))},
        "git_commit": tree["git_commit"],
        "outputs_sha256": {q.name: _sha256(q) for q in sorted(out.glob("*.parquet"))},
        "parameters_sha256": _sha256(out / "parameters.json"),
        "daily_rows": daily_rows,
        "runtime_seconds": round(time.time() - t0, 1),
        "peak_rss_bytes": xrapm.peak_rss_bytes(),
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True))
    return manifest


def rate_day(
    o_prior: FloatArray, d_prior: FloatArray, o_delta: FloatArray, d_delta: FloatArray,
    weights: FloatArray,
) -> tuple[FloatArray, FloatArray, float, float]:  # fmt: skip
    """(o, d, center_o, center_d): o = o_prior + o_delta - center_o with center_o the
    ``weights``-weighted mean of o_prior + o_delta (0 when every weight is 0), so
    o == o_prior + (o_delta - center_o) identically (#360 review)."""
    ro, rd = o_prior + o_delta, d_prior + d_delta
    co = cd = 0.0
    if weights.sum() > 0:
        co = float(np.sum(weights * ro) / weights.sum())
        cd = float(np.sum(weights * rd) / weights.sum())
    return ro - co, rd - cd, co, cd


def write_arm(
    path: Path, model_id: str, arm: str, ctx: Context, st: States,
    cal: Mapping[int, tuple[int, int]], seasons: Sequence[int],
    desc: dict[str, list[Any]] | None, config_hash: Mapping[str, Any],
) -> int:  # fmt: skip
    """Daily rows from each opener to the last regular-season date: o = p + delta, centered per
    date (possession-weighted over players with centering weight), carried forward between game
    dates through the as-of prior and state (§3.8)."""
    prior_arm = PRIOR_OF[arm]
    cols: dict[str, list[Any]] = {k: [] for k in ("season", "day", "player_id", "o", "d", "u")}
    s0 = config_hash.get("theta", {})
    entry = float(s0.get("s0_o", np.nan)) + float(s0.get("s0_d", np.nan))
    for s in seasons:
        by_day = {dp.day: dp for dp in ctx.priors[s][:-1]}  # every calendar day (rolling.py)
        game_days = {int(d) for d in np.unique(ctx.obs.day[ctx.obs.season == s])}
        opener, last = cal[s]
        for day in range(opener, last + 1):
            dp = by_day[day]
            if dp.players.size == 0:
                continue
            o, d = dp.o[prior_arm], dp.d[prior_arm]
            delta, var = st.at(day, s)
            pos = np.searchsorted(ctx.ids, dp.players)
            pos = np.minimum(pos, ctx.ids.size - 1)
            known = ctx.ids[pos] == dp.players
            do = np.where(known, delta[0][pos], 0.0)
            dd = np.where(known, delta[1][pos], 0.0)
            ro, rd, co, cd = rate_day(o, d, do, dd, dp.weights)
            cols["season"].append(np.full(ro.size, s))
            cols["day"].append(np.full(ro.size, day - feat.EPOCH_ORDINAL))
            cols["player_id"].append(dp.players)
            cols["o"].append(ro)
            cols["d"].append(rd)
            vo = np.where(known, var[0][pos], np.nan)
            vd = np.where(known, var[1][pos], np.nan)
            # Posterior sd of net = o + d from the marginal variances: sqrt(var_o + var_d). This
            # omits each player's posterior O-D covariance 2 Cov(o_i, d_i), which the block
            # filter carries in the cohort but does not export (documented approximation; exact
            # for kalman-diag). Unseen players get the entry variance s0_O + s0_D.
            cols["u"].append(np.sqrt(np.where(np.isfinite(vo + vd), vo + vd, entry)))
            if desc is not None and day in game_days:
                desc["arm"].append(np.full(ro.size, arm))
                desc["season"].append(np.full(ro.size, s))
                desc["as_of_date"].append(np.full(ro.size, day - feat.EPOCH_ORDINAL))
                desc["player_id"].append(dp.players)
                desc["o_prior"].append(o)
                desc["d_prior"].append(d)
                desc["o_delta"].append(do)
                desc["d_delta"].append(dd)
                desc["o_delta_centered"].append(do - co)
                desc["d_delta_centered"].append(dd - cd)
                desc["o_std"].append(np.sqrt(vo))
                desc["d_std"].append(np.sqrt(vd))
                desc["o"].append(ro)
                desc["d"].append(rd)
    table = {k: np.concatenate(v) for k, v in cols.items()}
    unc = ", u AS uncertainty_std" if arm != "kalman-off" else ""
    n = table["day"].size
    table["model_id"] = np.full(n, model_id)
    table["config_hash"] = np.full(n, ss.config_hash(config_hash))
    db = duckdb.connect()
    db.register("raw", table)
    db.execute(
        f"""COPY (
            SELECT model_id, config_hash, 'pregame' AS clock_type, CAST(season AS INTEGER) AS season,
                   CAST(DATE '1970-01-01' + CAST(day AS INTEGER) AS DATE) AS as_of_date,
                   CAST(DATE '1970-01-01' + CAST(day - 1 AS INTEGER) AS DATE) AS fit_through,
                   player_id, o AS o_impact, d AS d_impact, o + d AS total_impact{unc}
            FROM raw ORDER BY as_of_date, player_id
        ) TO {_quote(str(path))} (FORMAT parquet, COMPRESSION zstd)"""
    )
    return int(n)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fit")
    f.add_argument("data_root", type=Path)
    f.add_argument("out", type=Path)
    f.add_argument("--workers", type=int, default=8)
    b = sub.add_parser("build")
    b.add_argument("data_root", type=Path)
    b.add_argument("out", type=Path)
    b.add_argument("--theta", type=Path, required=True)
    args = parser.parse_args()
    if args.cmd == "fit":
        fit(args.data_root, args.out, args.workers)
    else:
        m = build(args.data_root, args.out, args.theta)
        print(json.dumps({k: m[k] for k in ("runtime_seconds", "peak_rss_bytes")}))


if __name__ == "__main__":
    main()
