"""APEX 1946-2026 Continuous Historical Bridge Utilities (80 NBA Seasons).

Enforces exact Four-Factor closure, hard season_end <= 2026 admissibility, and formats
standardized historical Top-15 player-impact tables spanning Era-1 (1946-96) and Gold PBP (1996-2026).
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from bil.models.apex.config import FOUR_FACTOR_NAMES, MAX_SEASON_END, require_admissible_season

HIST_FACTORS: tuple[str, ...] = tuple(
    f"{side}_{name}" for side in ("o", "d") for name in FOUR_FACTOR_NAMES
)


def validate_historical_table(
    df: pd.DataFrame,
    max_season_end: int = MAX_SEASON_END,
    tol: float = 1e-4,
    *,
    allow_authorized_2027: bool = False,
) -> None:
    """Validate historical player-season ratings and exact Four-Factor closure."""
    if df.empty:
        raise ValueError("Historical table is empty")
    max_s = int(df["season_end"].max())
    require_admissible_season(
        max_s,
        max_season_end=max_season_end,
        allow_authorized_2027=allow_authorized_2027,
    )
    if df.duplicated(["season_end", "is_playoffs", "player_id"]).any():
        raise ValueError("Duplicate (season_end, is_playoffs, player_id) keys")
    o_err = float(
        np.max(
            np.abs(
                df["o_rating"].to_numpy()
                - df[[f"o_{n}" for n in FOUR_FACTOR_NAMES]].sum(axis=1).to_numpy()
            )
        )
    )
    d_err = float(
        np.max(
            np.abs(
                df["d_rating"].to_numpy()
                - df[[f"d_{n}" for n in FOUR_FACTOR_NAMES]].sum(axis=1).to_numpy()
            )
        )
    )
    net_err = float(
        np.max(
            np.abs(
                df["net_rating"].to_numpy()
                - (df["o_rating"].to_numpy() + df["d_rating"].to_numpy())
            )
        )
    )
    if max(o_err, d_err, net_err) >= tol:
        raise ValueError(
            f"Historical closure failed: o_err={o_err:.3e}, d_err={d_err:.3e}, net_err={net_err:.3e}"
        )


def format_historical_top15_markdown(
    df: pd.DataFrame,
    seasons: Sequence[int] = (1962, 1986, 1996, 2003, 2016, 2024, 2025, 2026),
    min_minutes: float = 1000.0,
    *,
    max_season_end: int = MAX_SEASON_END,
    allow_authorized_2027: bool = False,
) -> str:
    """Format canonical regular-season Top-15 leaderboards across iconic NBA eras."""
    validate_historical_table(
        df,
        max_season_end=max_season_end,
        allow_authorized_2027=allow_authorized_2027,
    )
    lines = [
        "# APEX Historical Regular-Season Player Impact (1946-47 through 2025-26) | 1,000+ Minutes",
        "",
        "Post-season estimates. Positive defense prevents points per 100 possessions. "
        "O and D each decompose exactly into Dean Oliver's Four Factors (Shooting, Turnovers, Rebounding, Free Throws).",
        "",
    ]
    sample = df[
        df["season_end"].isin(seasons) & (~df["is_playoffs"]) & (df["minutes"] >= min_minutes)
    ]
    for yr in seasons:
        seg = sample[sample["season_end"] == yr].sort_values("net_rating", ascending=False).head(15)
        if seg.empty:
            continue
        src = str(seg["source"].iloc[0])
        lines.append(f"## {yr - 1}–{yr % 100:02d} (`{src}`)")
        lines.append("")
        lines.append(
            "| Player | MIN | O | D | Net | SD | O shot | O TOV | O REB | O FT | D shot | D TOV | D REB | D FT |"
        )
        lines.append("|---|" + "---:|" * 13)
        for row in seg.itertuples(index=False):
            vals = " | ".join(
                f"{getattr(row, c):.2f}"
                for c in ("o_rating", "d_rating", "net_rating", "net_sd", *HIST_FACTORS)
            )
            lines.append(f"| {row.player_name} | {row.minutes:.0f} | {vals} |")
        lines.append("")
    return "\n".join(lines)
