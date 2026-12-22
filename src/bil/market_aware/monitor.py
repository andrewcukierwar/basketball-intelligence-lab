"""How long BIL Pure and the market disagree about a team, and who is closer (#785).

Every number is signed from the team's side: positive means Pure rates the team above the market.
A game's gap splits in two. The ``standing`` part is Pure minus the margin implied by earlier
lines. The ``news`` part is that implied margin minus the actual line, so it holds whatever the
market learned or changed since: late scratches, matchups and noise.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

WINDOWS = (1, 3, 5, 10)
HALF_LIFE = 10.0
SPANS = (*(f"last_{n}" for n in WINDOWS), "season", "decayed")
BIG_MISS = 10.0
GAP_EDGES = (0.0, 1.0, 2.0, 4.0, math.inf)
FIELDS = ("gap", "standing", "news", "pure_error", "market_error")


def team_games(rows: Sequence[Mapping[str, Any]]) -> dict[tuple[int, str], list[dict[str, Any]]]:
    """Each team's games in order, signed from its own side."""
    out: dict[tuple[int, str], list[dict[str, Any]]] = defaultdict(list)
    for r in sorted(rows, key=lambda r: (r["game_date"], r["game_id"])):
        for team, sign in ((r["home"], 1.0), (r["away"], -1.0)):
            entry = {k: sign * r[k] for k in FIELDS}
            out[r["season"], team].append(entry | {"game_date": r["game_date"], "game_id": r["game_id"]})  # noqa: E501  # fmt: skip
    return dict(out)


def spans(history: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, float]]:
    """Every window over a team's games so far: average gap, direction, misses and who was closer."""
    if not history:
        return {}
    a = {k: np.array([h[k] for h in history], dtype=np.float64) for k in FIELDS}
    n = len(history)
    age = np.arange(n - 1, -1, -1, dtype=np.float64)
    out = {}
    for name in SPANS:
        if name.startswith("last_"):
            size = int(name[5:])
            if n < size:
                continue
            w = (age < size).astype(np.float64)
        else:
            w = np.ones(n) if name == "season" else 0.5 ** (age / HALF_LIFE)
        w /= w.sum()
        gap = float(w @ a["gap"])
        out[name] = {
            "games": float(min(n, int(name[5:]))) if name.startswith("last_") else float(n),
            **{k: float(w @ a[k]) for k in FIELDS},
            "same_direction": float(w @ (np.sign(a["gap"]) == np.sign(gap))) if gap else 0.0,
            "pure_minus_market_abs_error": float(
                w @ (np.abs(a["pure_error"]) - np.abs(a["market_error"]))
            ),
        }
    return out


def _corr(x: Sequence[float], y: Sequence[float]) -> float | None:
    if len(x) < 30 or np.std(x) == 0 or np.std(y) == 0:
        return None
    return round(float(np.corrcoef(x, y)[0, 1]), 4)


def persistence(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Does a team's trailing average gap describe its next game's gap?"""
    pairs: dict[tuple[str, str], tuple[list[float], list[float]]] = defaultdict(lambda: ([], []))
    for games in team_games(rows).values():
        for i in range(1, len(games)):
            for name, span in spans(games[:i]).items():
                for part in ("gap", "standing", "news"):
                    xs, ys = pairs[name, part]
                    xs.append(span[part])
                    ys.append(games[i][part])
    return {
        name: {
            part: {
                "team_games": len(pairs[name, part][0]),
                "correlation_with_next": _corr(*pairs[name, part]),
                "same_sign_next": round(float(np.mean(np.sign(pairs[name, part][0]) == np.sign(pairs[name, part][1]))), 4),  # noqa: E501
            }
            for part in ("gap", "standing", "news")
        }
        for name in SPANS
        if (name, "gap") in pairs
    }  # fmt: skip


def misses(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """How often both miss badly the same way, and how often Pure is closer, by size of gap."""
    pure = np.array([r["pure_error"] for r in rows])
    market = np.array([r["market_error"] for r in rows])
    gap = np.abs([r["gap"] for r in rows])
    both = (np.abs(pure) >= BIG_MISS) & (np.abs(market) >= BIG_MISS) & (pure * market > 0)
    out: dict[str, Any] = {"games": len(rows), "both_miss_by_10": round(float(both.mean()), 4)}
    for low, high in zip(GAP_EDGES, GAP_EDGES[1:], strict=False):
        at = (gap >= low) & (gap < high)
        if at.any():
            out[f"gap_{low:g}_to_{high:g}"] = {
                "games": int(at.sum()),
                "pure_closer": round(float(np.mean(np.abs(pure[at]) < np.abs(market[at]))), 4),
                "pure_minus_market_mae": round(float(np.mean(np.abs(pure[at]) - np.abs(market[at]))), 3),  # noqa: E501
            }  # fmt: skip
    return out


def team_seasons(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One line per team and season, ranked by size of the average gap within the season."""
    out: list[dict[str, Any]] = []
    for (season, team), games in sorted(team_games(rows).items()):
        s = spans(games)["season"]
        values = np.array([g["gap"] for g in games])
        out.append(
            {
                "season": season,
                "team": team,
                "last_10_gap": round(spans(games[-10:])["season"]["gap"], 2),
                "gap_sd": round(float(values.std(ddof=1)), 2) if len(values) > 1 else None,
                **{k: round(v, 3) for k, v in s.items()},
            }
        )
    for season in {r["season"] for r in out}:
        ranked = sorted((r for r in out if r["season"] == season), key=lambda r: -abs(r["gap"]))
        for rank, r in enumerate(ranked, 1):
            r["gap_rank"] = rank
    return out
