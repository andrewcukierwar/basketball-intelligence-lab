"""Reference career-exposure blend experiment for DARKO #308."""

from __future__ import annotations

import argparse
import csv
import gzip
import json
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.models.darko.aging import load_birthdates
from bil.models.darko.career_history import load_warmup
from bil.models.darko.dpm import (
    DPMSnapshot,
    FloatArray,
    KalmanSkillTracker,
    build_box_dpm_features,
    fit_box_dpm,
    fit_dpm_as_of,
    predict_box_dpm,
    predict_dpm_possessions,
)
from bil.models.darko.validation import (
    AGE_PARQUET,
    SKILLS_BENCH,
    TARGETS_CSV,
    _assemble_box_dataset,
    _build_season_end_snapshots,
    _dpm_to_team_snapshot,
    _load_all_logs_and_games,
    _load_contiguous_targets,
    _load_kalman_params,
)
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.rapm.expanded_inputs import load_inputs
from bil.models.rapm.multiseason import (
    SEASON_PINS,
    TEMPORAL_BY_NAME,
    Analysis,
    Scenario,
    assemble,
    build_matrix,
    load_season,
    paired_delta,
    week_clusters,
)
from bil.models.refresh_cadence import latest
from bil.models.team_outcomes import (
    BoxIndex,
    Snapshot,
    metrics,
    normal_cdf,
    paired,
    project_minutes,
    team_net,
)

IntArray = NDArray[np.int64]
BLEND_SCALE = np.array([10_000.0, 6_000.0])


@dataclass(frozen=True)
class ReferenceBlend:
    box: FloatArray
    on_off: FloatArray
    combined: FloatArray
    on_off_share: FloatArray


def blend_components(box: FloatArray, on_off: FloatArray, career: FloatArray) -> ReferenceBlend:
    """Exposure-center each side and preserve the centered box prior at zero possessions."""
    if box.shape != on_off.shape or box.shape != (career.size, 2):
        raise ValueError("component arrays must be player by offense/defense")
    if np.any(career < 0) or not all(np.isfinite(x).all() for x in (box, on_off, career)):
        raise ValueError("blend inputs must be finite with nonnegative career exposure")
    share = career[:, None] / (career[:, None] + BLEND_SCALE)
    if not career.any():
        return ReferenceBlend(box.copy(), on_off.copy(), box.copy(), share)
    box = box - np.average(box, axis=0, weights=career)
    on_off = on_off - np.average(on_off, axis=0, weights=career)
    combined = box + share * (on_off - box)
    # Put all three published components on the combined rating's league baseline. A common
    # translation preserves the exact blend identity, including for the cold prior.
    center = np.average(combined, axis=0, weights=career)
    return ReferenceBlend(box - center, on_off - center, combined - center, share)


def _reference_as_of(
    analysis: Analysis,
    snap: DPMSnapshot,
    box: FloatArray,
    box_var: FloatArray,
    cold_total: float,
    scored: IntArray,
    archived_career: FloatArray,
) -> tuple[FloatArray, Snapshot, dict[str, Any]]:
    design, rows = analysis.design, analysis.rows
    m = design.size
    temporal = TEMPORAL_BY_NAME[snap.temporal_name]
    index, weights = analysis.window(snap.cutoff, temporal)
    offset = rows.context[index] @ snap.gamma
    fit = analysis.fit(snap.cutoff, temporal, snap.offense_ridge, snap.defense_ridge, offset=offset)
    # Gold rows are in chronological order. Career exposure uses every admitted prior row,
    # even when the time-decayed fit discards a row outside its estimation window.
    prior = np.flatnonzero((rows.day < snap.cutoff.toordinal()) & analysis.scenario.available)
    counts = np.asarray(design.on_court[prior].sum(axis=0)).ravel()
    career = (counts[:m] + counts[m:]) / 2 + archived_career
    on_off = fit.effects.reshape(2, m).T
    blend = blend_components(box, on_off, career)
    effects = blend.combined.T.ravel()
    offset = rows.context[index] @ snap.gamma + design.players[index] @ effects
    intercept = float(np.average(rows.y[index] - offset, weights=weights))
    pred: FloatArray = (
        intercept + rows.context[scored] @ snap.gamma + design.players[scored] @ effects
    )

    # Working diagonal predictive variance. Cross-player and box/on-off covariance are omitted.
    off_resid = rows.y[index] - rows.context[index] @ snap.gamma - fit.intercept
    off_resid -= design.players[index] @ fit.effects
    noise = float(np.average(off_resid**2, weights=weights))
    effective = np.asarray(weights @ design.on_court[index]).reshape(2, m).T
    on_var = noise / (effective + np.array([snap.offense_ridge, snap.defense_ridge]))
    variance = (1 - blend.on_off_share) ** 2 * box_var + blend.on_off_share**2 * on_var
    z = (rows.y[scored] - pred) / np.sqrt(noise + design.on_court[scored] @ variance.T.ravel())
    future_counts = np.asarray(design.on_court[scored].sum(axis=0)).reshape(2, m).mean(axis=0)
    avg_career = np.asarray(design.on_court[scored] @ np.tile(career, 2)) / 10
    known = np.isin(design.player_ids, snap.player_ids)
    center = float((box[0] - blend.box[0]).sum())
    ratings = Snapshot(
        snap.cutoff,
        {
            p: float(v)
            for p, v, keep in zip(design.player_ids, blend.combined.sum(axis=1), known, strict=True)
            if keep
        },
        cold_total - center,
        "darko_reference_blend",
    )
    # Future possession evidence by player, pooling the two sides without interpreting the
    # lineup residual as the player's own rating error.
    future_design = design.on_court[scored]
    player_z2 = np.asarray(future_design.T @ (z**2)).reshape(2, m).mean(axis=0)
    diagnostics = {
        "player_z2": player_z2,
        "career": career,
        "future_counts": future_counts,
        "known": known,
        "avg_career": avg_career,
        "z": z,
        "components": blend,
    }
    return pred, ratings, diagnostics


def run(
    raw: Path, processed: Path, output: Path, ratings_path: Path | None = None
) -> dict[str, Any]:
    """Replay weekly cutoffs with matched 2023–25 regular-season possession and game arms."""

    def pin(path: Path) -> Path:
        return processed / path.relative_to("data/processed")

    archived = json.loads((processed / "darko/m9_dpm_validation_v2.json").read_text())
    selection = archived["dev_selection"]
    temporal = TEMPORAL_BY_NAME[selection["oncourt_and_calibration"]["selected_temporal"]]
    penalties = selection["oncourt_and_calibration"]["selected_penalties"]
    calibration = selection["oncourt_and_calibration"]["daily_calibration"]
    params = _load_kalman_params(pin(SKILLS_BENCH))
    birthdates = load_birthdates(pin(AGE_PARQUET))
    logs, games = _load_all_logs_and_games(raw, parse_config(ADDENDUM.read_text()))
    apps = [a for season in sorted(logs) for a in logs[season]]
    box_index = BoxIndex.build(logs)
    train_seasons = tuple(range(2018, 2023))
    snapshots = _build_season_end_snapshots(logs, params, birthdates, train_seasons)
    train_end = snapshots[2022].cutoff
    target = _load_contiguous_targets(pin(TARGETS_CSV))[f"contiguous@{train_end}"]
    tr = _assemble_box_dataset(target, train_seasons, snapshots, params, birthdates)
    box_fit = fit_box_dpm(
        tr[0],
        tr[2],
        tr[3],
        tr[4],
        tr[5],
        train_cutoff=date(2023, 7, 1),
        model_kind=selection["box_dpm"]["selected_kind"],
        **selection["box_dpm"]["selected_hyperparams"],
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    seasons = tuple(SEASON_PINS)
    with TemporaryDirectory(prefix=".blend-", dir=output.parent) as tmp:
        temp = Path(tmp)
        rows = assemble([load_season(processed, s, seasons, temp) for s in seasons])
        registration = Path("docs/research/expanded-rapm-cohort-v1.json")
        expanded = load_inputs(
            processed.parent, registration, "conditional_16", temp, closes_season=2016
        )
        historical: Counter[int] = Counter()
        historical_rows = 0
        for season_load in expanded:
            historical_rows += int(len(season_load.data["game_id"]))
            for key in ("o1", "o2", "o3", "o4", "o5", "d1", "d2", "d3", "d4", "d5"):
                ids, counts = np.unique(season_load.data[key].astype(np.int64), return_counts=True)
                historical.update(dict(zip(ids.tolist(), counts.tolist(), strict=True)))
        del expanded

    design = build_matrix(rows.offense, rows.defense)
    archived_career = np.array([historical[p] for p in design.player_ids], dtype=np.float64) / 2
    analysis = Analysis(rows, design, Scenario("gold", np.ones(len(rows), dtype=bool)), [], [])
    tracker = KalmanSkillTracker(apps, params, birthdates)
    arms = ("box", "prior_centered", "reference")
    scored_games = [
        g for g in games if g.season in (2023, 2024) and not g.playoff and g.home and g.away
    ]
    day0 = min(g.day for g in scored_games)

    def bucket(day: date) -> date:
        return day0 + timedelta(days=7 * ((day - day0).days // 7))

    cutoffs = sorted({bucket(g.day) for g in scored_games})
    poss: dict[str, list[FloatArray]] = {arm: [] for arm in arms}
    game_pred: dict[str, list[float]] = {arm: [] for arm in arms}
    maps: dict[date, dict[str, Snapshot]] = {}
    used = []
    z_scores = []
    historical_lineup_exposure = []
    no_future_counts = []
    player_exposure = []
    early_box = {a.player_id for a in load_warmup(raw)}
    truncated_indices = np.array([str(pid) in early_box for pid in design.player_ids])
    last_components = {}
    rating_rows: list[tuple[Any, ...]] = []
    for cutoff in cutoffs:
        print(cutoff, flush=True)
        scored = np.flatnonzero(
            (rows.day >= cutoff.toordinal())
            & (rows.day < (cutoff + timedelta(days=7)).toordinal())
            & np.isin(rows.season, (2023, 2024))
            & ~rows.playoff
        )
        if not scored.size:
            continue
        skills = tracker.advance_to(cutoff)
        current = fit_dpm_as_of(
            analysis,
            cutoff=cutoff,
            skill_snapshot=skills,
            box_fit=box_fit,
            kalman_params=params,
            birthdates=birthdates,
            temporal=temporal,
            **penalties,
        )
        known = set(current.player_ids)
        x, ratio = build_box_dpm_features(
            skills,
            [str(p) if p in known else "__cold__" for p in design.player_ids],
            params,
            birthdates,
        )
        bo, bd, vo, vd = predict_box_dpm(box_fit, x, ratio)
        box_team = _dpm_to_team_snapshot(
            current, skills, box_fit, params, birthdates, box_only=True
        )
        ref_pred, ref_team, diag = _reference_as_of(
            analysis,
            current,
            np.column_stack((bo, bd)),
            np.column_stack((vo, vd)),
            box_team.cold,
            scored,
            archived_career,
        )
        analysis._windows.clear()
        maps[cutoff] = {
            "box": box_team,
            "prior_centered": _dpm_to_team_snapshot(current, skills, box_fit, params, birthdates),
            "reference": ref_team,
        }
        used.append(scored)
        poss["box"].append(predict_dpm_possessions(analysis, current, scored, box_only=True))
        poss["prior_centered"].append(predict_dpm_possessions(analysis, current, scored))
        poss["reference"].append(ref_pred)
        z_scores.append(diag["z"])
        historical_lineup_exposure.append(diag["avg_career"])
        no_future_counts.append(int(np.count_nonzero(diag["known"] & (diag["future_counts"] == 0))))
        known = diag["known"]
        player_exposure.append(
            np.column_stack(
                (
                    diag["career"][known],
                    diag["future_counts"][known],
                    diag["player_z2"][known],
                )
            )
        )
        blend = diag["components"]
        last_components = {
            str(p): {
                "career_audited_possessions": int(diag["career"][i]),
                "audit_possessions_before_2018": int(archived_career[i]),
                "known_box_play_before_possession_panel": bool(truncated_indices[i]),
                "box": blend.box[i].tolist(),
                "box_total": float(blend.box[i].sum()),
                "on_off": blend.on_off[i].tolist(),
                "on_off_total": float(blend.on_off[i].sum()),
                "combined": blend.combined[i].tolist(),
                "total": float(blend.combined[i].sum()),
            }
            for i, p in enumerate(design.player_ids)
            if diag["known"][i]
        }

        if ratings_path is not None:
            rating_rows.extend(
                (
                    cutoff.isoformat(),
                    p,
                    diag["career"][i],
                    archived_career[i],
                    bool(truncated_indices[i]),
                    *blend.box[i],
                    float(blend.box[i].sum()),
                    *blend.on_off[i],
                    float(blend.on_off[i].sum()),
                    *blend.combined[i],
                    float(blend.combined[i].sum()),
                )
                for i, p in enumerate(design.player_ids)
                if diag["known"][i]
            )

    if ratings_path is not None:
        with gzip.open(ratings_path, "wt", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                (
                    "as_of",
                    "player_id",
                    "audited_career_possessions",
                    "audit_possessions_before_2018",
                    "known_pre_2018_box",
                    "box_offense",
                    "box_defense",
                    "box_total",
                    "on_off_offense",
                    "on_off_defense",
                    "on_off_total",
                    "combined_offense",
                    "combined_defense",
                    "combined_total",
                )
            )
            writer.writerows(rating_rows)
    days = sorted(maps)
    margin = np.array([g.margin for g in scored_games], dtype=np.float64)
    weeks = week_clusters(np.array([g.day.toordinal() for g in scored_games]))
    from bil.models.refresh_cadence import _published_games

    pace = float(_published_games(processed)[0]["pace"])
    for game in scored_games:
        assert game.home is not None and game.away is not None
        home = project_minutes(box_index, game.season, game.home, game.day)
        away = project_minutes(box_index, game.season, game.away, game.day)
        for arm, snap in maps[latest(days, game.day)].items():
            h, _ = team_net(home.minutes, snap)
            a, _ = team_net(away.minutes, snap)
            game_pred[arm].append((h - a) * pace / 100)
    calibrated = {}
    for arm in arms:
        point = calibration["a"] + calibration["b"] * np.asarray(game_pred[arm])
        calibrated[arm] = (point, normal_cdf(point / calibration["sigma"]))
    scored = np.concatenate(used)
    actual = rows.y[scored]
    pred = {arm: np.concatenate(values) for arm, values in poss.items()}
    z, exposure = np.concatenate(z_scores), np.concatenate(historical_lineup_exposure)
    uncertainty = {}
    for low, high in ((0, 6000), (6000, 10000), (10000, np.inf)):
        keep = (exposure >= low) & (exposure < high)
        uncertainty[str(low)] = {
            "possessions": int(keep.sum()),
            "z_rms": float(np.sqrt(np.mean(z[keep] ** 2))) if keep.any() else None,
            "coverage_95": float(np.mean(np.abs(z[keep]) <= 1.96)) if keep.any() else None,
        }
    player_panel = np.vstack(player_exposure)
    future_diagnostics = {}
    for low, high in ((0, 1), (1, 100), (100, 300), (300, np.inf)):
        exposure_band = (player_panel[:, 1] >= low) & (player_panel[:, 1] < high)
        for c_low, c_high in ((0, 6000), (6000, 10000), (10000, np.inf)):
            take = exposure_band & (player_panel[:, 0] >= c_low) & (player_panel[:, 0] < c_high)
            n = float(player_panel[take, 1].sum())
            future_diagnostics[f"future_{low}_career_{c_low}"] = {
                "player_weeks": int(take.sum()),
                "future_oncourt_rows": int(n),
                "lineup_z_rms": float(np.sqrt(player_panel[take, 2].sum() / n)) if n else None,
            }
    rated = [p for p in last_components.values() if p["career_audited_possessions"] > 0]
    last_box = np.array([p["box"] for p in rated])
    last_on = np.array([p["on_off"] for p in rated])
    agreement = {
        "offense": float(np.corrcoef(last_box[:, 0], last_on[:, 0])[0, 1]),
        "defense": float(np.corrcoef(last_box[:, 1], last_on[:, 1])[0, 1]),
        "total": float(np.corrcoef(last_box.sum(axis=1), last_on.sum(axis=1))[0, 1]),
    }
    result = {
        "protocol": "Weekly #305 Gold replay with earlier #168/#171 audited career exposure",
        "possessions": len(scored),
        "team_games": len(margin),
        "cutoffs": len(days),
        "historical_exposure_rows_before_2018": historical_rows,
        "possession_mse": {arm: float(np.mean((p - actual) ** 2)) for arm, p in pred.items()},
        "possession_delta": {
            arm: paired_delta(actual, pred["reference"], pred[arm], {"game": rows.game[scored]})
            for arm in ("box", "prior_centered")
        },
        "team_metrics": {arm: metrics(margin, *values) for arm, values in calibrated.items()},
        "team_delta": {
            arm: paired(
                margin,
                calibrated["reference"],
                calibrated[arm],
                {"game": np.arange(len(margin)), "week": weeks},
            )
            for arm in ("box", "prior_centered")
        },
        "lineup_uncertainty_by_mean_career_possessions": uncertainty,
        "known_player_weeks_with_no_future_possessions": sum(no_future_counts),
        "player_week_future_evidence": future_diagnostics,
        "last_snapshot_box_on_off_agreement": agreement,
        "last_snapshot_players_known_pre_2018": sum(
            p["known_box_play_before_possession_panel"] for p in rated
        ),
        "last_snapshot": {"as_of": str(days[-1]), "players": last_components},
    }
    output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--ratings", type=Path)
    args = parser.parse_args()
    run(args.raw, args.processed, args.output, args.ratings)
