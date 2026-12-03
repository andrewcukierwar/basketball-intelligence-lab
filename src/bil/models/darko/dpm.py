"""DARKO Box DPM and decayed prior-informed on-court DPM engine (M9.4 / #299).

Implements two coupled layers on top of the per-stat Kalman box-skill engine:
1. **Box DPM** (``fit_box_dpm`` / ``predict_box_dpm``): maps strictly as-of Kalman box-skill
   projections + chronological age + experience + skill uncertainty to offensive and defensive
   impact per 100 possessions. Supports pure-NumPy exposure-weighted ``ridge``, regularized
   ``gbdt`` (``GBDTModel``), and ``blend``, trained strictly against independent pre-2023
   multi-season RAPM targets (``issue-28-v1``) — never published DARKO or EPM labels.
2. **Decayed Prior-Informed On-Court DPM** (``fit_dpm_as_of``): fits an exponentially decayed
   two-penalty sparse ridge RAPM centered on the daily Box DPM prior using only possessions
   played strictly before ``cutoff``, and reports explicit diagonal posterior uncertainty
   ``(offense_std, defense_std, total_std)`` combining Box DPM uncertainty with effective
   decayed on-court possession precision.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from bil.features.box import FEATURES, Appearance, Feature
from bil.models.darko.aging import AgeCurve, player_age_years
from bil.models.darko.kalman_skills import (
    MIN_VAR,
    OFFSEASON_GAP_DAYS,
    SkillSnapshot,
    StatKalmanParams,
    _PlayerStatState,
)
from bil.models.rapm.multiseason import Analysis, PlayerFit, Temporal, predict

FloatArray = NDArray[np.float64]
ModelKind = Literal["ridge", "gbdt", "blend"]

DEFAULT_AGE_FALLBACK = 26.0
DEFAULT_RESIDUAL_POSS_VAR = 12_000.0  # approx Var(100 * possession_points)

BOX_DPM_FEATURE_NAMES: tuple[str, ...] = (
    *(f.code for f in FEATURES),
    "age",
    "log_career_minutes",
    "mean_post_var_ratio",
)


class KalmanSkillTracker:
    """Incremental chronological Kalman skill tracker for fast multi-cutoff replay.

    Produces snapshots mathematically identical to ``project_skills_as_of`` while processing
    each appearance at most once as ``cutoff`` advances monotonically.
    """

    def __init__(
        self,
        appearances: Sequence[Appearance],
        params: Mapping[str, StatKalmanParams],
        birthdates: Mapping[str, date],
        *,
        aging_curves: Mapping[str, AgeCurve] | None = None,
        features: Sequence[Feature] = FEATURES,
    ) -> None:
        self.params = dict(params)
        self.birthdates = dict(birthdates)
        self.aging_curves = dict(aging_curves) if aging_curves else None
        self.features = tuple(features)
        self.codes = tuple(f.code for f in self.features)

        self._sorted = sorted(appearances, key=lambda a: (a.game_date, a.player_id, a.game_id))
        self._cursor = 0
        self._last_cutoff: date | None = None

        self._games_played: dict[str, int] = defaultdict(int)
        self._career_min: dict[str, float] = defaultdict(float)
        self._states: dict[str, dict[str, _PlayerStatState]] = {c: {} for c in self.codes}

    def advance_to(self, cutoff: date) -> SkillSnapshot:
        """Advance internal Kalman state strictly before ``cutoff`` and project to ``cutoff``."""
        if self._last_cutoff is not None and cutoff < self._last_cutoff:
            raise ValueError(
                f"KalmanSkillTracker requires monotonic cutoffs ({cutoff} < {self._last_cutoff})"
            )
        self._last_cutoff = cutoff

        n = len(self._sorted)
        while self._cursor < n and self._sorted[self._cursor].game_date < cutoff:
            day = self._sorted[self._cursor].game_date
            end = self._cursor
            while end < n and self._sorted[end].game_date == day:
                end += 1

            day_apps = self._sorted[self._cursor : end]
            for app in day_apps:
                self._games_played[app.player_id] += 1
                self._career_min[app.player_id] += app.minutes_ms / 60_000.0

            # Batch updates per day so same-day games never see each other.
            for feat in self.features:
                p = self.params[feat.code]
                curve = self.aging_curves.get(feat.code) if self.aging_curves else None
                st_map = self._states[feat.code]
                updates: list[tuple[str, float, float, float | None]] = []
                for app in day_apps:
                    num = feat.numerator(app)
                    den = feat.denominator(app)
                    if num is None or den is None or den <= 0:
                        continue
                    y = feat.scale * float(num) / float(den)
                    w = float(den)
                    age = player_age_years(self.birthdates.get(app.player_id), day)
                    st = st_map.get(app.player_id)
                    if st is None:
                        pm, pv = p.prior_mean, p.prior_var
                    else:
                        dt = max(0, (day - st.last_date).days) if st.last_date is not None else 0
                        is_off = dt > OFFSEASON_GAP_DAYS
                        drift = curve.drift(st.last_age, age) if curve is not None else 0.0
                        if is_off:
                            pm = (1.0 - p.rho_off) * st.mean + p.rho_off * p.prior_mean + drift
                            pv = st.var + p.q_day * min(dt, OFFSEASON_GAP_DAYS) + p.q_off
                        else:
                            pm = st.mean + drift
                            pv = st.var + p.q_day * dt
                    obs_var = max(MIN_VAR, p.obs_var / (w / p.w_ref))
                    gain = pv / (pv + obs_var)
                    updates.append(
                        (
                            app.player_id,
                            pm + gain * (y - pm),
                            max(MIN_VAR, (1.0 - gain) * pv),
                            age,
                        )
                    )
                for pid, post_m, post_v, age in updates:
                    st_map[pid] = _PlayerStatState(post_m, post_v, day, age)

            self._cursor = end

        # Project all known players forward from their last played game to `cutoff`.
        means: dict[str, tuple[float, ...]] = {}
        variances: dict[str, tuple[float, ...]] = {}
        for pid in self._games_played:
            curr_age = player_age_years(self.birthdates.get(pid), cutoff)
            m_list: list[float] = []
            v_list: list[float] = []
            for feat in self.features:
                p = self.params[feat.code]
                curve = self.aging_curves.get(feat.code) if self.aging_curves else None
                st = self._states[feat.code].get(pid)
                if st is None:
                    m_list.append(p.prior_mean)
                    v_list.append(p.prior_var)
                else:
                    dt = max(0, (cutoff - st.last_date).days) if st.last_date is not None else 0
                    is_off = dt > OFFSEASON_GAP_DAYS
                    drift = curve.drift(st.last_age, curr_age) if curve is not None else 0.0
                    if is_off:
                        m_list.append(
                            (1.0 - p.rho_off) * st.mean + p.rho_off * p.prior_mean + drift
                        )
                        v_list.append(st.var + p.q_day * min(dt, OFFSEASON_GAP_DAYS) + p.q_off)
                    else:
                        m_list.append(st.mean + drift)
                        v_list.append(st.var + p.q_day * dt)
            means[pid] = tuple(m_list)
            variances[pid] = tuple(v_list)

        return SkillSnapshot(
            cutoff=cutoff,
            feature_codes=self.codes,
            means=means,
            variances=variances,
            games_played=dict(self._games_played),
            career_minutes=dict(self._career_min),
        )


def build_box_dpm_features(
    snapshot: SkillSnapshot,
    player_ids: Sequence[str],
    params: Mapping[str, StatKalmanParams],
    birthdates: Mapping[str, date],
) -> tuple[FloatArray, FloatArray]:
    """Build ``(X, var_ratio)`` matrices for ``player_ids`` at ``snapshot.cutoff``.

    ``X`` has shape ``(len(player_ids), len(BOX_DPM_FEATURE_NAMES))``.
    ``var_ratio`` has shape ``(len(player_ids),)`` giving mean ``post_var / prior_var`` per player
    (1.0 for cold-start players with no pre-cutoff appearances).
    """
    codes = snapshot.feature_codes
    prior_means = np.asarray([params[c].prior_mean for c in codes], dtype=np.float64)
    prior_vars = np.asarray([max(MIN_VAR, params[c].prior_var) for c in codes], dtype=np.float64)

    n = len(player_ids)
    k = len(codes)
    x = np.empty((n, k + 3), dtype=np.float64)
    ratios = np.empty(n, dtype=np.float64)

    for i, pid in enumerate(player_ids):
        age = player_age_years(birthdates.get(pid), snapshot.cutoff)
        age_val = age if age is not None else DEFAULT_AGE_FALLBACK
        if pid in snapshot.means:
            m_vec = np.asarray(snapshot.means[pid], dtype=np.float64)
            v_vec = np.asarray(snapshot.variances[pid], dtype=np.float64)
            ratio = float(np.mean(np.clip(v_vec / prior_vars, 0.01, 2.0)))
            cmin = float(snapshot.career_minutes.get(pid, 0.0))
        else:
            m_vec = prior_means
            ratio = 1.0
            cmin = 0.0
        x[i, :k] = m_vec
        x[i, k] = age_val
        x[i, k + 1] = math.log1p(max(0.0, cmin))
        x[i, k + 2] = ratio
        ratios[i] = ratio

    return x, ratios


@dataclass(frozen=True)
class RidgeModel:
    """Pure-NumPy exposure-weighted Ridge regression model."""

    coef: FloatArray
    intercept: float

    def predict(self, z: FloatArray) -> FloatArray:
        return np.asarray(self.intercept + z @ self.coef, dtype=np.float64)


def _fit_ridge(z: FloatArray, y: FloatArray, w: FloatArray, alpha: float) -> RidgeModel:
    w_sum = float(np.sum(w))
    y_mean = float(np.sum(w * y) / w_sum)
    z_mean = np.sum(w[:, None] * z, axis=0) / w_sum
    zc = z - z_mean
    yc = y - y_mean
    zw = zc * w[:, None]
    gram = zw.T @ zc + alpha * np.eye(z.shape[1], dtype=np.float64)
    rhs = zw.T @ yc
    coef = np.asarray(np.linalg.solve(gram, rhs), dtype=np.float64)
    intercept = y_mean - float(z_mean @ coef)
    return RidgeModel(coef=coef, intercept=intercept)


@dataclass(frozen=True)
class _TreeNode:
    leaf_value: float
    feature: int = -1
    threshold: float = 0.0
    left: _TreeNode | None = None
    right: _TreeNode | None = None


def _fit_reg_tree(
    z: FloatArray,
    grad: FloatArray,
    hess: FloatArray,
    idx: NDArray[np.int64],
    *,
    depth: int,
    max_depth: int,
    min_samples_leaf: int,
    l2_reg: float,
    thresholds: Sequence[FloatArray],
) -> _TreeNode:
    g_tot = float(np.sum(grad[idx]))
    h_tot = float(np.sum(hess[idx]))
    leaf = -g_tot / (h_tot + l2_reg) if h_tot + l2_reg > 1e-12 else 0.0
    if depth >= max_depth or idx.size < 2 * min_samples_leaf:
        return _TreeNode(leaf_value=leaf)

    parent_score = (g_tot * g_tot) / (h_tot + l2_reg)
    best_gain = 1e-9
    best_feat = -1
    best_thresh = 0.0
    best_left: NDArray[np.int64] | None = None
    best_right: NDArray[np.int64] | None = None

    g_sub = grad[idx]
    h_sub = hess[idx]
    for f_idx, cand_t in enumerate(thresholds):
        col = z[idx, f_idx]
        for t in cand_t:
            left_mask = col <= t
            n_left = int(np.sum(left_mask))
            if n_left < min_samples_leaf or (idx.size - n_left) < min_samples_leaf:
                continue
            g_l = float(np.sum(g_sub[left_mask]))
            h_l = float(np.sum(h_sub[left_mask]))
            g_r = g_tot - g_l
            h_r = h_tot - h_l
            gain = (g_l * g_l) / (h_l + l2_reg) + (g_r * g_r) / (h_r + l2_reg) - parent_score
            if gain > best_gain:
                best_gain = gain
                best_feat = f_idx
                best_thresh = float(t)
                best_left = idx[left_mask]
                best_right = idx[~left_mask]

    if best_feat < 0 or best_left is None or best_right is None:
        return _TreeNode(leaf_value=leaf)

    return _TreeNode(
        leaf_value=leaf,
        feature=best_feat,
        threshold=best_thresh,
        left=_fit_reg_tree(
            z,
            grad,
            hess,
            best_left,
            depth=depth + 1,
            max_depth=max_depth,
            min_samples_leaf=min_samples_leaf,
            l2_reg=l2_reg,
            thresholds=thresholds,
        ),
        right=_fit_reg_tree(
            z,
            grad,
            hess,
            best_right,
            depth=depth + 1,
            max_depth=max_depth,
            min_samples_leaf=min_samples_leaf,
            l2_reg=l2_reg,
            thresholds=thresholds,
        ),
    )


def _predict_tree(node: _TreeNode, z: FloatArray) -> FloatArray:
    out = np.empty(z.shape[0], dtype=np.float64)

    def _fill(cur: _TreeNode, mask: NDArray[np.bool_]) -> None:
        if not np.any(mask):
            return
        if cur.feature < 0 or cur.left is None or cur.right is None:
            out[mask] = cur.leaf_value
            return
        go_left = mask & (z[:, cur.feature] <= cur.threshold)
        go_right = mask & (~go_left)
        _fill(cur.left, go_left)
        _fill(cur.right, go_right)

    _fill(node, np.ones(z.shape[0], dtype=np.bool_))
    return out


@dataclass(frozen=True)
class GBDTModel:
    """Pure-NumPy exposure-weighted L2-regularized gradient boosted decision trees."""

    base_score: float
    learning_rate: float
    trees: tuple[_TreeNode, ...]

    def predict(self, z: FloatArray) -> FloatArray:
        pred = np.full(z.shape[0], self.base_score, dtype=np.float64)
        for tree in self.trees:
            pred += self.learning_rate * _predict_tree(tree, z)
        return pred


def _fit_gbdt(
    z: FloatArray,
    y: FloatArray,
    w: FloatArray,
    *,
    max_iter: int,
    max_depth: int,
    min_samples_leaf: int,
    learning_rate: float,
    l2_reg: float,
) -> GBDTModel:
    base = float(np.sum(w * y) / np.sum(w))
    pred = np.full(z.shape[0], base, dtype=np.float64)
    quantiles = np.linspace(0.05, 0.95, 19)
    thresholds = [np.unique(np.quantile(z[:, f], quantiles)) for f in range(z.shape[1])]
    all_idx = np.arange(z.shape[0], dtype=np.int64)
    trees: list[_TreeNode] = []
    for _ in range(max_iter):
        grad = w * (pred - y)
        hess = w
        tree = _fit_reg_tree(
            z,
            grad,
            hess,
            all_idx,
            depth=0,
            max_depth=max_depth,
            min_samples_leaf=min_samples_leaf,
            l2_reg=l2_reg,
            thresholds=thresholds,
        )
        trees.append(tree)
        pred += learning_rate * _predict_tree(tree, z)
    return GBDTModel(base_score=base, learning_rate=learning_rate, trees=tuple(trees))


@dataclass(frozen=True)
class BoxDPMFit:
    """Trained DARKO Box DPM model (Ridge, GBDT, or 50/50 Blend) fit strictly pre-cutoff."""

    model_kind: ModelKind
    train_cutoff: date
    feature_names: tuple[str, ...]
    mean: FloatArray
    scale: FloatArray
    ridge_off: RidgeModel | None
    ridge_def: RidgeModel | None
    gbdt_off: GBDTModel | None
    gbdt_def: GBDTModel | None
    base_off_var: float  # predictive residual variance for offense at var_ratio = 1
    base_def_var: float  # predictive residual variance for defense at var_ratio = 1
    hyperparams: Mapping[str, Any]
    train_rows: int


def fit_box_dpm(
    x: FloatArray,
    y_off: FloatArray,
    y_def: FloatArray,
    w_off: FloatArray,
    w_def: FloatArray,
    *,
    model_kind: ModelKind = "ridge",
    train_cutoff: date,
    ridge_alpha: float = 100.0,
    gbdt_max_iter: int = 80,
    gbdt_max_depth: int = 3,
    gbdt_min_samples_leaf: int = 30,
    gbdt_learning_rate: float = 0.05,
    gbdt_l2: float = 10.0,
) -> BoxDPMFit:
    """Fit Box DPM offense & defense models against independent RAPM targets."""
    if x.ndim != 2 or x.shape[0] < 10:
        raise ValueError("need at least 10 training rows to fit Box DPM")
    if not np.all(np.isfinite(x)):
        raise ValueError("Box DPM feature matrix contains non-finite values")
    if model_kind not in ("ridge", "gbdt", "blend"):
        raise ValueError(f"unsupported Box DPM model_kind: {model_kind}")

    w_avg = 0.5 * (w_off + w_def)
    mean = np.average(x, axis=0, weights=w_avg)
    var = np.average((x - mean) ** 2, axis=0, weights=w_avg)
    scale = np.where(var > 1e-12, np.sqrt(var), 1.0)
    z = (x - mean) / scale

    ridge_off: RidgeModel | None = None
    ridge_def: RidgeModel | None = None
    gbdt_off: GBDTModel | None = None
    gbdt_def: GBDTModel | None = None

    # Normalize weights to mean 1 so Ridge alpha and GBDT l2 are comparable across sample sizes.
    nw_off = w_off / max(1e-12, float(np.mean(w_off)))
    nw_def = w_def / max(1e-12, float(np.mean(w_def)))

    if model_kind in ("ridge", "blend"):
        ridge_off = _fit_ridge(z, y_off, nw_off, ridge_alpha)
        ridge_def = _fit_ridge(z, y_def, nw_def, ridge_alpha)

    if model_kind in ("gbdt", "blend"):
        gbdt_off = _fit_gbdt(
            z,
            y_off,
            nw_off,
            max_iter=gbdt_max_iter,
            max_depth=gbdt_max_depth,
            min_samples_leaf=gbdt_min_samples_leaf,
            learning_rate=gbdt_learning_rate,
            l2_reg=gbdt_l2,
        )
        gbdt_def = _fit_gbdt(
            z,
            y_def,
            nw_def,
            max_iter=gbdt_max_iter,
            max_depth=gbdt_max_depth,
            min_samples_leaf=gbdt_min_samples_leaf,
            learning_rate=gbdt_learning_rate,
            l2_reg=gbdt_l2,
        )

    # Estimate residual predictive variance (floor at 0.5^2 to prevent overconfidence).
    pred_off = _predict_side(z, model_kind, ridge_off, gbdt_off)
    pred_def = _predict_side(z, model_kind, ridge_def, gbdt_def)
    base_off_var = max(0.25, float(np.average((y_off - pred_off) ** 2, weights=nw_off)))
    base_def_var = max(0.25, float(np.average((y_def - pred_def) ** 2, weights=nw_def)))

    return BoxDPMFit(
        model_kind=model_kind,
        train_cutoff=train_cutoff,
        feature_names=BOX_DPM_FEATURE_NAMES,
        mean=mean,
        scale=scale,
        ridge_off=ridge_off,
        ridge_def=ridge_def,
        gbdt_off=gbdt_off,
        gbdt_def=gbdt_def,
        base_off_var=base_off_var,
        base_def_var=base_def_var,
        hyperparams={
            "ridge_alpha": ridge_alpha,
            "gbdt_max_iter": gbdt_max_iter,
            "gbdt_max_depth": gbdt_max_depth,
            "gbdt_min_samples_leaf": gbdt_min_samples_leaf,
            "gbdt_learning_rate": gbdt_learning_rate,
            "gbdt_l2": gbdt_l2,
        },
        train_rows=int(x.shape[0]),
    )


def _predict_side(
    z: FloatArray,
    model_kind: ModelKind,
    ridge: RidgeModel | None,
    gbdt: GBDTModel | None,
) -> FloatArray:
    if model_kind == "ridge":
        assert ridge is not None
        return ridge.predict(z)
    if model_kind == "gbdt":
        assert gbdt is not None
        return gbdt.predict(z)
    assert ridge is not None and gbdt is not None
    return 0.5 * (ridge.predict(z) + gbdt.predict(z))


def predict_box_dpm(
    fit: BoxDPMFit,
    x: FloatArray,
    var_ratio: FloatArray,
) -> tuple[FloatArray, FloatArray, FloatArray, FloatArray]:
    """Predict ``(box_off, box_def, box_off_var, box_def_var)`` in pts/100 possessions."""
    z = (x - fit.mean) / fit.scale
    off = _predict_side(z, fit.model_kind, fit.ridge_off, fit.gbdt_off)
    defn = _predict_side(z, fit.model_kind, fit.ridge_def, fit.gbdt_def)
    # Scale predictive variance smoothly by Kalman uncertainty ratio (0.5 base + 0.5 * ratio).
    scale_factor = 0.5 + 0.5 * np.clip(var_ratio, 0.05, 2.0)
    off_var = fit.base_off_var * scale_factor
    def_var = fit.base_def_var * scale_factor
    return off, defn, off_var, def_var


@dataclass(frozen=True)
class DPMSnapshot:
    """As-of DARKO DPM ratings and posterior uncertainties at ``cutoff``."""

    cutoff: date
    player_ids: NDArray[np.int64]
    offense: FloatArray
    defense: FloatArray
    box_offense: FloatArray
    box_defense: FloatArray
    on_court_off_delta: FloatArray
    on_court_def_delta: FloatArray
    offense_std: FloatArray
    defense_std: FloatArray
    total_std: FloatArray
    eff_off_poss: FloatArray
    eff_def_poss: FloatArray
    temporal_name: str
    offense_ridge: float
    defense_ridge: float
    window_rows: int
    context_intercept: float
    box_only_intercept: float
    gamma: FloatArray
    prior_offset: FloatArray
    fit: PlayerFit

    @property
    def total(self) -> FloatArray:
        return self.offense + self.defense

    def to_net_map(self) -> dict[int, float]:
        """Return ``{player_id: total_dpm}`` compatible with ``team_outcomes.team_net``."""
        tot = self.total
        return {int(pid): float(val) for pid, val in zip(self.player_ids, tot, strict=True)}

    def to_box_net_map(self) -> dict[int, float]:
        """Return ``{player_id: box_dpm_total}`` for Box-only DPM ablation."""
        tot = self.box_offense + self.box_defense
        return {int(pid): float(val) for pid, val in zip(self.player_ids, tot, strict=True)}


def diagonal_posterior_variance(
    box_var: FloatArray, eff_poss: FloatArray, sigma2_y: float
) -> FloatArray:
    """Conjugate Bayesian diagonal posterior variance: ``1 / (1 / box_var + n_eff / sigma2_y)``.

    Equals ``box_var`` at ``eff_poss = 0`` and decreases strictly monotonically for all ``eff_poss > 0``.
    """
    return np.asarray((sigma2_y * box_var) / (sigma2_y + eff_poss * box_var), dtype=np.float64)


def fit_dpm_as_of(
    analysis: Analysis,
    *,
    cutoff: date,
    skill_snapshot: SkillSnapshot,
    box_fit: BoxDPMFit,
    kalman_params: Mapping[str, StatKalmanParams],
    birthdates: Mapping[str, date],
    temporal: Temporal,
    offense_ridge: float,
    defense_ridge: float,
    label: str = "darko_dpm",
) -> DPMSnapshot:
    """Fit decayed prior-informed on-court DARKO DPM strictly before ``cutoff``."""
    if skill_snapshot.cutoff != cutoff:
        raise ValueError(
            f"skill_snapshot cutoff ({skill_snapshot.cutoff}) != DPM cutoff ({cutoff})"
        )
    if box_fit.train_cutoff >= cutoff:
        raise ValueError(
            f"Box DPM train_cutoff ({box_fit.train_cutoff}) is not strictly before {cutoff}"
        )

    rows, design = analysis.rows, analysis.design
    index, weights = analysis.window(cutoff, temporal)
    if not index.size:
        raise ValueError(f"no on-court possessions before {cutoff}")
    if int(np.max(rows.day[index])) >= cutoff.toordinal():
        raise ValueError(f"leakage guard: window row on/after {cutoff}")

    context_intercept, gamma = analysis.context_fit(cutoff, temporal)

    design_ids = np.asarray(design.player_ids, dtype=np.int64)
    design_set = {int(p) for p in design.player_ids}
    extra_ids = np.asarray(
        sorted(int(pid) for pid in skill_snapshot.means if int(pid) not in design_set),
        dtype=np.int64,
    )
    player_ids = np.concatenate([design_ids, extra_ids])
    # The matrix also contains players from future scoring rows. They receive the
    # common cold prior for prediction and are absent from the published ratings.
    weighted_diag = np.asarray(weights @ design.on_court[index], dtype=np.float64).ravel()
    m = design.size
    observed = np.array([str(p) in skill_snapshot.means for p in player_ids])
    observed[:m] |= (weighted_diag[:m] + weighted_diag[m:]) > 0
    str_ids = [
        str(p) if known else "__cold__" for p, known in zip(player_ids, observed, strict=True)
    ]

    x, var_ratio = build_box_dpm_features(skill_snapshot, str_ids, kalman_params, birthdates)
    box_off, box_def, box_off_var, box_def_var = predict_box_dpm(box_fit, x, var_ratio)

    prior_offset = np.asarray(
        design.players @ np.concatenate([box_off[:m], box_def[:m]]), dtype=np.float64
    )
    fit_offset = rows.context[index] @ gamma + prior_offset[index]
    box_only_intercept = float(np.average(rows.y[index] - fit_offset, weights=weights))
    fit = analysis.fit(
        cutoff, temporal, offense_ridge, defense_ridge, offset=fit_offset, label=label
    )

    # Combine Box DPM prior with on-court residual deviation.
    delta_off = np.zeros(player_ids.size, dtype=np.float64)
    delta_def = np.zeros(player_ids.size, dtype=np.float64)
    delta_off[:m] = fit.effects[:m]
    delta_def[:m] = fit.effects[m:]

    dpm_off = box_off + delta_off
    dpm_def = box_def + delta_def

    # Compute effective decayed on-court exposure (diagonal of X^T W_d X).
    eff_off = np.zeros(player_ids.size, dtype=np.float64)
    eff_def = np.zeros(player_ids.size, dtype=np.float64)
    eff_off[:m] = weighted_diag[:m]
    eff_def[:m] = weighted_diag[m:]

    # Empirical residual variance of possessions in the window.
    pred_window = predict(fit, design, index) + fit_offset
    resid = rows.y[index] - pred_window
    sigma2_y = float(np.average(resid**2, weights=weights))
    if not math.isfinite(sigma2_y) or sigma2_y <= 0:
        sigma2_y = DEFAULT_RESIDUAL_POSS_VAR

    off_post_var = diagonal_posterior_variance(box_off_var, eff_off, sigma2_y)
    def_post_var = diagonal_posterior_variance(box_def_var, eff_def, sigma2_y)
    off_std = np.sqrt(np.maximum(MIN_VAR, off_post_var))
    def_std = np.sqrt(np.maximum(MIN_VAR, def_post_var))
    tot_std = np.sqrt(np.maximum(MIN_VAR, off_post_var + def_post_var))

    public_index = np.flatnonzero(observed)
    public_index = public_index[np.argsort(player_ids[public_index])]
    return DPMSnapshot(
        cutoff=cutoff,
        player_ids=player_ids[public_index],
        offense=dpm_off[public_index],
        defense=dpm_def[public_index],
        box_offense=box_off[public_index],
        box_defense=box_def[public_index],
        on_court_off_delta=delta_off[public_index],
        on_court_def_delta=delta_def[public_index],
        offense_std=off_std[public_index],
        defense_std=def_std[public_index],
        total_std=tot_std[public_index],
        eff_off_poss=eff_off[public_index],
        eff_def_poss=eff_def[public_index],
        temporal_name=temporal.name,
        offense_ridge=offense_ridge,
        defense_ridge=defense_ridge,
        window_rows=int(index.size),
        context_intercept=context_intercept,
        box_only_intercept=box_only_intercept,
        gamma=gamma,
        prior_offset=prior_offset,
        fit=fit,
    )


def predict_dpm_possessions(
    analysis: Analysis,
    snap: DPMSnapshot,
    scored: NDArray[np.int64],
    *,
    box_only: bool = False,
) -> FloatArray:
    """Predict possession points-per-100 on ``scored`` rows using ``snap``."""
    base = analysis.rows.context[scored] @ snap.gamma + snap.prior_offset[scored]
    if box_only:
        return snap.box_only_intercept + base
    return predict(snap.fit, analysis.design, scored, "both") + base
