"""The replica against and beside APEX and JALEN: the main test of #1047.

    python scripts/m15_replica_final.py UPSTREAM JALEN FORECASTS PRIOR LAYER OUT

LAYER holds the game layer's files up to 2023-24, made by ``m15_game_layer.py --last 2024``.
FORECASTS are the stored walk-forward margins of APEX's H2 head and JALEN v1. The replica's forecast
is its ratings times T-30 minutes in a small game model, refitted weekly on earlier games since
2016-17. Main test, once, on the regular season of 2021-24: equal thirds of the three against APEX
and JALEN 50/50. No EPM value and no market data is read.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import duckdb
import m15_game_layer as layer
import m15_stage2 as first
import m15_thin_slice as thin
import numpy as np

from bil.models import slice_1038 as sl

SEASONS, LAST = (2022, 2023, 2024), 2024
GAMES = 3690  # the whole regular season of all three
LEARN = 2019  # first season behind the learned weights
HALF, THIRDS = "APEX + JALEN", "equal thirds"


def stacked(parts: np.ndarray, y: np.ndarray, week: np.ndarray, start: int) -> np.ndarray:
    """Learned weights that add up to one and may be negative, from earlier weeks; a leaning to equal parts."""
    out = np.full(len(y), np.nan)
    base = parts.mean(1)
    x = parts[:, 1:] - parts[:, :1]
    centre = np.full(x.shape[1], 1 / parts.shape[1])
    for w in np.unique(week[week >= start]):
        old, now = week < w, week == w
        gram = x[old].T @ x[old] + 1000 * np.eye(x.shape[1])
        beta = centre + np.linalg.solve(gram, x[old].T @ (y[old] - base[old]))
        out[now] = parts[now, 0] + x[now] @ beta
    return out


def test(upstream: Path, jalen: Path, forecasts: Path, root: Path, prior: Path, made: Path, out: Path) -> dict[str, Any]:  # fmt: skip
    if (out / "final.json").exists():
        raise SystemExit("the main test is run once")
    game_day = layer.write(prior, made, LAST)
    t, _ = first.listed(upstream, jalen, root, made / "on", LAST)
    y, week, _ = first.results(upstream, t, (2017, LAST))
    begin = int(week[t["season"] == LEARN].min())
    x = np.column_stack([t["new"], t["at home"], t["rest"]])
    replica = sl.head(x, y, week, begin, 0, 0.0)
    c = duckdb.execute(f"""SELECT game_id::BIGINT game, h2_margin, v1_margin FROM '{forecasts}'
        WHERE season_end <= {LAST} ORDER BY 1""").fetchnumpy()
    game = np.asarray(c["game"])
    if (np.diff(game) <= 0).any():
        raise ValueError("a game is stored twice")
    spot = np.minimum(np.searchsorted(game, t["game"]), len(game) - 1)
    there = game[spot] == t["game"]
    stored = {k: np.where(there, np.ma.filled(c[v].astype(float), np.nan)[spot], np.nan) for k, v in (("APEX", "h2_margin"), ("JALEN", "v1_margin"))}  # fmt: skip
    f = {"replica": replica, **stored}
    f[HALF] = (f["APEX"] + f["JALEN"]) / 2
    f[THIRDS] = (f["replica"] + f["APEX"] + f["JALEN"]) / 3
    f["replica + APEX"] = (f["replica"] + f["APEX"]) / 2
    some = t["regular"] & ~np.isnan(f[THIRDS])
    learned = np.full(len(y), np.nan)
    three = np.column_stack([f[k] for k in ("replica", "APEX", "JALEN")])[some]
    learned[some] = stacked(three, y[some], week[some], int(week[t["season"] == SEASONS[0]].min()))
    f["learned weights"] = learned
    use = some & np.isin(t["season"], SEASONS)
    if use.sum() != GAMES or not all(np.isfinite(v[use]).all() for v in f.values()):
        raise ValueError(f"{use.sum()} games with all forecasts, not the {GAMES} frozen")
    square = {k: (y - v)[use] ** 2 for k, v in f.items()}
    many = first.drawn(week[use], square, np.ones(int(use.sum())))
    season = t["season"][use]
    said: dict[str, Any] = {"games": int(use.sum()), "regular-season games left out": int((t["regular"] & np.isin(t["season"], SEASONS)).sum() - use.sum()), "game-day weights": game_day["on"]}  # fmt: skip
    for k, v in square.items():
        gap = np.sqrt(many[k]) - np.sqrt(many[HALF])
        said[k] = {"rmse": float(np.sqrt(v.mean())), f"against {HALF}": float(np.sqrt(v.mean()) - np.sqrt(square[HALF].mean())),
                   "interval": np.quantile(gap, [0.025, 0.975]).tolist(),
                   "by season": {int(s): float(np.sqrt(v[season == s].mean()) - np.sqrt(square[HALF][season == s].mean())) for s in SEASONS}}  # fmt: skip
    miss = np.column_stack([(y - f[k])[use] for k in ("replica", "APEX", "JALEN")])
    said["correlation of errors: replica, APEX, JALEN"] = np.corrcoef(miss.T).round(4).tolist()
    said["passes"] = bool(said[THIRDS]["interval"][1] < 0)
    out.mkdir(parents=True, exist_ok=True)
    (out / "final.json").write_text(json.dumps(said, indent=1))
    return said


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=thin.ROOT)
    for name in ("upstream", "jalen", "forecasts", "prior", "layer", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    print(json.dumps(test(a.upstream, a.jalen, a.forecasts, a.repo_root, a.prior, a.layer, a.out), indent=1))  # fmt: skip


if __name__ == "__main__":
    main()
