"""Locked Tier A attribution of the already registered #129 head comparison.

No model or calibrator is trained here. The archived #129 head already trained on
2023-24. Its frozen versus chronological head is compared on the same 2024-25
regular key set. Mean-only and residual-scale-only substitution are diagnostic
contrasts, never candidates. Margins come from the pinned #36 team log. All arms
retain the incumbent player forecasts; no external EPM or 2025-26/2026-27 access.
"""

import argparse
import csv
import hashlib
import json
from datetime import date
from pathlib import Path

import numpy as np
from scipy.stats import norm

from bil.features.box_build import TEAM_LOG
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.rapm.multiseason import SEASON_PINS
from bil.models.team_outcomes import calibration, metrics, normal_cdf, paired, team_games


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_digest(path: Path, expected: str) -> None:
    if digest(path) != expected:
        raise ValueError(f"Archive digest differs from its pin: {path.name}")


def audit(data: Path) -> dict:
    candidate_manifest = (
        Path(__file__).resolve().parents[1] / "docs/research/epm-candidate-manifest-v1.json"
    )
    archive = data / "processed/team_outcomes/issue-129-v1"
    candidate = json.loads(candidate_manifest.read_text())

    expected = next(
        v
        for k, v in candidate.items()
        if isinstance(v, dict) and "team_outcomes/issue-129-v1/results.json" in v
    )
    for filename in ("manifest.json", "results.json"):
        verify_digest(archive / filename, expected[f"team_outcomes/issue-129-v1/{filename}"])
    manifest = json.loads((archive / "manifest.json").read_text())
    verify_digest(archive / "predictions.csv", manifest["outputs"]["predictions.csv"])
    receipt = json.loads((archive / "results.json").read_text())
    addendum = parse_config(ADDENDUM.read_text())
    season = 2024
    pin = addendum["box_logs"][str(season)]
    directory = (data / "raw") / SEASON_PINS[season].label / pin["snapshot"]
    snapshot = directory / "snapshot.json"
    verify_digest(snapshot, pin["sha256"])
    team_pin = next(
        a["sha256"] for a in json.loads(snapshot.read_text())["artifacts"] if a["name"] == TEAM_LOG
    )
    verify_digest(directory / TEAM_LOG, team_pin)
    games = {
        g.game_id: g
        for g in team_games(directory, season)[0]
        if not g.playoff and g.home and g.away
    }
    with (archive / "predictions.csv").open() as fp:
        rows = [
            r for r in csv.DictReader(fp) if int(r["season"]) == season and r["game_id"] in games
        ]
    if {r["game_id"] for r in rows} != set(games) or len(rows) != len(games) or len(games) != 1225:
        raise ValueError("Forecasts and outcomes do not match the registered 1,225 game keys")
    if not all(
        r["home"] == games[r["game_id"]].home
        and r["away"] == games[r["game_id"]].away
        and date.fromisoformat(r["date"]) == games[r["game_id"]].day
        for r in rows
    ):
        raise ValueError("Home, away or game date differs between forecasts and outcomes")
    y = np.array([games[r["game_id"]].margin for r in rows], dtype=float)
    weeks = np.array([(date.fromisoformat(r["date"]).toordinal() - 1) // 7 for r in rows])
    clusters = {"game": np.arange(len(rows)), "week": weeks}
    unique_weeks = np.unique(weeks)
    groups = [np.flatnonzero(weeks == k) for k in unique_weeks]
    draw = np.random.default_rng(39).integers(0, len(groups), size=(2000, len(groups)))
    boot = [np.concatenate([groups[i] for i in pick]) for pick in draw]
    wins = (y > 0).astype(float)
    out = {"games": len(y), "weeks": len(unique_weeks), "team_log_sha256": team_pin}
    ei_forecasts = {}
    for arm, source in (("ei_daily", "ei"), ("team_daily", "team_rating")):
        first = receipt["matched_calibration"][source]
        second = receipt["strict_calibration"]["daily"][source]
        x = np.array([float(r[f"{arm}_raw"]) for r in rows])
        coefficients = {
            "frozen": first,
            "archived_strict": second,
            "new_mean_only": {**first, "a": second["a"], "b": second["b"]},
            "new_spread_only": {**first, "sigma": second["sigma"]},
        }
        out[arm] = {}
        forecasts = {}
        for name, c in coefficients.items():
            margin = c["a"] + c["b"] * x
            p_home = normal_cdf(margin / c["sigma"])
            forecasts[name] = (margin, p_home)
            m = metrics(y, margin, p_home)
            calibration_stats = m.pop("calibration")
            slope = calibration_stats["slope"]
            result = {
                **c,
                **m,
                "slope": slope,
                "intercept": calibration_stats["intercept"],
                "empirical_80_margin_coverage": float(
                    (np.abs(y - margin) <= norm.ppf(0.9) * c["sigma"]).mean()
                ),
                "mean_predicted_home_win": float(p_home.mean()),
                "observed_home_win": float(wins.mean()),
            }
            if name in ("frozen", "archived_strict"):
                e = "evaluation_frozen_2024_25" if name == "frozen" else "evaluation_strict_2024_25"
                archived_slope = receipt[e]["regular"]["pooled"][arm]["calibration"]["slope"]
                if not abs(slope - archived_slope) < 1e-6:
                    raise ValueError(f"Slope does not reproduce archived {arm} {name} at 1e-6")
                result["slope_week_ci95"] = np.percentile(
                    [calibration(p_home[i], wins[i])["slope"] for i in boot], [2.5, 97.5]
                ).tolist()
            if name != "frozen":
                result["vs_same_arm_frozen"] = paired(
                    y, forecasts[name], forecasts["frozen"], clusters
                )
            out[arm][name] = result
        if arm == "ei_daily":
            ei_forecasts = forecasts
        else:
            out["archived_strict_ei_vs_archived_strict_team"] = paired(
                y, ei_forecasts["archived_strict"], forecasts["archived_strict"], clusters
            )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path, help="Path to the local private data archive")
    args = parser.parse_args()
    print(json.dumps(audit(args.data), indent=2))


if __name__ == "__main__":
    main()
