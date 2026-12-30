"""The APEX head without its matchup and pressure terms, and with a recent home advantage (#1033).

The plan was posted before the first fit. Exposed seasons, no market data, nothing is adopted.
``python scripts/m15_head_cleanup.py REFRESH_ROOT OUT.json [LAST MATCH,PRESSURE,HALF_LIFE]``. The last
two score one combined arm (1 removes a group; half-life in days, 0 for none). LAST 2024 scores it on
the deciding seasons, 2026 on 2024-25 and 2025-26.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from m15_context_bundle import errors, passes
from m15_schedule_features import captured
from scipy.special import expit  # type: ignore[import-untyped]

from bil.models.apex.config import PLAYOFF_WIN_LOGIT_SCALE
from bil.models.apex.head import fit_h2_head_with_states
from bil.models.apex.tipoff import PRESS_SK

PRESSURE = ("pressure_late", "pressure_threes", *PRESS_SK)
HALF_LIVES = (180.0, 365.0, 730.0)
SHRINK = 200.0  # games
CHOOSING, DECIDING, LATER = (2019, 2020, 2021), (2022, 2023, 2024), (2025, 2026)


def pruned(inputs: dict[str, Any], match: bool, pressure: bool) -> dict[str, Any]:
    """The captured design without the matchup layer, the pressure terms, or both."""
    out = inputs.copy()
    if match:
        for key in ("off_team", "def_team", "off_player", "def_player"):
            out[key] = np.zeros_like(inputs[key])  # no spread, so the layer adds exactly nothing
    if pressure:
        keep = [i for i, n in enumerate(inputs["names"]) if n not in PRESSURE]
        if len(inputs["names"]) - len(keep) != len(PRESSURE):
            raise ValueError("the head has other pressure terms now")
        out["names"] = [inputs["names"][i] for i in keep]
        out["x_design"] = inputs["x_design"][:, :, keep]
        out["b0"], out["prior_sd"] = inputs["b0"][:, keep], inputs["prior_sd"][keep]
        out["player_raw"] = {k: v for k, v in inputs["player_raw"].items() if k not in PRESSURE}
    return out


def recent_home(days: Any, home: Any, miss: Any, life: float) -> np.ndarray:
    """Points to add at home before each day: the shrunk, decayed mean of earlier misses there.

    ``home`` is the head's own home flag (0 at a neutral site, partial without fans).
    """
    out = np.zeros(len(days))
    top = weight = 0.0
    at = days[0]
    for day in np.unique(days):
        fade = 0.5 ** ((day - at) / life)
        top, weight, at = top * fade, weight * fade, day
        rows = days == day
        out[rows] = home[rows] * top / (weight + SHRINK)
        ok = rows & np.isfinite(miss)
        top += float((home[ok] * miss[ok]).sum())
        weight += float((home[ok] ** 2).sum())
    return out


def shifted(found: pd.DataFrame, shift: Any) -> pd.DataFrame:
    out = found.copy()
    out["h2_margin"] = found.h2_margin + shift
    out["h2_win_prob"] = expit(PLAYOFF_WIN_LOGIT_SCALE * out.h2_margin / found.h2_sigma)
    return out


def bias(found: pd.DataFrame, truth: Any, home: Any, parts: Any) -> dict[str, float]:
    """Mean forecast less result where there is a home side."""
    gap = found.h2_margin.to_numpy() - truth[:, 0]
    return {k: round(float(gap[r & (home > 0)].mean()), 3) for k, r in parts.items()}


def run(root: Path, last: int = 2024, final: tuple[bool, bool, float] | None = None) -> Any:
    base, inputs = captured(root, last)
    truth, seasons, po = inputs["y"], inputs["seasons"], inputs["is_playoffs"]
    home = inputs["x_design"][:, 0, inputs["names"].index("calibration")]
    days = pd.DatetimeIndex(base.game_date).map(lambda d: d.toordinal()).to_numpy()
    judged = LATER if last > DECIDING[-1] else DECIDING
    parts = {
        "regular": np.isin(seasons, judged) & ~po,
        "playoffs": np.isin(seasons, judged) & po,
        **{f"regular_{s}": (seasons == s) & ~po for s in judged},
    }

    def shift(found: pd.DataFrame, life: float) -> np.ndarray:
        # Forecasts from 2016-17 on were made from earlier seasons only.
        miss = np.where(seasons >= 2017, truth[:, 0] - found.h2_margin.to_numpy(), np.nan)
        return recent_home(days, home, miss, life)

    def summary(found: pd.DataFrame) -> dict[str, Any]:
        return errors(found, base, truth, parts) | {"home_bias": bias(found, truth, home, parts)}

    result: dict[str, Any] = {
        "seasons": judged,
        "games": {k: int(v.sum()) for k, v in parts.items()},
        "reference": {
            "margin_rmse": {
                k: round(float(np.sqrt(np.mean((base.h2_margin - truth[:, 0])[r] ** 2))), 4)
                for k, r in parts.items()
            },
            "home_bias": bias(base, truth, home, parts),
        },
    }
    if last > DECIDING[-1] and not final:
        raise ValueError("the later seasons are for the final arm only")
    if final:
        match, pressure, life = final
        found = fit_h2_head_with_states(**pruned(inputs, match, pressure))[0]
        result["final"] = {"parts": final} | summary(
            shifted(found, shift(found, life)) if life else found
        )
        result["passes"] = passes(result["final"])
        return result

    with ThreadPoolExecutor(3) as pool:
        jobs = {
            name: pool.submit(fit_h2_head_with_states, **pruned(inputs, *cut))
            for name, cut in {
                "no_match": (True, False),
                "no_pressure": (False, True),
                "no_both": (True, True),
            }.items()
        }
        fits = {k: j.result()[0] for k, j in jobs.items()}
    early = np.isin(seasons, CHOOSING) & ~po

    def chosen(found: pd.DataFrame) -> tuple[float, dict[str, float]]:
        tried = {
            h: float(
                np.sqrt(np.mean((found.h2_margin + shift(found, h) - truth[:, 0])[early] ** 2))
            )
            for h in HALF_LIVES
        }
        return min(tried, key=lambda h: tried[h]), {str(k): round(v, 4) for k, v in tried.items()}

    for name, found in (("recent_home", base), ("clean", fits["no_both"])):
        life, tried = chosen(found)
        fits[name] = shifted(found, shift(found, life))
        result[f"half_life_{name}"] = {"chosen": life, "rmse_2019_21": tried}
    result["arms"] = {k: summary(f) for k, f in fits.items()}
    result["passes"] = {k: passes(v) for k, v in result["arms"].items()}
    mean = result["reference"]["home_bias"]["regular"]
    result["bias_smaller"] = {
        k: abs(v["home_bias"]["regular"]) < abs(mean) for k, v in result["arms"].items()
    }
    by_season = {}
    for s in range(2017, last + 1):
        rows = (seasons == s) & ~po & (home > 0)
        by_season[s] = {
            "real_home_margin": round(float(truth[rows, 0].mean()), 2),
            "forecast": round(float(base.h2_margin.to_numpy()[rows].mean()), 2),
        }
    result["home_edge_by_season"] = by_season
    return result


if __name__ == "__main__":
    out = Path(sys.argv[2])
    if len(sys.argv) > 3:
        match_, pressure_, life_ = sys.argv[4].split(",")
        said = run(Path(sys.argv[1]), int(sys.argv[3]), (match_ == "1", pressure_ == "1", float(life_)))  # fmt: skip
    else:
        said = run(Path(sys.argv[1]))
    with out.open("x") as handle:
        handle.write(json.dumps(said, indent=1) + "\n")
    print(json.dumps(said, indent=1))
