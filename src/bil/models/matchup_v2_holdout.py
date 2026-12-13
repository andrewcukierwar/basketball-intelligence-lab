"""Preregistered holdout replay for #486/#630 on the extended v3 anchor.

Runs the frozen protocol in ``docs/research/m12-486-holdout-preregistration.md``
once over folds 2023-2024: arms shooting_conversion/playmaking/full (box-only
is the reference), court MSE deltas with game-clustered intervals, opening K0
RMSE deltas (chronological head) overall and by minutes slice with
player-clustered intervals, and the four frozen gates applied mechanically.
The 2019-2022 retrospective path in ``matchup_v2_validate`` is untouched.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from threadpoolctl import threadpool_limits  # type: ignore[import-untyped]

from bil.data.mirror_capture import sha256_path
from bil.models.matchup_v2 import ARMS, correction_model, opening_correction
from bil.models.matchup_v2_anchor_ext import (
    EXTENDED_SEASONS,
    PREREGISTRATION,
    checked_logs_ext,
    load_ext,
    load_ext_labels,
    origin_cutoff,
)
from bil.models.matchup_v2_validate import (
    _asof,
    box_prediction,
    completed_k0_targets,
    score_opening,
)
from bil.models.rapm.multiseason import REPO_ROOT, paired_delta
from bil.models.spm import completed_history, feature_matrix
from bil.models.spm_build import load_labels

HOLDOUT_ARMS: dict[str, list[str]] = {
    name: ARMS[name] for name in ("shooting_conversion", "playmaking", "full")
}
HOLDOUT_SEASONS: tuple[int, ...] = (2023, 2024)
HISTORY_SEASONS: tuple[int, ...] = (2019, 2020, 2021, 2022)
UNDER15_GUARDRAIL = 0.05


def prior_panels(
    history: Mapping[int, pd.DataFrame], calendar: Mapping[int, tuple[date, date]], cutoff: date
) -> tuple[list[int], list[pd.DataFrame]]:
    """Completed prior opening panels (seasons closing before ``cutoff``), in season order."""
    years = sorted(year for year in history if calendar[year][1] < cutoff)
    return years, [history[year] for year in years]


def gate_decision(
    *,
    court_regular: Mapping[str, Any],
    court_playoff: Mapping[str, Any],
    k0_overall: Mapping[str, Any],
    k0_under15: Mapping[str, Any],
) -> dict[str, Any]:
    """The four frozen preregistration gates for one arm (chronological K0 head)."""
    gates = {
        "court_regular_below_zero": bool(court_regular["ci95_game"][1] < 0),
        "court_playoff_below_zero": bool(court_playoff["ci95_game"][1] < 0),
        "k0_overall_below_zero": bool(k0_overall["ci95"][1] < 0),
        "k0_under15_upper_within_guardrail": bool(k0_under15["ci95"][1] <= UNDER15_GUARDRAIL),
    }
    return {**gates, "verdict": "supported" if all(gates.values()) else "not_supported"}


def _court_scores(court: pd.DataFrame, arms: Mapping[str, Sequence[str]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, selection in (("regular", ~court.playoff), ("playoffs", court.playoff)):
        rows = court[selection]
        out[key] = {
            "n": int(len(rows)),
            "base_mse": float(((rows.box - rows.actual) ** 2).mean()) if len(rows) else None,
            **{
                a: paired_delta(
                    rows.actual.to_numpy(),
                    rows[a].to_numpy(),
                    rows.box.to_numpy(),
                    {"game": rows.game_id.to_numpy()},
                )
                for a in arms
            },
        }
    return out


def run_holdout(
    data: Path,
    matchup: Path,
    anchor: Path,
    *,
    arms: Mapping[str, Sequence[str]] = HOLDOUT_ARMS,
    seasons: Sequence[int] = HOLDOUT_SEASONS,
    league_pseudo: float = 50.0,
    history_seasons: Sequence[int] = HISTORY_SEASONS,
) -> dict[str, Any]:
    """Single preregistered replay; caller owns the no-overwrite output policy."""
    started = time.perf_counter()
    processed = data / "processed"
    index = json.loads((anchor / "index.json").read_bytes())
    calendar = {
        int(year): (date.fromisoformat(pair[0]), date.fromisoformat(pair[1]))
        for year, pair in index["calendar"].items()
    }
    records = {
        **index["extended_origins"],
        **json.loads((anchor / "ext_targets.json").read_bytes())["origins"],
    }
    train28 = load_labels(processed / "rapm_targets/issue-28-v1/targets.csv", evaluation=False)
    train_ext = load_ext_labels(anchor / "ext_training_labels.csv", evaluation=False)
    test_labels = load_ext_labels(anchor / "ext_evaluation_labels.csv", evaluation=True)
    files = {
        entry["season"]: entry for entry in json.loads((matchup / "manifest.json").read_bytes())
    }
    tracking: dict[int, pd.DataFrame] = {}
    for year, item in sorted(files.items()):
        if year > max(EXTENDED_SEASONS):
            continue
        path = matchup / f"{year}.parquet"
        if sha256_path(path) != item["output_sha256"]:
            raise ValueError(f"{year}: feature pin differs")
        loaded = duckdb.read_parquet(str(path)).df()
        loaded["game_date"] = pd.to_datetime(loaded["game_date"])
        tracking[year] = loaded
        threes = tracking[year]
        if not (
            threes["three_fga"].fillna(-1).eq(threes["expected_three_attempts"].fillna(-1)).all()
            and threes["three_fgm"].isna().eq(threes["three_fga"].isna()).all()
        ):
            raise ValueError(f"{year}: observed and expected threes have different support")
    court_rows: list[pd.DataFrame] = []
    opening_rows: list[pd.DataFrame] = []
    original_opening_rows: list[pd.DataFrame] = []
    opening_history: dict[int, pd.DataFrame] = {}
    tuning: dict[str, Any] = {}
    opening_tuning: dict[str, Any] = {}
    opening_target_origins: dict[int, Any] = {}
    fold_seasons = tuple(seasons)
    # Seed the expanding-season history with completed prior opening panels
    # (seasons closing before the first holdout opening day). Without this
    # the chronological head is box-only by construction and gates 3-4 are
    # trivial constants; the preregistration's rule is over all completed
    # prior panels. Panels are training data only, never scored as holdout.
    for hy in history_seasons:
        if hy >= fold_seasons[0]:
            continue
        hfolder = anchor / f"contiguous-{hy}"
        for name, digest in index["folds"][str(hy)]["inputs_sha256"].items():
            if sha256_path(hfolder / name) != digest:
                raise ValueError(f"v3 anchor {name} pin differs")
        target_cutoff = calendar[hy][1] + timedelta(days=1)
        closing_origin = f"contiguous@{target_cutoff.isoformat()}"
        penalties_h = (
            float(records[closing_origin]["offense_ridge"]),
            float(records[closing_origin]["defense_ridge"]),
        )
        with TemporaryDirectory() as temp:
            raw_h = load_ext(processed, hy, Path(temp), earlier=True)
        target_h = completed_k0_targets(raw_h, hy, target_cutoff, penalties_h)
        both_h = pd.concat([tracking[hy - 1], tracking[hy]])
        with np.load(hfolder / "opening.npz", allow_pickle=False) as href:
            fh, nh = _asof(
                both_h,
                pd.DataFrame(
                    {
                        "player_id": href["players"],
                        "game_date": pd.Timestamp(calendar[hy][0]),
                    }
                ),
                league_pseudo,
            )
            available_h = fh.assign(player_id=href["players"], box=href["box"][:, 1], exposure=nh)
        opening_history[hy] = available_h.merge(target_h, on="player_id", validate="one_to_one")
        opening_target_origins[hy] = {"origin": closing_origin, "penalties": penalties_h}
    for yr in fold_seasons:
        fold = index["folds"][str(yr)]
        folder = anchor / f"contiguous-{yr}"
        for name, digest in fold["inputs_sha256"].items():
            if sha256_path(folder / name) != digest:
                raise ValueError(f"v3 anchor {name} pin differs")
        origin = fold["origin"]
        cutoff = date.fromisoformat(fold["cutoff"])
        opening = date.fromisoformat(fold["opening"])
        if origin != f"contiguous@{origin_cutoff(calendar, yr - 1).isoformat()}":
            raise ValueError(f"{yr}: anchor origin breaks the extended origin rule")
        if cutoff != origin_cutoff(calendar, yr - 1) or opening != calendar[yr][0]:
            raise ValueError(f"{yr}: anchor cutoff/opening breaks the extended calendar")
        metadata = json.loads((folder / "fits.json").read_bytes())["candidates"]["box"]["defense"]
        labels_seasons = train28.get(origin)
        if labels_seasons is None:
            if origin != f"contiguous@{origin_cutoff(calendar, 2023).isoformat()}":
                raise ValueError(f"{yr}: no training labels for origin {origin}")
            labels_seasons = train_ext
        train_f, train_y, train_w, train_n, train_players = [], [], [], [], []
        train_years = [s for s in EXTENDED_SEASONS if s <= yr - 1]
        for y in train_years:
            logs, _ = checked_logs_ext(data / "raw", y)
            history = completed_history(logs, cutoff)
            players = sorted(
                p
                for (year, p), label in labels_seasons.items()
                if year == y and label.enough() and p in history
            )
            box = feature_matrix(history, players)[0]
            if y not in tracking:
                continue
            day = max(a.game_date for a in logs) + timedelta(days=1)
            request = pd.DataFrame({"player_id": players, "game_date": pd.Timestamp(day)})
            window = pd.concat([tracking[j] for j in (y - 1, y) if j in tracking])
            f, n = _asof(window, request, league_pseudo)
            supported = np.isfinite(n) & (n > 0)
            train_f.append(f[supported])
            train_n.extend(n[supported])
            train_players.extend(np.array(players)[supported])
            train_y.extend(
                (
                    np.array([labels_seasons[y, p].values[1] for p in players])
                    - box_prediction(metadata, box)
                )[supported]
            )
            exp = np.array([labels_seasons[y, p].exposure[1] for p in players])
            train_w.extend((exp / (exp + 1000))[supported])
        training = pd.concat(train_f)
        models, pseudos = {}, {}
        for name, names in arms.items():
            model, pseudo, alpha = correction_model(
                training,
                np.asarray(train_y, dtype=float),
                np.asarray(train_w, dtype=float),
                np.asarray(train_n, dtype=float),
                np.asarray(train_players),
                names,
            )
            models[name], pseudos[name] = model, pseudo
            tuning[f"{yr}/{name}"] = {"pseudo": pseudo, "alpha": alpha}
        both_years = pd.concat([tracking[yr - 1], tracking[yr]])
        with TemporaryDirectory() as temp:
            raw = load_ext(processed, yr, Path(temp), earlier=True)
        with np.load(folder / "opening.npz", allow_pickle=False) as open_ref:
            from bil.features.defensive_tracking_v2 import exposure_gate

            f, n = _asof(
                both_years,
                pd.DataFrame(
                    {"player_id": open_ref["players"], "game_date": pd.Timestamp(opening)}
                ),
                league_pseudo,
            )
            positions = {int(p): i for i, p in enumerate(open_ref["players"])}
            use = [
                (p, label)
                for (year, p), label in test_labels.items()
                if year == yr and label.enough()
            ]
            pos = np.array([positions.get(p, len(positions)) for p, _ in use])
            base = np.append(open_ref["box"][:, 1], open_ref["cold"][1])[pos]
            score = pd.DataFrame(
                {
                    "player_id": [p for p, _ in use],
                    "box": base,
                    "actual": [label.values[1] for _, label in use],
                    "mpg": np.append(open_ref["minutes"], np.nan)[pos],
                }
            )
            original = score.copy()
            panel = pd.concat([score, f.reindex(pos).reset_index(drop=True)], axis=1)
            panel["exposure"] = np.append(n, np.nan)[pos]
            prior_years, panels = prior_panels(opening_history, calendar, cutoff)
            for name, names in arms.items():
                delta = models[name].predict(f[list(names)]) * exposure_gate(n, pseudos[name])
                original[name] = base + np.append(delta, 0)[pos]
                opening_delta, method = opening_correction(panels, panel, names)
                score[name] = base + opening_delta
                opening_tuning[f"{yr}/{name}"] = {"prior_seasons": prior_years, **method}
            if yr != fold_seasons[-1]:
                target_cutoff = calendar[yr][1] + timedelta(days=1)
                closing_origin = f"contiguous@{target_cutoff.isoformat()}"
                target_ref = records[closing_origin]
                if int(target_ref["closes_season"]) != yr:
                    raise ValueError(f"Unexpected K0 training target origin for {yr}")
                penalties = (float(target_ref["offense_ridge"]), float(target_ref["defense_ridge"]))
                target = completed_k0_targets(raw, yr, target_cutoff, penalties)
                available = f.assign(
                    player_id=open_ref["players"], box=open_ref["box"][:, 1], exposure=n
                )
                opening_history[yr] = available.merge(target, on="player_id", validate="one_to_one")
                opening_target_origins[yr] = {"origin": closing_origin, "penalties": penalties}
            opening_rows.append(score.assign(season=yr))
            original_opening_rows.append(original.assign(season=yr))
        with np.load(folder / "court.npz", allow_pickle=False) as anchor_npz:
            from bil.features.defensive_tracking_v2 import exposure_gate

            akeys = (anchor_npz["game_id"].astype(str), anchor_npz["possession_seq"])
            bkeys = (raw.data["game_id"].astype(str), raw.data["possession_seq"])
            if not all(np.array_equal(a, b) for a, b in zip(akeys, bkeys, strict=True)):
                raise ValueError("Frozen v3 forecast keys differ from outcome keys")
            lineup = np.column_stack([raw.data[f"d{i}"] for i in range(1, 6)]).astype(np.int64)
            days = pd.to_datetime(raw.data["game_date"]).astype("datetime64[us]")
            requests = pd.DataFrame({"game_date": np.repeat(days, 5), "player_id": lineup.ravel()})
            k = list(requests)
            unique = requests.drop_duplicates().reset_index(drop=True)
            f, n = _asof(both_years, unique, league_pseudo)
            score = pd.DataFrame(
                {
                    "game_id": raw.data["game_id"].astype(np.int64),
                    "playoff": raw.data["season_type"] == "playoffs",
                    "actual": raw.data["model_points"],
                    "box": anchor_npz["box"] / 100,
                }
            )
            for name, names in arms.items():
                unique["delta"] = models[name].predict(f[list(names)]) * exposure_gate(
                    n, pseudos[name]
                )
                delta = requests.merge(unique, on=k, validate="many_to_one")["delta"].to_numpy()
                score[name] = score["box"] - delta.reshape(-1, 5).sum(axis=1) / 100
            court_rows.append(score.assign(season=yr))
    court, player = pd.concat(court_rows), pd.concat(opening_rows)
    pooled_court = _court_scores(court, arms)
    per_season_court = {
        str(yr): _court_scores(court[court.season == yr], arms) for yr in fold_seasons
    }
    pooled_k0 = score_opening(player, arms)
    per_season_k0 = {
        str(yr): score_opening(player[player.season == yr], arms) for yr in fold_seasons
    }
    gates = {
        name: gate_decision(
            court_regular=pooled_court["regular"][name],
            court_playoff=pooled_court["playoffs"][name],
            k0_overall=pooled_k0["all"][name],
            k0_under15=pooled_k0["under15"][name],
        )
        for name in arms
    }
    from bil.models.matchup_v2_validate import stability

    return {
        "evidence_tier": "feature-unexposed/study-exposed",
        "preregistration": {
            "path": PREREGISTRATION,
            "sha256": sha256_path(REPO_ROOT / PREREGISTRATION),
        },
        "anchor_index_sha256": sha256_path(anchor / "index.json"),
        "seasons": list(fold_seasons),
        "history_seasons": [int(y) for y in history_seasons if y < fold_seasons[0]],
        "arms": {name: list(names) for name, names in arms.items()},
        "court": pooled_court,
        "court_per_season": per_season_court,
        "k0_chronological": pooled_k0,
        "k0_per_season": per_season_k0,
        "k0_court_tuned": score_opening(pd.concat(original_opening_rows), arms),
        "gates": gates,
        "stability": stability({y: tracking[y] for y in fold_seasons if y in tracking}),
        "training_only_tuning": tuning,
        "opening_tuning": opening_tuning,
        "opening_target_origins": {
            str(k): {"origin": v["origin"], "penalties": list(v["penalties"])}
            for k, v in opening_target_origins.items()
        },
        "seconds": time.perf_counter() - started,
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--matchups", type=Path, required=True)
    p.add_argument("--anchor", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    if a.output.exists():
        raise FileExistsError(f"refusing to overwrite holdout evidence: {a.output}")
    with threadpool_limits(limits=1):
        result = run_holdout(a.data, a.matchups, a.anchor)
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(json.dumps(result["gates"], indent=2))


if __name__ == "__main__":
    main()
