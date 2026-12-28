"""In-season refits, win calibration, tactical matchups, an independent arm and learned blends.

The registered plans are on #1006 and #1007. Exposed seasons only, nothing is adopted.
Run: ``python scripts/m15_model_alternatives.py REFRESH_ROOT [OUT.json]``.
"""

from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from m15_schedule_features import PRIOR_SD, SEASONS, captured, interval, periods
from scipy.optimize import minimize  # type: ignore[import-untyped]
from scipy.special import expit, logit  # type: ignore[import-untyped]

from bil.models.apex.head import fit_h2_head_with_states

# name: (attack, defence). The defence column is the opponent's.
TACTICS = {
    "rim": ("rim_freq", "rim_d"),
    "paint": ("paint_scoring", "paint_d"),
    "pick_and_roll": ("pnr_o", "pnr_d"),
    "transition": ("transition_share", "live_tov36"),
    "open_threes": ("wide_open", "perim_3pt_d"),
    "above_break": ("abovebreak", "deep_d"),
    "rebounding": ("oreb_contested", "dreb_contested"),
    "post_size": ("post_volume", "height_delta"),
    "ball_movement": ("pass_vol", "deflections"),
}


def monthly(inputs: dict[str, Any], days: Any) -> pd.DataFrame:
    """The same head, fitted again before each month on every earlier game."""
    month = days.year * 12 + days.month
    _, code = np.unique(month, return_inverse=True)
    if (np.diff(code) < 0).any():
        raise ValueError("games are not in order of date")
    late = 2024 - code.max() + code  # stand-ins for seasons, in the same order
    out = inputs | {"seasons": late, "eval_seasons": np.unique(late).tolist()}
    return fit_h2_head_with_states(**out)[0]


def calibrated(margin: Any, sigma: Any, home: Any, won: Any, seasons: Any) -> np.ndarray:
    """A slope and a home shift for the win chance, fitted on earlier seasons only."""
    z = margin / sigma
    out = np.full(len(z), np.nan)
    for season in SEASONS:
        old = (seasons < season) & (seasons >= 2017)

        def loss(w: Any, old: Any = old) -> float:
            p = np.clip(expit(w[0] * z[old] + w[1] * home[old]), 1e-9, 1 - 1e-9)
            return float(-np.mean(np.where(won[old], np.log(p), np.log1p(-p))))

        slope, shift = minimize(loss, [1.7, 0.0], method="Nelder-Mead").x
        rows = seasons == season
        out[rows] = expit(slope * z[rows] + shift * home[rows])
    return out


def tactical(root: Path, base: pd.DataFrame, inputs: dict[str, Any]) -> dict[str, Any]:
    """The captured design with nine products of team skills, each starting from zero."""
    columns = sorted({c for pair in TACTICS.values() for c in pair})
    rows = inputs["player_ids_df"][["player_id"]].copy()
    side = inputs["player_side_idx"]
    rows["d"] = pd.to_datetime(base.game_date.to_numpy()[side // 2]).date
    rows["n"] = np.arange(len(rows))
    with duckdb.connect() as db:
        db.register("rows", rows)
        skills = db.execute(
            f"""SELECT {", ".join(f"coalesce(e.{c}, 0) AS {c}" for c in columns)}
            FROM rows LEFT JOIN read_parquet(?) e
            ON e.game_date = rows.d AND e.player_id = rows.player_id ORDER BY n""",
            [str(root / "enrich_v2_2027.parquet")],
        ).fetchdf()
    if len(skills) != len(rows):
        raise ValueError("a player joined twice")
    share = inputs["player_share"]
    sides = 2 * len(base)
    team = {c: np.bincount(side, share * skills[c].to_numpy(float), sides) for c in columns}
    early = np.repeat(inputs["seasons"] < SEASONS[0], 2)
    z = {c: (v - v[early].mean()) / v[early].std() for c, v in team.items()}
    extra = []
    for attack, defence in TACTICS.values():
        home = z[attack][::2] * z[defence][1::2]
        away = z[attack][1::2] * z[defence][::2]
        extra.append(np.stack([home - away, home + away], 1))
    out = inputs.copy()
    out["x_design"] = np.concatenate([inputs["x_design"], np.stack(extra, 2)], axis=2)
    out["names"] = [*inputs["names"], *(f"tactic_{n}" for n in TACTICS)]
    out["b0"] = np.concatenate([inputs["b0"], np.zeros((2, len(TACTICS)))], axis=1)
    out["prior_sd"] = np.concatenate([inputs["prior_sd"], np.full(len(TACTICS), PRIOR_SD)])
    return out


def strength(
    base: pd.DataFrame, margin: Any, home: Any, step: float, edge: float, carry: float
) -> np.ndarray:
    """A forecast from earlier final margins alone."""
    rating: dict[int, float] = {}
    out = np.empty(len(base))
    season = None
    for i, (s, h, a) in enumerate(
        zip(base.season_end, base.home_team_id, base.away_team_id, strict=True)
    ):
        if s != season:
            rating = {t: carry * r for t, r in rating.items()}
            season = s
        out[i] = rating.get(h, 0.0) - rating.get(a, 0.0) + edge * home[i]
        miss = step * (margin[i] - out[i])
        rating[h], rating[a] = rating.get(h, 0.0) + miss, rating.get(a, 0.0) - miss
    return out


def chosen_strength(base: pd.DataFrame, margin: Any, home: Any) -> tuple[np.ndarray, Any]:
    early = (base.season_end >= 2017).to_numpy() & (base.season_end < SEASONS[0]).to_numpy()
    grid = itertools.product(
        (0.01, 0.02, 0.03, 0.05, 0.07), (1.5, 2.0, 2.5, 3.0), (0.1, 0.3, 0.5, 0.7, 0.85)
    )
    fits = {g: strength(base, margin, home, *g) for g in grid}
    best = min(fits, key=lambda g: float(np.mean((fits[g] - margin)[early] ** 2)))
    return fits[best], best


def blended(arms: Any, truth: Any, seasons: Any, ok: Any) -> tuple[np.ndarray, dict[int, Any]]:
    """Least-squares weights without a constant, from earlier seasons only."""
    out, weights = np.full(len(truth), np.nan), {}
    for season in SEASONS:
        old = ok & (seasons < season)
        w = np.linalg.lstsq(arms[old], truth[old], rcond=None)[0]
        rows = ok & (seasons == season)
        out[rows], weights[season] = arms[rows] @ w, [round(float(v), 3) for v in w]
    return out, weights


def run(root: Path) -> dict[str, Any]:
    base, inputs = captured(root)
    truth, seasons = inputs["y"], inputs["seasons"]
    margin, won = truth[:, 0], truth[:, 0] > 0
    days = pd.DatetimeIndex(base.game_date)
    weeks = days.strftime("%G-%V").to_numpy()
    home = (inputs["x_design"][:, 0, inputs["names"].index("basketball_base")] != 0).astype(float)
    parts = periods(inputs)
    regular = {k: v for k, v in parts.items() if k != "playoffs"}
    h2 = base.h2_margin.to_numpy()

    def log_loss(p: Any) -> np.ndarray:
        return -np.log(np.where(won, p, 1 - p))

    def gap(new: Any, old: Any, scale: Any = np.sqrt, among: Any = parts) -> dict[str, Any]:
        return {k: interval(new[r], old[r], weeks[r], measure=scale) for k, r in among.items()}

    def mean(x: Any) -> Any:
        return x

    def errors(found: pd.DataFrame) -> dict[str, Any]:
        return {
            "margin": gap((found.h2_margin.to_numpy() - margin) ** 2, (h2 - margin) ** 2),
            "total": gap(
                (found.h2_total.to_numpy() - truth[:, 1]) ** 2,
                (base.h2_total.to_numpy() - truth[:, 1]) ** 2,
            ),
            "log_loss": gap(
                log_loss(found.h2_win_prob.to_numpy()),
                log_loss(base.h2_win_prob.to_numpy()),
                mean,
            ),
        }

    result: dict[str, Any] = {"monthly_refits": errors(monthly(inputs, days))}

    p0 = base.h2_win_prob.to_numpy()
    p1 = calibrated(h2, base.h2_sigma.to_numpy(), home, won, seasons)
    result["win_calibration"] = {
        "log_loss": gap(log_loss(p1), log_loss(p0), mean),
        "brier": gap((p1 - won) ** 2, (p0 - won) ** 2, mean),
        "mean_chance_less_wins_before": {
            k: round(float((p0 - won)[r].mean()), 4) for k, r in parts.items()
        },
        "slope_on_own_scale": round(
            float(np.std(logit(p1[parts["regular"]])) / np.std(logit(p0[parts["regular"]]))), 3
        ),
    }

    design = tactical(root, base, inputs)
    found, _, states = fit_h2_head_with_states(**design)
    at = [states[2024].names.index(f"tactic_{n}") for n in TACTICS]
    result["tactics"] = errors(found) | {
        "margin_points_per_sd_2024": {
            n: round(float(states[2024].coeff[0, i]), 3) for n, i in zip(TACTICS, at, strict=True)
        }
    }

    own, setting = chosen_strength(base, margin, home)
    jalen_file = Path(str(root) + "-replay") / "apex_v3_forecasts_2027.parquet"
    with duckdb.connect() as db:
        saved = db.execute(
            "SELECT game_id_str, v1_margin FROM read_parquet(?)", [str(jalen_file)]
        ).fetchdf()
    v1 = saved.set_index("game_id_str").v1_margin.reindex(base.game_id_str).to_numpy(float)
    ok = np.isfinite(v1) & ~inputs["is_playoffs"]
    half = (h2 + v1) / 2
    result["independent_arm"] = {
        "step_edge_carry": setting,
        "rmse": {k: round(float(np.sqrt(np.mean((own - margin)[r] ** 2))), 4) for k, r in parts.items()},
        "error_correlation_with_h2": round(
            float(np.corrcoef((own - margin)[parts["regular"]], (h2 - margin)[parts["regular"]])[0, 1]), 4
        ),
    }  # fmt: skip
    for name, arms in {
        "h2_jalen": [h2, v1],
        "h2_own": [h2, own],
        "h2_jalen_own": [h2, v1, own],
    }.items():
        mixed, weights = blended(np.stack(arms, 1), margin, seasons, ok)
        result[f"blend_{name}"] = {
            "weights": weights,
            "less_h2": gap((mixed - margin) ** 2, (h2 - margin) ** 2, among=regular),
            "less_half_half": gap((mixed - margin) ** 2, (half - margin) ** 2, among=regular),
        }
    result["half_half_less_h2"] = gap((half - margin) ** 2, (h2 - margin) ** 2, among=regular)
    return result


if __name__ == "__main__":
    text = json.dumps(run(Path(sys.argv[1])), indent=1)
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(text + "\n")
    print(text)
