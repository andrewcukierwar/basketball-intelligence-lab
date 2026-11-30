"""Registered chronological selection for the final RAPM history experiment (#215)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import fsum, isfinite

from bil.models.rapm.final_history import WINDOWS

INNER_ORIGINS = tuple(f"{season}-R{block}" for season in (2021, 2022) for block in range(1, 5))
FIXED_RIDGE = (8000, 8000)
PENALTIES = (
    (4000, 4000),
    FIXED_RIDGE,
    (16000, 16000),
    (4000, 8000),
    (8000, 4000),
    (8000, 16000),
    (16000, 8000),
)
TIE_TOLERANCE = 1e-6


@dataclass(frozen=True)
class Specification:
    window: str
    offense_ridge: float
    defense_ridge: float


@dataclass(frozen=True)
class InnerLoss:
    """Loss on one frozen regular-season block using its full common possession keys."""

    possessions: int
    squared_error: float


@dataclass(frozen=True)
class SelectedHistory:
    by_window: dict[str, Specification]
    inner_mse: dict[Specification, float]
    career_window: str


def inner_grid() -> tuple[Specification, ...]:
    return tuple(Specification(window, *penalty) for window in WINDOWS for penalty in PENALTIES)


def select_history(
    losses: Mapping[str, Mapping[Specification, InnerLoss]],
) -> SelectedHistory:
    """Pool the eight registered inner blocks, with no input from an outer or playoff score."""
    if set(losses) != set(INNER_ORIGINS):
        raise ValueError(
            "selection requires exactly the eight registered regular-season inner blocks"
        )
    grid = inner_grid()
    expected_specs = set(grid)
    for origin in INNER_ORIGINS:
        results = losses[origin]
        if set(results) != expected_specs:
            raise ValueError(f"{origin} must contain each registered specification")
        counts = {loss.possessions for loss in results.values()}
        if len(counts) != 1 or any(type(count) is not int or count <= 0 for count in counts):
            raise ValueError(f"{origin} does not have a common positive possession count")
        if any(
            not isfinite(loss.squared_error) or loss.squared_error < 0 for loss in results.values()
        ):
            raise ValueError(f"{origin} contains a nonfinite or negative squared error")
    count = sum(losses[origin][grid[0]].possessions for origin in INNER_ORIGINS)
    mse = {
        spec: fsum(losses[origin][spec].squared_error for origin in INNER_ORIGINS) / count
        for spec in grid
    }
    by_window: dict[str, Specification] = {}
    for window in WINDOWS:
        specs = tuple(spec for spec in grid if spec.window == window)
        best = min(mse[spec] for spec in specs)
        fixed = Specification(window, *FIXED_RIDGE)
        if mse[fixed] <= best + TIE_TOLERANCE:
            by_window[window] = fixed
        else:
            by_window[window] = next(spec for spec in specs if mse[spec] <= best + TIE_TOLERANCE)
    h365, h730 = by_window["CAREER-H365"], by_window["CAREER-H730"]
    career = h365 if mse[h365] <= mse[h730] + TIE_TOLERANCE else h730
    return SelectedHistory(by_window, mse, career.window)
