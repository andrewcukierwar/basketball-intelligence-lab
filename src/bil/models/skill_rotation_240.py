"""Expected-rotation context replay for game-optimized Estimated Skills (#240 / #224).

Builds directly on the reviewed `#239` historical context cohort (`2023-24` and `2024-25` regular
season and playoffs, frozen `#125` Estimated Skills bundles, `Oct 1..Jan 1` calibration frozen
before `Jan 1`):
1. Uses strictly-earlier (`day' < day`) projected rotation minutes (`team_outcomes.project_minutes`)
   to aggregate pre-day teammate (`tm_rot`, excluding self) and opponent (`opp_rot`) rotation-
   weighted skill context on the link scale.
2. Compares five matched arms on identical games and appearances:
   - `agnostic`: frozen `#125` game-agnostic Skills
   - `recal`: Oct–Dec intercept recalibration control
   - `add_opp`: reviewed `#239` opponent-allowed team context arm
   - `add_opp_proj_rot`: `#240` candidate (`opp` + `tm_rot` + `opp_rot` using projected minutes)
   - `add_opp_oracle_rot_diagnostic`: separately labeled realized-minutes diagnostic applying the
     exact frozen `add_opp_proj_rot` weights to realized game minutes (isolating minutes headroom).
3. Evaluates BOTH:
   - Conditional next-game skill normalized NLL (exact `#239` practical scales) with paired
     game-cluster, player-cluster, and week-cluster 95% bootstrap CIs.
   - Downstream team-game margin RMSE, win log loss, and calibration by mapping each arm's
     player skill forecasts through the frozen `#30` box SPM prior and identical `#39` projected
     minutes, pace, and calibration (isolating skill-context changes from rating refresh).
"""

from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.features.box import FEATURES, Appearance
from bil.features.box_build import load_appearances
from bil.features.skill_context import Adjustment, inverse_link, link_values
from bil.features.skill_history import loss_terms, target_of
from bil.models.expected_impact import SPM_MANIFEST, SPM_RUN, spm_fit
from bil.models.expected_impact_outer import ADDENDUM
from bil.models.expected_impact_outer import parse_config as parse_addendum
from bil.models.rapm.multiseason import week_clusters
from bil.models.refresh_cadence import _published_games
from bil.models.skill_age_era_baseline import SkillsReplay
from bil.models.skill_context_hist import (
    CODES,
    MIN_CAL_APPEARANCES,
    OUTER_SEASONS,
    PRACTICAL_SCALE,
    SEASON_FOLDS,
    SeasonContextState,
    eval_arm_delta,
    fit_arm_adjustment,
    load_pinned_bundles,
    load_schedule,
    verified_box_folders,
)
from bil.models.spm_build import checked_file, read_json
from bil.models.team_outcomes import (
    BoxIndex,
    Game,
    Snapshot,
    metrics,
    normal_cdf,
    paired,
    project_minutes,
    team_games,
    team_net,
)

FloatArray = NDArray[np.float64]

VERSION = "skill-rotation-issue-240-v1"
BOOTSTRAP_DRAWS = 2000
ROT_ARMS: tuple[str, ...] = (
    "agnostic",
    "recal",
    "add_opp",
    "add_opp_proj_rot",
    "add_opp_oracle_rot_diagnostic",
)


def _league_rate(replay: SkillsReplay) -> FloatArray:
    return np.asarray(
        np.divide(
            replay.league[0],
            replay.league[1],
            out=np.full(len(FEATURES), np.nan, dtype=np.float64),
            where=replay.league[1] > 0,
        ),
        dtype=np.float64,
    )


def rotation_weighted_link(
    minutes: Mapping[int, float],
    player_link: Mapping[int, FloatArray],
    league_link: FloatArray,
    *,
    exclude_player: int | None = None,
) -> FloatArray:
    """Compute minute-weighted mean `(link(skill) - link(league))` across a rotation."""
    num = np.zeros(len(FEATURES), dtype=np.float64)
    den = 0.0
    for pid, mins in minutes.items():
        if exclude_player is not None and pid == exclude_player:
            continue
        if mins <= 0.0:
            continue
        vec = player_link.get(pid)
        diff = (vec - league_link) if vec is not None else np.zeros(len(FEATURES), dtype=np.float64)
        num += mins * diff
        den += mins
    if den <= 0.0:
        return np.zeros(len(FEATURES), dtype=np.float64)
    return num / den


def _bootstrap_cluster_ci(
    delta_by_cluster: Mapping[Any, FloatArray],
    denom_by_cluster: Mapping[Any, FloatArray],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int,
) -> tuple[float, list[float]]:
    """Compute pooled normalized NLL delta and 2,000-draw cluster bootstrap 95% CI."""
    keys = sorted(delta_by_cluster)
    n_c = len(keys)
    if n_c == 0:
        return 0.0, [0.0, 0.0]
    d_mat = np.vstack([delta_by_cluster[k] for k in keys])  # (C, F)
    w_mat = np.vstack([denom_by_cluster[k] for k in keys])  # (C, F)

    def _pooled_norm(d_sum: FloatArray, w_sum: FloatArray) -> FloatArray:
        per_feat = np.divide(d_sum, w_sum, out=np.zeros_like(d_sum), where=w_sum > 0)
        return np.mean(per_feat / PRACTICAL_SCALE, axis=-1)

    point = float(_pooled_norm(d_mat.sum(axis=0), w_mat.sum(axis=0)))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n_c, size=(draws, n_c))
    boot_vals = _pooled_norm(d_mat[idx].sum(axis=1), w_mat[idx].sum(axis=1))
    return round(point, 4), [
        round(float(np.quantile(boot_vals, 0.025)), 4),
        round(float(np.quantile(boot_vals, 0.975)), 4),
    ]


def _predict_spm_snapshot(
    day: date,
    player_ids: Sequence[int],
    skill_matrix: FloatArray,
    spm_model: Any,
    cold_total: float,
    label: str,
) -> Snapshot:
    """Map an `(N, 13)` player skill matrix through frozen `#30` box SPM to a `Snapshot`."""
    if not player_ids:
        return Snapshot(as_of=day, total={}, cold=cold_total, snapshot_id=label)
    off = spm_model.pair[0].predict(skill_matrix)
    def_ = spm_model.pair[1].predict(skill_matrix)
    totals = {int(pid): float(off[i] + def_[i]) for i, pid in enumerate(player_ids)}
    return Snapshot(as_of=day, total=totals, cold=cold_total, snapshot_id=label)


def _season_replay(
    season: int,
    db: duckdb.DuckDBPyConnection,
    folders: Mapping[int, Path],
    prior_apps: Mapping[int, list[Appearance]],
    bundles: Mapping[int, Any],
    box_index: BoxIndex,
    spm_model: Any,
    season_games_by_id: Mapping[str, Game],
) -> dict[str, Any]:
    bundle = bundles[season]
    cal_start, eval_start, po_start, _ = SEASON_FOLDS[season]
    audit = load_schedule(folders[season], season)

    prior_rows = [a for y in bundle.history_seasons for a in prior_apps[y]]
    replay = SkillsReplay(prior_rows, bundle, cal_start)

    sched_by_day: dict[date, list[Any]] = defaultdict(list)
    for g in audit.games:
        sched_by_day[g.game_date].append(g)

    all_season_apps, _ = load_appearances(db, folders[season], season_start_year=season)
    apps_by_day: dict[date, list[Appearance]] = defaultdict(list)
    for a in all_season_apps:
        apps_by_day[a.game_date].append(a)

    all_days = sorted(sched_by_day)
    cal_days = [d for d in all_days if d < eval_start]
    eval_days = [d for d in all_days if d >= eval_start]

    ctx_state = SeasonContextState(season)
    cal_buf: dict[str, dict[str, list[float]]] = {code: defaultdict(list) for code in CODES}

    def _day_player_links(
        day: date, pids: Sequence[int], league: FloatArray
    ) -> tuple[dict[int, FloatArray], dict[int, FloatArray], FloatArray]:
        uniq = sorted(set(pids))
        league_link = np.asarray(
            [float(link_values(f, np.array([league[fi]]))[0]) for fi, f in enumerate(FEATURES)],
            dtype=np.float64,
        )
        if not uniq:
            return {}, {}, league_link
        vals = replay.values(day, uniq)
        vals = np.where(np.isfinite(vals), vals, league[None, :])
        links = np.zeros_like(vals)
        for fi, feat in enumerate(FEATURES):
            links[:, fi] = link_values(feat, vals[:, fi])
        val_map = {pid: vals[i] for i, pid in enumerate(uniq)}
        link_map = {pid: links[i] for i, pid in enumerate(uniq)}
        return val_map, link_map, league_link

    # 1. Calibration pass (strictly < eval_start)
    for day in cal_days:
        day_sched = sched_by_day[day]
        day_apps = apps_by_day.get(day, [])
        ctx_cols, _ = ctx_state.features_for_day(day, day_sched)
        sched_idx = {(g.game_id, g.team_id): i for i, g in enumerate(day_sched)}
        league = _league_rate(replay)

        proj_by_team: dict[tuple[str, str], dict[int, float]] = {}
        needed_pids: set[int] = {int(a.player_id) for a in day_apps}
        for g in day_sched:
            pm = dict(project_minutes(box_index, season, g.team_id, day).minutes)
            proj_by_team[(g.game_id, g.team_id)] = pm
            needed_pids.update(pm)

        val_map, link_map, league_link = _day_player_links(day, sorted(needed_pids), league)

        for row in day_apps:
            if row.season_type != "regular":
                continue
            s_i = sched_idx[(row.game_id, row.team_id)]
            g_obj = day_sched[s_i]
            pid = int(row.player_id)
            tm_vec = rotation_weighted_link(
                proj_by_team[(g_obj.game_id, g_obj.team_id)],
                link_map,
                league_link,
                exclude_player=pid,
            )
            opp_vec = rotation_weighted_link(
                proj_by_team[(g_obj.game_id, g_obj.opp_team_id)],
                link_map,
                league_link,
            )
            p_vals = val_map[pid]
            for f_i, feature in enumerate(FEATURES):
                num, den, status = target_of(feature, row)
                if status != "observed" or num is None or den is None:
                    continue
                buf = cal_buf[feature.code]
                buf["base"].append(float(p_vals[f_i]))
                buf["num"].append(float(num))
                buf["exp"].append(float(den / feature.scale))
                buf["opp"].append(float(ctx_cols[feature.code]["opp"][s_i]))
                buf["tm_rot"].append(float(tm_vec[f_i]))
                buf["opp_rot"].append(float(opp_vec[f_i]))
                buf["designation_known"].append(
                    float(ctx_cols[feature.code]["designation_known"][s_i])
                )

        replay.ingest(day_apps)
        ctx_state.ingest_day(day, day_sched, day_apps)

    # Fit frozen calibration adjustments strictly before eval_start
    fits: dict[str, dict[str, Adjustment]] = {code: {} for code in CODES}
    for feature in FEATURES:
        code = feature.code
        buf = cal_buf[code]
        if len(buf["base"]) < MIN_CAL_APPEARANCES:
            raise ValueError(f"{season}/{code} has too few calibration rows")
        base_arr = np.asarray(buf["base"], dtype=np.float64)
        num_arr = np.asarray(buf["num"], dtype=np.float64)
        exp_arr = np.asarray(buf["exp"], dtype=np.float64)
        offset = link_values(feature, base_arr)
        cols = {k: np.asarray(buf[k], dtype=np.float64) for k in ("opp", "tm_rot", "opp_rot")}
        dk = np.asarray(buf["designation_known"], dtype=np.bool_)
        fits[code]["recal"] = fit_arm_adjustment(feature, (), cols, dk, offset, num_arr, exp_arr)
        fits[code]["add_opp"] = fit_arm_adjustment(
            feature, ("opp",), cols, dk, offset, num_arr, exp_arr
        )
        fits[code]["add_opp_proj_rot"] = fit_arm_adjustment(
            feature, ("opp", "tm_rot", "opp_rot"), cols, dk, offset, num_arr, exp_arr
        )

    # 2. Evaluation pass (>= eval_start)
    reg_game_loss: dict[str, dict[str, FloatArray]] = {
        a: defaultdict(lambda: np.zeros(len(FEATURES))) for a in ROT_ARMS
    }
    reg_game_den: dict[str, FloatArray] = defaultdict(lambda: np.zeros(len(FEATURES)))
    reg_player_loss: dict[str, dict[int, FloatArray]] = {
        a: defaultdict(lambda: np.zeros(len(FEATURES))) for a in ROT_ARMS
    }
    reg_player_den: dict[int, FloatArray] = defaultdict(lambda: np.zeros(len(FEATURES)))
    reg_week_loss: dict[str, dict[tuple[int, int], FloatArray]] = {
        a: defaultdict(lambda: np.zeros(len(FEATURES))) for a in ROT_ARMS
    }
    reg_week_den: dict[tuple[int, int], FloatArray] = defaultdict(lambda: np.zeros(len(FEATURES)))

    po_game_loss: dict[str, dict[str, FloatArray]] = {
        a: defaultdict(lambda: np.zeros(len(FEATURES))) for a in ROT_ARMS
    }
    po_game_den: dict[str, FloatArray] = defaultdict(lambda: np.zeros(len(FEATURES)))

    # Downstream team-game margin predictions (regular season >= eval_start)
    team_game_records: list[dict[str, Any]] = []
    reg_rows_scored = 0
    po_rows_scored = 0

    for day in eval_days:
        day_sched = sched_by_day[day]
        day_apps = apps_by_day.get(day, [])
        ctx_cols, _ = ctx_state.features_for_day(day, day_sched)
        sched_idx = {(g.game_id, g.team_id): i for i, g in enumerate(day_sched)}
        league = _league_rate(replay)

        proj_by_team = {}
        oracle_by_team: dict[tuple[str, str], dict[int, float]] = defaultdict(dict)
        needed_pids = {int(a.player_id) for a in day_apps}
        for g in day_sched:
            pm = dict(project_minutes(box_index, season, g.team_id, day).minutes)
            proj_by_team[(g.game_id, g.team_id)] = pm
            needed_pids.update(pm)
        for a in day_apps:
            if a.minutes_ms is not None and a.minutes_ms > 0:
                oracle_by_team[(a.game_id, a.team_id)][int(a.player_id)] = (
                    float(a.minutes_ms) / 60_000.0
                )

        val_map, link_map, league_link = _day_player_links(day, sorted(needed_pids), league)
        cold_off = spm_model.pair[0].predict(league[None, :])
        cold_def = spm_model.pair[1].predict(league[None, :])
        cold_total = float(cold_off[0] + cold_def[0])

        # Helper to predict a player's 13-feature skill vector under each arm for a team-game
        def _arm_skill_vec(pid: int, g_obj: Any, s_i: int) -> dict[str, FloatArray]:
            base_v = val_map[pid]
            base_l = link_map[pid]
            tm_p = rotation_weighted_link(
                proj_by_team[(g_obj.game_id, g_obj.team_id)],
                link_map,
                league_link,
                exclude_player=pid,
            )
            opp_p = rotation_weighted_link(
                proj_by_team[(g_obj.game_id, g_obj.opp_team_id)],
                link_map,
                league_link,
            )
            tm_o = rotation_weighted_link(
                oracle_by_team[(g_obj.game_id, g_obj.team_id)],
                link_map,
                league_link,
                exclude_player=pid,
            )
            opp_o = rotation_weighted_link(
                oracle_by_team[(g_obj.game_id, g_obj.opp_team_id)],
                link_map,
                league_link,
            )
            dk1 = np.array([bool(ctx_cols[CODES[0]]["designation_known"][s_i])], dtype=np.bool_)
            out_vecs: dict[str, FloatArray] = {"agnostic": base_v.copy()}
            for arm in ("recal", "add_opp", "add_opp_proj_rot", "add_opp_oracle_rot_diagnostic"):
                vec = np.empty(len(FEATURES), dtype=np.float64)
                for f_i, feat in enumerate(FEATURES):
                    c = feat.code
                    opp_val = float(ctx_cols[c]["opp"][s_i])
                    if arm == "add_opp_oracle_rot_diagnostic":
                        adj = fits[c]["add_opp_proj_rot"]
                        cols_1 = {
                            "opp": np.array([opp_val]),
                            "tm_rot": np.array([tm_o[f_i]]),
                            "opp_rot": np.array([opp_o[f_i]]),
                        }
                    else:
                        adj = fits[c][arm]
                        cols_1 = {
                            "opp": np.array([opp_val]),
                            "tm_rot": np.array([tm_p[f_i]]),
                            "opp_rot": np.array([opp_p[f_i]]),
                        }
                    delta = float(eval_arm_delta(adj, cols_1, dk1)[0])
                    vec[f_i] = float(inverse_link(feat, np.array([base_l[f_i] + delta]))[0])
                out_vecs[arm] = vec
            return out_vecs

        # Score next-game conditional skill NLL on all played appearances
        iso = day.isocalendar()
        wk_key = (season, int(iso.year) * 100 + int(iso.week))
        for row in day_apps:
            s_i = sched_idx[(row.game_id, row.team_id)]
            g_obj = day_sched[s_i]
            pid = int(row.player_id)
            arm_vecs = _arm_skill_vec(pid, g_obj, s_i)
            is_reg = row.season_type == "regular" and day < po_start
            if is_reg:
                reg_rows_scored += 1
            else:
                po_rows_scored += 1
            for f_i, feat in enumerate(FEATURES):
                num, den, status = target_of(feat, row)
                if status != "observed" or num is None or den is None:
                    continue
                exp_val = float(den / feat.scale)
                if is_reg:
                    reg_game_den[row.game_id][f_i] += exp_val
                    reg_player_den[pid][f_i] += exp_val
                    reg_week_den[wk_key][f_i] += exp_val
                else:
                    po_game_den[row.game_id][f_i] += exp_val
                for arm in ROT_ARMS:
                    lv = float(loss_terms(feat, num, den, float(arm_vecs[arm][f_i])))
                    if is_reg:
                        reg_game_loss[arm][row.game_id][f_i] += lv
                        reg_player_loss[arm][pid][f_i] += lv
                        reg_week_loss[arm][wk_key][f_i] += lv
                    else:
                        po_game_loss[arm][row.game_id][f_i] += lv

        # Downstream team-game margin predictions for regular-season games on `day`
        if day < po_start:
            by_gid: dict[str, list[tuple[int, Any]]] = defaultdict(list)
            for s_i, g_obj in enumerate(day_sched):
                if g_obj.season_type == "regular":
                    by_gid[g_obj.game_id].append((s_i, g_obj))
            for gid, sides in sorted(by_gid.items()):
                g_rec = season_games_by_id.get(gid)
                if (
                    g_rec is None
                    or g_rec.playoff
                    or g_rec.home is None
                    or g_rec.away is None
                    or g_rec.margin is None
                ):
                    continue
                side_by_tid = {g_obj.team_id: (s_i, g_obj) for s_i, g_obj in sides}
                if g_rec.home not in side_by_tid or g_rec.away not in side_by_tid:
                    continue

                raw_by_arm: dict[str, float] = {}
                for arm in ROT_ARMS:
                    side_nets: dict[str, float] = {}
                    for tid in (g_rec.home, g_rec.away):
                        s_i, g_obj = side_by_tid[tid]
                        mins = proj_by_team[(gid, tid)]
                        pids = sorted(mins)
                        mat = (
                            np.vstack([_arm_skill_vec(p, g_obj, s_i)[arm] for p in pids])
                            if pids
                            else np.empty((0, len(FEATURES)), dtype=np.float64)
                        )
                        snap = _predict_spm_snapshot(day, pids, mat, spm_model, cold_total, arm)
                        side_nets[tid] = team_net(mins, snap)[0]
                    raw_by_arm[arm] = side_nets[g_rec.home] - side_nets[g_rec.away]

                # Separately labeled oracle-minutes + oracle-rotation diagnostic
                oracle_nets: dict[str, float] = {}
                for tid in (g_rec.home, g_rec.away):
                    s_i, g_obj = side_by_tid[tid]
                    mins_o = oracle_by_team[(gid, tid)]
                    pids_o = sorted(mins_o)
                    mat_o = (
                        np.vstack(
                            [
                                _arm_skill_vec(p, g_obj, s_i)["add_opp_oracle_rot_diagnostic"]
                                for p in pids_o
                            ]
                        )
                        if pids_o
                        else np.empty((0, len(FEATURES)), dtype=np.float64)
                    )
                    snap_o = _predict_spm_snapshot(
                        day, pids_o, mat_o, spm_model, cold_total, "oracle_both"
                    )
                    oracle_nets[tid] = team_net(mins_o, snap_o)[0]
                raw_by_arm["oracle_minutes_and_rot_diagnostic"] = (
                    oracle_nets[g_rec.home] - oracle_nets[g_rec.away]
                )

                team_game_records.append(
                    {
                        "season": season,
                        "game_id": gid,
                        "day": day,
                        "margin": float(g_rec.margin),
                        "raw": raw_by_arm,
                    }
                )

        replay.ingest(day_apps)
        ctx_state.ingest_day(day, day_sched, day_apps)

    return {
        "season": season,
        "reg_rows_scored": reg_rows_scored,
        "po_rows_scored": po_rows_scored,
        "reg_game_loss": reg_game_loss,
        "reg_game_den": reg_game_den,
        "reg_player_loss": reg_player_loss,
        "reg_player_den": reg_player_den,
        "reg_week_loss": reg_week_loss,
        "reg_week_den": reg_week_den,
        "po_game_loss": po_game_loss,
        "po_game_den": po_game_den,
        "team_game_records": team_game_records,
    }


def run_rotation_replay(data: Path, output_json: Path) -> dict[str, Any]:
    """Execute the `#240` historical expected-rotation replay across 2023–25."""
    started = time.perf_counter()
    folders = verified_box_folders(data)
    bundles = load_pinned_bundles(data)

    addendum = parse_addendum(ADDENDUM.read_text(encoding="utf-8"))
    spm_dir = data / "processed" / "spm" / SPM_RUN
    checked_file(spm_dir / "manifest.json", SPM_MANIFEST)
    spm_model = spm_fit(
        read_json(checked_file(spm_dir / addendum["spm_fit"], addendum["spm_fit_sha256"]))
    )

    team_results, _ = _published_games(data / "processed")
    ei_calib = team_results["calibration"]["ei"]
    pace = float(team_results["pace"])

    with duckdb.connect() as db:
        prior_apps: dict[int, list[Appearance]] = {}
        for s in (2020, 2021, 2022, 2023, 2024):
            prior_apps[s], _ = load_appearances(db, folders[s], season_start_year=s)
        box_index = BoxIndex.build(prior_apps)

        season_outs = []
        for s in OUTER_SEASONS:
            tgs, _ = team_games(folders[s], s)
            by_id = {g.game_id: g for g in tgs}
            season_outs.append(
                _season_replay(s, db, folders, prior_apps, bundles, box_index, spm_model, by_id)
            )

    # Pool skill NLL across 2023-24 & 2024-25
    pooled_game_loss: dict[str, dict[str, FloatArray]] = {a: {} for a in ROT_ARMS}
    pooled_game_den: dict[str, FloatArray] = {}
    pooled_player_loss: dict[str, dict[int, FloatArray]] = {
        a: defaultdict(lambda: np.zeros(len(FEATURES))) for a in ROT_ARMS
    }
    pooled_player_den: dict[int, FloatArray] = defaultdict(lambda: np.zeros(len(FEATURES)))
    pooled_week_loss: dict[str, dict[tuple[int, int], FloatArray]] = {a: {} for a in ROT_ARMS}
    pooled_week_den: dict[tuple[int, int], FloatArray] = {}
    pooled_po_loss: dict[str, dict[str, FloatArray]] = {a: {} for a in ROT_ARMS}
    pooled_po_den: dict[str, FloatArray] = {}

    all_team_records: list[dict[str, Any]] = []
    for out in season_outs:
        for gid, d in out["reg_game_den"].items():
            pooled_game_den[gid] = d
            for a in ROT_ARMS:
                pooled_game_loss[a][gid] = out["reg_game_loss"][a][gid]
        for pid, d in out["reg_player_den"].items():
            pooled_player_den[pid] += d
            for a in ROT_ARMS:
                pooled_player_loss[a][pid] += out["reg_player_loss"][a][pid]
        for wk, d in out["reg_week_den"].items():
            pooled_week_den[wk] = d
            for a in ROT_ARMS:
                pooled_week_loss[a][wk] = out["reg_week_loss"][a][wk]
        for gid, d in out["po_game_den"].items():
            pooled_po_den[gid] = d
            for a in ROT_ARMS:
                pooled_po_loss[a][gid] = out["po_game_loss"][a][gid]
        all_team_records.extend(out["team_game_records"])

    def _contrast(a1: str, a2: str, seed_base: int) -> dict[str, Any]:
        g_diff = {g: pooled_game_loss[a1][g] - pooled_game_loss[a2][g] for g in pooled_game_den}
        p_diff = {
            p: pooled_player_loss[a1][p] - pooled_player_loss[a2][p] for p in pooled_player_den
        }
        w_diff = {w: pooled_week_loss[a1][w] - pooled_week_loss[a2][w] for w in pooled_week_den}
        po_diff = {g: pooled_po_loss[a1][g] - pooled_po_loss[a2][g] for g in pooled_po_den}
        pt_g, ci_g = _bootstrap_cluster_ci(g_diff, pooled_game_den, seed=seed_base)
        _, ci_p = _bootstrap_cluster_ci(p_diff, pooled_player_den, seed=seed_base + 1)
        _, ci_w = _bootstrap_cluster_ci(w_diff, pooled_week_den, seed=seed_base + 2)
        pt_po, ci_po = _bootstrap_cluster_ci(po_diff, pooled_po_den, seed=seed_base + 3)

        # Per-feature regular-season NLL delta
        tot_d = sum(g_diff.values(), np.zeros(len(FEATURES), dtype=np.float64))
        tot_w = sum(pooled_game_den.values(), np.zeros(len(FEATURES), dtype=np.float64))
        per_feat = {
            CODES[i]: round(float(tot_d[i] / tot_w[i]), 6) if tot_w[i] > 0 else 0.0
            for i in range(len(FEATURES))
        }
        return {
            "regular_normalized_delta": pt_g,
            "regular_ci95_game": ci_g,
            "regular_ci95_player": ci_p,
            "regular_ci95_week": ci_w,
            "playoffs_normalized_delta": pt_po,
            "playoffs_ci95_game": ci_po,
            "per_feature_regular_delta": per_feat,
        }

    skill_contrasts = {
        "add_opp_minus_recal": _contrast("add_opp", "recal", 24000),
        "add_opp_proj_rot_minus_add_opp": _contrast("add_opp_proj_rot", "add_opp", 24010),
        "add_opp_proj_rot_minus_agnostic": _contrast("add_opp_proj_rot", "agnostic", 24020),
        "add_opp_proj_rot_minus_recal": _contrast("add_opp_proj_rot", "recal", 24030),
        "oracle_rot_diagnostic_minus_proj_rot": _contrast(
            "add_opp_oracle_rot_diagnostic", "add_opp_proj_rot", 24040
        ),
    }

    # Downstream team-game outcomes on identical 1,496 regular-season games
    all_team_records.sort(key=lambda r: (r["day"], r["game_id"]))
    y_margin = np.asarray([r["margin"] for r in all_team_records], dtype=np.float64)
    weeks = week_clusters(
        np.asarray([r["day"].toordinal() for r in all_team_records], dtype=np.int64)
    )
    clusters = {"game": np.arange(len(all_team_records), dtype=np.int64), "week": weeks}
    a_cal, b_cal, sigma = float(ei_calib["a"]), float(ei_calib["b"]), float(ei_calib["sigma"])

    game_arms_list = (*ROT_ARMS, "oracle_minutes_and_rot_diagnostic")
    cal_preds: dict[str, tuple[FloatArray, FloatArray]] = {}
    for arm in game_arms_list:
        raw = np.asarray([r["raw"][arm] * pace / 100.0 for r in all_team_records], dtype=np.float64)
        m_hat = a_cal + b_cal * raw
        cal_preds[arm] = (m_hat, normal_cdf(m_hat / sigma))

    game_arms = {k: metrics(y_margin, v[0], v[1]) for k, v in cal_preds.items()}
    game_contrasts = {
        "add_opp_proj_rot_minus_add_opp": paired(
            y_margin, cal_preds["add_opp_proj_rot"], cal_preds["add_opp"], clusters
        ),
        "add_opp_proj_rot_minus_agnostic": paired(
            y_margin, cal_preds["add_opp_proj_rot"], cal_preds["agnostic"], clusters
        ),
        "oracle_rot_diagnostic_minus_proj_rot": paired(
            y_margin,
            cal_preds["add_opp_oracle_rot_diagnostic"],
            cal_preds["add_opp_proj_rot"],
            clusters,
        ),
        "oracle_minutes_and_rot_minus_proj_rot": paired(
            y_margin,
            cal_preds["oracle_minutes_and_rot_diagnostic"],
            cal_preds["add_opp_proj_rot"],
            clusters,
        ),
    }

    payload = {
        "version": VERSION,
        "runtime_seconds": round(time.perf_counter() - started, 2),
        "provenance": {
            "cohort": "2023-25_exposed_historical_development_replay",
            "seasons": list(OUTER_SEASONS),
            "regular_games": len(pooled_game_den),
            "regular_appearances": sum(o["reg_rows_scored"] for o in season_outs),
            "playoff_games": len(pooled_po_den),
            "playoff_appearances": sum(o["po_rows_scored"] for o in season_outs),
            "team_outcome_games": len(all_team_records),
            "shadow_44_unchanged": True,
        },
        "skill_nll_contrasts": skill_contrasts,
        "downstream_spm_team_outcomes": {
            "games": len(all_team_records),
            "weeks": int(np.unique(weeks).size),
            "arms": game_arms,
            "contrasts": game_contrasts,
        },
    }
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return payload


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run #240 historical expected-rotation replay")
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/processed/expected_impact/issue-240-rotation-replay-v1/results.json"),
    )
    args = parser.parse_args(argv)
    res = run_rotation_replay(args.data, args.output)
    print(
        json.dumps(
            {
                "runtime_seconds": res["runtime_seconds"],
                "provenance": res["provenance"],
                "skill_nll_contrasts": {
                    k: {
                        "regular_normalized_delta": v["regular_normalized_delta"],
                        "regular_ci95_game": v["regular_ci95_game"],
                        "regular_ci95_player": v["regular_ci95_player"],
                        "regular_ci95_week": v["regular_ci95_week"],
                        "playoffs_normalized_delta": v["playoffs_normalized_delta"],
                    }
                    for k, v in res["skill_nll_contrasts"].items()
                },
                "downstream_spm_team_outcomes": {
                    "games": res["downstream_spm_team_outcomes"]["games"],
                    "rmse": {
                        k: round(v["margin_rmse"], 4)
                        for k, v in res["downstream_spm_team_outcomes"]["arms"].items()
                    },
                    "log_loss": {
                        k: round(v["log_loss"], 5)
                        for k, v in res["downstream_spm_team_outcomes"]["arms"].items()
                    },
                    "contrasts": res["downstream_spm_team_outcomes"]["contrasts"],
                },
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
