#!/usr/bin/env python3
"""Tracked CLI runner for APEX replay, live T-30 slate sealing, and T-0 tipoff re-scoring (#996).

Subcommands:
  - ``replay``: Run tracked H2 + H4 + Playoff RAPM diagnostic replay over completed games.
  - ``seal-day``: Produce and atomically seal strictly pre-tip T-30 forecasts for ``--day``
    (refuses if any target game has already tipped; optional RFC 3161 signing).
  - ``live-tipoff``: Re-score ``--day`` from a live ``lineups/<day>.json`` file with strict
    live freshness checks (``enforce_live_freshness=True``, ``0 <= now - observed <= 20 min``,
    ``now < tip_utc``) and full ``player_lookup`` for unlisted starters.
  - ``tipoff-replay``: Offline historical replay over ``bil-live-865/tipoff/<day>/`` receipts
    (``enforce_live_freshness=False``, still enforcing ``observed_utc < tip_utc`` and full
    ``player_lookup``).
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
    load_day_player_lookup,
    read_live_slate,
    rescore_from_live_tipoff_dir,
    rescore_live_lineups_file,
    run_full_replay,
    seal_daily_slate,
)
from bil.models.apex.tipoff import fit_fives_prior_from_panels

ROOT = Path(__file__).resolve().parents[1]


def _train_fives(paths: RunnerPaths, target_day: dt.date) -> object:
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
    return fit_fives_prior_from_panels(
        paths.artifacts_dir / "panels", proj_map, before_day=target_day
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="APEX tracked replay, slate sealer & T-0 runner")
    sub = parser.add_subparsers(dest="cmd", required=True)

    for name in ("replay", "seal-day", "live-tipoff", "tipoff-replay"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", type=Path, default=ROOT)
        p.add_argument("--artifacts-dir", type=Path, required=True)
        p.add_argument("--out-dir", type=Path, required=True)
        p.add_argument("--live-refresh-dir", type=Path, default=None)
        p.add_argument("--jalen-v1-json", type=Path, default=None)
        p.add_argument("--jalen-v2-json", type=Path, default=None)
        p.add_argument("--max-season-end", type=int, default=MAX_SEASON_END)
        p.add_argument("--max-game-date", default=None)
        p.add_argument("--allow-authorized-2027", action="store_true")
        if name in ("seal-day", "live-tipoff", "tipoff-replay"):
            p.add_argument("--day", required=True, help="Target game date YYYY-MM-DD")
            p.add_argument("--sign-rfc3161", action="store_true")
        if name == "seal-day":
            p.add_argument(
                "--game-id",
                action="append",
                default=None,
                help="Optional game_id(s) to seal individually (repeatable)",
            )
            p.add_argument(
                "--max-lead-minutes",
                type=float,
                default=None,
                help="Seal only games tipping within (0, M] minutes (e.g., 60 for T-30 waves)",
            )
            p.add_argument(
                "--skip-tipped",
                action="store_true",
                help="Skip already-tipped games instead of refusing the whole slate",
            )
        if name == "live-tipoff":
            p.add_argument("--lineups-file", type=Path, required=True)
            p.add_argument(
                "--jalen-t0-dir",
                type=Path,
                default=None,
                help="Optional bil-live-865/tipoff/<day> dir to pair JALEN v1 T-0 ensemble",
            )
        if name == "tipoff-replay":
            p.add_argument("--tipoff-dir", type=Path, required=True)

    args = parser.parse_args(argv)
    paths = RunnerPaths(
        repo_root=args.repo_root,
        artifacts_dir=args.artifacts_dir,
        out_dir=args.out_dir,
        live_refresh_dir=args.live_refresh_dir,
        jalen_v1_json=args.jalen_v1_json,
        jalen_v2_json=args.jalen_v2_json,
    )
    max_s = 2027 if args.allow_authorized_2027 else args.max_season_end

    if args.cmd == "replay":
        _, _, _, manifest = run_full_replay(
            paths,
            max_season_end=max_s,
            allow_authorized_2027=args.allow_authorized_2027,
            max_game_date=args.max_game_date,
        )
        print(json.dumps(manifest, indent=2, sort_keys=True))
        return 0

    df, states, frames, _manifest = run_full_replay(
        paths,
        max_season_end=max_s,
        allow_authorized_2027=args.allow_authorized_2027,
        frame_dates={args.day},
        max_game_date=args.max_game_date,
    )

    if args.cmd == "seal-day":
        _, slate_tips = read_live_slate(paths.live_refresh_dir)
        day_rows = df[df["game_date"].dt.strftime("%Y-%m-%d") == args.day]

        def _opt_float(row_obj: object, attr: str) -> float | None:
            val = getattr(row_obj, attr, None)
            if val is None:
                return None
            f_val = float(val)
            return f_val if f_val == f_val else None

        slate_payload: list[dict[str, object]] = []
        for r in day_rows.itertuples(index=False):
            gid = str(r.game_id_str)
            tip_iso = slate_tips.get(gid)
            if tip_iso is None:
                raise ValueError(f"Game {gid} on {args.day} has no tip_utc in extension.json")
            slate_payload.append(
                {
                    "game_id": gid,
                    "tip_utc": tip_iso,
                    "home_team_id": int(r.home_team_id),
                    "away_team_id": int(r.away_team_id),
                    "h2_margin": float(r.h2_margin),
                    "h2_win_prob": float(r.h2_win_prob),
                    "h2_total": float(r.h2_total),
                    "apex_total": float(r.apex_total),
                    "jalen_v1_margin": _opt_float(r, "v1_margin"),
                    "jalen_v1_prob": _opt_float(r, "v1_prob"),
                    "apex_ens_v1_margin": _opt_float(r, "apex_ens_v1_margin"),
                    "apex_ens_v1_prob": _opt_float(r, "apex_ens_v1_prob"),
                }
            )
        _path, meta = seal_daily_slate(
            day_str=args.day,
            slate_rows=slate_payload,
            out_dir=args.out_dir / "sealed",
            game_ids=set(args.game_id) if args.game_id else None,
            max_lead_minutes=args.max_lead_minutes,
            skip_tipped=args.skip_tipped,
            sign_rfc3161=args.sign_rfc3161,
        )
        print(json.dumps(meta, indent=2, sort_keys=True))
        return 0

    target_day = dt.date.fromisoformat(args.day)
    fives_model = _train_fives(paths, target_day)
    player_lookup = load_day_player_lookup(paths, max_s, args.day)

    if args.cmd == "live-tipoff":
        jalen_t0: dict[str, tuple[float, float]] = {}
        if args.jalen_t0_dir is not None and args.jalen_t0_dir.is_dir():
            for jp in sorted(args.jalen_t0_dir.glob("*.json")):
                jrec = json.loads(jp.read_text(encoding="utf-8"))
                jgid = str(jrec["game_id"]).zfill(10)
                jt0 = jrec.get("tipoff", {})
                if isinstance(jt0, dict) and "margin" in jt0:
                    jp_val = jt0.get("probability", jt0.get("prob"))
                    if jp_val is not None:
                        jalen_t0[jgid] = (float(jt0["margin"]), float(jp_val))
        receipts, skipped = rescore_live_lineups_file(
            lineups_path=args.lineups_file,
            frames=frames,
            state=states[max_s],
            fives_model=fives_model,  # type: ignore[arg-type]
            out_dir=args.out_dir / "tipoff-live" / args.day,
            player_lookup=player_lookup,
            jalen_t0_by_game=jalen_t0 or None,
            sign_rfc3161=args.sign_rfc3161,
        )
        print(
            json.dumps(
                {
                    "day": args.day,
                    "mode": "live_strict_freshness",
                    "rescored_games": len(receipts),
                    "skipped": skipped,
                    "max_t0_closure_err": max((r.t0_closure_err for r in receipts), default=0.0),
                    "max_t0_closure_err_total": max(
                        (r.t0_closure_err_total for r in receipts), default=0.0
                    ),
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    receipts = rescore_from_live_tipoff_dir(
        tipoff_day_dir=args.tipoff_dir,
        frames=frames,
        state=states[max_s],
        fives_model=fives_model,  # type: ignore[arg-type]
        out_dir=args.out_dir / "tipoff" / args.day,
        enforce_live_freshness=False,
        player_lookup=player_lookup,
        sign_rfc3161=args.sign_rfc3161,
    )
    summary = {
        "day": args.day,
        "mode": "offline_tipoff_replay",
        "rescored_games": len(receipts),
        "mean_minutes_l1_shift": (
            sum(r.minutes_l1_shift for r in receipts) / len(receipts) if receipts else 0.0
        ),
        "max_t0_closure_err": max((r.t0_closure_err for r in receipts), default=0.0),
        "max_t0_closure_err_total": max((r.t0_closure_err_total for r in receipts), default=0.0),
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
