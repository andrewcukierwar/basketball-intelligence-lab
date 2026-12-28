"""Historical, evaluation-only margin and total comparisons. No fitting or selection."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]


def compare(df: pd.DataFrame, playoffs: bool) -> dict[str, Any]:
    arms = {"h2": ("h2_margin", "h2_win_prob")}
    if playoffs:
        arms["po_blend"] = ("apex_po_ens_margin", "apex_po_ens_prob")
    else:
        arms.update(
            jalen=("v1_margin", "v1_prob"), blend=("apex_ens_v1_margin", "apex_ens_v1_prob")
        )
    required = [c for pair in arms.values() for c in pair]
    paired = df.dropna(subset=required + ["spread", "actual_margin"])
    if df.game_id_str.duplicated().any():
        raise ValueError("Duplicated lines")
    prob = paired.dropna(subset=["moneyline"])
    totals = df.dropna(subset=["apex_total", "total", "actual_total"])
    result: dict[str, Any] = {
        "total_excluded": df.loc[~df.index.isin(totals.index), "game_id_str"].tolist(),
        "prob_excluded": df.loc[~df.index.isin(prob.index), "game_id_str"].tolist(),
        "eligible": len(df),
        "margin_n": len(paired),
        "prob_n": len(prob),
        "excluded": df.loc[~df.index.isin(paired.index), "game_id_str"].tolist(),
    }
    for target, group, market, models in (
        ("margin", paired, "spread", {k: v[0] for k, v in arms.items()}),
        (
            "total",
            totals,
            "total",
            {"apex": "apex_total"},
        ),
    ):
        if group.empty:
            continue
        trials = {"market": market, **models}
        actual = group["actual_" + target]
        err = group[list(trials.values())].sub(actual, axis=0)
        keys = group.game_id_str.str[:-1] if playoffs else group.game_date.dt.to_period("W-SUN")
        weekly = err.pow(2).groupby(keys)
        weights = np.random.default_rng(1008).multinomial(
            len(weekly), np.full(len(weekly), 1 / len(weekly)), size=2000
        )
        rms = np.sqrt(
            (weights @ weekly.sum().to_numpy()) / (weights @ weekly.size().to_numpy())[:, None]
        )
        ci = np.quantile(rms - rms[:, [0]], [0.025, 0.975], axis=0)
        result[target] = {"n": len(group), "clusters": len(weekly)}
        for i, (label, col) in enumerate(trials.items()):
            stats = dict(
                rmse=float(np.sqrt(err[col].pow(2).mean())),
                mae=float(err[col].abs().mean()),
                bias=float(err[col].mean()),
                delta95=ci[:, i].tolist(),
            )
            if i:
                edge = group[col] - group[market]
                outcome = (actual - group[market]) * np.sign(edge)
                stats["picks"] = {
                    "win": int((outcome > 0).sum()),
                    "loss": int((outcome < 0).sum()),
                    "push": int(((outcome == 0) & (edge != 0)).sum()),
                    "pass": int((edge == 0).sum()),
                }
            if target == "margin" and len(prob):
                p = prob["moneyline" if i == 0 else arms[label][1]]
                if not ((p > 0) & (p < 1)).all():
                    raise ValueError("bad probability")
                won = (prob.actual_margin > 0).astype(float)
                stats.update(
                    log_loss=float(-(won * np.log(p) + (1 - won) * np.log1p(-p)).mean()),
                    home_probability_bias=float((p - won).mean()),
                )
            result[target][label] = stats
    sources = []
    for field, frame in (("spread", paired), ("total", totals), ("moneyline", prob)):
        if field + "_source" not in frame:
            continue
        for (year, source, clock, espn), sample in frame.groupby(
            ["season_end", field + "_source", field + "_clock", field + "_espn"], dropna=False
        ):
            rec = dict(
                year=int(year),
                market=field,
                source=source,
                clock=clock,
                espn_derived=bool(espn),
                n=len(sample),
            )
            if field == "moneyline":
                y = (sample.actual_margin > 0).astype(float)
                for name, col in {"market": field, **{a: b[1] for a, b in arms.items()}}.items():
                    p = sample[col]
                    rec[name + "_ll"] = float(-(y * np.log(p) + (1 - y) * np.log1p(-p)).mean())
            else:
                cols = {
                    "market": field,
                    **(
                        {a: b[0] for a, b in arms.items()}
                        if field == "spread"
                        else {"apex": "apex_total"}
                    ),
                }
                for name, col in cols.items():
                    rec[name + "_rmse"] = float(
                        np.sqrt(
                            (
                                (
                                    sample[col]
                                    - sample[
                                        "actual_margin" if field == "spread" else "actual_total"
                                    ]
                                )
                                ** 2
                            ).mean()
                        )
                    )
            sources.append(rec)
    result["selected_sources"] = sources
    return result


def run(forecasts: Path, store: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    with duckdb.connect() as db:
        out["clock_counts"] = db.execute(
            """select source_id,phase,clock_basis,count(*),
          count(quote_clock_utc),countif(quote_clock_utc::timestamptz <= reference_clock_utc::timestamptz-interval '30 minutes')
          from read_parquet(?) where season between '2021-22' and '2025-26'
          group by all order by 1,2,3""",
            [str(store / "quotes.parquet")],
        ).fetchall()
        selections = {}
        metadata = ",".join(
            f"max({column}) filter(market='{market}') as {market}_{key}"
            for market in ("spread", "total", "moneyline")
            for column, key in (
                ("source_id", "source"),
                ("clock_basis", "clock"),
                ("espn_derived", "espn"),
            )
        )
        for phase in ("open", "close"):
            df = db.execute(
                f"""with prices as (
              select game_id, {metadata}, -max(value) filter(market='spread') as spread,
                max(value) filter(market='total') as total,max(value) filter(market='moneyline') as moneyline,
                count(*)<>count(distinct market) as duplicate_price
              from read_parquet(?) where season between '2021-22' and '2025-26' and phase=? group by 1)
              select f.*,p.* exclude(game_id) from read_parquet(?) f
              left join prices p on p.game_id=f.game_id_str
              where f.season_end between 2022 and 2026 and not f.is_standin order by f.game_id_str""",
                [str(store / "lines.parquet"), phase, str(forecasts)],
            ).fetchdf()
            if df.duplicate_price.any():
                raise ValueError("duplicate market quotes")
            selections[phase] = df
            for po in (False, True):
                part = df[df.is_playoffs == po]
                for name, subset in [("all", part), *part.groupby("season_end")]:
                    key = f"{phase}_{'PO' if po else 'RS'}_{name}"
                    out[key] = compare(subset, po)
        # Retain line-of-record precedence even when matching phases.
        common = set.intersection(
            *(set(df.dropna(subset=["spread", "total"]).game_id_str) for df in selections.values())
        )
        for phase, df in selections.items():
            for po in (False, True):
                paired = df[(df.is_playoffs == po) & df.game_id_str.isin(common)].copy()
                paired["moneyline"] = np.nan
                out[f"common_spread_total_{phase}_{'PO' if po else 'RS'}"] = compare(paired, po)
    return out


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1]), Path(sys.argv[2])), indent=2, allow_nan=False))
