"""The ratio rule for benched regulars beside the Tier 1 bundle, scored at tip by APEX H2 (#1005).

The plan and its rule were posted before the run. Nothing is tuned: the ratio is the one of
``m15_lineup_scenarios`` and the head is the final one of ``m15_context_bundle``. Exposed seasons.

``python scripts/m15_tip_bundle.py REFRESH_ROOT CREWS PICKS OUT.json``
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from m15_context_bundle import CHANNELS, DECIDING, FINAL, LIMITS, columns, fit
from m15_late_lineups import compare, half_l1, lineups, measured
from m15_lineup_scenarios import add_ratio

from bil.models.apex import runner
from bil.models.apex.tipoff import score_h2_game_from_state

ARMS = ("t30", "live", "ratio", "bundle_t30", "bundle_live", "bundle_ratio")
FIELDS = ("margin", "total", "log_loss", "minutes")
PAIRS = (
    ("bundle_ratio", "live"),
    ("ratio", "live"),
    ("bundle_live", "live"),
    ("bundle_ratio", "bundle_live"),
    ("live", "t30"),
    ("bundle_ratio", "bundle_t30"),
)


def moved(frame: Any, state: Any, margin: float, total: float) -> Any:
    """The frame with a game context that makes ``state`` give exactly this T-30 forecast.

    Inputs of the game, such as rest or the crew, enter the head as a sum and do not depend on
    minutes, so a new head's context differs from the old one's by a constant per game.
    """
    now = score_h2_game_from_state(frame, state)
    return replace(
        frame,
        ctx_margin_base=frame.ctx_margin_base + margin - now.h2_margin,
        ctx_total_base=frame.ctx_total_base + total - now.h2_total,
    )


def score(job: Any) -> dict[str, tuple[float, float, float]]:
    frame, old, new, forecast, minutes, lookup = job
    out = {}
    for name, held, state in (
        ("", frame, old),
        ("bundle_", moved(frame, new, *forecast), new),
    ):
        for arm in ("t30", "live", "ratio"):
            r = score_h2_game_from_state(held, state, minutes.get(arm), player_lookup=lookup)
            out[name + arm] = (r.h2_margin, r.h2_total, r.h2_win_prob)
    return out


def table(root: Path, crews: Path, picks: Path) -> tuple[pd.DataFrame, float]:
    archive = Path(str(root) + "-replay")
    with duckdb.connect() as db:
        cal = db.execute(
            "SELECT * FROM read_parquet(?) WHERE s BETWEEN 2014 AND 2024 ORDER BY d, g, hm DESC",
            [str(archive / "apex_v3_calendar_2027.parquet")],
        ).fetchdf()
    wanted = {str(d.date()) for d, s in zip(cal.d, cal.s, strict=True) if s in DECIDING}
    paths = runner.RunnerPaths(Path.cwd(), root, archive)
    inputs: dict[str, Any] = {}

    def capture(**held: Any) -> Any:
        inputs.update(held)
        return whole(**held)

    whole = runner.fit_h2_head_with_states
    with patch.object(runner, "fit_h2_head_with_states", capture):
        base, _, states, frames = runner.run_h2_with_frames(
            paths, cal, max_season_end=2024, frame_dates=wanted
        )
    extra = columns(base, inputs, root / "game_context.parquet", crews, picks)
    day = pd.DatetimeIndex(base.game_date)
    names = tuple(n for k in FINAL for n in CHANNELS[k])
    final, monthly = fit(inputs, extra, names, day.year * 12 + day.month)
    games, _ = lineups(root)
    ratio = add_ratio(games)

    jobs, rows = [], []
    lookups: dict[str, Any] = {}
    for i, row in enumerate(base.itertuples()):
        if row.season_end not in DECIDING:
            continue
        sides = {t: games[row.game_id_str, t] for t in (row.home_team_id, row.away_team_id)}
        frame = frames[row.game_id_str]
        minutes = {
            "live": {t: s["arms"]["both"] for t, s in sides.items()},
            "ratio": {t: s["arms"]["ratio"] for t, s in sides.items()},
        }
        if frame.game_date not in lookups:
            lookups[frame.game_date] = runner.load_day_player_lookup(
                paths, frame.season_end, frame.game_date
            )
        fives = set().union(*(s["five"] for s in sides.values()))
        lookup = {p: v for p, v in lookups[frame.game_date].items() if p in fives}
        new = monthly[int(final.season_end.iloc[i])]
        said = float(final.h2_margin.iloc[i]), float(final.h2_total.iloc[i])
        jobs.append((frame, states[row.season_end], new, said, minutes, lookup))
        rows.append((i, row, sides))
    with ProcessPoolExecutor(6) as pool:
        scored = list(pool.map(score, jobs, chunksize=50))

    out = []
    for (i, row, sides), found in zip(rows, scored, strict=True):
        for arm, known in (("t30", base), ("bundle_t30", final)):
            told = known.iloc[i][["h2_margin", "h2_total", "h2_win_prob"]].to_numpy(float)
            if np.abs(told - found[arm]).max() > 1e-6:
                raise ValueError(f"{row.game_id_str}: {arm} is not the fitted forecast")
        made: dict[str, Any] = {
            "season": row.season_end,
            "playoffs": row.is_playoffs,
            "week": pd.Timestamp(row.game_date).strftime("%G-%V"),
            "benched": any(s["benched"] for s in sides.values()),
        }
        for arm, (margin, total, chance) in found.items():
            made[f"margin:{arm}"] = (margin - row.actual_margin) ** 2
            made[f"total:{arm}"] = (total - row.actual_total) ** 2
            won = chance if row.actual_margin > 0 else 1 - chance
            made[f"log_loss:{arm}"] = -float(np.log(won))
            rule = {"live": "both"}.get(arm.removeprefix("bundle_"), arm.removeprefix("bundle_"))
            made[f"minutes:{arm}"] = float(
                np.mean([half_l1(s["arms"][rule], s["arms"]["actual"]) for s in sides.values()])
            )
        out.append(made)
    return pd.DataFrame(out), ratio


def report(df: pd.DataFrame) -> dict[str, Any]:
    regular = df[~df.playoffs]
    parts = {"regular": regular, "playoffs": df[df.playoffs], "benched": regular[regular.benched]}
    parts |= {f"regular_{s}": regular[regular.season == s] for s in DECIDING}
    out: dict[str, Any] = {
        name: {
            "games": len(part),
            "levels": {
                a: {n: round(float(measured(n, part[f"{n}:{a}"].mean())), 4) for n in FIELDS}
                for a in ARMS
            },
            "differences": {f"{a} - {b}": compare(part, a, b) for a, b in PAIRS},
        }
        for name, part in parts.items()
    }
    return out | {"rule": rule(out)}


def rule(found: dict[str, Any]) -> dict[str, bool]:
    def harmless(pair: str) -> bool:
        return all(found["regular"]["differences"][pair][k][2] < v for k, v in LIMITS.items())

    return {
        "bundle_with_ratio": harmless("bundle_ratio - live"),
        "ratio": harmless("ratio - live"),
        "minutes_better_each_season": all(
            found[f"regular_{s}"]["differences"]["ratio - live"]["minutes"][0] < 0 for s in DECIDING
        ),
    }


if __name__ == "__main__":
    frame_, ratio_ = table(*(Path(a) for a in sys.argv[1:4]))
    text = json.dumps({"ratio_at_the_end": ratio_} | report(frame_), indent=1)
    with Path(sys.argv[4]).open("x") as handle:
        handle.write(text + "\n")
    print(text)
