"""Thin CLI over ``bil.models.matchup_v2_placebo`` (logic lives in src)."""

from __future__ import annotations

from bil.models.matchup_v2_placebo import SEED, STUDY_ARMS, permuted_tracking, run_study

__all__ = ["SEED", "STUDY_ARMS", "permuted_tracking", "run_study", "main"]


def main() -> None:
    from bil.models.matchup_v2_placebo import main as _main

    _main()


if __name__ == "__main__":
    main()
