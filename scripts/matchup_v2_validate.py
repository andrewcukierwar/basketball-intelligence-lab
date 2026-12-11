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
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from bil.data.mirror_capture import sha256_path
from bil.features.defensive_tracking_v2 import (
    RATES,
    exposure_gate,
    matchup_rates,
    three_point_residual,
)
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

ANCHOR_SHA = "a67239dae866a1b4f969a6b9cf0e0b7a5553fb9094a26c7e6826c15148438ba8"
PSEUDOS = (500, 1500, 2500)
ALPHAS = (30, 100, 300)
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
    "shot_volume": ["two_fga_rate", "three_fga_rate"],
    "shooting_conversion": ["two_fg_pct", "three_fg_pct"],
    "shot_quality_luck_adjusted": ["two_fga_rate", "three_fga_rate", "expected_three_pct"],
    "playmaking": ["assist_rate", "potential_assist_rate", "fta_rate", "foul_rate", "tov_rate"],
}
ARMS["no_raw_conversion"] = ARMS["shot_quality_luck_adjusted"] + ARMS["playmaking"]
ARMS["full"] = list(dict.fromkeys(name for names in ARMS.values() for name in names))
ARMS["three_residual"] = ["three_residual_pct"]
ARMS["three_residual_plus_volume"] = [*ARMS["shot_volume"], *ARMS["three_residual"]]
COUNTS = sorted({"partial_possessions", *(item for a, b, _ in RATES.values() for item in (a, b))})


def latest(frame, requests):
    days = frame.groupby(["player_id", "game_date"], as_index=False)[COUNTS].sum(min_count=1)
    days = days.sort_values(["player_id", "game_date"])
    history = pd.concat(
        [
            days[["player_id", "game_date"]],
            days[COUNTS].fillna(0).groupby(days["player_id"]).cumsum(),
            days[COUNTS].notna().groupby(days["player_id"]).cumsum().add_prefix("known_"),
        ],
        axis=1,
    )
    requests = requests.astype({"game_date": "datetime64[us]", "player_id": "int64"})

    def cumulative(query):
        return (
            pd.merge_asof(
                query.assign(row_number=np.arange(len(query))).sort_values("game_date"),
                history.sort_values("game_date"),
                on="game_date",
                by="player_id",
                allow_exact_matches=False,
            )
            .sort_values("row_number")
            .reset_index(drop=True)
        )

    recent = cumulative(requests)
    earlier = cumulative(requests.assign(game_date=requests.game_date - pd.Timedelta(days=365)))
    support = [f"known_{name}" for name in COUNTS]
    known = recent[support].sub(earlier[support].fillna(0)).set_axis(COUNTS, axis=1)
    result = recent[COUNTS].sub(earlier[COUNTS].fillna(0)).where(known > 0)
    # EB conversion means are learned on the same earlier sample, at each request date.
    # Pool means from all defenders on that date, including those outside the requested lineup.
    league = days.groupby("game_date")[
        ["fgm", "fga", "two_fgm", "two_fga", "three_fgm", "three_fga"]
    ].sum()
    date_index = pd.DatetimeIndex(requests.game_date)
    date_totals = league.cumsum()
    end = date_totals.reindex(date_index - pd.Timedelta(days=1), method="ffill").reset_index(
        drop=True
    )
    start = date_totals.reindex(date_index - pd.Timedelta(days=366), method="ffill").reset_index(
        drop=True
    )
    league = end - start.fillna(0)
    rates = matchup_rates(result)
    for key, prefix in {"mfg_pct": "", "two_fg_pct": "two_", "three_fg_pct": "three_"}.items():
        made, attempts = prefix + "fgm", prefix + "fga"
        mean = league[made] / league[attempts].where(league[attempts] > 0)
        rates[key] = (result[made] + 50 * mean) / (result[attempts] + 50).where(
            result[attempts] > 0
        )
    rates["three_residual_pct"] = three_point_residual(result, pseudo=50)
    return rates, result["partial_possessions"].to_numpy(dtype=float)


def fit_correction(features, residual, weight, exposure, pseudo, alpha):
    gate = exposure_gate(exposure, pseudo)
    supported = gate > 0
    model = make_pipeline(
        SimpleImputer(keep_empty_features=True, add_indicator=True),
        StandardScaler(),
        Ridge(alpha=alpha),
    )
    model.fit(
        features.iloc[supported],
        residual[supported] / gate[supported],
        ridge__sample_weight=weight[supported] * gate[supported] ** 2,
    )
    return model


def correction_model(train, y, weight, exposure, groups, names):
    y, weight, exposure = map(np.asarray, (y, weight, exposure))
    folds = list(GroupKFold(n_splits=4).split(train, groups=groups))
    features = train[names]

    def fit_rows(indices, pseudo, alpha):
        return fit_correction(
            features.iloc[indices], y[indices], weight[indices], exposure[indices], pseudo, alpha
        )

    def error(pseudo, alpha):
        total = 0.0
        for fit, score in folds:
            model = fit_rows(fit, pseudo, alpha)
            delta = model.predict(features.iloc[score]) * exposure_gate(exposure[score], pseudo)
            total += float(np.sum(weight[score] * (y[score] - delta) ** 2))
        return total

    _, pseudo, alpha = min((error(p, a), p, a) for p in PSEUDOS for a in ALPHAS)
    return fit_rows(np.arange(len(train)), pseudo, alpha), pseudo, alpha


def opening_correction(history, requests, names):
    """Fit to opening-day errors, using expanding prior seasons to tune the head."""
    if len(history) < 2:
        return np.zeros(len(requests)), {"method": "box_only", "tuning_folds": 0}

    def fit(panel, pseudo, alpha):
        return fit_correction(
            panel[names],
            (panel["actual"] - panel["box"]).to_numpy(),
            np.ones(len(panel)),
            panel["exposure"].to_numpy(),
            pseudo,
            alpha,
        )

    def predict(model, panel, pseudo):
        return model.predict(panel[names]) * exposure_gate(panel["exposure"].to_numpy(), pseudo)

    splits = [(pd.concat(history[:i]), history[i]) for i in range(1, len(history))]
    baseline = sum(((score["actual"] - score["box"]) ** 2).sum() for _, score in splits)

    def error(pseudo, alpha):
        return sum(
            (
                (score["actual"] - score["box"] - predict(fit(train, pseudo, alpha), score, pseudo))
                ** 2
            ).sum()
            for train, score in splits
        )

    best, neg_pseudo, neg_alpha = min((error(p, a), -p, -a) for p in PSEUDOS for a in ALPHAS)
    if best >= baseline:
        return np.zeros(len(requests)), {"method": "box_only", "tuning_folds": len(splits)}

    pseudo, alpha = -neg_pseudo, -neg_alpha
    model = fit(pd.concat(history), pseudo, alpha)
    return predict(model, requests, pseudo), {
        "method": "chronological",
        "tuning_folds": len(splits),
        "pseudo": pseudo,
        "alpha": alpha,
    }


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


def score_opening(player):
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
                for arm in ARMS
            },
        }
    return scores


def completed_k0_targets(raw, year, target_cutoff, penalties):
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


def run(data, matchup):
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
    tracking = {}
    for year, item in files.items():
        path = matchup / f"{year}.parquet"
        if sha256_path(path) != item["output_sha256"]:
            raise ValueError(f"{path}: feature pin differs")
        tracking[year] = duckdb.read_parquet(str(path)).df()
        tracking[year]["game_date"] = pd.to_datetime(tracking[year]["game_date"])
        threes = tracking[year]
        if not (
            threes["three_fga"].fillna(-1).eq(threes["expected_three_attempts"].fillna(-1)).all()
            and threes["three_fgm"].isna().eq(threes["three_fga"].isna()).all()
        ):
            raise ValueError(f"{path}: observed and expected threes have different support")
    court_rows, opening_rows, original_opening_rows = [], [], []
    opening_history, tuning, opening_tuning, opening_target_origins = {}, {}, {}, {}
    tunable_openings = []
    seasons = (2019, 2020, 2021, 2022)
    for yr in seasons:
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
            window = pd.concat([tracking[j] for j in (y - 1, y) if j in tracking])
            f, n = latest(window, request)
            supported = np.isfinite(n) & (n > 0)
            train_f.append(f[supported])
            train_n.extend(n[supported])
            train_players.extend(np.array(players)[supported])
            train_y.extend(
                (
                    np.array([labels[y, p].values[1] for p in players])
                    - box_prediction(metadata, box)
                )[supported]
            )
            exp = np.array([labels[y, p].exposure[1] for p in players])
            train_w.extend((exp / (exp + 1000))[supported])
        training = pd.concat(train_f)
        models, pseudos = {}, {}
        for name, names in ARMS.items():
            model, pseudo, alpha = correction_model(
                training, train_y, train_w, train_n, train_players, names
            )
            models[name], pseudos[name] = model, pseudo
            tuning[f"{yr}/{name}"] = {"pseudo": pseudo, "alpha": alpha}
        both_years = pd.concat([tracking[yr - 1], tracking[yr]])
        with TemporaryDirectory() as temp:
            raw = _load(processed, yr, Path(temp), earlier=True)

        with np.load(folder / "opening.npz", allow_pickle=False) as open_ref:
            f, n = latest(
                both_years,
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
            original = score.copy()
            panel = pd.concat([score, f.reindex(pos).reset_index(drop=True)], axis=1)
            panel["exposure"] = np.append(n, np.nan)[pos]
            prior_years = [year for year in opening_history if calendar[year][1] < cutoff]
            prior_panels = [opening_history[year] for year in prior_years]
            if len(prior_years) >= 2:
                tunable_openings.append(yr)
            for name, names in ARMS.items():
                delta = models[name].predict(f[names]) * exposure_gate(n, pseudos[name])
                original[name] = base + np.append(delta, 0)[pos]
                opening_delta, method = opening_correction(prior_panels, panel, names)
                score[name] = base + opening_delta
                opening_tuning[f"{yr}/{name}"] = {"prior_seasons": prior_years, **method}
            if yr != seasons[-1]:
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
                unique["delta"] = models[name].predict(f[names]) * exposure_gate(n, pseudos[name])
                delta = requests.merge(unique, on=k, validate="many_to_one")["delta"].to_numpy()
                score[name] = score["box"] - delta.reshape(-1, 5).sum(axis=1) / 100
            court_rows.append(score)
    court, player = pd.concat(court_rows), pd.concat(opening_rows)
    scores = {"court": {}}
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
    return {
        **scores,
        "k0": score_opening(player),
        "k0_chronologically_tuned_seasons": score_opening(
            player[player.season.isin(tunable_openings)]
        ),
        "k0_court_tuned": score_opening(pd.concat(original_opening_rows)),
        "stability": stability(tracking),
        "training_only_tuning": tuning,
        "opening_tuning": opening_tuning,
        "opening_target_origins": opening_target_origins,
    }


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
