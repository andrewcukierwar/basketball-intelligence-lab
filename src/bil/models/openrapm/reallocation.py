"""Possession-weighted team credit conservation for the OpenRAPM Box Adj line."""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]


def hold_team_totals(line: FloatArray, anchor: FloatArray, exposure: FloatArray) -> FloatArray:
    """Conserve each team's weighted anchor, including players shared across teams.

    Rows of `exposure` are teams and columns align to the rating vectors. A traded
    player's adjustment is a blend of their teams' shifts proportional to their
    exposure. Zero-exposure players keep their line rating. The minimum-norm solution
    also works when two teams have proportional exposure columns and therefore
    impose redundant constraints.
    """
    if line.ndim != 1 or line.shape != anchor.shape:
        raise ValueError("line and anchor must be aligned player vectors")
    if exposure.ndim != 2 or exposure.shape[1] != len(line):
        raise ValueError("exposure must be team by player")
    if not all(np.isfinite(a).all() for a in (line, anchor, exposure)) or np.any(exposure < 0):
        raise ValueError("ratings and nonnegative exposure must be finite")
    exposure = np.asarray(exposure, dtype=np.float64)
    total = exposure.sum(axis=0)
    mix = np.divide(exposure, total, out=np.zeros_like(exposure), where=total > 0).T
    shift = np.linalg.lstsq(exposure @ mix, exposure @ (line - anchor), rcond=None)[0]
    projected: FloatArray = line - mix @ shift
    return projected
