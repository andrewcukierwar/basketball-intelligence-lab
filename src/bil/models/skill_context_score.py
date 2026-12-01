"""Independently verify and score frozen #239 historical Skills context forecasts."""

from __future__ import annotations

import io
import json
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from time import perf_counter
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.features.box import FEATURES, Appearance
from bil.features.box_build import load_appearances
from bil.features.skill_context import inverse_link, link_values
from bil.features.skill_decay import nll
from bil.features.skill_history import target_of
from bil.models.rapm.final_history_inner_score import _pinned_bytes
from bil.models.rapm.multiseason import REPO_ROOT
from bil.models.rapm.targets import verify_protocol
from bil.models.skill_context_hist import (
    ARMS,
    BUNDLE_MANIFEST_PIN,
    BUNDLE_RESULTS_PIN,
    CODES,
    OUTER_SEASONS,
    PRACTICAL_SCALE,
    PROTOCOL,
    PROTOCOL_PIN,
    REGISTRATION_PIN,
    SEASON_FOLDS,
    load_schedule,
    verified_box_folders,
)

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]

DRAWS = 2000
SEED_GAME = 23900
SEED_PLAYER = 23901
SEED_WEEK = 23902

# Key arm pairs (cand_idx, ref_idx)
ARM_IDX = {name: i for i, name in enumerate(ARMS)}
PAIRS: tuple[tuple[int, int], ...] = (
    (ARM_IDX["add_opp"], ARM_IDX["recal"]),
    (ARM_IDX["add_opp"], ARM_IDX["agnostic"]),
    (ARM_IDX["recal"], ARM_IDX["agnostic"]),
    (ARM_IDX["add_team"], ARM_IDX["recal"]),
    (ARM_IDX["add_rest"], ARM_IDX["recal"]),
    (ARM_IDX["add_seasonality"], ARM_IDX["recal"]),
    (ARM_IDX["add_designation"], ARM_IDX["recal"]),
    (ARM_IDX["full"], ARM_IDX["recal"]),
    (ARM_IDX["full"], ARM_IDX["agnostic"]),
    (ARM_IDX["full_without_opp"], ARM_IDX["recal"]),
    (ARM_IDX["full"], ARM_IDX["full_without_opp"]),
)
PAIR_NAMES: tuple[str, ...] = tuple(f"{ARMS[a]}_minus_{ARMS[b]}" for a, b in PAIRS)


@dataclass(frozen=True)
class VerifiedDay:
    day: date
    players: IntArray
    base: FloatArray  # (P, 13)
    league: FloatArray  # (13,)
    game_id: NDArray[np.str_]
    team_id: NDArray[np.str_]
    designation_known: BoolArray
    delta: FloatArray  # (M, 13, A)


def _monday_week(ordinals: IntArray) -> IntArray:
    # 1970-01-01 is ordinal 719163 (Thursday). Using Python date.toordinal():
    # Monday 0001-01-01 is ordinal 1, so (ordinal - 1) // 7 is exact ISO Monday week index.
    return np.asarray((ordinals - 1) // 7, dtype=np.int64)


def verified_context(
    data: Path, directory: Path, index_pin: str, fit_commit: str
) -> tuple[dict[str, Any], dict[int, list[VerifiedDay]], dict[str, Any]]:
    """Verify every #239 forecast receipt, digest, source date, and schedule key before scoring."""
    scorer = verify_protocol(PROTOCOL, PROTOCOL_PIN, REPO_ROOT)
    expected_protocol = {**scorer, "head_commit": fit_commit}
    index = json.loads(_pinned_bytes(directory / "index.json", index_pin))
    if (
        index["protocol"] != expected_protocol
        or index["registration_sha256"] != REGISTRATION_PIN
        or index["bundle_manifest_sha256"] != BUNDLE_MANIFEST_PIN
        or index["bundle_results_sha256"] != BUNDLE_RESULTS_PIN
        or tuple(index["arms"]) != ARMS
        or tuple(index["codes"]) != CODES
        or set(index["seasons"]) != {str(s) for s in OUTER_SEASONS}
    ):
        raise ValueError("forecast index differs from registered #239 protocol")

    folders = verified_box_folders(data)
    verified: dict[int, list[VerifiedDay]] = {}
    for season in OUTER_SEASONS:
        _, eval_start, _, _ = SEASON_FOLDS[season]
        audit = load_schedule(folders[season], season)
        sched_by_day: dict[date, list[Any]] = defaultdict(list)
        for g in audit.games:
            if g.game_date >= eval_start:
                sched_by_day[g.game_date].append(g)
        expected_days = sorted(sched_by_day)

        entries = index["seasons"][str(season)]["days"]
        if [date.fromisoformat(e["date"]) for e in entries] != expected_days:
            raise ValueError(f"{season} forecast calendar differs from pinned schedule")

        folder = directory / str(season)
        days_out: list[VerifiedDay] = []
        for entry in entries:
            day = date.fromisoformat(entry["date"])
            for src_key in (
                "max_skills_source_date",
                "max_box_source_date",
                "max_rest_source_date",
            ):
                src = entry.get(src_key)
                if src is not None and date.fromisoformat(src) >= day:
                    raise ValueError(f"{season}/{day} has {src_key}={src} >= forecast date")
            raw = _pinned_bytes(folder / entry["file"], entry["sha256"])
            with np.load(io.BytesIO(raw), allow_pickle=False) as arc:
                players = arc["players"]
                base = arc["base"]
                league = arc["league"]
                gids = arc["game_id"].astype(str)
                tids = arc["team_id"].astype(str)
                desig_known = arc["designation_known"].astype(np.bool_)
                delta = arc["delta"]

            day_sched = sched_by_day[day]
            exp_gids = np.array([g.game_id for g in day_sched], dtype=str)
            exp_tids = np.array([g.team_id for g in day_sched], dtype=str)
            exp_desig_known = np.array([g.designation_known for g in day_sched], dtype=np.bool_)
            m = len(day_sched)
            if (
                players.ndim != 1
                or (players.size > 1 and not np.all(np.diff(players) > 0))
                or base.shape != (players.size, len(FEATURES))
                or league.shape != (len(FEATURES),)
                or not np.array_equal(gids, exp_gids)
                or not np.array_equal(tids, exp_tids)
                or not np.array_equal(desig_known, exp_desig_known)
                or delta.shape != (m, len(FEATURES), len(ARMS))
                or not np.isfinite(base).all()
                or not np.isfinite(league).all()
                or not np.isfinite(delta).all()
                or (base < 0).any()
                or (league < 0).any()
                or not np.all(delta[:, :, 0] == 0.0)
            ):
                raise ValueError(f"invalid factorized forecast arrays at {season}/{day}")
            days_out.append(
                VerifiedDay(
                    day=day,
                    players=players,
                    base=base,
                    league=league,
                    game_id=gids,
                    team_id=tids,
                    designation_known=desig_known,
                    delta=delta,
                )
            )
        verified[season] = days_out
    return index, verified, scorer


def _bootstrap_ci(
    diff_sum: FloatArray,  # (N, 13, P)
    exp: FloatArray,  # (N, 13)
    clusters: IntArray,  # (N,)
    seasons: IntArray | None,  # (N,) if stratified by season, else None
    seed: int,
) -> dict[str, Any]:
    """2,000-draw paired cluster bootstrap reusing each draw across stats & arms."""
    n_stats = len(FEATURES)
    n_pairs = len(PAIRS)
    rng = np.random.default_rng(seed)

    if seasons is None:
        uniq, inv = np.unique(clusters, return_inverse=True)
        n_c = uniq.size
        w = np.zeros((n_c, n_stats), dtype=np.float64)
        s = np.zeros((n_c, n_stats, n_pairs), dtype=np.float64)
        np.add.at(w, inv, exp)
        np.add.at(s, inv, diff_sum)
        draws = rng.multinomial(n_c, np.full(n_c, 1.0 / n_c), size=DRAWS).astype(np.float64)
        den = draws @ w
        num = (draws @ s.reshape(n_c, -1)).reshape(DRAWS, n_stats, n_pairs)
    else:
        den = np.zeros((DRAWS, n_stats), dtype=np.float64)
        num = np.zeros((DRAWS, n_stats, n_pairs), dtype=np.float64)
        for yr in sorted(np.unique(seasons).tolist()):
            mask = seasons == yr
            uniq, inv = np.unique(clusters[mask], return_inverse=True)
            n_c = uniq.size
            w = np.zeros((n_c, n_stats), dtype=np.float64)
            s = np.zeros((n_c, n_stats, n_pairs), dtype=np.float64)
            np.add.at(w, inv, exp[mask])
            np.add.at(s, inv, diff_sum[mask])
            draws = rng.multinomial(n_c, np.full(n_c, 1.0 / n_c), size=DRAWS).astype(np.float64)
            den += draws @ w
            num += (draws @ s.reshape(n_c, -1)).reshape(DRAWS, n_stats, n_pairs)

    zero_den_reps = int(np.any(den <= 0, axis=1).sum())
    if zero_den_reps > 0:
        return {"available": False, "zero_denominator_replicates": zero_den_reps}

    per_stat = num / den[:, :, None]  # (DRAWS, 13, P)
    norm_pooled = (per_stat / PRACTICAL_SCALE[None, :, None]).mean(axis=1)  # (DRAWS, P)
    stat_ci = np.quantile(per_stat, [0.025, 0.975], axis=0)  # (2, 13, P)
    pool_ci = np.quantile(norm_pooled, [0.025, 0.975], axis=0)  # (2, P)
    return {
        "available": True,
        "zero_denominator_replicates": 0,
        "pairs": {
            pname: {
                "normalized_pooled_ci95": pool_ci[:, p_i].tolist(),
                "features_ci95": {
                    CODES[f_i]: stat_ci[:, f_i, p_i].tolist() for f_i in range(n_stats)
                },
            }
            for p_i, pname in enumerate(PAIR_NAMES)
        },
    }


def _score_slice(
    loss: FloatArray,  # (N, 13, A)
    sq_err: FloatArray,  # (N, 13, A) -- exposure-weighted squared rate error
    bias_err: FloatArray,  # (N, 13, A) -- exposure-weighted signed (pred - obs)
    exp: FloatArray,  # (N, 13)
    game_ids: IntArray,
    player_ids: IntArray,
    weeks: IntArray,
    seasons: IntArray,
    *,
    with_ci: bool = True,
) -> dict[str, Any]:
    n_rows = int(exp.shape[0])
    if n_rows == 0:
        return {"rows": 0}
    tot_exp = exp.sum(axis=0)  # (13,)
    valid = tot_exp > 0
    arm_nll = np.divide(
        loss.sum(axis=0),
        tot_exp[:, None],
        out=np.full((len(FEATURES), len(ARMS)), np.nan),
        where=valid[:, None],
    )
    arm_mse = np.divide(
        sq_err.sum(axis=0),
        tot_exp[:, None],
        out=np.full((len(FEATURES), len(ARMS)), np.nan),
        where=valid[:, None],
    )
    arm_bias = np.divide(
        bias_err.sum(axis=0),
        tot_exp[:, None],
        out=np.full((len(FEATURES), len(ARMS)), np.nan),
        where=valid[:, None],
    )
    diff_sum = np.stack([loss[:, :, a] - loss[:, :, b] for a, b in PAIRS], axis=2)  # (N, 13, P)
    pair_delta = np.divide(
        diff_sum.sum(axis=0),
        tot_exp[:, None],
        out=np.full((len(FEATURES), len(PAIRS)), np.nan),
        where=valid[:, None],
    )
    norm_delta = (pair_delta / PRACTICAL_SCALE[:, None]).mean(axis=0)  # (P,)

    support_by_stat: dict[str, dict[str, int]] = {}
    for f_i, code in enumerate(CODES):
        m = exp[:, f_i] > 0
        support_by_stat[code] = {
            "rows": int(m.sum()),
            "games": int(np.unique(game_ids[m]).size),
            "players": int(np.unique(player_ids[m]).size),
            "weeks": int(np.unique(weeks[m]).size),
        }

    out: dict[str, Any] = {
        "rows": n_rows,
        "games": int(np.unique(game_ids).size),
        "players": int(np.unique(player_ids).size),
        "weeks": int(np.unique(weeks).size),
        "exposure": {CODES[i]: float(tot_exp[i]) for i in range(len(FEATURES))},
        "support_by_stat": support_by_stat,
        "arms": {
            arm: {
                "nll": {CODES[f_i]: float(arm_nll[f_i, a_i]) for f_i in range(len(FEATURES))},
                "mse": {CODES[f_i]: float(arm_mse[f_i, a_i]) for f_i in range(len(FEATURES))},
                "bias": {CODES[f_i]: float(arm_bias[f_i, a_i]) for f_i in range(len(FEATURES))},
            }
            for a_i, arm in enumerate(ARMS)
        },
        "pairs": {
            pname: {
                "normalized_pooled_delta": float(norm_delta[p_i]),
                "features_delta": {
                    CODES[f_i]: float(pair_delta[f_i, p_i]) for f_i in range(len(FEATURES))
                },
            }
            for p_i, pname in enumerate(PAIR_NAMES)
        },
    }
    if with_ci and bool(valid.all()):
        out["bootstrap"] = {
            "game": _bootstrap_ci(diff_sum, exp, game_ids, seasons, SEED_GAME),
            "player": _bootstrap_ci(diff_sum, exp, player_ids, None, SEED_PLAYER),
            "week": _bootstrap_ci(diff_sum, exp, weeks, seasons, SEED_WEEK),
        }
    return out


def decide_context(
    regular_pooled: Mapping[str, Any],
    regular_by_season: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Apply the exact #239 mechanical gate for add_opp vs recal."""
    primary_pair = "add_opp_minus_recal"
    agnostic_pair = "add_opp_minus_agnostic"

    pooled_delta = float(regular_pooled["pairs"][primary_pair]["normalized_pooled_delta"])
    agnostic_delta = float(regular_pooled["pairs"][agnostic_pair]["normalized_pooled_delta"])
    season_deltas = {
        s: float(regular_by_season[s]["pairs"][primary_pair]["normalized_pooled_delta"])
        for s in sorted(regular_by_season)
    }

    boot = regular_pooled.get("bootstrap", {})
    cis: dict[str, list[float] | None] = {}
    all_ci_below_zero = True
    for key in ("game", "player", "week"):
        entry = boot.get(key, {})
        if not entry.get("available", False):
            cis[key] = None
            all_ci_below_zero = False
        else:
            band = entry["pairs"][primary_pair]["normalized_pooled_ci95"]
            cis[key] = band
            if band[1] >= 0.0:
                all_ci_below_zero = False

    support_ok = bool(regular_by_season)
    min_support: dict[str, dict[str, int]] = {}
    for s, sdata in sorted(regular_by_season.items()):
        s_stats = sdata["support_by_stat"]
        min_g = min(v["games"] for v in s_stats.values())
        min_p = min(v["players"] for v in s_stats.values())
        min_w = min(v["weeks"] for v in s_stats.values())
        min_support[s] = {"min_games": min_g, "min_players": min_p, "min_weeks": min_w}
        if min_g < 100 or min_p < 100 or min_w < 12:
            support_ok = False

    passed = bool(
        support_ok
        and pooled_delta <= -1.0
        and all_ci_below_zero
        and bool(season_deltas)
        and all(d < 0.0 for d in season_deltas.values())
        and agnostic_delta < 0.0
    )
    return {
        "verdict": "eligible_for_240" if passed else "retain_agnostic_skills",
        "pooled_normalized_add_opp_minus_recal": pooled_delta,
        "pooled_normalized_add_opp_minus_agnostic": agnostic_delta,
        "season_normalized_add_opp_minus_recal": season_deltas,
        "ci95": cis,
        "support_ok": support_ok,
        "min_support_by_season": min_support,
    }


def score_historical_context(
    data: Path, directory: Path, index_pin: str, fit_commit: str, output: Path
) -> str:
    """Verify frozen #239 forecasts, then independently score 2023-25 evaluation outcomes."""
    if output.exists():
        raise FileExistsError(output)
    started = perf_counter()
    index, verified_days, scorer = verified_context(data, directory, index_pin, fit_commit)
    folders = verified_box_folders(data)
    with duckdb.connect() as db:
        all_apps = {
            y: load_appearances(db, folders[y], season_start_year=y)[0]
            for y in (2020, 2021, 2022, 2023, 2024)
        }

    # Collect per-appearance arrays across both outer seasons
    loss_list: list[FloatArray] = []
    sq_list: list[FloatArray] = []
    bias_list: list[FloatArray] = []
    exp_list: list[FloatArray] = []
    gid_int_list: list[int] = []
    pid_list: list[int] = []
    week_list: list[int] = []
    season_list: list[int] = []
    is_po_list: list[bool] = []
    month_list: list[int] = []
    desig_known_list: list[bool] = []
    cold_list: list[bool] = []
    sparse_1_9_list: list[bool] = []
    low_min_list: list[bool] = []
    layoff_list: list[bool] = []
    low_shoot_list: list[bool] = []

    gid_to_int: dict[str, int] = {}
    cold_count = 0
    zero_exp_excluded = 0

    for season in OUTER_SEASONS:
        cal_start, eval_start, po_start, _ = SEASON_FOLDS[season]
        # Track strictly prior player appearance counts, minutes, and last played date
        prior_count: dict[int, int] = defaultdict(int)
        prior_min_ms: dict[int, int] = defaultdict(int)
        prior_last_date: dict[int, date] = {}
        for y in range(season - 3, season):
            for a in all_apps[y]:
                if a.minutes_ms > 0:
                    pid = int(a.player_id)
                    prior_count[pid] += 1
                    prior_min_ms[pid] += a.minutes_ms
                    if pid not in prior_last_date or a.game_date > prior_last_date[pid]:
                        prior_last_date[pid] = a.game_date

        apps_by_day: dict[date, list[Appearance]] = defaultdict(list)
        for a in all_apps[season]:
            apps_by_day[a.game_date].append(a)
        for d in sorted(apps_by_day):
            if d < eval_start:
                for a in apps_by_day[d]:
                    if a.minutes_ms > 0:
                        pid = int(a.player_id)
                        prior_count[pid] += 1
                        prior_min_ms[pid] += a.minutes_ms
                        prior_last_date[pid] = d

        for vd in verified_days[season]:
            day_apps = apps_by_day.get(vd.day, [])
            sched_map = {
                (str(g), str(t)): i
                for i, (g, t) in enumerate(zip(vd.game_id, vd.team_id, strict=True))
            }
            p_map = {int(p): i for i, p in enumerate(vd.players)}
            day_ord = vd.day.toordinal()
            day_week = int(_monday_week(np.array([day_ord], dtype=np.int64))[0])

            for row in day_apps:
                key = (row.game_id, row.team_id)
                if key not in sched_map:
                    raise ValueError(f"observed appearance {key} missing from verified {vd.day}")
                s_i = sched_map[key]
                pid = int(row.player_id)
                is_cold = pid not in p_map
                base_vec = vd.league if is_cold else vd.base[p_map[pid]]
                if is_cold:
                    cold_count += 1

                row_loss = np.zeros((len(FEATURES), len(ARMS)), dtype=np.float64)
                row_sq = np.zeros((len(FEATURES), len(ARMS)), dtype=np.float64)
                row_bias = np.zeros((len(FEATURES), len(ARMS)), dtype=np.float64)
                row_exp = np.zeros(len(FEATURES), dtype=np.float64)
                any_pos = False

                for f_i, feature in enumerate(FEATURES):
                    num, den, status = target_of(feature, row)
                    if status == "zero_exposure":
                        zero_exp_excluded += 1
                        continue
                    if status != "observed" or num is None or den is None:
                        continue
                    exp = den / feature.scale
                    any_pos = True
                    row_exp[f_i] = exp
                    obs_rate = num / exp
                    eta0 = float(link_values(feature, np.array([base_vec[f_i]]))[0])
                    preds = inverse_link(feature, eta0 + vd.delta[s_i, f_i, :])
                    row_loss[f_i, :] = nll(
                        feature,
                        np.full(len(ARMS), float(num), dtype=np.float64),
                        np.full(len(ARMS), float(den), dtype=np.float64),
                        preds,
                    )
                    err = preds - obs_rate
                    row_sq[f_i, :] = exp * (err * err)
                    row_bias[f_i, :] = exp * err

                if not any_pos:
                    continue
                if (row.season_type == "playoffs") != (vd.day >= po_start):
                    raise ValueError(f"season_type mismatch for {row.key} on {vd.day}")

                g_int = gid_to_int.setdefault(row.game_id, len(gid_to_int))
                loss_list.append(row_loss)
                sq_list.append(row_sq)
                bias_list.append(row_bias)
                exp_list.append(row_exp)
                gid_int_list.append(g_int)
                pid_list.append(pid)
                week_list.append(day_week)
                season_list.append(season)
                is_po_list.append(vd.day >= po_start)
                month_list.append(vd.day.month)
                desig_known_list.append(bool(vd.designation_known[s_i]))
                cold_list.append(is_cold)
                pc = prior_count.get(pid, 0)
                sparse_1_9_list.append(1 <= pc <= 9)
                mean_min = (prior_min_ms.get(pid, 0) / 60_000.0 / pc) if pc > 0 else 0.0
                low_min_list.append(pc > 0 and mean_min < 15.0)
                last_d = prior_last_date.get(pid)
                layoff_list.append(last_d is not None and (vd.day - last_d).days >= 10)
                low_shoot_list.append(row.fga is not None and row.fga < 5)

            for row in day_apps:
                if row.minutes_ms > 0:
                    pid = int(row.player_id)
                    prior_count[pid] += 1
                    prior_min_ms[pid] += row.minutes_ms
                    prior_last_date[pid] = vd.day

    loss_arr = np.stack(loss_list)
    sq_arr = np.stack(sq_list)
    bias_arr = np.stack(bias_list)
    exp_arr = np.stack(exp_list)
    gid_arr = np.asarray(gid_int_list, dtype=np.int64)
    pid_arr = np.asarray(pid_list, dtype=np.int64)
    week_arr = np.asarray(week_list, dtype=np.int64)
    season_arr = np.asarray(season_list, dtype=np.int64)
    is_po = np.asarray(is_po_list, dtype=np.bool_)
    is_reg = np.logical_not(is_po)
    month_arr = np.asarray(month_list, dtype=np.int64)
    desig_known_arr = np.asarray(desig_known_list, dtype=np.bool_)

    def _slice(mask: BoolArray, *, with_ci: bool = True) -> dict[str, Any]:
        return _score_slice(
            loss_arr[mask],
            sq_arr[mask],
            bias_arr[mask],
            exp_arr[mask],
            gid_arr[mask],
            pid_arr[mask],
            week_arr[mask],
            season_arr[mask],
            with_ci=with_ci,
        )

    reg_pooled = _slice(is_reg, with_ci=True)
    reg_by_season = {
        str(s): _slice(is_reg & (season_arr == s), with_ci=True) for s in OUTER_SEASONS
    }
    po_pooled = _slice(is_po, with_ci=True)
    po_by_season = {str(s): _slice(is_po & (season_arr == s), with_ci=False) for s in OUTER_SEASONS}

    monthly: dict[str, dict[str, Any]] = {}
    for s in OUTER_SEASONS:
        monthly[str(s)] = {
            "jan": _slice(is_reg & (season_arr == s) & (month_arr == 1), with_ci=False),
            "feb": _slice(is_reg & (season_arr == s) & (month_arr == 2), with_ci=False),
            "mar_end": _slice(is_reg & (season_arr == s) & (month_arr >= 3), with_ci=False),
        }

    subgroups = {
        "designation_known_regular": _slice(is_reg & desig_known_arr, with_ci=False),
        "designation_unknown_regular": _slice(
            is_reg & np.logical_not(desig_known_arr), with_ci=False
        ),
        "cold_regular": _slice(is_reg & np.asarray(cold_list, dtype=np.bool_), with_ci=False),
        "sparse_1_9_regular": _slice(
            is_reg & np.asarray(sparse_1_9_list, dtype=np.bool_), with_ci=False
        ),
        "low_minutes_lt15_regular": _slice(
            is_reg & np.asarray(low_min_list, dtype=np.bool_), with_ci=False
        ),
        "layoff_ge10d_regular": _slice(
            is_reg & np.asarray(layoff_list, dtype=np.bool_), with_ci=False
        ),
        "low_shooting_opp_regular": _slice(
            is_reg & np.asarray(low_shoot_list, dtype=np.bool_), with_ci=False
        ),
    }

    verdict = decide_context(reg_pooled, reg_by_season)
    payload = {
        "scorer_protocol": scorer,
        "fit_commit": fit_commit,
        "fit_index_sha256": index_pin,
        "arms": list(ARMS),
        "codes": list(CODES),
        "practical_scale": {CODES[i]: float(PRACTICAL_SCALE[i]) for i in range(len(FEATURES))},
        "coverage": {
            "total_scorable_appearance_rows": int(loss_arr.shape[0]),
            "cold_appearance_rows": cold_count,
            "zero_exposure_stat_entries_excluded": zero_exp_excluded,
        },
        "verdict": verdict,
        "regular_pooled": reg_pooled,
        "regular_by_season": reg_by_season,
        "playoffs_pooled": po_pooled,
        "playoffs_by_season": po_by_season,
        "monthly_regular": monthly,
        "subgroups": subgroups,
        "seconds": perf_counter() - started,
    }
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json(output, payload)
    return sha256_file(output)
