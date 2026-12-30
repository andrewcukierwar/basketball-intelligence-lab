"""Gap audit against private EPM exports: offense, defense and what they are made of (#1047)

    python scripts/m15_epm_audit_ratings.py UPSTREAM SKILLS SECOND EXPORTS OUT

Compares the second design (#1044), its prior and APEX with EPM on the same mornings of 2023-24:
agreement, spread, tilt by height and playing time, and how much ratings move. Then it asks how much
of EPM's ratings its own published skills explain, linearly and with trees. That reads its form
(ADR-0148); no coefficient is stored or enters a model. Prints aggregates only.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import duckdb
import lightgbm as lgb  # type: ignore[import-untyped]
import numpy as np
import pandas as pd

DATES = ("2023-10-25", "2023-12-01", "2024-01-16", "2024-01-17", "2024-01-18", "2024-02-08", "2024-02-09", "2024-02-21", "2024-02-23", "2024-04-15", "2024-06-18")  # fmt: skip
SIDES = {"offense": "o", "defense": "d", "total": "t"}


def dated(t: pd.DataFrame, v: pd.DataFrame) -> pd.DataFrame:
    t, v = (p.assign(date=p.date.astype("datetime64[ns]")).sort_values("date") for p in (t, v))
    return pd.merge_asof(t, v, on="date", by="player_id", tolerance=pd.Timedelta("21D"))


def load(a: argparse.Namespace) -> pd.DataFrame:
    e = pd.concat(
        pd.read_csv(a.exports / "structure" / f"epm_expected_{d}.csv").assign(date=pd.Timestamp(d)) for d in DATES
    ).rename(columns={"nba_id": "player_id", "oepm": "EPM o", "depm": "EPM d"})  # fmt: skip
    apex = duckdb.execute(f"""SELECT player_id, game_date::TIMESTAMP date, o_rating "APEX o", d_rating "APEX d"
        FROM '{a.upstream}/ratings_apex_daily_2027.parquet' WHERE season_end = 2024""").df()
    with np.load(a.second) as z, np.load(a.skills / "rows.npz") as r:
        at = r["season"] == 2024
        v = pd.DataFrame(z["value"][at], columns=["second o", "second d", "prior o", "prior d"])
        v["player_id"], v["date"] = r["player"][at], pd.Timestamp("1990-01-01") + pd.to_timedelta(r["day"][at], "D")  # fmt: skip
        v["age"] = r["age"][at]
        size = r["traits"][at]
        # Stored as height, its square, and weight less height
        v["trait 0"], v["trait 1"] = size[:, 0], size[:, 2] + size[:, 0]
        v = v.dropna(subset=["second o"])
    t = dated(dated(e, apex), v)
    for s in ("EPM", "APEX", "second", "prior"):
        t[f"{s} t"] = t[f"{s} o"] + t[f"{s} d"]
    return t


def agree(t: pd.DataFrame, a: str, b: str) -> dict[str, float]:
    z = t[[a, b, "p_mpg"]].dropna()
    w = z.p_mpg.to_numpy()
    c = np.cov(z[[a, b]].T, aweights=w)
    return {"r": c[0, 1] / np.sqrt(c[0, 0] * c[1, 1]), "spread over EPM's": np.sqrt(c[0, 0] / c[1, 1]),
            "mean less EPM's": float(np.average(z[a] - z[b], weights=w))}  # fmt: skip


def explained(t: pd.DataFrame, y: str, x: list[str]) -> dict[str, float]:
    """Out-of-player share of a rating explained by some columns."""
    z = t.dropna(subset=[y, *x])
    fold = z.player_id.to_numpy() % 5
    w = z.p_mpg.to_numpy()
    made = {k: np.zeros(len(z)) for k in ("linear", "trees")}
    X = z[x].to_numpy(float)
    X = (X - X.mean(0)) / X.std(0)
    v = z[y].to_numpy()
    for f in range(5):
        old = fold != f
        d = np.column_stack([np.ones(len(z)), X])
        r = np.sqrt(w[old])[:, None]
        made["linear"][~old] = d[~old] @ np.linalg.lstsq(d[old] * r, v[old] * r[:, 0], rcond=None)[0]  # fmt: skip
        m = lgb.LGBMRegressor(n_estimators=400, learning_rate=0.03, num_leaves=15, min_child_samples=60, verbose=-1, n_jobs=2, random_state=0)  # fmt: skip
        made["trees"][~old] = m.fit(X[old], v[old], sample_weight=w[old]).predict(X[~old])
    level = np.average((v - np.average(v, weights=w)) ** 2, weights=w)
    return {k: float(1 - np.average((v - p) ** 2, weights=w) / level) for k, p in made.items()}


def study(t: pd.DataFrame) -> dict[str, Any]:
    said: dict[str, Any] = {"rows": len(t), "players": int(t.player_id.nunique())}
    for s in ("second", "prior", "APEX"):
        for side, k in SIDES.items():
            one = agree(t, f"{s} {k}", f"EPM {k}")
            for j, name in enumerate(("height", "weight")):
                z = t.dropna(subset=[f"{s} {k}", f"trait {j}"])
                gap = z[f"{s} {k}"] - one["spread over EPM's"] * z[f"EPM {k}"]
                one[f"tilt per sd of {name}"] = float(np.polyfit(z[f"trait {j}"], gap, 1, w=np.sqrt(z.p_mpg))[0] * z[f"trait {j}"].std())  # fmt: skip
            for name, on in (("under 15 minutes", t.p_mpg < 15), ("over 28 minutes", t.p_mpg > 28)):
                one[f"mean less EPM's, {name}"] = agree(t[on], f"{s} {k}", f"EPM {k}")["mean less EPM's"]  # fmt: skip
            said[f"{s}, {side}"] = one
    skills = [c for c in t if c.startswith("p_")]
    body = ["trait 0", "trait 1", "age"]
    for side, k in SIDES.items():
        said[f"EPM {side} from its skills"] = {
            "skills": explained(t, f"EPM {k}", skills), "with size and age": explained(t, f"EPM {k}", skills + body),
            "with our second design": explained(t, f"EPM {k}", [*skills, *body, f"second {k}"]),
            "with APEX": explained(t, f"EPM {k}", [*skills, *body, f"APEX {k}"]),
        }  # fmt: skip
    moves = {}
    wide = t.set_index(["date", "player_id"])
    for a, b in (("2024-01-17", "2024-01-18"), ("2023-12-01", "2024-01-16"), ("2023-10-25", "2024-04-15")):  # fmt: skip
        d = (wide.loc[pd.Timestamp(b)] .join(wide.loc[pd.Timestamp(a)], rsuffix=" old", how="inner")).query("p_mpg > 15")  # fmt: skip
        moves[f"{a} to {b}"] = {f"{s} {k}": float((d[f"{s} {k}"] - d[f"{s} {k} old"]).std()) for s in ("EPM", "second", "APEX") for k in "od"}  # fmt: skip
    said["sd of change, over 15 minutes"] = moves
    return said


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for name in ("upstream", "skills", "second", "exports", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    said = study(load(a))
    a.out.write_text(json.dumps(said, indent=1))
    for k, v in said.items():
        print(k, json.dumps(v, default=float) if not isinstance(v, dict) else {i: (round(j, 3) if isinstance(j, float) else {m: round(n, 3) for m, n in j.items()}) for i, j in v.items()})  # fmt: skip


if __name__ == "__main__":
    main()
