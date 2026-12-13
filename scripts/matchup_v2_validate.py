"""Thin CLI over ``bil.models.matchup_v2_validate`` (logic lives in src)."""

from __future__ import annotations

from bil.features.defensive_tracking_v2 import latest
from bil.models.matchup_v2 import ARMS, opening_correction
from bil.models.matchup_v2_validate import ANCHOR_SHA, completed_k0_targets, run

__all__ = [
    "ANCHOR_SHA",
    "ARMS",
    "completed_k0_targets",
    "latest",
    "opening_correction",
    "run",
    "main",
]


def main() -> None:
    from bil.models.matchup_v2_validate import main as _main

    _main()


if __name__ == "__main__":
    main()
