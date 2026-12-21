"""Pinned M12 v2 margin replay for the separate sub-13 experiment (#725)."""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation import m12_reference
from bil.models import m12_direct_margin_v2 as v2

RATINGS = "da75732eb1d274d3a561d9d5a7e77749b391dcda20fe75c6765d8828d67e4153"
REFERENCE = "bc9e053b4feab5c4b55dd72c74a9a9fa3621d181a55382a679ff65bbb520fb3f"
DEV = (2021, 2022)
STRESS = (2023, 2024, 2025)
COUNTS = {2021: 1230, 2022: 1230, 2023: 1230, 2024: 1225, 2025: 1225}
GOLD = (2023, 2024)
SILVER = (2025,)
SCOPES = {"2023": (2023,), "2024": (2024,), "gold": GOLD, "silver": SILVER, "all": STRESS}


@dataclass(frozen=True)
class Forecast:
    margin: float
    probability: float

    def __post_init__(self) -> None:
        if not math.isfinite(self.margin) or not 0 < self.probability < 1:
            raise ValueError("nonfinite margin or invalid probability")


def require_keys(games: Sequence[v2.GameExampleV2], forecasts: Mapping[int, Forecast]) -> None:
    ids = {g.game_id for g in games}
    if len(ids) != len(games) or ids != forecasts.keys() or not ids:
        raise ValueError("empty, duplicate or mismatched game keys")


def align_fixture(
    games: Sequence[v2.GameExampleV2], expected: Mapping[int, tuple[int, int, float]]
) -> None:
    """An ID match alone misses swapped sides, changed dates and stale finals."""
    actual = {g.game_id: (g.season, g.day.toordinal(), g.margin) for g in games}
    if not expected or len(actual) != len(games) or actual != expected:
        raise ValueError("fixture key, season, date or margin mismatch")


def load_pool(
    data: Path, ratings_csv: Path, last: int
) -> tuple[list[v2.GameExampleV2], v2.RatingsSource]:
    if last not in (DEV[-1], STRESS[-1]):
        raise ValueError("choose development or complete stress history")
    ratings = v2.load_ratings_source(ratings_csv, expected_sha256=RATINGS)
    years = list(range(2012, last + 1))
    pace, _ = v2.build_pace_rolling_extended(data, years)
    context, _ = v2.load_context_ledger(data, seasons=years)
    games, counts = v2.build_examples_v2(
        data_root=data,
        ratings=ratings,
        pace_by_game=pace,
        context_by_game=context,
        seasons=years,
        extended_universe=True,
    )
    if any(
        counts[k]
        for k in (
            "missing_context_ledger",
            "missing_minutes_provider",
            "missing_ratings_origin",
            "pace_fallback_center_flagged",
        )
    ):
        raise ValueError("incomplete warm history")
    if (
        len(games) != (16888 if last == 2025 else 13208)
        or len({g.game_id for g in games}) != len(games)
        or Counter(g.season for g in games if g.season >= 2021)
        != {y: n for y, n in COUNTS.items() if y <= last}
    ):
        raise ValueError("unexpected #686 game universe")
    return games, ratings


def score_b(pool: Sequence[v2.GameExampleV2]) -> dict[int, Forecast]:
    """Retain warm-up forecasts for earlier-season calibration and residuals."""
    scores = v2.score_all_seasons(pool, specs={v2.ARM_B: v2.ARM_SPECS[v2.ARM_B]})[v2.ARM_B]
    predictions = {
        g.game_id: Forecast(float(m), float(p))
        for season in scores.values()
        for g, m, p in zip(season.examples, season.pred, season.prob, strict=True)
    }
    require_keys(pool, predictions)
    return predictions


def stress_controls(
    fixture_dir: Path, games: Sequence[v2.GameExampleV2]
) -> tuple[dict[str, dict[int, Forecast]], float]:
    fixture = m12_reference.read_fixture(fixture_dir)
    if fixture.manifest["manifest_sha256"] != REFERENCE:
        raise ValueError("expected original #536 fixture")
    f = fixture.games
    indices = np.flatnonzero(~np.asarray(f["playoff"], dtype=bool))
    expected = {
        int(f["game_id"][i]): (int(f["season"][i]), int(f["day"][i]), float(f["margin"][i]))
        for i in indices
    }
    if len(expected) != len(indices) or len(expected) != 3680:
        raise ValueError("unexpected reference denominator")
    align_fixture(games, expected)
    # #570 convention uses the RMS sigma of all twelve projected heads.
    heads = fixture.manifest["heads"]["projected"]
    sigma = math.sqrt(sum(float(h["sigma"]) ** 2 for h in heads.values()) / len(heads))
    arms = [*fixture.manifest["arms"], "team_daily"]
    output = {
        arm: {
            int(f["game_id"][i]): Forecast(
                float(f["projected_" + arm][i]), float(f["projected_prob_" + arm][i])
            )
            for i in indices
        }
        for arm in arms
    }
    output["ten"] = normal_forecasts(
        {int(f["game_id"][i]): float(f["ensemble_all_projected"][i]) for i in indices}, sigma
    )
    return output, sigma


def normal_forecasts(margins: Mapping[int, float], sigma: float) -> dict[int, Forecast]:
    p = v2.win_prob_phi(np.array(list(margins.values()), dtype=float), sigma)
    return {k: Forecast(m, float(prob)) for (k, m), prob in zip(margins.items(), p, strict=True)}


def baseline_check(
    games: Sequence[v2.GameExampleV2], b: Mapping[int, Forecast], ten: Mapping[int, Forecast]
) -> dict[str, Any]:
    require_keys(games, b)
    require_keys(games, ten)
    checks: dict[str, Any] = {}
    for name, years in SCOPES.items():
        rows = [g for g in games if g.season in years]
        result: dict[str, Any] = {"n": len(rows)}
        for key, values in (("ten", ten), ("b", b)):
            mse = math.fsum((values[g.game_id].margin - g.margin) ** 2 for g in rows) / len(rows)
            result[key] = {"rmse": math.sqrt(mse), "mse_minus_169": mse - 169}
        checks[name] = result
    for name, ref_rmse, b_rmse in (
        ("gold", 13.934452356396376, 13.93497641071516),
        ("silver", 14.414005583987251, 14.48995229744408),
    ):
        for key, pin in (("ten", ref_rmse), ("b", b_rmse)):
            if abs(checks[name][key]["rmse"] - pin) > 1e-8:
                raise ValueError(f"{name} {key} baseline drift")
    return checks


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("data", "ratings", "fixture"):
        parser.add_argument("--" + arg, required=True, type=Path)
    args = parser.parse_args()
    pool, _ = load_pool(args.data, args.ratings, 2025)
    games = [g for g in pool if g.season in STRESS]
    predictions = score_b(pool)
    controls, _sigma = stress_controls(args.fixture, games)
    print(
        json.dumps(
            baseline_check(
                games, {g.game_id: predictions[g.game_id] for g in games}, controls["ten"]
            ),
            indent=2,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
