"""Matched next-game career decay and Kalman forecasts for DARKO #306."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.features.box import FEATURES, Appearance
from bil.features.skill_bundle import SkillBundle, check_bundle, rows_digest, stream_for
from bil.features.skill_decay import possession_exposure
from bil.features.skill_history import season_start_year
from bil.models.darko.aging import load_birthdates
from bil.models.darko.career_history import load_warmup
from bil.models.darko.dpm import (
    FloatArray,
    GBDTModel,
    KalmanSkillTracker,
    _fit_gbdt,
    build_box_dpm_features,
    fit_box_dpm,
    predict_box_dpm,
)
from bil.models.darko.kalman_skills import (
    MIN_VAR,
    OFFSEASON_GAP_DAYS,
    StatKalmanParams,
    fit_kalman_params,
)
from bil.models.darko.run_skills_benchmark import load_2018_25_appearances
from bil.models.darko.validation import (
    AGE_PARQUET,
    SKILLS_BENCH,
    TARGETS_CSV,
    _assemble_box_dataset,
    _build_season_end_snapshots,
    _load_contiguous_targets,
    _load_kalman_params,
)
from bil.models.rapm.multiseason import (
    SEASON_PINS,
    TEMPORAL_BY_NAME,
    Analysis,
    Scenario,
    assemble,
    build_matrix,
    load_season,
    paired_delta,
)
from bil.models.skill_context_hist import load_pinned_bundles

HALF_LIVES = np.array([30, 60, 120, 240, 480, 960, 1920, 3840], dtype=np.float64)
SHRINKAGE = 5.0
SHORT_START = date(2018, 7, 1)
DEV_START = date(2019, 10, 1)
FOLD_STARTS = (date(2021, 7, 21), date(2022, 6, 17))
FINAL_START = date(2023, 7, 1)


@dataclass(frozen=True)
class Panel:
    player_ids: list[str]
    rows: list[Appearance]
    dates: NDArray[np.int64]
    players: NDArray[np.int64]
    outcome: FloatArray
    weight: FloatArray

    @classmethod
    def build(cls, rows: Sequence[Appearance], *, include_zero_minutes: bool = False) -> Panel:
        ordered = sorted(
            (a for a in rows if include_zero_minutes or a.minutes_ms > 0),
            key=lambda a: (a.game_date, a.key),
        )
        dates = np.array([a.game_date.toordinal() for a in ordered], dtype=np.int64)
        player_ids, players = np.unique([a.player_id for a in ordered], return_inverse=True)
        nums = np.array(
            [[feat.numerator(a) for feat in FEATURES] for a in ordered], dtype=np.float64
        )
        den = np.array(
            [[feat.denominator(a) for feat in FEATURES] for a in ordered], dtype=np.float64
        )
        weight = np.where(np.isfinite(nums) & np.isfinite(den) & (den > 0), den, 0)
        outcome = np.divide(
            nums * np.array([f.scale for f in FEATURES]),
            den,
            out=np.zeros_like(den),
            where=weight > 0,
        )
        return cls(player_ids.tolist(), ordered, dates, players, outcome, weight)

    def batches(self) -> Sequence[tuple[int, int]]:
        edges = np.r_[0, np.flatnonzero(np.diff(self.dates)) + 1, len(self.rows)]
        return list(zip(edges[:-1].tolist(), edges[1:].tolist(), strict=True))


def decay_replay(
    panel: Panel, start: date, checkpoints: dict[int, FloatArray] | None = None
) -> tuple[NDArray[np.float32], NDArray[np.int64], FloatArray]:
    """#32 exposure-weighted shrinkage and day clock, replayed strictly by date."""
    p = int(panel.players.max(axis=0)) + 1
    k = len(FEATURES)
    n, d = np.zeros((p, k, len(HALF_LIVES))), np.zeros((p, k, len(HALF_LIVES)))
    count = np.zeros(p, dtype=np.int64)
    observed_days = np.zeros(p, dtype=np.int64)
    weighted_y = panel.weight * panel.outcome
    weights = panel.weight / np.array([f.scale for f in FEATURES])
    values = panel.outcome * weights
    league_n, league_d = np.zeros(k), np.zeros(k)
    keep = int(np.searchsorted(panel.dates, DEV_START.toordinal()))
    result = np.empty((len(panel.rows) - keep, k, len(HALF_LIVES)), dtype=np.float32)
    experience = np.empty(len(panel.rows) - keep, dtype=np.int64)
    rolling = np.empty((len(panel.rows) - keep, k))
    history_n, history_d = np.zeros((p, 10, k)), np.zeros((p, 10, k))
    for lo, hi in panel.batches():
        day = panel.dates[lo]
        if day < start.toordinal():
            continue
        if checkpoints is not None and day in checkpoints:
            all_memory = np.exp2(-(day - observed_days)[:, None, None] / HALF_LIVES[None, None, :])
            checkpoints[day] = (n * all_memory + SHRINKAGE * (league_n / league_d)[:, None]) / (
                d * all_memory + SHRINKAGE
            )
        ids = panel.players[lo:hi]
        gap = day - observed_days[ids]
        memory = np.exp2(-gap[:, None, None] / HALF_LIVES[None, None, :])
        old_n, old_d = n[ids] * memory, d[ids] * memory
        league = np.divide(league_n, league_d, out=np.zeros(k), where=league_d > 0)
        if lo >= keep:
            result[lo - keep : hi - keep] = (old_n + SHRINKAGE * league[:, None]) / (
                old_d + SHRINKAGE
            )
            experience[lo - keep : hi - keep] = count[ids]
            num, den = history_n[ids].sum(axis=1), history_d[ids].sum(axis=1)
            rolling[lo - keep : hi - keep] = np.divide(
                num, den, out=np.broadcast_to(league, num.shape).copy(), where=den > 0
            )
        n[ids], d[ids] = old_n, old_d
        np.add.at(n, ids, values[lo:hi, :, None])
        np.add.at(d, ids, weights[lo:hi, :, None])
        if len(ids) != len(np.unique(ids)):
            for row, pid in enumerate(ids, start=lo):
                offset = count[pid] % 10
                history_n[pid, offset], history_d[pid, offset] = weighted_y[row], panel.weight[row]
                count[pid] += 1
        else:
            offset = count[ids] % 10
            history_n[ids, offset], history_d[ids, offset] = weighted_y[lo:hi], panel.weight[lo:hi]
            count[ids] += 1
        league_n += values[lo:hi].sum(axis=0)
        league_d += weights[lo:hi].sum(axis=0)
        observed_days[ids] = day
    return result, experience, rolling


def kalman_replay(
    panel: Panel, params: Mapping[str, StatKalmanParams], start: date, end: date, history: date
) -> tuple[FloatArray, FloatArray]:
    """Batch the existing no-aging Kalman recursion across players and stats."""
    fields = [params[f.code] for f in FEATURES]
    mu, var, obs, q, offseason, rho, w_ref = (
        np.array([getattr(field, name) for field in fields], dtype=np.float64)
        for name in ("prior_mean", "prior_var", "obs_var", "q_day", "q_off", "rho_off", "w_ref")
    )
    shape = (int(panel.players.max(axis=0)) + 1, len(FEATURES))
    means = np.broadcast_to(mu, shape).copy()
    variances = np.broadcast_to(var, shape).copy()
    last = np.zeros(shape, dtype=np.int64)
    first, stop = np.searchsorted(panel.dates, (start.toordinal(), end.toordinal()))
    predictions = np.empty((stop - first, len(FEATURES)))
    predictive_var = np.empty_like(predictions)
    for lo, hi in panel.batches():
        day = panel.dates[lo]
        if day < history.toordinal():
            continue
        if lo >= stop:
            break
        ids = panel.players[lo:hi]
        dt = np.where(last[ids] > 0, day - last[ids], 0)
        off = dt > OFFSEASON_GAP_DAYS
        m = means[ids] + off * rho * (mu - means[ids])
        v = variances[ids] + q * np.minimum(dt, OFFSEASON_GAP_DAYS) + offseason * off
        w = panel.weight[lo:hi]
        r = np.maximum(MIN_VAR, obs * w_ref / np.where(w > 0, w, 1))
        if lo >= first:
            predictions[lo - first : hi - first] = m
            predictive_var[lo - first : hi - first] = v + r
        if len(ids) != len(np.unique(ids)):
            # Historical game dates can collide. Pool same-day observations before advancing.
            unique, inverse = np.unique(ids, return_inverse=True)
            total = np.zeros((len(unique), len(FEATURES)))
            num = np.zeros_like(total)
            np.add.at(total, inverse, w)
            np.add.at(num, inverse, w * panel.outcome[lo:hi])
            _, first_row = np.unique(ids, return_index=True)
            joint_var = np.maximum(MIN_VAR, obs * w_ref / np.where(total > 0, total, 1))
            gain = v[first_row] / (v[first_row] + joint_var)
            avg = np.divide(num, total, out=np.zeros_like(num), where=total > 0)
            means[unique] = np.where(
                total > 0, m[first_row] + gain * (avg - m[first_row]), means[unique]
            )
            variances[unique] = np.where(
                total > 0, np.maximum(MIN_VAR, (1 - gain) * v[first_row]), variances[unique]
            )
            last[unique] = np.where(total > 0, day, last[unique])
            continue
        gain = v / (v + r)
        means[ids] = np.where(w > 0, m + gain * (panel.outcome[lo:hi] - m), means[ids])
        variances[ids] = np.where(w > 0, np.maximum(MIN_VAR, (1 - gain) * v), variances[ids])
        last[ids] = np.where(w > 0, day, last[ids])
    return predictions, predictive_var


def frozen_skill_replay(rows: Sequence[Appearance], bundle: SkillBundle) -> dict[str, FloatArray]:
    """Apply the pinned #125 parameters to their registered four-season rolling input."""
    season = bundle.scoring_season
    check_bundle(bundle, date(season, 10, 1), season)
    if rows_digest(stream_for(rows, bundle.history_seasons)) != bundle.source_view:
        raise ValueError("Frozen Skills history differs from the #125 source view")
    stream = stream_for(rows, (*bundle.history_seasons, season))
    poss, _ = possession_exposure(stream)
    panel = Panel.build(stream, include_zero_minutes=True)
    n_players = int(panel.players.max(axis=0)) + 1
    k = len(FEATURES)
    totals = np.zeros((n_players, k, 2))
    counts = np.zeros(n_players, dtype=np.int64)
    last = np.zeros(n_players, dtype=np.int64)
    league = np.zeros((k, 2))
    params = [bundle.params[f.code] for f in FEATURES]
    decay = np.array([p.half_life for p in params])
    strength = np.array([p.k for p in params])
    day_clock = np.array([p.clock == "day" for p in params])
    game_clock = np.array([p.clock == "games" for p in params])
    output = {}
    for lo, hi in panel.batches():
        ids = panel.players[lo:hi]
        day = panel.dates[lo]
        gap = day - last[ids]
        values = totals[ids] * np.exp2(-gap[:, None] * day_clock / decay)[:, :, None]
        if day >= date(season, 7, 1).toordinal():
            league_rate = np.divide(
                league[:, 0], league[:, 1], out=np.zeros(k), where=league[:, 1] > 0
            )
            estimates = (values[:, :, 0] + strength * league_rate) / (values[:, :, 1] + strength)
            for j, a in enumerate(panel.rows[lo:hi]):
                if a.minutes_ms > 0 and counts[ids[j]] and season_start_year(a.game_id) == season:
                    output[a.key] = estimates[j].copy()
        totals[ids] = values
        # Exposure-clock histories are advanced after forecasts so same-day evidence stays out.
        for j, a in enumerate(panel.rows[lo:hi], start=lo):
            pid = panel.players[j]
            row = np.zeros((k, 2))
            for col, feature in enumerate(FEATURES):
                num, den = feature.numerator(a), feature.denominator(a)
                if num is not None and den is not None:
                    row[col] = (num, den / feature.scale)
            counts[pid] += a.minutes_ms > 0
            elapsed = np.where(game_clock, 1.0, np.where(day_clock, 0.0, poss[a.key]))
            totals[pid] *= np.exp2(-elapsed / decay)[:, None]
            totals[pid] += row
            league += row
        last[ids] = day
    return output


def _fit_boost(
    x: FloatArray,
    y: FloatArray,
    w: FloatArray,
) -> GBDTModel:
    return _fit_gbdt(
        x,
        y,
        w / w.mean(),
        max_iter=35,
        max_depth=2,
        min_samples_leaf=100,
        learning_rate=0.08,
        l2_reg=10.0,
    )


def _interval(squared_delta: FloatArray, weight: FloatArray, pid: NDArray[np.int64]) -> list[float]:
    _, group = np.unique(pid, return_inverse=True)
    numerator = np.bincount(group, weights=weight * squared_delta)
    denominator = np.bincount(group, weights=weight)
    rng = np.random.default_rng(306)
    draw = rng.integers(len(numerator), size=(1000, len(numerator)))
    delta = numerator[draw].sum(axis=1) / denominator[draw].sum(axis=1)
    return [float(q) for q in np.quantile(delta, (0.025, 0.975))]


def _select_arm(
    predictions: Mapping[str, FloatArray],
    actual: FloatArray,
    weight: FloatArray,
    players: NDArray[np.int64],
) -> str:
    """Require a negative player-bootstrap interval to advance each complexity tier."""
    valid = weight > 0
    incumbent = "kalman_2018"
    for arm in ("kalman_long", "decay_long", "boosted", "cross_stat"):
        delta = (predictions[arm][valid] - actual[valid]) ** 2 - (
            predictions[incumbent][valid] - actual[valid]
        ) ** 2
        if (
            np.average(delta, weights=weight[valid]) < 0
            and _interval(delta, weight[valid], players[valid])[1] < 0
        ):
            incumbent = arm
    return incumbent


def _box_replay(
    processed: Path,
    scratch: Path,
    panel: Panel,
    modern: Sequence[Appearance],
    params: Mapping[str, StatKalmanParams],
    cutoffs: Sequence[date],
    decay_snapshots: Mapping[int, FloatArray],
    decay_choice: NDArray[np.int64],
    selected: Sequence[str],
    models: Sequence[tuple[GBDTModel, GBDTModel]],
) -> dict[str, Any]:
    """Hold the archived Box DPM head fixed and replace supported upstream rate inputs."""

    def pin(path: Path) -> Path:
        return processed / path.relative_to("data/processed")

    archived = json.loads((processed / "darko/m9_dpm_validation_v2.json").read_text())
    cfg = archived["dev_selection"]
    temporal = TEMPORAL_BY_NAME[cfg["oncourt_and_calibration"]["selected_temporal"]]
    birthdates = load_birthdates(pin(AGE_PARQUET))
    seasons = tuple(range(2018, 2023))
    by_season = {s: stream_for(modern, (s,)) for s in seasons}
    train = _build_season_end_snapshots(by_season, params, birthdates, seasons)
    targets = _load_contiguous_targets(pin(TARGETS_CSV))[f"contiguous@{train[2022].cutoff}"]
    x, _, y_off, y_def, w_off, w_def = _assemble_box_dataset(
        targets, seasons, train, params, birthdates
    )
    head = fit_box_dpm(
        x,
        y_off,
        y_def,
        w_off,
        w_def,
        model_kind=cfg["box_dpm"]["selected_kind"],
        train_cutoff=FINAL_START,
        **cfg["box_dpm"]["selected_hyperparams"],
    )
    row_seasons = tuple(range(2019, 2025))
    with TemporaryDirectory(prefix=".career-box-", dir=scratch) as temp:
        rows = assemble(
            [load_season(processed, s, row_seasons, Path(temp), SEASON_PINS) for s in row_seasons]
        )
    design = build_matrix(rows.offense, rows.defense)
    analysis = Analysis(rows, design, Scenario("gold", np.ones(len(rows), dtype=bool)), [], [])
    baseline = KalmanSkillTracker(modern, params, birthdates)
    long = KalmanSkillTracker(panel.rows, params, birthdates)
    ids = [str(p) for p in design.player_ids]
    packed_row = {p: i for i, p in enumerate(panel.player_ids)}
    pad = len(panel.player_ids)
    positions = np.array([packed_row.get(p, pad) for p in ids])
    common = np.array([params[f.code].prior_mean for f in FEATURES])
    cols = np.arange(len(FEATURES))
    observations: list[NDArray[np.int64]] = []
    candidate: list[FloatArray] = []
    incumbent: list[FloatArray] = []
    for i, day in enumerate(cutoffs):
        stop = cutoffs[i + 1].toordinal() if i + 1 < len(cutoffs) else date(2025, 7, 1).toordinal()
        scored = np.flatnonzero(
            (rows.season == 2024)
            & ~rows.playoff
            & (rows.day >= day.toordinal())
            & (rows.day < stop)
        )
        if not scored.size:
            continue
        short = baseline.advance_to(day)
        warm = long.advance_to(day)
        base_x, ratio = build_box_dpm_features(
            short, [p if p in short.means else "__cold__" for p in ids], params, birthdates
        )
        long_rate = np.array([warm.means.get(p, common) for p in ids])
        decay = np.vstack((decay_snapshots[day.toordinal()][:, cols, decay_choice], common))[
            positions
        ]
        contender = np.column_stack((decay, long_rate))
        candidate_x = base_x.copy()
        for j, arm in enumerate(selected):
            if arm == "kalman_long":
                candidate_x[:, j] = long_rate[:, j]
            elif arm == "decay_long":
                candidate_x[:, j] = decay[:, j]
            elif arm == "boosted":
                candidate_x[:, j] = models[j][0].predict(contender[:, [j, j + len(FEATURES)]])
            elif arm == "cross_stat":
                candidate_x[:, j] = models[j][1].predict(contender)
        # A player without box history in the long panel still receives the common cold input.
        candidate_x[[p not in warm.means for p in ids]] = base_x[[p not in warm.means for p in ids]]
        idx, weights = analysis.window(day, temporal)
        _, gamma = analysis.context_fit(day, temporal)
        for matrix, store in ((base_x, incumbent), (candidate_x, candidate)):
            off, defense, _, _ = predict_box_dpm(head, matrix, ratio)
            effects = np.concatenate((off, defense))
            residual = rows.y[idx] - rows.context[idx] @ gamma - design.players[idx] @ effects
            intercept = np.average(residual, weights=weights)
            store.append(
                intercept + rows.context[scored] @ gamma + design.players[scored] @ effects
            )
        observations.append(scored)
        analysis._windows.clear()
    observed = np.concatenate(observations)
    y = rows.y[observed]
    a = np.concatenate(candidate)
    b = np.concatenate(incumbent)
    return {
        "protocol": "2024–25 matched weekly Gold possessions; frozen #305 Box DPM head",
        "possessions": int(y.size),
        "base_mse": float(np.mean((y - b) ** 2)),
        "candidate_mse": float(np.mean((y - a) ** 2)),
        "paired_mse": paired_delta(y, a, b, {"game": rows.game[observed]}),
    }


def run(raw: Path, processed: Path, output: Path, *, include_box: bool = False) -> dict[str, Any]:
    modern = load_2018_25_appearances(raw)
    panel = Panel.build([*load_warmup(raw), *modern])
    box_dates: list[date] = []
    box_days: dict[int, FloatArray] = {}
    if include_box:
        # First played day of each full 2024–25 scoring week. The next cutoff ends each block.
        outer_days = sorted(
            {
                a.game_date
                for a in modern
                if season_start_year(a.game_id) == 2024 and a.season_type == "regular"
            }
        )
        week_to_day: dict[tuple[int, int], date] = {}
        for day in outer_days:
            iso = day.isocalendar()
            week_to_day.setdefault((iso.year, iso.week), day)
        box_dates = list(week_to_day.values())
        box_days = {day.toordinal(): np.empty(0) for day in box_dates}
    long_decay, experience, rolling = decay_replay(panel, date(2001, 7, 1), box_days)
    short_decay, short_experience, _ = decay_replay(panel, SHORT_START)
    dev_row = int(np.searchsorted(panel.dates, DEV_START.toordinal()))
    days = panel.dates[dev_row:]
    y = panel.outcome[dev_row:]
    w = panel.weight[dev_row:]
    players = panel.players[dev_row:]
    final_params = _load_kalman_params(processed / SKILLS_BENCH.relative_to("data/processed"))
    stop = date(2025, 7, 1)
    kalman_parts = []
    decay_parts = []
    chosen = {}
    for start, end in zip(
        (*FOLD_STARTS, FINAL_START), (*FOLD_STARTS[1:], FINAL_START, stop), strict=True
    ):
        print("Forecast fold", start, flush=True)
        inner = days < start.toordinal()
        target = (days >= start.toordinal()) & (days < end.toordinal())
        errors = np.sum(w[inner, :, None] * (long_decay[inner] - y[inner, :, None]) ** 2, axis=0)
        picks = np.argmin(errors, axis=1)
        chosen[str(start)] = dict(
            zip((f.code for f in FEATURES), HALF_LIVES[picks].tolist(), strict=True)
        )
        cols = np.arange(len(FEATURES))
        decay_parts.append(
            (long_decay[target][:, cols, picks], short_decay[target][:, cols, picks])
        )
        params = (
            final_params
            if start == FINAL_START
            else fit_kalman_params(
                [a for a in modern if a.game_date < start], {}, score_after=DEV_START, maxiter=45
            )
        )
        kalman_parts.append(
            (
                *kalman_replay(panel, params, start, end, date(2001, 7, 1)),
                kalman_replay(panel, params, start, end, SHORT_START)[0],
            )
        )
    train = (days >= FOLD_STARTS[0].toordinal()) & (days < FINAL_START.toordinal())
    test = days >= FINAL_START.toordinal()
    union = train | test
    n_train = int(train.sum())
    frozen = {}
    for bundle in load_pinned_bundles(processed.parent).values():
        frozen.update(frozen_skill_replay(modern, bundle))
    test_apps = [a for a in panel.rows if a.game_date >= FINAL_START]
    frozen_rates = np.vstack([frozen.get(a.key, np.full(len(FEATURES), np.nan)) for a in test_apps])
    decay, decay_short = (np.concatenate([p[i] for p in decay_parts]) for i in range(2))
    kalman, variance, kalman_short = (
        np.concatenate([p[i] for p in kalman_parts]) for i in range(3)
    )
    contenders = np.column_stack((decay, kalman))
    results = {}
    selected_arms = []
    models = []
    choose = np.array([season_start_year(a.game_id) == 2023 for a in test_apps])
    for j, feature in enumerate(FEATURES):
        observed = w[union, j] > 0
        fit_rows = observed[:n_train]
        target, weight = y[union, j], w[union, j]
        simple = contenders[:, [j, j + len(FEATURES)]]
        core = _fit_boost(
            simple[:n_train][fit_rows], target[:n_train][fit_rows], weight[:n_train][fit_rows]
        )
        interaction = _fit_boost(
            contenders[:n_train][fit_rows], target[:n_train][fit_rows], weight[:n_train][fit_rows]
        )
        predictions = {
            "kalman_long": kalman[n_train:, j],
            "kalman_2018": kalman_short[n_train:, j],
            "decay_long": decay[n_train:, j],
            "decay_2018": decay_short[n_train:, j],
            "rolling10": rolling[test, j],
            "boosted": core.predict(simple[n_train:]),
            "cross_stat": interaction.predict(contenders[n_train:]),
        }
        cohort = experience[test]
        player = players[test]
        actual, den = target[n_train:], weight[n_train:]
        comparisons: dict[str, Any] = {}
        for label, subset in {
            "all": np.ones_like(cohort, dtype=bool),
            "first_25_observed": cohort < 25,
            "26_to_164": (cohort >= 25) & (cohort < 164),
            "165_plus": cohort >= 164,
        }.items():
            take = subset & (den > 0)
            squared = {
                arm: (forecast[take] - actual[take]) ** 2 for arm, forecast in predictions.items()
            }
            baseline = squared["kalman_2018"]
            comparisons[label] = {
                "rows": int(take.sum()),
                "players": int(np.unique(player[take]).size),
                "weighted_mse": {
                    k: float(np.average(v, weights=den[take])) for k, v in squared.items()
                },
                "delta_mse_ci95_vs_kalman_2018": {
                    k: _interval(v - baseline, den[take], player[take]) for k, v in squared.items()
                },
                "kalman_long_z2": float(
                    np.mean(squared["kalman_long"] / variance[n_train:, j][take])
                ),
            }
        matched = np.isfinite(frozen_rates[:, j]) & (den > 0)
        frozen_squared = (frozen_rates[matched, j] - actual[matched]) ** 2
        comparisons["matched_frozen_125"] = {
            "rows": int(matched.sum()),
            "frozen_125_mse": float(np.average(frozen_squared, weights=den[matched])),
            "arm_mse": {
                arm: float(
                    np.average((value[matched] - actual[matched]) ** 2, weights=den[matched])
                )
                for arm, value in predictions.items()
            },
        }
        selected = _select_arm(predictions, actual, den * choose, player)
        selected_arms.append(selected)
        models.append((core, interaction))
        comparisons["selection_from_2023_24"] = selected
        valid = (~choose) & (den > 0)
        comparisons["selected_2024_25"] = {
            "rows": int(valid.sum()),
            "weighted_mse": {
                arm: float(
                    np.average((predictions[arm][valid] - actual[valid]) ** 2, weights=den[valid])
                )
                for arm in {selected, "kalman_2018"}
            },
        }
        results[feature.code] = comparisons
    warmed = experience[test] > short_experience[test]
    first_observed: dict[str, int] = {}
    earliest_minutes = np.zeros(len(panel.player_ids), dtype=np.int64)
    before_modern = panel.dates < SHORT_START.toordinal()
    np.add.at(earliest_minutes, panel.players[before_modern], 1)
    for appearance in panel.rows:
        first_observed.setdefault(appearance.player_id, season_start_year(appearance.game_id))
    player_coverage = {
        panel.player_ids[p]: {
            "first_observed_season": first_observed[panel.player_ids[p]],
            "pre_2018_appearances": int(earliest_minutes[p]),
        }
        for p in np.unique(players[test])
    }
    coverage_by_first_season: dict[int, int] = {}
    for player_history in player_coverage.values():
        first = player_history["first_observed_season"]
        coverage_by_first_season[first] = coverage_by_first_season.get(first, 0) + 1
    artifact = {
        "protocol": "Expanding chronological folds; #298 final Kalman frozen; 2023–25 previously inspected",
        "half_life_days": chosen,
        "coverage": {
            "archive_appearances": dev_row
            - sum(a.game_date < DEV_START and a.minutes_ms > 0 for a in modern),
            "scoring_player_games_with_pre_2018_warmup": int(warmed.sum()),
            "scoring_players_with_pre_2018_warmup": int(np.unique(players[test][warmed]).size),
            "scoring_player_games": int(test.sum()),
            "scoring_players_by_first_observed_season": coverage_by_first_season,
            "players": player_coverage,
        },
        "stats": results,
    }
    if include_box:
        selected_decay = np.array(
            [int(np.searchsorted(HALF_LIVES, chosen[str(FINAL_START)][f.code])) for f in FEATURES]
        )
        artifact["box_dpm"] = _box_replay(
            processed,
            output.parent,
            panel,
            modern,
            final_params,
            box_dates,
            box_days,
            selected_decay,
            selected_arms,
            models,
        )
    output.write_text(json.dumps(artifact, indent=2, allow_nan=False) + "\n")
    return artifact


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--box-dpm", action="store_true")
    args = parser.parse_args()
    run(args.raw, args.processed, args.output, include_box=args.box_dpm)
