"""EPM+ v2 (#810): Estimated Skills, a skill box prior, and separate O/D informed RAPM."""

from __future__ import annotations

import numpy as np

from bil.models.plus2 import core
from bil.models.plus2 import prior as pr
from bil.models.plus2.skills import STATS, Skills

#: the replica's own shape (``raw|W5-H365|4000_4000``)
HALF_LIFE = 365.0
PENALTY = 4000.0
PENALTY_GRID = (1000.0, 2000.0, 4000.0, 8000.0, 16000.0)
HALF_LIFE_GRID = (180.0, 365.0, 730.0)
LUCK = 1.0


def build(context: pr.Context) -> tuple[dict[str, core.TableRatings], dict[str, object]]:
    store = context.store
    skills = Skills(store)

    def raw(player: int, season: int, day: int) -> pr.FloatArray:
        return np.asarray(
            np.r_[store.box_rates(player, season, day), store.bio(player, season, day)[:4]]
        )

    def raw_rich(player: int, season: int, day: int) -> pr.FloatArray:
        return np.asarray(np.r_[raw(player, season, day), store.tier_f(player, season, day)])

    def skill(player: int, season: int, day: int) -> pr.FloatArray:
        estimate, evidence = skills.estimate(player, season, day)
        return np.asarray(np.r_[estimate, np.log1p(evidence), store.bio(player, season, day)])

    def skill_rich(player: int, season: int, day: int) -> pr.FloatArray:
        return np.asarray(np.r_[skill(player, season, day), store.tier_f(player, season, day)])

    priors = {
        name: pr.SeasonPriors(context, features)
        for name, features in (
            ("raw", raw),
            ("raw_rich", raw_rich),
            ("skill", skill),
            ("skill_rich", skill_rich),
        )
    }
    cached = {name: pr.WeeklyCache(model) for name, model in priors.items()}

    pairs = [(o, d) for o in PENALTY_GRID for d in PENALTY_GRID]
    tuning: dict[tuple[float, float, float], float] = {}
    for half_life in HALF_LIFE_GRID:
        fits = pr.refit(context, cached["skill_rich"], pr.tuning_days(context), half_life, pairs)
        for pair, fit in zip(pairs, fits, strict=True):
            tuning[half_life, *pair] = pr.tune_error(context, fit)
    best_half_life, best_o, best_d = min(tuning, key=lambda k: tuning[k])

    days = pr.serving_days(context)
    specs = {
        "native_replica": ("raw", HALF_LIFE, PENALTY, PENALTY, 0.0),
        "data_refresh": ("raw_rich", HALF_LIFE, PENALTY, PENALTY, 0.0),
        "skills": ("skill", HALF_LIFE, PENALTY, PENALTY, 0.0),
        "skills_tierf": ("skill_rich", HALF_LIFE, PENALTY, PENALTY, 0.0),
        "skills_tierf_od": ("skill_rich", best_half_life, best_o, best_d, 0.0),
        "skills_tierf_od_luck": ("skill_rich", best_half_life, best_o, best_d, LUCK),
    }
    out = {}
    for name, (which, half_life, lam_o, lam_d, luck) in specs.items():
        target = context.poss.target(luck)
        (served,) = pr.refit(context, cached[which], days, half_life, [(lam_o, lam_d)], target)
        out[name] = pr.ratings(f"epm_v2plus_{name}", served)
    audit = {
        "skill_decay": dict(zip([s for s, _ in STATS], skills.decay.tolist(), strict=True)),
        "skill_padding": dict(zip([s for s, _ in STATS], skills.pad.tolist(), strict=True)),
        "prior_penalty": {name: model.penalty for name, model in priors.items()},
        "tuned": {"half_life": best_half_life, "lambda_o": best_o, "lambda_d": best_d},
        "tuning_grid_size": len(tuning),
    }
    return out, audit
