"""Fixed historical development screen. See docs/research/m15-apex-dev-screen.md."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from lightgbm import LGBMRegressor

GROUPS = {
    "match": [f"match_{i}" for i in range(9)],
    "team": ["team_o", "team_d", "team_pace", "form_o", "form_d"],
    "rest_travel": ["schedule", "rest", "travel", "altitude"],
    "pressure": [
        "pressure_late",
        "pressure_threes",
        "shot_pressure_load",
        "shot_pressure_screens",
        "shot_pressure_late",
        "shot_pressure_threes",
    ],
    "talent": ["uncertainty", "star_max", "crowding", "extra_load"],
    "clutch": ["o_clutch", "d_clutch"],
    "factors": [
        side + "_" + k
        for side in ("o", "d")
        for k in ("shooting", "turnovers", "rebounding", "free_throws")
    ],
}


def load(root: Path) -> pd.DataFrame:
    with duckdb.connect() as db:
        f = db.execute(
            """select game_id,season_end,game_date,actual_margin,actual_total,h2_margin,h2_total,
              apex_total,v1_margin,apex_ens_v1_margin from read_parquet(?)
              where season_end between 2019 and 2024 and not is_playoffs and not is_standin
              order by game_date,game_id""",
            [str(root / "apex_v3_forecasts_2027.parquet")],
        ).fetchdf()
        m = db.execute(
            """select game_id,sum(columns('^m_')) from read_parquet(?)
                      where season_end between 2019 and 2024 group by game_id""",
            [str(root / "apex_v3_ledger_2027.parquet")],
        ).fetchdf()
    m = m.set_index("game_id").reindex(f.game_id)
    if (
        f.game_id.duplicated().any()
        or f.isna().any().any()
        or m.isna().any().any()
        or not np.allclose(m.sum(axis=1), f.h2_margin, rtol=0, atol=1e-8)
    ):
        raise ValueError("missing forecasts or inconsistent ledger")
    for name, terms in GROUPS.items():
        f[name] = m[["m_" + k for k in terms]].sum(axis=1).to_numpy()
    return f


def drift(residual: np.ndarray, dates: pd.Series, freq: str) -> np.ndarray:
    bucket = dates.dt.to_period(freq)
    stats = (
        pd.Series(residual, index=dates.index)
        .groupby(bucket)
        .agg(["sum", "size"])
        .sort_index()
        .cumsum()
        .shift(fill_value=0)
    )
    return np.asarray(bucket.map(stats["sum"] / (200 + stats["size"])), dtype=float)


def score(f: pd.DataFrame) -> dict[str, Any]:
    pieces = []
    for yr in (2022, 2023, 2024):
        train = f[f.season_end < yr]
        test = f[f.season_end == yr].copy()
        if train.empty or test.empty:
            raise ValueError("missing development season")
        features = ["h2_margin", "h2_total", *GROUPS]
        model = LGBMRegressor(
            n_estimators=30,
            learning_rate=0.03,
            num_leaves=4,
            min_child_samples=150,
            reg_lambda=10,
            random_state=1006,
            n_jobs=1,
            verbosity=-1,
        )
        model.fit(train[features], train.actual_margin - train.h2_margin)
        test["trees"] = test.h2_margin + model.predict(test[features])
        for key in GROUPS:
            test["without_" + key] = test.h2_margin - test[key]
        for target, base in (("margin", "h2_margin"), ("total", "apex_total")):
            actual = "actual_" + target
            test[target + "_past"] = test[base] + (train[actual] - train[base]).mean()
            for freq in ("D", "W-SUN", "M"):
                test[target + "_" + freq] = test[base] + drift(
                    (test[actual] - test[base]).to_numpy(), test.game_date, freq
                )
        pieces.append(test)
    ev = pd.concat(pieces)
    out: dict[str, Any] = {}
    for target, base, others in (
        (
            "margin",
            "h2_margin",
            ["v1_margin", "apex_ens_v1_margin", "trees", *["without_" + k for k in GROUPS]],
        ),
        ("total", "apex_total", ["h2_total"]),
    ):
        names = [base, *others, *[target + "_" + k for k in ("past", "D", "W-SUN", "M")]]
        err = ev[names].sub(ev["actual_" + target], axis=0).pow(2)
        byweek = err.groupby(ev.game_date.dt.to_period("W-SUN"))
        weights = np.random.default_rng(1006).multinomial(
            len(byweek), np.full(len(byweek), 1 / len(byweek)), size=2000
        )
        rms = np.sqrt(
            (weights @ byweek.sum().to_numpy()) / (weights @ byweek.size().to_numpy())[:, None]
        )
        out[target] = {
            "n": len(ev),
            "rmse": np.sqrt(err.mean()).to_dict(),
            "annual": np.sqrt(err.groupby(ev.season_end).mean()).to_dict(),
            "delta95": dict(
                zip(
                    names,
                    np.quantile(rms - rms[:, [0]], [0.025, 0.975], axis=0).T.tolist(),
                    strict=True,
                )
            ),
        }
    return out


if __name__ == "__main__":
    print(json.dumps(score(load(Path(sys.argv[1]))), indent=2, allow_nan=False))
