"""Independently audit the #729 retrospective decision from sealed forecasts.

Run with --stress DIR --games FILE --decision-sha256 HEX. Prints aggregates only.
Report support comes from the recorded season counts. The prediction rows have no
report or slice membership. No training, minutes replay or forecast generation.
"""

import argparse
import json
from collections import Counter
from datetime import date
from hashlib import sha256
from pathlib import Path
from statistics import NormalDist

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = "docs/research/sub13-protocol.md"
SEASONS = {2023: 1230, 2024: 1225, 2025: 1225}
SCOPES = {
    "2023": [2023],
    "2024": [2024],
    "gold": [2023, 2024],
    "silver": [2025],
    "all": list(SEASONS),
}
ORIGINAL = (
    "arc bpm_bpm2 current_pulse darko_dpm ei_daily epm_v2 lebron openrapm pipm_classic xpm team_daily"
).split()
REFERENCES = ("ten", "matched")
PAIRED = (*REFERENCES, "b")
ARMS = {*ORIGINAL, *PAIRED, "candidate", "minutes", "rotation", "half_diagnostic", "t90_diagnostic"}


def require(ok, field):
    if not ok:
        raise ValueError(f"Independent check failed for {field}")


def compare(record, measured, path):
    """Tolerance applies only to reported statistics. Decisions use unrounded values."""
    for key, value in measured.items():
        actual = record[key]
        field = f"{path}.{key}"
        if isinstance(value, dict):
            compare(actual, value, field)
        elif isinstance(value, (float, list)):
            require(
                np.shape(value) == np.shape(actual)
                and np.allclose(value, actual, rtol=0, atol=1e-10),
                field,
            )
        else:
            require(type(actual) is type(value) and actual == value, field)


def development(dev):
    minutes, scores = dev["minutes"], dev["scores"]
    years = ("2021", "2022")
    eligible = [
        arm
        for arm in ("out", "weighted", "return")
        if all(minutes[y]["arms"][arm]["mae"] < minutes[y]["arms"]["pure39"]["mae"] for y in years)
    ]
    workload = min(eligible, key=lambda a: minutes["pooled"]["arms"][a]["mae"], default="pure39")
    pooled = scores["pooled"]
    passed = [
        arm
        for arm in ("minutes", "rotation")
        if all(scores[y][arm]["margin_rmse"] < scores[y]["b"]["margin_rmse"] for y in years)
        and pooled[arm]["win_log_loss"] <= pooled["b"]["win_log_loss"] + 0.001
    ]
    selected = min(passed, key=lambda a: pooled[a]["margin_rmse"], default="b")
    return workload, selected


def align(rows, fixture):
    """Look up the original regular games in ledger order, never sort the predictions."""
    regular = np.flatnonzero(~fixture["playoff"])
    positions = {fixture["game_id"][i]: i for i in regular}
    ids = [r["game_id"] for r in rows]
    require(len(regular) == len(positions) == len(ids) and set(ids) == positions.keys(), "game IDs")
    ix = np.array([positions[k] for k in ids])
    for row, i in zip(rows, ix, strict=True):
        require(row["season"] == fixture["season"][i], "season")
        require(row["day"] == date.fromordinal(int(fixture["day"][i])).isoformat(), "date")
        require(row["margin"] == fixture["margin"][i] != 0, "final margin")
    return ix


def forecasts(rows, fixture, ix, stress_arm, sigma):
    require(all(row["forecasts"].keys() == ARMS for row in rows), "arm coverage")
    arms = {a: np.array([row["forecasts"][a] for row in rows]) for a in sorted(ARMS)}
    for a, pair in arms.items():
        require(pair.shape == (len(rows), 2) and np.isfinite(pair).all(), f"{a} predictions")
        require(((pair[:, 1] > 0) & (pair[:, 1] < 1)).all(), f"{a} probabilities")
    # #570 uses RMS over all 12 frozen head sigmas. Recover each scale from the
    # corresponding fixture margins and probabilities, without looking at outcomes.
    scales = []
    inverse = NormalDist().inv_cdf
    for a in (*ORIGINAL, "hca"):
        margin, prob = fixture[f"projected_{a}"][ix], fixture[f"projected_prob_{a}"][ix]
        if a != "hca":
            require(np.array_equal(arms[a].T, [margin, prob]), f"{a} fixture")
        z = np.array(list(map(inverse, prob)))
        scale = np.linalg.norm(margin) / np.linalg.norm(z)
        require(np.allclose(margin, scale * z, rtol=0, atol=1e-10), f"{a} scale")
        scales.append(scale)
    require(abs(sigma - np.sqrt(np.mean(np.square(scales)))) < 1e-10, "control sigma")
    require(np.array_equal(arms["ten"][:, 0], fixture["ensemble_all_projected"][ix]), "ten fixture")
    require(np.array_equal(arms["candidate"], arms[stress_arm]), "locked candidate")
    require(
        np.array_equal(arms["half_diagnostic"], (arms["matched"] + arms["candidate"]) / 2), "half"
    )
    for a in REFERENCES:
        margin, prob = arms[a].T
        z = list(map(inverse, prob))
        require(np.allclose(z, margin / sigma, rtol=0, atol=1e-12), f"{a} probability mapping")
    return arms


def score(actual, pair, calibration):
    margin, p = pair.T
    error = margin - actual
    won = actual > 0
    mse = float(np.mean(error**2))
    # Check both logistic score equations at the reported diagnostic, without a refit.
    x = np.log(p / (1 - p))
    residual = won - 1 / (1 + np.exp(-calibration["intercept"] - calibration["slope"] * x))
    require(
        calibration["n"] == len(p)
        and abs(residual.mean()) < 1e-9
        and abs((residual * x).mean()) < 1e-9,
        "reliability diagnostic",
    )
    return {
        "n": len(p),
        "margin_rmse": mse**0.5,
        "margin_mse": mse,
        "mse_minus_169": mse - 169,
        "margin_mae": float(np.abs(error).mean()),
        "bias_pred_minus_actual": float(error.mean()),
        "win_log_loss": float(-np.log(np.where(won, p, 1 - p)).mean()),
        "win_bias": float((p - won).mean()),
        "win_brier": float(((p - won) ** 2).mean()),
    }


def bootstrap(squared, days=None):
    """Recompute game-weighted RMSEs on shared draws of Monday weeks or games."""
    # Ordinal 1 is a Monday. Unique returns clusters in ascending order.
    labels = (days - 1) // 7 if days is not None else np.arange(len(squared))
    keys, inverse = np.unique(labels, return_inverse=True)
    k = len(keys)
    totals = np.zeros((k, squared.shape[1] + 1))
    np.add.at(totals, inverse, np.column_stack((squared, np.ones(len(squared)))))
    rng = np.random.default_rng(535)
    draws = np.empty((10_000, squared.shape[1]))
    for batch in np.split(draws, 100):  # Same RNG stream as (10_000, k), bounded memory.
        summed = totals[rng.integers(0, k, (len(batch), k))].sum(axis=1)
        batch[:] = np.sqrt(summed[:, :-1] / summed[:, -1:])
    return k, draws.T


def gates(candidate, control, week_upper, support):
    ref = control["margin_rmse"]
    return {
        "relative_gain": candidate["margin_rmse"] <= ref - max(0.05, ref * 0.01),
        "paired_week_interval": week_upper < 0,
        "bias": abs(candidate["bias_pred_minus_actual"]) <= 1,
        "win_bias": abs(candidate["win_bias"]) <= 0.02,
        "log_loss": candidate["win_log_loss"] <= control["win_log_loss"] + 0.001,
        "support": support >= 0.95,
    }


def interval(draws):
    return np.percentile(draws, [2.5, 97.5]).tolist()


def rescore(name, sealed, arms, actual, days, both):
    scope = sealed["scopes"][name]
    n = len(actual)
    support = both / n
    require(scope["scores"].keys() == arms.keys(), f"{name} score coverage")
    scores = {
        a: score(actual, pair, scope["scores"][a]["reliability_slope_in_slice_diagnostic"])
        for a, pair in arms.items()
    }
    baseline = {
        a: {"rmse": scores[a]["margin_rmse"], "mse_minus_169": scores[a]["mse_minus_169"]}
        for a in ("b", "ten")
    }
    compare(sealed["baselines"][name], {"n": n, **baseline}, f"{name}.baseline")
    candidate = scores["candidate"]
    rmse = candidate["margin_rmse"]
    squared = np.column_stack([(arms[a][:, 0] - actual) ** 2 for a in ("candidate", *PAIRED)])
    comparisons = {a: {} for a in PAIRED}
    for cluster, labels, controls in (("week", days, PAIRED), ("game", None, REFERENCES)):
        count, draws = bootstrap(squared, labels)
        if cluster == "week":
            absolute = interval(draws[0])
        for j, arm in enumerate(controls, 1):
            delta = draws[0] - draws[j]
            comparisons[arm][cluster] = {
                "ci95": interval(delta),
                "delta_rmse": rmse - scores[arm]["margin_rmse"],
                "n": n,
                "n_clusters": count,
                "cluster": cluster,
                "draws": 10_000,
                "seed": 535,
                "p_two_sided": float(min(1, 2 * (delta <= 0).mean(), 2 * (delta >= 0).mean())),
            }
    failed = {}
    for arm in REFERENCES:
        upper = comparisons[arm]["week"]["ci95"][1]
        checks = gates(candidate, scores[arm], upper, support)
        comparisons[arm]["hurdles"] = checks
        failed[arm] = [k for k, passed in checks.items() if not passed]
    target = {
        "week_ci95": absolute,
        "point_below_13": rmse < 13,
        "upper_below_13": absolute[1] < 13,
    }
    compare(
        scope,
        {"scores": scores, "support": support, "comparisons": comparisons, "target": target},
        name,
    )
    return {
        "games": n,
        "both": both,
        "support": support,
        "rmse": rmse,
        "target": target,
        "failed": failed,
    }


def read_sealed(path, digest):
    data = path.read_bytes()
    require(sha256(data).hexdigest() == digest, f"{path.name} SHA-256")
    return json.loads(data)


def decision(eligible, summary):
    passes = all(not summary[k]["failed"][arm] for k in ("gold", "silver") for arm in REFERENCES)
    return "offline_advance" if eligible and passes else "retain"


def verify(stress, games, decision_sha256):
    sealed = read_sealed(stress / "decision.json", decision_sha256)
    rows = read_sealed(stress / "predictions.json", sealed["predictions_sha256"])["rows"]
    dev = read_sealed(
        ROOT / "docs/research/sub13-development-a1.json", sealed["development_sha256"]
    )
    protocol = sha256((ROOT / PROTOCOL).read_bytes()).hexdigest()
    for record in (dev, sealed):
        compare(
            record["manifest"],
            {"sources": {PROTOCOL: protocol}, "draws": 10_000, "seed": 535},
            "manifest",
        )
    workload, selected = development(dev)
    eligible = selected != "b"
    stress_arm = selected if eligible else "rotation"
    compare(
        dev,
        {
            "workload": workload,
            "selected": selected,
            "eligible": eligible,
            "stress_arm": stress_arm,
            "origin_lead_minutes": 30,
        },
        "development",
    )

    with np.load(games, allow_pickle=False) as fixture:
        ix = align(rows, fixture)
        years, days, margins = (fixture[k][ix] for k in ("season", "day", "margin"))
        require(Counter(years) == SEASONS, "regular season counts")
        arms = forecasts(rows, fixture, ix, stress_arm, sealed["control_sigma"])

    minutes = sealed["minutes"]
    for y, n in SEASONS.items():
        record = minutes[str(y)]
        both = record["both"]
        reported = record["team_reasons"]["reported"]
        require(
            record["games"] == n
            and type(both) is int
            and 0 <= both <= n
            and 2 * both <= reported <= n + both,
            f"{y} support counts",
        )
    summary = {}
    for name, cohort in SCOPES.items():
        mask = np.isin(years, cohort)
        both = sum(minutes[str(y)]["both"] for y in cohort)
        summary[name] = rescore(
            name, sealed, {a: p[mask] for a, p in arms.items()}, margins[mask], days[mask], both
        )
    compare(minutes["pooled"], {"both": summary["all"]["both"], "games": len(rows)}, "pooled")
    outcome = {
        "workload": workload,
        "selected": selected,
        "screen_passed": eligible,
        "decision": decision(eligible, summary),
        "prospective_claim": False,
    }
    compare(sealed, outcome, "decision")
    return {**outcome, "scopes": summary, "support_source": "recorded season counts only"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stress", required=True, type=Path)
    parser.add_argument("--games", required=True, type=Path)
    parser.add_argument("--decision-sha256", required=True)
    print(json.dumps(verify(**vars(parser.parse_args())), indent=2, allow_nan=False))
