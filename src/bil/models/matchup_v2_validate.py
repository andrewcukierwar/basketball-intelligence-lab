"""Evaluate box-centered matchup corrections against the frozen #221 predictions.

This module holds the run logic formerly in ``scripts/matchup_v2_validate.py``;
the script is now a thin CLI over :func:`run`. Defaults reproduce the committed
2019-2022 retrospective evidence exactly.
"""

from __future__ import annotations

import argparse
import json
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
from bil.features.defensive_tracking_v2 import (
    AS_OF_COUNT_COLUMNS,
    as_of_features,
    exposure_gate,
    matchup_rates,
)
from bil.models.matchup_v2 import ARMS, correction_model, opening_correction
from bil.models.matchup_v2_anchor import ANCHOR_INDEX_SHA256
from bil.models.rapm.multiseason import assemble, paired_delta
from bil.models.rapm.targets import (
    MIN_ROLE_POSSESSIONS,
    SEASON_ONLY_KERNEL,
    fit_season,
    labels,
    origin_data,
    team_codes,
)
from bil.models.spm import DEFENSE, completed_history, feature_matrix
from bil.models.spm_build import checked_logs, load_labels, target_inputs
from bil.models.tracking_shrinkage_run import _load
from bil.models.tracking_shrinkage_score import _paired

ANCHOR_SHA = ANCHOR_INDEX_SHA256


def _asof(
    frame: pd.DataFrame, requests: pd.DataFrame, league_pseudo: float
) -> tuple[pd.DataFrame, Any]:
    features = as_of_features(frame, requests, league_pseudo=league_pseudo)
    rates = features.drop(
        columns=["player_id", "game_date", "partial_possessions", "status", "evidence_tier"]
    )
    return rates, features["partial_possessions"].to_numpy(dtype=float)


def box_prediction(metadata: Mapping[str, Any], x: Any) -> Any:
    x = x[:, list(DEFENSE)]
    x = np.where(np.isfinite(x), x, metadata["mean"])
    return float(metadata["intercept"]) + ((x - metadata["mean"]) / metadata["scale"]) @ np.asarray(
        metadata["coefficients"]
    )


def correlation(left: pd.Series, right: pd.Series) -> dict[str, Any]:
    common = pd.concat([left, right], axis=1).dropna()
    n = len(common)
    if n < 2 or common.nunique().min() <= 1:
        return {"r": None, "n": n}
    return {"r": float(common.iloc[:, 0].corr(common.iloc[:, 1])), "n": n}


def stability(data: Mapping[int, pd.DataFrame]) -> dict[str, Any]:
    halves, annual, position_coverage = {}, {}, {}
    for year, frame in data.items():
        days = sorted(frame["game_date"].unique())
        midpoint = days[len(days) // 2]
        split = [
            matchup_rates(sub.groupby("player_id")[list(AS_OF_COUNT_COLUMNS)].sum(min_count=1))
            for sub in (frame[frame["game_date"] < midpoint], frame[frame["game_date"] >= midpoint])
        ]
        halves[year] = {name: correlation(split[0][name], split[1][name]) for name in split[0]}
        annual[year] = matchup_rates(
            frame.groupby("player_id")[list(AS_OF_COUNT_COLUMNS)].sum(min_count=1)
        )
        position_coverage[year] = float(
            frame["position_pp"].sum() / frame["partial_possessions"].sum()
        )
    between = {
        year: {name: correlation(annual[year - 1][name], panel[name]) for name in panel}
        for year, panel in annual.items()
        if year - 1 in annual
    }
    return {"split_half": halves, "year_to_year": between, "position_coverage": position_coverage}


def score_opening(player: pd.DataFrame, arms: Mapping[str, Sequence[str]] = ARMS) -> dict[str, Any]:
    scores = {}
    for key, selection in (
        ("all", player.box.notna()),
        ("under15", player.mpg < 15),
        ("15to25", player.mpg.ge(15) & player.mpg.lt(25)),
        ("25plus", player.mpg >= 25),
    ):
        rows = player[selection]
        base = (rows.box - rows.actual) ** 2
        scores[key] = {
            "n": len(rows),
            "base_rmse": float(np.sqrt(base.mean())),
            **{
                arm: _paired(
                    (rows[arm] - rows.actual).to_numpy() ** 2,
                    base.to_numpy(),
                    rows.player_id.to_numpy(),
                    rmse=True,
                )
                for arm in arms
            },
        }
    return scores


def completed_k0_targets(
    raw: Any, year: int, target_cutoff: date, penalties: tuple[float, float]
) -> pd.DataFrame:
    """Build a season-only training target without final-origin penalty information."""
    rows = assemble([raw])
    if np.any(rows.season != year) or np.any(rows.day >= target_cutoff.toordinal()):
        raise ValueError(f"K0 training rows are outside the completed season {year}")
    teams = team_codes(np.asarray(raw.data["offense_team_id"]), rows.game)
    source = origin_data(rows, teams, np.ones(len(rows), dtype=bool), [])
    target = labels(source, fit_season(source, year, SEASON_ONLY_KERNEL, *penalties))
    eligible = (
        np.minimum(target["offense_possessions"], target["defense_possessions"])
        >= MIN_ROLE_POSSESSIONS
    )
    return pd.DataFrame(
        {"player_id": target["player_id"][eligible], "actual": target["defense"][eligible]}
    )


def run(
    data: Path,
    matchup: Path,
    *,
    arms: Mapping[str, Sequence[str]] = ARMS,
    tracking_override: Mapping[int, pd.DataFrame] | None = None,
    league_pseudo: float = 50.0,
    seasons: Sequence[int] = (2019, 2020, 2021, 2022),
) -> dict[str, Any]:
    archive = data / "processed/tracking_spm/issue-249-shrinkage-v2"
    manifest = archive / "index.json"
    if sha256_path(manifest) != ANCHOR_SHA:
        raise ValueError("The #221 anchor index differs")
    index = json.loads(manifest.read_bytes())
    processed = data / "processed"
    directory, registered, frozen, calendar, _ = target_inputs(processed)
    train_labels = load_labels(directory / "targets.csv", evaluation=False)
    test_labels = load_labels(directory / "evaluation_labels.csv", evaluation=True)[
        registered["contiguous"]["outer_seasons_use"]
    ]
    files = {
        entry["season"]: entry for entry in json.loads((matchup / "manifest.json").read_bytes())
    }
    tracking: dict[int, pd.DataFrame] = {}
    for year, item in files.items():
        if tracking_override is not None and year in tracking_override:
            frame = tracking_override[year].copy()
            frame["game_date"] = pd.to_datetime(frame["game_date"])
            tracking[year] = frame
        else:
            path = matchup / f"{year}.parquet"
            if sha256_path(path) != item["output_sha256"]:
                raise ValueError(f"{path}: feature pin differs")
            loaded = duckdb.read_parquet(str(path)).df()
            loaded["game_date"] = pd.to_datetime(loaded["game_date"])
            tracking[year] = loaded
        threes = tracking[year]
        if not (
            threes["three_fga"].fillna(-1).eq(threes["expected_three_attempts"].fillna(-1)).all()
            and threes["three_fgm"].isna().eq(threes["three_fga"].isna()).all()
        ):
            raise ValueError(f"{year}: observed and expected threes have different support")
    court_rows, opening_rows, original_opening_rows = [], [], []
    opening_history: dict[int, pd.DataFrame] = {}
    tuning: dict[str, Any] = {}
    opening_tuning: dict[str, Any] = {}
    opening_target_origins: dict[int, Any] = {}
    tunable_openings = []
    fold_seasons = tuple(seasons)
    for yr in fold_seasons:
        fold = index["folds"][str(yr)]
        folder = archive / f"contiguous-{yr}"
        for name, digest in fold["inputs_sha256"].items():
            if sha256_path(folder / name) != digest:
                raise ValueError(f"#221 {name} pin differs")
        origin = fold["origin"]
        cutoff = date.fromisoformat(fold["cutoff"])
        opening = date.fromisoformat(fold["opening"])
        metadata = json.loads((folder / "fits.json").read_bytes())["candidates"]["box"]["defense"]
        train_f, train_y, train_w, train_n, train_players = [], [], [], [], []
        for y in frozen[origin]["seasons"]:
            logs, _ = checked_logs(data / "raw", y)
            history = completed_history(logs, cutoff)
            labels_season = train_labels[origin]
            players = sorted(
                p
                for (year, p), label in labels_season.items()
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
                    np.array([labels_season[y, p].values[1] for p in players])
                    - box_prediction(metadata, box)
                )[supported]
            )
            exp = np.array([labels_season[y, p].exposure[1] for p in players])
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
            raw = _load(processed, yr, Path(temp), earlier=True)

        with np.load(folder / "opening.npz", allow_pickle=False) as open_ref:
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
            prior_years = [year for year in opening_history if calendar[year][1] < cutoff]
            prior_panels = [opening_history[year] for year in prior_years]
            if len(prior_years) >= 2:
                tunable_openings.append(yr)
            for name, names in arms.items():
                delta = models[name].predict(f[list(names)]) * exposure_gate(n, pseudos[name])
                original[name] = base + np.append(delta, 0)[pos]
                opening_delta, method = opening_correction(prior_panels, panel, names)
                score[name] = base + opening_delta
                opening_tuning[f"{yr}/{name}"] = {"prior_seasons": prior_years, **method}
            if yr != fold_seasons[-1]:
                target_cutoff = calendar[yr][1] + timedelta(days=1)
                closing_origin = f"contiguous@{target_cutoff}"
                target_ref = frozen[closing_origin]
                if target_ref["closes_season"] != yr:
                    raise ValueError(f"Unexpected K0 training target origin for {yr}")
                penalties = (target_ref["offense_ridge"], target_ref["defense_ridge"])
                target = completed_k0_targets(raw, yr, target_cutoff, penalties)
                available = f.assign(
                    player_id=open_ref["players"], box=open_ref["box"][:, 1], exposure=n
                )
                opening_history[yr] = available.merge(target, on="player_id", validate="one_to_one")
                opening_target_origins[yr] = {"origin": closing_origin, "penalties": penalties}
            opening_rows.append(score.assign(season=yr))
            original_opening_rows.append(original.assign(season=yr))
        with np.load(folder / "court.npz", allow_pickle=False) as anchor:
            akeys = (anchor["game_id"].astype(str), anchor["possession_seq"])
            bkeys = (raw.data["game_id"].astype(str), raw.data["possession_seq"])
            if not all(np.array_equal(a, b) for a, b in zip(akeys, bkeys, strict=True)):
                raise ValueError("Frozen #221 forecast keys differ from outcome keys")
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
                    "box": anchor["box"] / 100,
                }
            )
            for name, names in arms.items():
                unique["delta"] = models[name].predict(f[list(names)]) * exposure_gate(
                    n, pseudos[name]
                )
                delta = requests.merge(unique, on=k, validate="many_to_one")["delta"].to_numpy()
                score[name] = score["box"] - delta.reshape(-1, 5).sum(axis=1) / 100
            court_rows.append(score)
    court, player = pd.concat(court_rows), pd.concat(opening_rows)
    scores: dict[str, Any] = {"court": {}}
    for key, selection in (("regular", ~court.playoff), ("playoffs", court.playoff)):
        rows = court[selection]
        scores["court"][key] = {
            "n": len(rows),
            "base_mse": float(((rows.box - rows.actual) ** 2).mean()),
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
    return {
        **scores,
        "k0": score_opening(player, arms),
        "k0_chronologically_tuned_seasons": score_opening(
            player[player.season.isin(tunable_openings)], arms
        ),
        "k0_court_tuned": score_opening(pd.concat(original_opening_rows), arms),
        "stability": stability(tracking),
        "training_only_tuning": tuning,
        "opening_tuning": opening_tuning,
        "opening_target_origins": opening_target_origins,
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--matchups", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    with threadpool_limits(limits=1):
        result = run(a.data, a.matchups)
    a.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
