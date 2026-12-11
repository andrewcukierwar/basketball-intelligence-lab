"""Evaluate box-centered matchup corrections against the frozen #221 predictions."""

from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from bil.data.mirror_capture import sha256_path
from bil.features.defensive_tracking_v2 import RATES, exposure_gate, matchup_rates
from bil.models.rapm.multiseason import paired_delta
from bil.models.spm import DEFENSE, completed_history, feature_matrix
from bil.models.spm_build import checked_logs, load_labels, target_inputs
from bil.models.tracking_shrinkage_run import _load
from bil.models.tracking_shrinkage_score import _paired

ANCHOR_SHA = "a67239dae866a1b4f969a6b9cf0e0b7a5553fb9094a26c7e6826c15148438ba8"
ARMS = {
    "difficulty": [n for n in RATES if n.startswith("difficulty") or n == "star_share"],
    "roles_help": [
        "guard_share",
        "forward_share",
        "center_share",
        "versatility",
        "switch_rate",
        "help_fga_rate",
        "help_fg_pct",
        "help_blocks_rate",
    ],
    "shooting_playmaking": [
        "two_fga_rate",
        "two_fg_pct",
        "three_fga_rate",
        "three_fg_pct",
        "assist_rate",
        "potential_assist_rate",
        "fta_rate",
        "foul_rate",
        "tov_rate",
    ],
}
ARMS["full"] = [name for names in ARMS.values() for name in names]
COUNTS = sorted({"partial_possessions", *(item for a, b, _ in RATES.values() for item in (a, b))})


def latest(frame, requests):
    days = frame.groupby(["player_id", "game_date"], as_index=False)[COUNTS].sum(min_count=1)
    days = days.sort_values(["player_id", "game_date"])
    covered = days[COUNTS].notna().groupby(days["player_id"]).cumsum()
    totals = days[COUNTS].fillna(0).groupby(days["player_id"]).cumsum().where(covered > 0)
    history = pd.concat([days[["player_id", "game_date"]], totals], axis=1)
    requests = requests.astype({"game_date": "datetime64[us]", "player_id": "int64"})
    result = pd.merge_asof(
        requests.assign(row_number=np.arange(len(requests))).sort_values("game_date"),
        history.sort_values("game_date"),
        on="game_date",
        by="player_id",
        allow_exact_matches=False,
    ).sort_values("row_number")
    return matchup_rates(result), result["partial_possessions"].to_numpy(dtype=float)


def box_prediction(metadata, x):
    x = x[:, list(DEFENSE)]
    x = np.where(np.isfinite(x), x, metadata["mean"])
    return float(metadata["intercept"]) + ((x - metadata["mean"]) / metadata["scale"]) @ np.asarray(
        metadata["coefficients"]
    )


def correlation(left, right):
    common = pd.concat([left, right], axis=1).dropna()
    n = len(common)
    if n < 2 or common.nunique().min() <= 1:
        return {"r": None, "n": n}
    return {"r": float(common.iloc[:, 0].corr(common.iloc[:, 1])), "n": n}


def stability(data):
    halves, annual, position_coverage = {}, {}, {}
    for year, frame in data.items():
        days = sorted(frame["game_date"].unique())
        midpoint = days[len(days) // 2]
        split = [
            matchup_rates(sub.groupby("player_id")[COUNTS].sum(min_count=1))
            for sub in (frame[frame["game_date"] < midpoint], frame[frame["game_date"] >= midpoint])
        ]
        halves[year] = {name: correlation(split[0][name], split[1][name]) for name in split[0]}
        annual[year] = matchup_rates(frame.groupby("player_id")[COUNTS].sum(min_count=1))
        position_coverage[year] = float(
            frame["position_pp"].sum() / frame["partial_possessions"].sum()
        )
    between = {
        year: {name: correlation(annual[year - 1][name], panel[name]) for name in panel}
        for year, panel in annual.items()
        if year - 1 in annual
    }
    return {"split_half": halves, "year_to_year": between, "position_coverage": position_coverage}


def run(data, matchup):
    archive = data / "processed/tracking_spm/issue-249-shrinkage-v2"
    manifest = archive / "index.json"
    if sha256_path(manifest) != ANCHOR_SHA:
        raise ValueError("The #221 anchor index differs")
    index = json.loads(manifest.read_bytes())
    processed = data / "processed"
    directory, registered, frozen, _, _ = target_inputs(processed)
    train_labels = load_labels(directory / "targets.csv", evaluation=False)
    test_labels = load_labels(directory / "evaluation_labels.csv", evaluation=True)[
        registered["contiguous"]["outer_seasons_use"]
    ]
    files = {
        entry["season"]: entry for entry in json.loads((matchup / "manifest.json").read_bytes())
    }
    tracking = {}
    for year, item in files.items():
        path = matchup / f"{year}.parquet"
        if sha256_path(path) != item["output_sha256"]:
            raise ValueError(f"{path}: feature pin differs")
        tracking[year] = duckdb.read_parquet(str(path)).df()
        tracking[year]["game_date"] = pd.to_datetime(tracking[year]["game_date"])
    court_rows, player_rows = [], []
    for yr in (2019, 2020, 2021, 2022):
        fold = index["folds"][str(yr)]
        folder = archive / f"contiguous-{yr}"
        for name, digest in fold["inputs_sha256"].items():
            if sha256_path(folder / name) != digest:
                raise ValueError(f"#221 {name} pin differs")
        origin = fold["origin"]
        cutoff = date.fromisoformat(fold["cutoff"])
        opening = date.fromisoformat(fold["opening"])
        metadata = json.loads((folder / "fits.json").read_bytes())["candidates"]["box"]["defense"]
        train_f, train_y, train_w = [], [], []
        for y in frozen[origin]["seasons"]:
            logs, _ = checked_logs(data / "raw", y)
            history = completed_history(logs, cutoff)
            labels = train_labels[origin]
            players = sorted(
                p
                for (year, p), label in labels.items()
                if year == y and label.enough() and p in history
            )
            box = feature_matrix(history, players)[0]
            if y not in tracking:
                continue
            day = max(a.game_date for a in logs) + timedelta(days=1)
            request = pd.DataFrame({"player_id": players, "game_date": pd.Timestamp(day)})
            f, n = latest(tracking[y], request)
            supported = np.isfinite(n) & (n > 0)
            train_f.append(f[supported])
            train_y.extend(
                (
                    np.array([labels[y, p].values[1] for p in players])
                    - box_prediction(metadata, box)
                )[supported]
            )
            exp = np.array([labels[y, p].exposure[1] for p in players])
            train_w.extend((exp / (exp + 1000))[supported])
        training = pd.concat(train_f)
        models = {}
        for name, names in ARMS.items():
            model = make_pipeline(
                SimpleImputer(keep_empty_features=True), StandardScaler(), Ridge(alpha=100)
            )
            model.fit(training[names], train_y, ridge__sample_weight=train_w)
            models[name] = model
        both_years = pd.concat([tracking[yr - 1], tracking[yr]])
        with np.load(folder / "opening.npz", allow_pickle=False) as open_ref:
            f, n = latest(
                tracking[yr - 1],
                pd.DataFrame(
                    {"player_id": open_ref["players"], "game_date": pd.Timestamp(opening)}
                ),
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
            for name, names in ARMS.items():
                delta = models[name].predict(f[names]) * exposure_gate(n)
                score[name] = base + np.append(delta, 0)[pos]
            player_rows.append(score)
        with TemporaryDirectory() as temp:
            raw = _load(processed, yr, Path(temp), earlier=True)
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
            f, n = latest(both_years, unique)
            score = pd.DataFrame(
                {
                    "game_id": raw.data["game_id"].astype(np.int64),
                    "playoff": raw.data["season_type"] == "playoffs",
                    "actual": raw.data["model_points"],
                    "box": anchor["box"] / 100,
                }
            )
            for name, names in ARMS.items():
                unique["delta"] = models[name].predict(f[names]) * exposure_gate(n)
                delta = requests.merge(unique, on=k, validate="many_to_one")["delta"].to_numpy()
                score[name] = score["box"] - delta.reshape(-1, 5).sum(axis=1) / 100
            court_rows.append(score)
    court, player = pd.concat(court_rows), pd.concat(player_rows)
    scores = {"court": {}, "k0": {}}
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
                for a in ARMS
            },
        }
    for key, selection in (
        ("all", player.box.notna()),
        ("under15", player.mpg < 15),
        ("15to25", player.mpg.ge(15) & player.mpg.lt(25)),
        ("25plus", player.mpg >= 25),
    ):
        rows = player[selection]
        base = (rows.box - rows.actual) ** 2
        scores["k0"][key] = {
            "n": len(rows),
            "base_rmse": float(np.sqrt(base.mean())),
            **{
                a: _paired(
                    (rows[a] - rows.actual).to_numpy() ** 2,
                    base.to_numpy(),
                    rows.player_id.to_numpy(),
                    rmse=True,
                )
                for a in ARMS
            },
        }
    return {**scores, "stability": stability(tracking)}


def main():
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
