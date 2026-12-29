"""Prepare one 2026–27 regular-season slate for scripts/apex_daily_run.py."""

import argparse
from datetime import date
from pathlib import Path

from bil.models.apex.runner import read_live_slate

from .config import BuildConfig
from .daily import build


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat, required=True, help="ET game date")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[4])
    parser.add_argument(
        "--live-refresh-dir",
        type=Path,
        required=True,
        help="Trusted local JALEN refresh, including shared.pkl",
    )
    parser.add_argument(
        "--snapshots", type=Path, required=True, help="availability-55 snapshot root"
    )
    parser.add_argument(
        "--panels", type=Path, required=True, help="Historical 1996.npz through 2025.npz"
    )
    parser.add_argument(
        "--ft-dir", type=Path, help="FT-aware 2026-27 split, made from the refresh if absent"
    )
    parser.add_argument(
        "--coach-cache", type=Path, required=True, help="Persistent dated coach releases"
    )
    parser.add_argument(
        "--offline-coaches",
        action="store_true",
        help="Reuse the captured releases without fetching",
    )
    parser.add_argument("--games", type=Path, help="This morning's sources.games folder")
    parser.add_argument("--newcomers", type=Path, help="The sources.newcomers folder")
    parser.add_argument(
        "--ratings-from", type=Path, help="A bundle of the same day whose ratings are used again"
    )
    parser.add_argument("--out-dir", type=Path, required=True, help="New bundle directory")
    args = parser.parse_args()
    cfg = BuildConfig(
        root=args.repo_root.resolve(),
        refresh=args.live_refresh_dir.resolve(),
        out=args.out_dir.resolve(),
        snapshots=args.snapshots.resolve(),
        panels=args.panels.resolve(),
        ft_dir=args.ft_dir and args.ft_dir.resolve(),
        day=args.day,
        standins=frozenset(read_live_slate(args.live_refresh_dir)[0]),
        games=args.games and args.games.resolve(),
        newcomers=args.newcomers and args.newcomers.resolve(),
    )
    build(cfg, args.coach_cache.resolve(), offline=args.offline_coaches, base=args.ratings_from)


if __name__ == "__main__":
    main()
