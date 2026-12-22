"""Compare the eight frozen arms of #785 to #787 on the same games (#788). It fits nothing."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from hashlib import sha256
from pathlib import Path
from typing import Any

import numpy as np

from bil.market_aware import contract as c
from bil.market_aware.corrections import compare
from bil.market_aware.study import DECIDING, LATER, PURE_MODEL, load_games

# Reviewed output of each registered run.
FORECASTS = {
    785: "23726449385b8e5bcfade6cbfc215dfa31e38519d025d38b247fb2de82683525",
    786: "26be7c8b8724b742f6da74e9dc22e5c1a93b85e87afe9ad11699a1fe6ba12c93",
    787: "1e47d619be4260d5d5db23b367739c58ecadedf801c9292236120814165e6307",
}
# Letter in the issue: (run, column in that run's file).
ARMS = {
    "B_results": (787, "results"),
    "C_gaps": (787, "gaps"),
    "D_both": (787, "both"),
    "E_bayes_results": (786, "results"),
    "F_bayes_joint": (786, "joint"),
    "G_implied_ratings": (785, "market"),
    "H_context": (787, "context"),
    "H_trees": (787, "trees"),
}
PAIRS = (("F_bayes_joint", "E_bayes_results"), ("D_both", "B_results"))
BINS = 10


def load_forecasts(path: Path, digest: str) -> dict[str, dict[str, Any]]:
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise c.ContractError("forecast file digest mismatch")
    body = json.loads(raw)
    if body.get("lineage") != c.MARKET:
        raise c.ContractError("not a Market-Aware forecast file")
    return {r["game_id"]: r for r in body["rows"]}


def calibration_gap(p: np.ndarray, won: np.ndarray) -> float:
    """Average distance between forecast and actual win rate over ten equal bins."""
    at = np.minimum((p * BINS).astype(int), BINS - 1)
    gaps = [abs(float(p[at == b].sum() - won[at == b].sum())) for b in range(BINS)]
    return float(sum(gaps) / len(p))


def groups(games: Sequence[Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    """Fixed slices, applied to every arm alike."""

    def v10(g: Mapping[str, Any]) -> float:
        return abs(float(g["forecasts"][PURE_MODEL][0]))

    return {
        "before_january": [g for g in games if g["game_date"][5:7] in ("10", "11", "12")],
        "january_on": [g for g in games if g["game_date"][5:7] not in ("10", "11", "12")],
        "v10_within_3": [g for g in games if v10(g) < 3.0],
        "v10_beyond_8": [g for g in games if v10(g) >= 8.0],
        "lineup_news_4": [g for g in games if abs(g["news"]) >= 4.0],
    }


def run(games: Sequence[Mapping[str, Any]], files: Mapping[int, Path]) -> dict[str, Any]:
    games = [g for g in games if PURE_MODEL in g["forecasts"]]
    loaded = {i: load_forecasts(files[i], digest) for i, digest in FORECASTS.items()}
    fc: dict[str, dict[str, Sequence[float]]] = {
        "A_v10": {g["game_id"]: g["forecasts"][PURE_MODEL] for g in games}
    }
    for arm, (issue, column) in ARMS.items():
        fc[arm] = {g["game_id"]: loaded[issue][g["game_id"]][column][:2] for g in games}
    pairs = [*PAIRS, *((a, "A_v10") for a in ARMS)]
    periods = {"deciding": DECIDING, "later": LATER} | {str(s): (s,) for s in (*DECIDING, *LATER)}
    rows = {p: [g for g in games if g["season"] in s] for p, s in periods.items()}
    out: dict[str, Any] = {
        "issue": 788,
        "lineage": c.MARKET,
        "prospective_claim": False,
        "inputs": {str(k): v for k, v in FORECASTS.items()},
        "scores": {p: compare(r, fc, pairs) for p, r in rows.items()},
        "groups": {
            p: {k: compare(g, fc, pairs) for k, g in groups(rows[p]).items() if g}
            for p in ("deciding", "later")
        },
    }
    for p in ("deciding", "later"):
        won = np.array([g["margin"] > 0 for g in rows[p]], dtype=np.float64)
        for arm, f in fc.items():
            probability = np.array([f[g["game_id"]][1] for g in rows[p]])
            out["scores"][p]["arms"][arm]["calibration_gap"] = calibration_gap(probability, won)
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("games", "ratings-run", "bayes-run", "regression-run", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    a = parser.parse_args(argv)
    files = {785: a.ratings_run, 786: a.bayes_run, 787: a.regression_run}
    record = run(load_games(a.games), files)
    c._write_once(a.output, json.dumps(record, indent=1, sort_keys=True).encode())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
