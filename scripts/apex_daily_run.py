#!/usr/bin/env python3
"""Tracked CLI runner for APEX end-to-end replay and live T-0 tipoff re-scoring (#996).

Examples:
  PYTHONPATH=src .venv/bin/python scripts/apex_daily_run.py replay \\
      --artifacts-dir "/Volumes/Mini SSD/bil-nextgen-out/phase4_996" \\
      --out-dir "/Volumes/Mini SSD/bil-nextgen-out/apex_v3_replay" \\
      --max-season-end 2026

  PYTHONPATH=src .venv/bin/python scripts/apex_daily_run.py tipoff-replay \\
      --day 2026-12-26 \\
      --artifacts-dir "/Volumes/Mini SSD/bil-nextgen-out/phase4_996" \\
      --live-refresh-dir "/Volumes/Mini SSD/bil-live-865/runs/2026-12-26/refresh-20261227T030806Z" \\
      --tipoff-dir "/Volumes/Mini SSD/bil-live-865/tipoff/2026-12-26" \\
      --out-dir "/Volumes/Mini SSD/bil-nextgen-out/apex_v3_tipoff" \\
      --allow-authorized-2027
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

import duckdb

from bil.models.apex.config import MAX_SEASON_END
from bil.models.apex.runner import (
    RunnerPaths,
    rescore_from_live_tipoff_dir,
    run_full_replay,
)
from bil.models.apex.tipoff import fit_fives_prior_from_panels

ROOT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="APEX tracked replay & T-0 tipoff runner")
    sub = parser.add_subparsers(dest="cmd", required=True)

    for name in ("replay", "tipoff-replay"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", type=Path, default=ROOT)
        p.add_argument("--artifacts-dir", type=Path, required=True)
        p.add_argument("--out-dir", type=Path, required=True)
        p.add_argument("--live-refresh-dir", type=Path, default=None)
        p.add_argument("--jalen-v2-json", type=Path, default=None)
        p.add_argument("--max-season-end", type=int, default=MAX_SEASON_END)
        p.add_argument("--allow-authorized-2027", action="store_true")
        if name == "tipoff-replay":
            p.add_argument("--day", required=True, help="Target game date YYYY-MM-DD")
            p.add_argument("--tipoff-dir", type=Path, required=True)
            p.add_argument("--sign-rfc3161", action="store_true")

    args = parser.parse_args(argv)
    paths = RunnerPaths(
        repo_root=args.repo_root,
        artifacts_dir=args.artifacts_dir,
        out_dir=args.out_dir,
        live_refresh_dir=args.live_refresh_dir,
        jalen_v2_json=args.jalen_v2_json,
    )

    if args.cmd == "replay":
        _, _, _, manifest = run_full_replay(
            paths,
            max_season_end=args.max_season_end,
            allow_authorized_2027=args.allow_authorized_2027,
        )
        print(json.dumps(manifest, indent=2, sort_keys=True))
        return 0

    max_s = 2027 if args.allow_authorized_2027 else args.max_season_end
    _, states, frames, manifest = run_full_replay(
        paths,
        max_season_end=max_s,
        allow_authorized_2027=args.allow_authorized_2027,
        frame_dates={args.day},
    )
    target_day = dt.date.fromisoformat(args.day)
    min_p = paths.artifacts_dir / paths.minutes_filename
    m_rel = duckdb.sql(
        f"""
        SELECT CAST(game_id AS BIGINT) AS gid, CAST(team_id AS BIGINT) AS tid,
               CAST(player_id AS BIGINT) AS pid, min_t30 AS mins
        FROM read_parquet('{min_p}')
        WHERE CAST(game_date AS DATE) < DATE '{target_day.isoformat()}'
          AND game_id LIKE '002%' AND min_t30 > 0
        """
    )
    assert m_rel is not None
    m_rows = m_rel.fetchall()
    proj_map: dict[tuple[int, int], dict[int, float]] = {}
    for gid_v, tid_v, pid_v, mins_v in m_rows:
        proj_map.setdefault((int(gid_v), int(tid_v)), {})[int(pid_v)] = float(mins_v)
    fives_model = fit_fives_prior_from_panels(
        paths.artifacts_dir / "panels", proj_map, before_day=target_day
    )
    receipts = rescore_from_live_tipoff_dir(
        tipoff_day_dir=args.tipoff_dir,
        frames=frames,
        state=states[max_s],
        fives_model=fives_model,
        out_dir=args.out_dir / "tipoff" / args.day,
        enforce_live_freshness=False,
        sign_rfc3161=args.sign_rfc3161,
    )
    summary = {
        "day": args.day,
        "rescored_games": len(receipts),
        "mean_minutes_l1_shift": (
            sum(r.minutes_l1_shift for r in receipts) / len(receipts) if receipts else 0.0
        ),
        "max_t0_closure_err": max((r.t0_closure_err for r in receipts), default=0.0),
        "games": [
            {
                "game_id": r.game_id,
                "t30_h2": round(r.t30_h2_margin, 3),
                "t0_h2": round(r.t0_h2_margin, 3),
                "delta": round(r.delta_h2_margin, 3),
                "t0_ens_v1": round(r.t0_ens_v1_margin, 3)
                if r.t0_ens_v1_margin is not None
                else None,
                "min_l1": round(r.minutes_l1_shift, 2),
            }
            for r in receipts
        ],
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
