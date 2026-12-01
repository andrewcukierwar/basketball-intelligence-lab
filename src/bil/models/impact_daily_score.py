"""Independently verify and score frozen #218 daily Expected Impact forecasts."""

from __future__ import annotations

import io
import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.features.box_build import TEAM_LOG
from bil.models.expected_impact_outer import ROW_SEASONS
from bil.models.impact_daily_reference import REFERENCE_PIN
from bil.models.impact_daily_run import ARMS, OUTER, PROTOCOL, REGISTRATION, REGISTRATION_PIN
from bil.models.rapm.final_history_forecast import KEYS, _forecast_keys
from bil.models.rapm.final_history_game_replay import read_game_plan
from bil.models.rapm.final_history_inner_score import _pinned_bytes, _scored_points
from bil.models.rapm.final_history_inputs import _subset
from bil.models.rapm.multiseason import (
    REPO_ROOT,
    SEASON_PINS,
    SeasonLoad,
    assemble,
    build_matrix,
    load_season,
)
from bil.models.rapm.targets import fit_joint, verify_protocol
from bil.models.spm_build import checked_file, read_json
from bil.models.team_outcomes import Game, metrics, normal_cdf, team_games

PROTOCOL_PIN = "fd03d9e69cbb63a794eed0e57972896cc508791f1cb32a784a835e8fcafae2af"
SEED = 218
DRAWS = 2000
MIN_K0_POSSESSIONS = 250
ROLES = ("offense", "defense", "total")
FloatArray = NDArray[np.float64]


@dataclass(frozen=True)
class VerifiedSeason:
    season: int
    view: SeasonLoad
    poss_pred: FloatArray  # (N, 3)
    shrinkage_slots: NDArray[np.int64]  # (N, 2)
    cold_slots: NDArray[np.int64]  # (N, 2)
    game_ids: NDArray[np.str_]
    game_margin: FloatArray  # (G, 3)
    game_prob: FloatArray  # (G, 3)
    team_margin: FloatArray  # (G,)
    minutes: FloatArray  # (G, 4)
    opening_ratings: dict[str, tuple[NDArray[np.int64], FloatArray, FloatArray]]


def _monday_week(days: NDArray[Any]) -> NDArray[np.int64]:
    ordinals = days.astype("datetime64[D]").astype(np.int64)
    return (ordinals + 3) // 7


def _paired_mean_ci(
    cand: FloatArray,
    ref: FloatArray,
    clusters: Mapping[str, NDArray[Any]],
    *,
    rmse: bool = False,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "delta": float(np.sqrt(cand.mean()) - np.sqrt(ref.mean()))
        if rmse
        else float(cand.mean() - ref.mean()),
    }
    rng = np.random.default_rng(SEED)
    for name, labels in clusters.items():
        unique, inv = np.unique(labels, return_inverse=True)
        n_clusters = len(unique)
        counts = np.bincount(inv).astype(np.float64)
        sum_c = np.bincount(inv, weights=cand)
        sum_r = np.bincount(inv, weights=ref)
        picks = rng.integers(0, n_clusters, size=(DRAWS, n_clusters))
        denom = counts[picks].sum(axis=1)
        mc = sum_c[picks].sum(axis=1) / denom
        mr = sum_r[picks].sum(axis=1) / denom
        diff = np.sqrt(mc) - np.sqrt(mr) if rmse else mc - mr
        out[f"ci95_{name}"] = np.percentile(diff, [2.5, 97.5]).tolist()
    return out


def _score_possessions_slice(
    y: FloatArray,
    pred: FloatArray,
    game_id: NDArray[np.str_],
    game_date: NDArray[Any],
) -> dict[str, Any]:
    if y.size == 0:
        return {"possessions": 0, "games": 0}
    sq = np.square(pred - y[:, None])
    ae = np.abs(pred - y[:, None])
    clusters = {"game": game_id, "week": _monday_week(game_date)}
    arms = {
        name: {"mse": float(sq[:, i].mean()), "mae": float(ae[:, i].mean())}
        for i, name in enumerate(ARMS)
    }
    pairs = {
        f"{name}_minus_incumbent": {
            "mse": _paired_mean_ci(sq[:, i], sq[:, 0], clusters, rmse=False),
            "mae": _paired_mean_ci(ae[:, i], ae[:, 0], clusters, rmse=False),
        }
        for i, name in enumerate(ARMS)
        if i > 0
    }
    return {
        "possessions": int(y.size),
        "games": int(np.unique(game_id).size),
        "arms": arms,
        "pairs": pairs,
    }


def _score_games_slice(
    margin: FloatArray,
    game_margin: FloatArray,
    game_prob: FloatArray,
    team_margin: FloatArray,
    team_sigma: float,
    game_id: NDArray[np.str_],
    game_date: NDArray[Any],
    minutes: FloatArray,
) -> dict[str, Any]:
    if margin.size == 0:
        return {"games": 0}
    won = (margin > 0).astype(np.float64)
    team_prob = np.clip(normal_cdf(team_margin / team_sigma), 1e-12, 1.0 - 1e-12)
    probs = np.clip(game_prob, 1e-12, 1.0 - 1e-12)
    clusters = {"game": game_id, "week": _monday_week(game_date)}

    def ll(p: FloatArray) -> FloatArray:
        return -(won * np.log(p) + (1.0 - won) * np.log(1.0 - p))

    sq_arm = [np.square(game_margin[:, i] - margin) for i in range(len(ARMS))]
    ll_arm = [ll(probs[:, i]) for i in range(len(ARMS))]
    sq_team = np.square(team_margin - margin)
    ll_team = ll(team_prob)

    arm_metrics = {
        name: metrics(margin, game_margin[:, i], probs[:, i]) for i, name in enumerate(ARMS)
    }
    arm_metrics["team_daily"] = metrics(margin, team_margin, team_prob)

    pairs = {
        f"{name}_minus_incumbent": {
            "margin_rmse": _paired_mean_ci(sq_arm[i], sq_arm[0], clusters, rmse=True),
            "log_loss": _paired_mean_ci(ll_arm[i], ll_arm[0], clusters, rmse=False),
        }
        for i, name in enumerate(ARMS)
        if i > 0
    }
    for i, name in enumerate(ARMS):
        pairs[f"{name}_minus_team_daily"] = {
            "margin_rmse": _paired_mean_ci(sq_arm[i], sq_team, clusters, rmse=True),
            "log_loss": _paired_mean_ci(ll_arm[i], ll_team, clusters, rmse=False),
        }
    total_min = float(minutes[:, :2].sum())
    cold_min = float(minutes[:, 2:].sum())
    return {
        "games": int(margin.size),
        "cold_minute_share": cold_min / total_min if total_min > 0 else 0.0,
        "empty_rotation_games": int(((minutes[:, 0] == 0) | (minutes[:, 1] == 0)).sum()),
        "arms": arm_metrics,
        "pairs": pairs,
    }


def _lookup_ratings(
    entry: tuple[NDArray[np.int64], FloatArray, FloatArray], cohort: NDArray[np.int64]
) -> FloatArray:
    ids, rating, cold = entry
    result = np.broadcast_to(cold, (cohort.size, 2)).copy()
    idx = np.searchsorted(ids, cohort)
    inside = idx < ids.size
    inside[inside] = ids[idx[inside]] == cohort[inside]
    result[inside] = rating[idx[inside]]
    return result


def _with_total(roles: FloatArray) -> FloatArray:
    return np.column_stack((roles, roles.sum(axis=1)))


def _summarize_k0(
    ids: NDArray[np.int64],
    raw: Mapping[str, FloatArray],
    centered: Mapping[str, FloatArray],
) -> dict[str, Any]:
    clusters = {"player": ids}
    arms = {}
    for arm in ARMS:
        r_err, c_err = raw[arm], centered[arm]
        arms[arm] = {
            "raw_rmse": dict(zip(ROLES, np.sqrt(np.square(r_err).mean(axis=0)), strict=True)),
            "raw_mae": dict(zip(ROLES, np.abs(r_err).mean(axis=0), strict=True)),
            "raw_bias": dict(zip(ROLES, r_err.mean(axis=0), strict=True)),
            "centered_rmse": dict(zip(ROLES, np.sqrt(np.square(c_err).mean(axis=0)), strict=True)),
        }
    pairs = {}
    for arm in ARMS[1:]:
        pairs[f"{arm}_minus_incumbent"] = {
            "raw": {
                role: _paired_mean_ci(
                    np.square(raw[arm][:, j]),
                    np.square(raw["incumbent"][:, j]),
                    clusters,
                    rmse=True,
                )
                for j, role in enumerate(ROLES)
            },
            "centered": {
                role: _paired_mean_ci(
                    np.square(centered[arm][:, j]),
                    np.square(centered["incumbent"][:, j]),
                    clusters,
                    rmse=True,
                )
                for j, role in enumerate(ROLES)
            },
        }
    return {
        "player_seasons": int(ids.size),
        "unique_players": int(np.unique(ids).size),
        "arms": arms,
        "pairs": pairs,
    }


def decide(
    poss_regular: Mapping[str, Any],
    poss_seasons: Mapping[str, Mapping[str, Any]],
    cold_treated_pooled: Mapping[str, Any],
    cold_treated_seasons: Mapping[str, Mapping[str, Any]],
    games_regular: Mapping[str, Any],
) -> dict[str, Any]:
    """Apply the registered #218 decision and material-harm rules."""
    verdicts: dict[str, Any] = {}
    for arm in ("shrinkage", "cold"):
        key = f"{arm}_minus_incumbent"
        overall_poss = poss_regular["pairs"][key]["mse"]
        overall_game = games_regular["pairs"][key]
        harm = {
            "poss_mse_week_lo": overall_poss["ci95_week"][0],
            "margin_rmse_week_lo": overall_game["margin_rmse"]["ci95_week"][0],
            "log_loss_week_lo": overall_game["log_loss"]["ci95_week"][0],
            "flagged": bool(
                overall_poss["ci95_week"][0] > 0.25
                or overall_game["margin_rmse"]["ci95_week"][0] > 0.01
                or overall_game["log_loss"]["ci95_week"][0] > 0.0005
            ),
        }
        if arm == "shrinkage":
            primary = overall_poss
            s_deltas = {s: poss_seasons[s]["pairs"][key]["mse"]["delta"] for s in poss_seasons}
            support_ok = True
            support_counts = {s: poss_seasons[s]["games"] for s in poss_seasons}
        else:
            support_counts = {s: cold_treated_seasons[s]["games"] for s in cold_treated_seasons}
            support_ok = bool(support_counts) and all(c >= 100 for c in support_counts.values())
            primary = (
                cold_treated_pooled["pairs"][key]["mse"]
                if cold_treated_pooled.get("possessions", 0) > 0
                else None
            )
            s_deltas = {
                s: (
                    cold_treated_seasons[s]["pairs"][key]["mse"]["delta"]
                    if cold_treated_seasons[s].get("possessions", 0) > 0
                    else None
                )
                for s in cold_treated_seasons
            }
        passed = bool(
            support_ok
            and primary is not None
            and primary["delta"] <= -0.25
            and all(d is not None and d < 0 for d in s_deltas.values())
            and primary["ci95_game"][1] < 0
            and primary["ci95_week"][1] < 0
            and not harm["flagged"]
        )
        verdicts[arm] = {
            "verdict": "advance_to_226" if passed else "retain_incumbent",
            "support_ok": support_ok,
            "support_games_by_season": support_counts,
            "primary_mse": primary,
            "season_deltas": s_deltas,
            "material_harm": harm,
        }
    return verdicts


def verified_daily(
    data: Path, directory: Path, index_pin: str, fit_commit: str, temp: Path
) -> tuple[dict[str, Any], list[VerifiedSeason], dict[str, Any]]:
    """Verify every frozen forecast receipt and key order before opening any outcome."""
    scorer = verify_protocol(PROTOCOL, PROTOCOL_PIN, REPO_ROOT)
    expected_protocol = {**scorer, "head_commit": fit_commit}
    index = json.loads(_pinned_bytes(directory / "index.json", index_pin))
    if (
        index["protocol"] != expected_protocol
        or index["daily_reference_sha256"] != REFERENCE_PIN
        or index["registration_sha256"] != REGISTRATION_PIN
        or tuple(index["arms"]) != ARMS
        or set(index["seasons"]) != {str(s) for s in OUTER}
    ):
        raise ValueError("daily forecast index differs from the registered #218 protocol")
    processed = data / "processed"
    plan = read_game_plan(data)
    verified: list[VerifiedSeason] = []
    for season in OUTER:
        view = load_season(
            processed,
            season,
            ROW_SEASONS,
            temp,
            include_stream_revision=True,
            include_game_revision=True,
            include_model_points=False,
        )
        if "model_points" in view.data:
            raise ValueError("outcome column present during forecast verification")
        days = view.data["game_date"].astype("datetime64[D]")
        season_games = [g for g in plan.games if g.season == season]
        n = len(view.data["game_id"])
        poss_pred = np.full((n, len(ARMS)), np.nan)
        shrink_slots = np.zeros((n, 2), dtype=np.int64)
        cold_slots = np.zeros((n, 2), dtype=np.int64)
        seen_poss = np.zeros(n, dtype=bool)
        game_ids: list[NDArray[np.str_]] = []
        game_margins: list[FloatArray] = []
        game_probs: list[FloatArray] = []
        team_margins: list[FloatArray] = []
        minutes_list: list[FloatArray] = []
        opening_ratings: dict[str, tuple[NDArray[np.int64], FloatArray, FloatArray]] = {}
        folder = directory / str(season)
        previous_cutoff: date | None = None
        for entry in index["seasons"][str(season)]:
            cutoff = date.fromisoformat(entry["date"])
            if previous_cutoff is not None and cutoff <= previous_cutoff:
                raise ValueError(f"non-increasing cutoff date {cutoff} in {season}")
            previous_cutoff = cutoff
            files = entry["files"]
            day = np.datetime64(cutoff, "D")
            local = np.flatnonzero(days == day)
            if local.size:
                fname = f"{cutoff}-poss.npz"
                if fname not in files:
                    raise ValueError(f"missing possession forecast for {season}/{cutoff}")
                with np.load(
                    io.BytesIO(_pinned_bytes(folder / fname, files[fname])), allow_pickle=False
                ) as arc:
                    keys = _forecast_keys({k: arc[k] for k in KEYS}, cutoff)
                    if any(not np.array_equal(keys[k], view.data[k][local]) for k in KEYS):
                        raise ValueError(f"possession keys mismatch at {season}/{cutoff}")
                    pred = arc["prediction"]
                    s_slots = arc["shrinkage_slots"]
                    c_slots = arc["cold_slots"]
                    if (
                        pred.shape != (local.size, len(ARMS))
                        or not np.isfinite(pred).all()
                        or s_slots.shape != (local.size, 2)
                        or c_slots.shape != (local.size, 2)
                        or np.any(s_slots < 0)
                        or np.any(c_slots < 0)
                    ):
                        raise ValueError(f"invalid possession predictions at {season}/{cutoff}")
                    poss_pred[local] = pred
                    shrink_slots[local] = s_slots
                    cold_slots[local] = c_slots
                    seen_poss[local] = True
            day_games = [g for g in season_games if g.day == cutoff]
            if day_games:
                fname = f"{cutoff}-games.npz"
                if fname not in files:
                    raise ValueError(f"missing game forecast for {season}/{cutoff}")
                with np.load(
                    io.BytesIO(_pinned_bytes(folder / fname, files[fname])), allow_pickle=False
                ) as arc:
                    expected_gids = np.array([g.game_id for g in day_games], dtype=str)
                    margin = arc["margin"]
                    prob = arc["probability"]
                    t_margin = arc["team_margin"]
                    mins = arc["minutes"]
                    if (
                        not np.array_equal(arc["game"].astype(str), expected_gids)
                        or margin.shape != (len(day_games), len(ARMS))
                        or prob.shape != (len(day_games), len(ARMS))
                        or t_margin.shape != (len(day_games),)
                        or mins.shape != (len(day_games), 4)
                        or not np.isfinite(margin).all()
                        or not np.isfinite(prob).all()
                        or not np.isfinite(t_margin).all()
                        or not np.isfinite(mins).all()
                    ):
                        raise ValueError(f"invalid game forecasts at {season}/{cutoff}")
                    game_ids.append(expected_gids)
                    game_margins.append(margin)
                    game_probs.append(prob)
                    team_margins.append(t_margin)
                    minutes_list.append(mins)
            if "opening-ratings.npz" in files:
                if cutoff != date(season, 10, 1):
                    raise ValueError(f"opening-ratings.npz attached to non-opening date {cutoff}")
                with np.load(
                    io.BytesIO(
                        _pinned_bytes(folder / "opening-ratings.npz", files["opening-ratings.npz"])
                    ),
                    allow_pickle=False,
                ) as arc:
                    for arm in ARMS:
                        ids = arc[f"{arm}_id"]
                        rating = arc[f"{arm}_rating"]
                        cold = arc[f"{arm}_cold"]
                        if (
                            ids.ndim != 1
                            or not np.all(np.diff(ids) > 0)
                            or rating.shape != (ids.size, 2)
                            or cold.shape != (2,)
                            or not np.isfinite(rating).all()
                            or not np.isfinite(cold).all()
                        ):
                            raise ValueError(f"invalid opening ratings for {season}/{arm}")
                        opening_ratings[arm] = (ids, rating, cold)
        expected_season_gids = np.array([g.game_id for g in season_games], dtype=str)
        actual_season_gids = np.concatenate(game_ids) if game_ids else np.array([], dtype=str)
        if (
            not seen_poss.all()
            or len(opening_ratings) != len(ARMS)
            or not np.array_equal(actual_season_gids, expected_season_gids)
        ):
            raise ValueError(f"{season} forecast archive is incomplete")
        verified.append(
            VerifiedSeason(
                season=season,
                view=view,
                poss_pred=poss_pred,
                shrinkage_slots=shrink_slots,
                cold_slots=cold_slots,
                game_ids=actual_season_gids,
                game_margin=np.vstack(game_margins),
                game_prob=np.vstack(game_probs),
                team_margin=np.concatenate(team_margins),
                minutes=np.vstack(minutes_list),
                opening_ratings=opening_ratings,
            )
        )
    return index, verified, scorer


def _verified_outer_log_folders(data: Path) -> dict[int, Path]:
    registration = read_json(checked_file(REGISTRATION, REGISTRATION_PIN))
    folders: dict[int, Path] = {}
    for season in OUTER:
        pin = registration["box"][str(season)]
        folder = data / "raw" / SEASON_PINS[season].label / pin["snapshot"]
        manifest = read_json(checked_file(folder / "snapshot.json", pin["snapshot_sha256"]))
        if manifest["season_start_year"] != season:
            raise ValueError("box snapshot season differs from #218 outer season")
        assets = {row["name"]: row["sha256"] for row in manifest["artifacts"]}
        checked_file(folder / TEAM_LOG, assets[TEAM_LOG])
        folders[season] = folder
    return folders


def score_daily(data: Path, directory: Path, index_pin: str, fit_commit: str, output: Path) -> str:
    """Verify frozen #218 forecasts, then independently score possessions, games and K0 players."""
    if output.exists():
        raise FileExistsError(output)
    started = perf_counter()
    with TemporaryDirectory(prefix="bil-issue-218-score-") as temp:
        index, seasons, scorer = verified_daily(data, directory, index_pin, fit_commit, Path(temp))
        plan = read_game_plan(data)
        team_sigma = float(plan.calibration["team_rating"]["sigma"])
        # Official game outcomes loaded only after all forecast receipts are verified.
        log_folders = _verified_outer_log_folders(data)
        official_games: dict[str, Game] = {}
        for year in OUTER:
            year_games, _ = team_games(log_folders[year], year)
            for game in year_games:
                official_games[game.game_id] = game
        reg_y, reg_pred, reg_gid, reg_date, reg_shrink, reg_cold = [], [], [], [], [], []
        po_y, po_pred, po_gid, po_date = [], [], [], []
        poss_reg_by_season: dict[str, Any] = {}
        poss_po_by_season: dict[str, Any] = {}
        shrink_treated_by_season: dict[str, Any] = {}
        cold_treated_by_season: dict[str, Any] = {}
        cold_neg_gap = 0.0

        g_reg_m, g_reg_pm, g_reg_pp, g_reg_tm, g_reg_id, g_reg_dt, g_reg_min = (
            [],
            [],
            [],
            [],
            [],
            [],
            [],
        )
        g_po_m, g_po_pm, g_po_pp, g_po_tm, g_po_id, g_po_dt, g_po_min = [], [], [], [], [], [], []
        games_reg_by_season: dict[str, Any] = {}

        k0_ids_all: list[NDArray[np.int64]] = []
        k0_raw_all: dict[str, list[FloatArray]] = {arm: [] for arm in ARMS}
        k0_cen_all: dict[str, list[FloatArray]] = {arm: [] for arm in ARMS}
        k0_by_season: dict[str, Any] = {}
        outcome_digests: dict[str, str] = {}

        for vs in seasons:
            label, row_set = vs.view.pin.label, vs.view.pin.row_set
            row_path = data / "processed" / label / row_set / "model_row.parquet"
            opening = date(vs.season, 10, 1)
            is_reg = vs.view.data["season_type"] == "regular"
            is_po = vs.view.data["season_type"] == "playoffs"
            if not bool(np.all(is_reg | is_po)):
                raise ValueError(f"season {vs.season} has unexpected season_type rows")
            points = np.empty(len(vs.view.data["game_id"]), dtype=np.float64)
            digest = ""
            for role, mask in (("regular", is_reg), ("playoffs", is_po)):
                if mask.any():
                    pts, role_digest = _scored_points(
                        row_path, _subset(vs.view, mask), opening, None, role
                    )
                    points[mask] = pts
                    digest = role_digest
            outcome_digests[str(vs.season)] = digest

            gids = vs.view.data["game_id"].astype(str)
            gdates = vs.view.data["game_date"]

            untouched = vs.cold_slots.sum(axis=1) == 0
            if untouched.any():
                cold_neg_gap = max(
                    cold_neg_gap,
                    float(np.max(np.abs(vs.poss_pred[untouched, 0] - vs.poss_pred[untouched, 2]))),
                )

            poss_reg_by_season[str(vs.season)] = _score_possessions_slice(
                points[is_reg], vs.poss_pred[is_reg], gids[is_reg], gdates[is_reg]
            )
            poss_po_by_season[str(vs.season)] = _score_possessions_slice(
                points[is_po], vs.poss_pred[is_po], gids[is_po], gdates[is_po]
            )
            st_mask = is_reg & (vs.shrinkage_slots.sum(axis=1) > 0)
            ct_mask = is_reg & (vs.cold_slots.sum(axis=1) > 0)
            shrink_treated_by_season[str(vs.season)] = _score_possessions_slice(
                points[st_mask], vs.poss_pred[st_mask], gids[st_mask], gdates[st_mask]
            )
            cold_treated_by_season[str(vs.season)] = _score_possessions_slice(
                points[ct_mask], vs.poss_pred[ct_mask], gids[ct_mask], gdates[ct_mask]
            )

            reg_y.append(points[is_reg])
            reg_pred.append(vs.poss_pred[is_reg])
            reg_gid.append(gids[is_reg])
            reg_date.append(gdates[is_reg])
            reg_shrink.append(vs.shrinkage_slots[is_reg])
            reg_cold.append(vs.cold_slots[is_reg])
            po_y.append(points[is_po])
            po_pred.append(vs.poss_pred[is_po])
            po_gid.append(gids[is_po])
            po_date.append(gdates[is_po])

            # Team games
            matched_games = [official_games[gid] for gid in vs.game_ids]
            if any(g.margin is None for g in matched_games):
                raise ValueError(f"season {vs.season} has unflagged game margin")
            margins = np.asarray(
                [float(g.margin) for g in matched_games if g.margin is not None], dtype=np.float64
            )
            playoff_flag = np.asarray([g.playoff for g in matched_games], dtype=np.bool_)
            gd = np.asarray([np.datetime64(g.day.isoformat(), "D") for g in matched_games])
            gr = np.logical_not(playoff_flag)
            games_reg_by_season[str(vs.season)] = _score_games_slice(
                margins[gr],
                vs.game_margin[gr],
                vs.game_prob[gr],
                vs.team_margin[gr],
                team_sigma,
                vs.game_ids[gr],
                gd[gr],
                vs.minutes[gr],
            )
            g_reg_m.append(margins[gr])
            g_reg_pm.append(vs.game_margin[gr])
            g_reg_pp.append(vs.game_prob[gr])
            g_reg_tm.append(vs.team_margin[gr])
            g_reg_id.append(vs.game_ids[gr])
            g_reg_dt.append(gd[gr])
            g_reg_min.append(vs.minutes[gr])
            g_po_m.append(margins[playoff_flag])
            g_po_pm.append(vs.game_margin[playoff_flag])
            g_po_pp.append(vs.game_prob[playoff_flag])
            g_po_tm.append(vs.team_margin[playoff_flag])
            g_po_id.append(vs.game_ids[playoff_flag])
            g_po_dt.append(gd[playoff_flag])
            g_po_min.append(vs.minutes[playoff_flag])

            # K0 opening target (regular + playoffs, home_score_time + season_type, 2000/4000)
            rows = assemble(
                [replace(vs.view, data={**vs.view.data, "model_points": np.zeros(points.size)})]
            )
            design = build_matrix(rows.offense, rows.defense)
            unpenalized = np.column_stack((rows.context, is_po.astype(np.float64)))
            k0, _ = fit_joint(
                design,
                np.arange(points.size, dtype=np.int64),
                points,
                np.ones(points.size),
                unpenalized,
                2000,
                4000,
            )
            if not k0.info["converged"]:
                raise RuntimeError(f"K0 fit failed to converge for {vs.season}")
            exposure = np.asarray(design.on_court.sum(axis=0)).reshape((2, -1)).T
            raw_eff = k0.effects.reshape((2, -1)).T
            # Preserve #28 target-season role-exposure centering (players active on both sides)
            active = (exposure > 0).all(axis=1)
            centered_target = np.column_stack(
                [
                    raw_eff[:, role]
                    - np.average(raw_eff[active, role], weights=exposure[active, role])
                    for role in (0, 1)
                ]
            )
            eligible = (exposure >= MIN_K0_POSSESSIONS).all(axis=1)
            cohort = np.asarray(design.player_ids, dtype=np.int64)[eligible]
            target = centered_target[eligible]
            target_path = output.parent / f"k0-target-{vs.season}.npz"
            output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            np.savez_compressed(
                target_path,
                player_id=cohort,
                target=target,
                exposure=exposure[eligible],
            )
            target_sha = sha256_file(target_path)
            season_raw = {
                arm: _with_total(_lookup_ratings(vs.opening_ratings[arm], cohort) - target)
                for arm in ARMS
            }
            season_cen = {
                arm: _with_total(
                    (_lookup_ratings(vs.opening_ratings[arm], cohort) - target)
                    - (_lookup_ratings(vs.opening_ratings[arm], cohort) - target).mean(axis=0)
                )
                for arm in ARMS
            }
            k0_by_season[str(vs.season)] = {
                **_summarize_k0(cohort, season_raw, season_cen),
                "possessions": int(points.size),
                "target_artifact": target_path.name,
                "target_sha256": target_sha,
                "solver": k0.info,
            }
            k0_ids_all.append(cohort)
            for arm in ARMS:
                k0_raw_all[arm].append(season_raw[arm])
                k0_cen_all[arm].append(season_cen[arm])

        reg_y_cat = np.concatenate(reg_y)
        reg_pred_cat = np.vstack(reg_pred)
        reg_gid_cat = np.concatenate(reg_gid)
        reg_date_cat = np.concatenate(reg_date)
        reg_shrink_cat = np.vstack(reg_shrink)
        reg_cold_cat = np.vstack(reg_cold)

        poss_reg_pooled = _score_possessions_slice(
            reg_y_cat, reg_pred_cat, reg_gid_cat, reg_date_cat
        )
        poss_po_pooled = _score_possessions_slice(
            np.concatenate(po_y),
            np.vstack(po_pred),
            np.concatenate(po_gid),
            np.concatenate(po_date),
        )
        st_all = reg_shrink_cat.sum(axis=1) > 0
        ct_all = reg_cold_cat.sum(axis=1) > 0
        shrink_treated_pooled = _score_possessions_slice(
            reg_y_cat[st_all], reg_pred_cat[st_all], reg_gid_cat[st_all], reg_date_cat[st_all]
        )
        cold_treated_pooled = _score_possessions_slice(
            reg_y_cat[ct_all], reg_pred_cat[ct_all], reg_gid_cat[ct_all], reg_date_cat[ct_all]
        )
        games_reg_pooled = _score_games_slice(
            np.concatenate(g_reg_m),
            np.vstack(g_reg_pm),
            np.vstack(g_reg_pp),
            np.concatenate(g_reg_tm),
            team_sigma,
            np.concatenate(g_reg_id),
            np.concatenate(g_reg_dt),
            np.vstack(g_reg_min),
        )
        games_po_pooled = _score_games_slice(
            np.concatenate(g_po_m),
            np.vstack(g_po_pm),
            np.vstack(g_po_pp),
            np.concatenate(g_po_tm),
            team_sigma,
            np.concatenate(g_po_id),
            np.concatenate(g_po_dt),
            np.vstack(g_po_min),
        )
        k0_pooled = _summarize_k0(
            np.concatenate(k0_ids_all),
            {arm: np.vstack(k0_raw_all[arm]) for arm in ARMS},
            {arm: np.vstack(k0_cen_all[arm]) for arm in ARMS},
        )
        verdicts = decide(
            poss_reg_pooled,
            poss_reg_by_season,
            cold_treated_pooled,
            cold_treated_by_season,
            games_reg_pooled,
        )
        write_json(
            output,
            {
                "scorer_protocol": scorer,
                "fit_index_sha256": index_pin,
                "fit_commit": fit_commit,
                "outcome_digests": outcome_digests,
                "cold_negative_control_max_abs_gap": cold_neg_gap,
                "reference_gaps": index["reference_gaps"],
                "possessions": {
                    "regular_pooled": poss_reg_pooled,
                    "regular_by_season": poss_reg_by_season,
                    "playoffs_pooled": poss_po_pooled,
                    "playoffs_by_season": poss_po_by_season,
                    "shrinkage_treated_regular_pooled": shrink_treated_pooled,
                    "shrinkage_treated_regular_by_season": shrink_treated_by_season,
                    "cold_treated_regular_pooled": cold_treated_pooled,
                    "cold_treated_regular_by_season": cold_treated_by_season,
                },
                "games": {
                    "regular_pooled": games_reg_pooled,
                    "regular_by_season": games_reg_by_season,
                    "playoffs_pooled": games_po_pooled,
                },
                "k0_players": {
                    "pooled": k0_pooled,
                    "by_season": k0_by_season,
                },
                "verdicts": verdicts,
                "seconds": perf_counter() - started,
            },
        )
        output.chmod(0o600)
    return sha256_file(output)
