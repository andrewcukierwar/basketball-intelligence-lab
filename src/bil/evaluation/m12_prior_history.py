"""How much history the M12 v2 prior should use (#699).

Protocol: docs/research/m12-prior-history-protocol.md. Reads #684's cached panel, features and
season targets, and calls its frozen fold evaluator unchanged.
"""

from __future__ import annotations

import argparse
import gc
import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.models import m12_impact_v2 as v2
from bil.models.m12_v2_panel import load_panel_v2_from_cache

CHOOSE = (2014, 2015, 2016, 2018, 2019, 2020)
LAST_TARGET = 2022  # #684 built season targets this far
CONFIRM = (2021, 2022)
REPORT = (2023, 2024, 2025)
OPENING_DAYS = 30
FloatArray = NDArray[np.float64]


@dataclass(frozen=True)
class History:
    factor: str
    last: int | None = None
    era: float | None = 6.0
    weight: float = 1000.0
    start: int = 2

    def seasons(self, season: int) -> tuple[int, ...]:
        every = tuple(range(2003, season - self.start))
        return every if self.last is None else every[-self.last :]


ARMS = {
    "base": History("base"),
    "last_1": History("window", last=1),
    "last_3": History("window", last=3),
    "last_6": History("window", last=6),
    "era_3": History("era", era=3.0),
    "era_none": History("era", era=None),
    "weight_250": History("weight", weight=250.0),
    "weight_4000": History("weight", weight=4000.0),
    "start_1": History("start", start=1),
    "start_3": History("start", start=3),
}


def combine(names: Sequence[str]) -> History:
    """One arm that takes each winning factor from its own arm."""
    chosen = {ARMS[n].factor: ARMS[n] for n in names}
    base = ARMS["base"]
    return History(
        "combined",
        last=chosen.get("window", base).last,
        era=chosen.get("era", base).era,
        weight=chosen.get("weight", base).weight,
        start=chosen.get("start", base).start,
    )


@contextmanager
def prior_weight(value: float) -> Iterator[None]:
    before = v2.PRIOR_WEIGHT_SCALE
    v2.PRIOR_WEIGHT_SCALE = value
    try:
        yield
    finally:
        v2.PRIOR_WEIGHT_SCALE = before


def score(season: int, arms: Mapping[str, History], cache: Path, store: Any, targets: Any) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    """Per-week squared-error sums for each arm on one season, over identical possessions."""
    panel, _ = load_panel_v2_from_cache(cache, list(range(2003, season + 1)))
    out: dict[str, Any] = {}
    for start in sorted({a.start for a in arms.values()}):
        # The fold only needs the latest prior season to police overlap with the residual window.
        fold = v2.build_fold_data_v2(panel, season, tuple(range(2003, season - start)), season - start)  # noqa: E501  # fmt: skip
        for name, arm in arms.items():
            seasons = arm.seasons(season)
            if arm.start != start or seasons[-1] > LAST_TARGET:
                continue
            examples = v2.build_prior_examples_from_store(store, targets, seasons, variant="raw_context")  # noqa: E501  # fmt: skip
            with prior_weight(arm.weight):
                prior = v2.fit_priors_v2(examples, season, era_half_life=arm.era)
            config = v2.ArmConfig(name, use_context=True, decay_half_life=730.0, prior_seasons=seasons)  # noqa: E501  # fmt: skip
            out[name] = weekly(fold, v2.evaluate_fold_v2(fold, store, prior, config))
        del fold
        gc.collect()
    if season in CONFIRM and "base" in arms:
        out["A1"] = a1(panel, season, tuple(range(2003, season - 2)), season - 2, store, targets)
        out["A1_v1_history"] = a1(panel, season, (2019,), 2020, store, targets)
    return out


def a1(panel: Any, season: int, priors: tuple[int, ...], start: int, store: Any, targets: Any) -> Any:  # noqa: E501  # fmt: skip
    fold = v2.build_fold_data_v2(panel, season, priors, start)
    examples = v2.build_prior_examples_from_store(store, targets, priors, variant="raw_nocontext")
    prior = v2.fit_priors_v2(examples, season, mode="rate17", use_rookie=False)
    config = v2.ArmConfig("A1", learner="v1", prior_seasons=priors)
    return weekly(fold, v2.evaluate_fold_v2(fold, store, prior, config))


def weekly(fold: Any, result: Any) -> dict[str, list[float]]:
    rows = fold.eval_rows_local
    loss = (result.y_eval - result.pred_combined) ** 2
    prior = (result.y_eval - result.pred_prior_only) ** 2
    opening = fold.known[rows] < fold.known[rows].min() + OPENING_DAYS
    weeks, at = np.unique(result.week_codes, return_inverse=True)

    def total(x: Any) -> list[float]:
        return [float(v) for v in np.bincount(at, x, weeks.size)]

    return {"week": [float(w) for w in weeks], "n": total(np.ones(loss.size)), "loss": total(loss),
            "prior_only": total(prior), "opening_n": total(opening.astype(float)),
            "opening_loss": total(np.where(opening, loss, 0.0))}  # fmt: skip


def contrast(folds: Mapping[int, Any], seasons: Sequence[int], arm: str, base: str, loss: str = "loss", n: str = "n") -> dict[str, Any]:  # noqa: E501  # fmt: skip
    """Pooled MSE difference, resampling weeks."""
    # Only 2025's one-season start is allowed to be missing: its target season was never built.
    have = [s for s in seasons if not (s == 2025 and arm == "start_1")]
    size: FloatArray = np.concatenate(
        [np.asarray(folds[s][base][n], dtype=np.float64) for s in have]
    )
    if any(folds[s][arm][k] != folds[s][base][k] for s in have for k in ("week", n)):
        raise ValueError("arms were scored on different possessions")
    gap = np.concatenate([np.subtract(folds[s][arm][loss], folds[s][base][loss]) for s in have])
    rng = np.random.default_rng(535)
    draw = rng.integers(0, size.size, (10_000, size.size))
    below: FloatArray = np.asarray(np.maximum(size[draw].sum(1), 1.0), dtype=np.float64)
    moved: FloatArray = np.asarray(gap[draw].sum(1), dtype=np.float64)
    low, high = np.quantile(moved / below, [0.025, 0.975])
    return {"delta": float(gap.sum() / size.sum()), "ci95": [float(low), float(high)],
            "folds": {s: (sum(folds[s][arm][loss]) - sum(folds[s][base][loss])) / sum(folds[s][base][n]) for s in have}}  # noqa: E501  # fmt: skip


def winners(folds: Mapping[int, Any]) -> list[str]:
    """Each factor's lowest-error arm, if its interval against the base is below zero."""
    best: dict[str, tuple[float, str, float]] = {}
    for name, arm in ARMS.items():
        if name != "base":
            c = contrast(folds, CHOOSE, name, "base")
            made = (c["delta"], name, c["ci95"][1])
            best[arm.factor] = min(best.get(arm.factor, made), made)
    return [name for _, name, high in best.values() if high < 0]


def recommended(folds: Mapping[int, Any]) -> bool:
    """The combined arm must beat the base while choosing and clearly when confirming."""
    return bool(
        contrast(folds, CHOOSE, "combined", "base")["delta"] < 0
        and contrast(folds, CONFIRM, "combined", "base")["ci95"][1] < 0
    )


def summary(folds: Mapping[int, Any], arms: Sequence[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for label, seasons in (("choose", CHOOSE), ("confirm", CONFIRM), ("report", REPORT)):
        out[label] = {
            a: {"all": contrast(folds, seasons, a, "base"),
                "openings": contrast(folds, seasons, a, "base", "opening_loss", "opening_n"),
                "prior_only": contrast(folds, seasons, a, "base", "prior_only")}
            for a in arms
        }  # fmt: skip
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("score", "choose"))
    parser.add_argument("--panel", type=Path)
    parser.add_argument("--issue-684", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seasons", type=int, nargs="*", default=[*CHOOSE, *CONFIRM, *REPORT])
    parser.add_argument("--combined", action="store_true", help="score the combined winner only")
    args = parser.parse_args(argv)
    args.output.mkdir(parents=True, exist_ok=True)

    def read(prefix: str) -> dict[int, Any]:
        return {int(p.stem.split("-")[1]): json.loads(p.read_text()) for p in sorted(args.output.glob(f"{prefix}-*.json"))}  # noqa: E501  # fmt: skip

    if args.command == "score":
        arms: Mapping[str, History] = ARMS
        if args.combined:
            arms = {"combined": combine(winners(read("arms")))}
        store = v2.FeatureStore(args.issue_684 / "feature-store")
        targets = v2.SeasonTargetsStore(args.issue_684 / "season-targets-v2")
        for season in args.seasons:
            made = score(season, arms, args.panel, store, targets)
            path = args.output / f"{'combined' if args.combined else 'arms'}-{season}.json"
            with path.open("x", encoding="utf-8") as stream:
                json.dump(made, stream)
            print(season, "done", flush=True)
        return 0
    folds = read("arms")
    for season, extra in read("combined").items():
        folds[season].update(extra)
    names = [a for a in (*ARMS, "combined") if a != "base" and all(a in folds[s] for s in CHOOSE)]
    result: dict[str, Any] = {"winners": winners(folds), "combined_recommended": recommended(folds), "arms": summary(folds, names),
              "v1_history": contrast(folds, CONFIRM, "A1_v1_history", "A1")}  # fmt: skip
    with (args.output / "results.json").open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=1)
    print(result["winners"], result["combined_recommended"])
    for label, block in result["arms"].items():
        for name, c in block.items():
            print(label, name, *(f"{k} {v['delta']:+.2f} [{v['ci95'][0]:+.2f},{v['ci95'][1]:+.2f}]" for k, v in c.items()))  # noqa: E501  # fmt: skip
    print("v1 history", result["v1_history"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
