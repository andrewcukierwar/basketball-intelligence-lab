"""How large is the gap between APEX and EPM's own forecasts, by season? (#1035)

``python scripts/m15_epm_gap.py FORECASTS.csv``. Diagnostic only (ADR-0001): it reads finished
forecasts and results, and nothing is fitted, chosen or tuned with it. The market's close is a
yardstick of how lucky a stretch was (ADR-0084: never an input). Whole weeks are drawn again.
"""

from __future__ import annotations

import sys

import numpy as np
import pandas as pd  # type: ignore[import-untyped]

NAMES = {
    "apex": "apex_v3_pred_home_margin",
    "epm": "epm_pred_home_margin_exact",
    "jalen": "jalen_v1_pred_home_margin",
    "close": "vegas_close_pred_home_margin",
}
PAIRS = (("apex", "epm"), ("jalen", "epm"), ("epm", "close"), ("apex", "close"))


def gap(a: np.ndarray, b: np.ndarray, weeks: np.ndarray, draws: int = 4000) -> list[float]:
    """RMSE of ``a`` less RMSE of ``b``, with a 95% interval."""
    _, code = np.unique(weeks, return_inverse=True)
    sums = np.stack([np.bincount(code, v) for v in (np.ones(len(a)), a**2, b**2)], 1)
    pick = np.random.default_rng(1035).integers(0, len(sums), (draws, len(sums)))
    n, x, y = sums[pick].sum(1).T
    spread = np.sqrt(x / n) - np.sqrt(y / n)
    told = np.sqrt(np.mean(a**2)) - np.sqrt(np.mean(b**2))
    return [round(float(v), 3) for v in (told, *np.percentile(spread, [2.5, 97.5]))]


if __name__ == "__main__":
    f = pd.read_csv(sys.argv[1], dtype={"game_id": str})
    f = f[(f.game_type == "regular_season") & f.actual_home_margin.notna()]
    f = f.dropna(subset=list(NAMES.values())).drop_duplicates("game_id")
    day = pd.to_datetime(f.date_et)
    f["week"] = day.dt.strftime("%G-%V")
    start = day.groupby(f.season).transform("min")
    opening = (day - start).dt.days < 70  # as far as 2026-27 has come
    groups = {s: f.season == s for s in sorted(f.season.unique())}
    groups |= {f"{s}, first ten weeks": r & opening for s, r in list(groups.items())}
    groups["both finished seasons"] = f.season != max(f.season)
    groups["all"] = f.season.notna()
    for name, rows in groups.items():
        g = f[rows]
        miss = {k: (g[c] - g.actual_home_margin).to_numpy() for k, c in NAMES.items()}
        rmse = {k: round(float(np.sqrt(np.mean(v**2))), 3) for k, v in miss.items()}
        print(name, len(g), rmse)
        for a, b in PAIRS:
            print(f"   {a} less {b}", gap(miss[a], miss[b], g.week.to_numpy()))
