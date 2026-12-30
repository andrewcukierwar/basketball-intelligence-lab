"""The replica of a season, with every weight from earlier seasons (#1047).

    python scripts/m15_replica_walk.py SEASON SKILLS FIDELITY OUT

The replica's weights come from 2003-04 to 2022-23, so its forecasts of those seasons know their results.
This refits all of them before SEASON: what players like him usually do, the parts of three-point %, the
SPM's features. The structure (memories, pulls, features, ridges) stays that of
FIDELITY/search.json, which was chosen on EPM's files of 2023-24 and 2026-27 (ADR-0148). Writes
the folder OUT/SEASON, which ``m15_replica_tonight.py --cut SEASON --seasons SEASON`` takes as FIDELITY;
it refits the SPM. No game is scored here.
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

import m15_replica_fidelity as fid


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("season", type=int)
    for name in ("skills", "fidelity", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    if not fid.TRACK_SEASONS[0] < a.season <= fid.CUT:
        raise SystemExit("the season has no earlier tracking, or is after the last label")
    here = a.out / str(a.season)
    here.mkdir(parents=True, exist_ok=True)
    shutil.copy(a.fidelity / "search.json", here / "search.json")
    fid.features(a.skills, here, a.season)
    fid.sums(here, a.season)


if __name__ == "__main__":
    main()
