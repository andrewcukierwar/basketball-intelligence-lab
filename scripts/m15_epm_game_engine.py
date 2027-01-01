"""Evaluate Actual EPM exports and the Daily EPM Replica on game margin prediction (#1047).

    uv run python scripts/m15_epm_game_engine.py UPSTREAM RUN3 FORECASTS OUT

Runs a complete 2x2 factorial evaluation (plus intermediate O/D and late-scratch arms),
separately for Actual EPM exports and Opus's daily EPM replica (using ``o_held/d_held`` on
2020-26 and ``o/d`` on 2026-27, matching m15_epm_daily.py):
  1. baseline_1wt_v2_t30: 1-weight rating sum + minutes_v2 (T-30) + court/b2b/rest/alt
  2. baseline_1wt_v3_t30: 1-weight rating sum + minutes_v3 (T-30) + court/b2b/rest/alt
  3. od_clean_v2_t30: O/D split + COVID-adjusted HCA + separate home/away B2B + minutes_v2 (T-30)
  4. engine_v2_t30: Full upgraded game engine + minutes_v2 (T-30)
  5. engine_v3_t30: Full upgraded game engine + minutes_v3 (T-30)
  6. engine_v3_t0_late: Full upgraded game engine + minutes_v3 + strictly incremental post-T-30
     (tip - 30m < published_at <= tip) late scratches

Selects standardized ridge penalty strictly on 2022-24 DEV seasons before scoring 2024-27.
Reads ONLY non-market columns from FORECASTS (ADR-0084). Prints aggregates only (ADR-0148/0149).
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import duckdb
import numpy as np
import pandas as pd

from bil.data.availability_report import _pages, load_snapshot, parse_pages
from bil.models.epm_game_engine import (
    EXTRA_T30_MINUTES_V3_FEATURES,
    GAME_ENGINE_CORE_COLS,
    GAME_ENGINE_EXTRA_COLS,
    attach_minutes_v3_features,
    build_causal_player_mpg_history,
    compute_causal_hca,
    compute_causal_team_residual,
    fit_predict_game_margin,
    fit_predict_minutes_v3,
    rmse,
    weekly_bootstrap_rmse_diff,
)

ROOT = Path(__file__).resolve().parents[1]
# Predetermined basketball fallback constants (zero future-data dependence!)
SKILL_FALLBACKS: dict[str, float] = {
    "p_usg": 0.18,
    "p_tov_100": 2.5,
    "p_fg3a_100": 5.5,
}
SKILL_COLS: tuple[str, ...] = tuple(SKILL_FALLBACKS.keys())
DEV_RIDGE_GRID: tuple[float, ...] = (50.0, 200.0, 500.0, 1500.0)


def _norm_key(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _build_name_resolver_2027(
    db: duckdb.DuckDBPyConnection, repo_root: Path
) -> tuple[dict[str, int], Any]:
    """Build team-name map and unambiguous player printed-name resolver for 2026-27 PDFs."""
    tmap = {
        _norm_key(str(n)): int(tid)
        for n, tid in db.execute(
            f"SELECT DISTINCT team_name, CAST(team_id AS BIGINT) "
            f"FROM '{repo_root}/data/processed/injury-ledger-669/full-v6/submissions.parquet' "
            f"WHERE team_id IS NOT NULL"
        ).fetchall()
    }
    name_to_pids: dict[str, set[int]] = defaultdict(set)
    for pn, pid in db.execute(
        f"SELECT DISTINCT printed_name, CAST(player_id AS BIGINT) "
        f"FROM '{repo_root}/data/processed/injury-ledger-669/full-v6/players.parquet' "
        f"WHERE player_id IS NOT NULL AND printed_name IS NOT NULL"
    ).fetchall():
        name_to_pids[_norm_key(str(pn))].add(int(pid))
    for fn, ln, pid in db.execute(
        f"SELECT first_name, last_name, CAST(player_id AS BIGINT) "
        f"FROM '{repo_root}/data/processed/nba-enrich-v2/player_index.parquet' "
        f"WHERE player_id IS NOT NULL"
    ).fetchall():
        f_s, l_s = str(fn or "").strip(), str(ln or "").strip()
        if f_s and l_s:
            name_to_pids[_norm_key(f"{l_s}, {f_s}")].add(int(pid))
            name_to_pids[_norm_key(f"{f_s} {l_s}")].add(int(pid))
    pre_box_27 = repo_root / "data/processed/preseason-nba-stats-938-v2/box.parquet"
    if pre_box_27.exists():
        for pl, pid in db.execute(
            f"SELECT DISTINCT player, CAST(player_id AS BIGINT) FROM '{pre_box_27}' "
            f"WHERE season_end = 2027 AND player_id IS NOT NULL AND player IS NOT NULL"
        ).fetchall():
            pl_s = str(pl).strip()
            name_to_pids[_norm_key(pl_s)].add(int(pid))
            parts = pl_s.split()
            if len(parts) >= 2:
                name_to_pids[_norm_key(f"{' '.join(parts[1:])}, {parts[0]}")].add(int(pid))

    def _resolve(printed: str) -> int | None:
        raw_k = _norm_key(printed)
        cands = set(name_to_pids.get(raw_k, set()))
        if not cands and "," in printed:
            p_last, p_first = [x.strip() for x in printed.split(",", 1)]
            cands = set(name_to_pids.get(_norm_key(f"{p_first} {p_last}"), set()))
        if not cands:
            stripped = re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", raw_k).strip()
            cands = set(name_to_pids.get(re.sub(r"\s+", " ", stripped), set()))
        return next(iter(cands)) if len(cands) == 1 else None

    return tmap, _resolve


def _load_snapshot_late_scratches_2027(
    db: duckdb.DuckDBPyConnection,
    repo_root: Path,
    snapshots: Path,
    tips_27: dict[str, datetime],
) -> pd.DataFrame:
    """Load strictly incremental post-T-30 pre-tip (tip-30m < max(pub, avail) <= tip) 2026-27
    OUT/DOUBTFUL/AVAILABLE rows from availability-55 snapshots (covering Nov 29 - Dec 30+).
    """
    tmap, _resolve = _build_name_resolver_2027(db, repo_root)

    best_pub: dict[tuple[str, int], datetime] = {}
    best_players: dict[tuple[str, int], list[tuple[int, str]]] = {}
    for sdir in sorted(p.parent for p in snapshots.glob("*/*/matchups.json")):
        m_list = json.loads((sdir / "matchups.json").read_text())
        if not any(str(item.get("game_id")) in tips_27 for item in m_list):
            continue
        rep = load_snapshot(sdir)
        pub = rep.published_at
        if pub is None:
            continue
        seen_at = max(pub, rep.available_at)
        m_idx: dict[tuple[str, str], tuple[str, datetime]] = {}
        for item in m_list:
            gid = str(item.get("game_id") or "")
            if gid not in tips_27:
                continue
            tip_dt = tips_27[gid]
            if item.get("scheduled_tip_at"):
                tip_dt = min(tip_dt, datetime.fromisoformat(str(item["scheduled_tip_at"])))
            m_idx[(str(item.get("game_date", "")), str(item.get("matchup", "")))] = (gid, tip_dt)
        for sub in rep.submissions:
            if sub.status not in ("reported", "no_injuries"):
                continue
            hit = m_idx.get((sub.game_date.isoformat(), str(sub.matchup)))
            if hit is None:
                continue
            gid, tip_dt = hit
            if seen_at <= tip_dt - timedelta(minutes=30) or seen_at > tip_dt:
                continue
            tid = tmap.get(_norm_key(str(sub.team)))
            if tid is None:
                continue
            key = (gid, tid)
            if key in best_pub and pub <= best_pub[key]:
                continue
            best_pub[key] = pub
            plist: list[tuple[int, str]] = []
            for pl in sub.players:
                st = str(pl.status or "").lower()
                if st not in ("out", "doubtful", "available"):
                    continue
                pid = _resolve(pl.name)
                if pid is not None:
                    plist.append((pid, st))
            best_players[key] = plist

    rows = [
        {"game": int(g), "team_id": t, "player_id": pid, "t0_status": st}
        for (g, t), plist in best_players.items()
        for (pid, st) in plist
    ]
    return pd.DataFrame(rows, columns=["game", "team_id", "player_id", "t0_status"])


def _load_injury_quarters_2027(
    db: duckdb.DuckDBPyConnection,
    repo_root: Path,
    upstream: Path,
    injury_quarters: Path,
    tips_27: dict[str, datetime],
) -> pd.DataFrame:
    """Load strictly pre-tip post-T-30 (tip-30m < max(pub, ret) <= tip) 15-min official PDFs."""
    tmap, _resolve = _build_name_resolver_2027(db, repo_root)
    gc_rows = db.execute(
        f"SELECT lpad(game_id::VARCHAR, 10, '0') AS game_id, CAST(game_date AS DATE)::VARCHAR AS gd, "
        f"CAST(team_id AS BIGINT) AS team_id FROM '{upstream}/game_context.parquet' "
        f"WHERE season = 2026"
    ).fetchall()
    gd_tid_to_game: dict[tuple[str, int], tuple[str, datetime]] = {}
    for gid, gd, tid in gc_rows:
        if gid in tips_27:
            gd_tid_to_game[(str(gd)[:10], int(tid))] = (str(gid), tips_27[str(gid)])

    best_pub: dict[tuple[str, int], datetime] = {}
    best_players: dict[tuple[str, int], list[tuple[int, str]]] = {}
    for rfile in sorted(injury_quarters.glob("*/*/receipt.json")):
        pdf_p = rfile.parent / "report.pdf"
        if not pdf_p.exists():
            continue
        rec = json.loads(rfile.read_text())
        pub = datetime.fromisoformat(rec["published_at"])
        ret = datetime.fromisoformat(rec["retrieved_at"])
        seen = max(pub, ret)
        subs = parse_pages(_pages(pdf_p.read_bytes()), pub)
        for sub in subs:
            if sub.status not in ("reported", "no_injuries"):
                continue
            tid = tmap.get(_norm_key(str(sub.team)))
            if tid is None:
                continue
            hit = gd_tid_to_game.get((sub.game_date.isoformat(), tid))
            if hit is None:
                continue
            gid, tip_dt = hit
            if seen <= tip_dt - timedelta(minutes=30) or seen > tip_dt:
                continue
            key = (gid, tid)
            if key in best_pub and pub <= best_pub[key]:
                continue
            best_pub[key] = pub
            plist: list[tuple[int, str]] = []
            for pl in sub.players:
                st = str(pl.status or "").lower()
                if st not in ("out", "doubtful", "available"):
                    continue
                pid = _resolve(pl.name)
                if pid is not None:
                    plist.append((pid, st))
            best_players[key] = plist

    rows = [
        {"game": int(g), "team_id": t, "player_id": pid, "t0_status": st}
        for (g, t), plist in best_players.items()
        for (pid, st) in plist
    ]
    return pd.DataFrame(rows, columns=["game", "team_id", "player_id", "t0_status"])


def _load_tipoff_lineups_2027(lineups: Path, tips_27: dict[str, datetime]) -> pd.DataFrame:
    """Load strictly pre-tip (stamp <= tip_utc) confirmed starters and inactives."""
    et_tz = ZoneInfo("America/New_York")
    rows: list[dict[str, Any]] = []
    for lp in sorted(lineups.glob("202*-*.json")):
        d = json.loads(lp.read_text())
        if not isinstance(d, dict) or "games" not in d:
            continue
        stamps = d.get("stamps", {})
        for role_key, role_val in (("games", "starter"), ("inactive", "inactive")):
            for gid_str, tdict in d.get(role_key, {}).items():
                if gid_str not in tips_27:
                    continue
                tip_dt = tips_27[gid_str]
                for tid_str, pids in tdict.items():
                    st_list = stamps.get(gid_str, {}).get(tid_str, [])
                    if not st_list:
                        continue
                    st_dt = datetime.fromisoformat(str(st_list[-1]))
                    if st_dt.tzinfo is None:
                        st_dt = st_dt.replace(tzinfo=et_tz)
                    if st_dt > tip_dt:
                        continue
                    for pid in pids:
                        rows.append(
                            {
                                "game": int(gid_str),
                                "team_id": int(tid_str),
                                "player_id": int(pid),
                                "lu_role": role_val,
                            }
                        )
    return pd.DataFrame(rows, columns=["game", "team_id", "player_id", "lu_role"]).drop_duplicates(
        ["game", "team_id", "player_id"], keep="last"
    )


def load_incremental_t0_late_scratches(
    db: duckdb.DuckDBPyConnection,
    repo_root: Path,
    upstream: Path,
    snapshots: Path | None = None,
    injury_quarters: Path | None = None,
    lineups: Path | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Strictly incremental post-T-30 pre-tip (tip - 30m < pub <= tip) late scratches.

    Reuses the exact ESPN-prioritized + schedule-mirror played-ET-date tip-resolution logic of
    upstream ``minutes.py`` across all seasons (2020-27).
    Note: historical ledgers record publication timestamps without independently witnessed capture
    timestamps; 2026-27 full-v6 covers Oct 20 - Nov 28.
    """
    sched = repo_root / "data/raw/stats-mirror-936-v3/schedule.parquet"
    gc_p = upstream / "game_context.parquet"
    sub_hist = repo_root / "data/processed/injury-unified-v1/submissions.parquet"
    pl_hist = repo_root / "data/processed/injury-unified-v1/players.parquet"
    sub_27 = repo_root / "data/processed/injury-ledger-669/full-v6/submissions.parquet"
    pl_27 = repo_root / "data/processed/injury-ledger-669/full-v6/players.parquet"

    espn_parts = [
        f"SELECT cw.nba_game_id AS game_id, e.start_date "
        f"FROM read_parquet('{repo_root}/data/raw/m12-sdv/crosswalk/nba_schedule_crosswalk_{y}.parquet') cw "
        f"JOIN read_parquet('{repo_root}/data/raw/m12-sdv/espn/nba_schedule_{y}.parquet') e "
        f"  ON CAST(cw.espn_game_id AS BIGINT) = CAST(e.game_id AS BIGINT)"
        for y in range(2020, 2028)
        if (repo_root / f"data/raw/m12-sdv/crosswalk/nba_schedule_crosswalk_{y}.parquet").exists()
    ]
    espn_sql = " UNION ALL ".join(espn_parts)
    valid_tips_cte = f"""
        WITH gc AS (
            SELECT lpad(game_id::VARCHAR, 10, '0') AS game_id,
                   (season + 1)::INT AS season_end,
                   MIN(CAST(game_date AS DATE)) AS game_date
            FROM '{gc_p}' WHERE season BETWEEN 2019 AND 2026 GROUP BY 1, 2
        ),
        s AS (
            SELECT game_id, MIN(CAST(tip_utc AS TIMESTAMPTZ)) AS tip_utc
            FROM '{sched}' WHERE season_end BETWEEN 2020 AND 2027 GROUP BY 1
        ),
        e AS (
            SELECT game_id, MIN(CAST(start_date AS TIMESTAMPTZ)) AS espn_tip
            FROM ({espn_sql}) GROUP BY 1
        ),
        valid_tips AS (
            SELECT gc.game_id, gc.season_end,
                   CASE
                       WHEN (e.espn_tip AT TIME ZONE 'America/New_York')::DATE = gc.game_date
                           THEN e.espn_tip
                       WHEN (s.tip_utc AT TIME ZONE 'America/New_York')::DATE = gc.game_date
                           THEN s.tip_utc
                   END AS tip_utc
            FROM gc
            LEFT JOIN s USING (game_id)
            LEFT JOIN e USING (game_id)
        )
    """

    t0_hist = db.execute(f"""
        {valid_tips_cte},
        subs AS (
            SELECT s.game_id, CAST(s.team_id AS BIGINT) AS team_id, s.source, s.published_at
            FROM '{sub_hist}' s JOIN valid_tips g USING (game_id)
            WHERE s.season_end BETWEEN 2020 AND 2026
              AND g.tip_utc IS NOT NULL
              AND s.published_at > g.tip_utc - INTERVAL '30 minutes'
              AND s.published_at <= g.tip_utc
              AND s.state = 'reported'
        ),
        latest AS (
            SELECT game_id, team_id, source, published_at FROM subs
            QUALIFY ROW_NUMBER() OVER (
                PARTITION BY game_id, team_id ORDER BY published_at DESC, (source = 'official_pdf') DESC
            ) = 1
        )
        SELECT l.game_id::BIGINT AS game, l.team_id, CAST(p.player_id AS BIGINT) AS player_id,
               LOWER(COALESCE(p.status, '')) AS t0_status
        FROM latest l
        JOIN '{pl_hist}' p
          ON l.game_id = p.game_id AND l.team_id = CAST(p.team_id AS BIGINT)
         AND l.source = p.source AND l.published_at = p.published_at
        WHERE p.player_id IS NOT NULL
          AND LOWER(COALESCE(p.status, '')) IN ('out', 'doubtful', 'available')
    """).df()

    t0_27 = db.execute(f"""
        {valid_tips_cte},
        subs AS (
            SELECT s.game_id, CAST(s.team_id AS BIGINT) AS team_id,
                   CAST(s.publication_utc AS TIMESTAMPTZ) AS pub
            FROM '{sub_27}' s JOIN valid_tips g USING (game_id)
            WHERE g.season_end = 2027 AND g.tip_utc IS NOT NULL
              AND CAST(s.publication_utc AS TIMESTAMPTZ) > g.tip_utc - INTERVAL '30 minutes'
              AND CAST(s.publication_utc AS TIMESTAMPTZ) <= g.tip_utc
              AND LOWER(COALESCE(s.status, '')) IN ('reported', 'no_injuries')
        ),
        latest AS (SELECT game_id, team_id, MAX(pub) AS pub FROM subs GROUP BY 1, 2)
        SELECT l.game_id::BIGINT AS game, l.team_id, CAST(p.player_id AS BIGINT) AS player_id,
               LOWER(COALESCE(p.status, '')) AS t0_status
        FROM latest l
        JOIN '{pl_27}' p
          ON l.game_id = p.game_id AND CAST(p.team_id AS BIGINT) = l.team_id
         AND CAST(p.publication_utc AS TIMESTAMPTZ) = l.pub
        WHERE p.player_id IS NOT NULL
          AND LOWER(COALESCE(p.status, '')) IN ('out', 'doubtful', 'available')
    """).df()

    parts = [t0_hist, t0_27]
    tips_27: dict[str, datetime] = {}
    if any(p is not None and p.exists() for p in (snapshots, injury_quarters, lineups)):
        tips_rows = db.execute(
            f"{valid_tips_cte} SELECT game_id, tip_utc FROM valid_tips "
            f"WHERE season_end = 2027 AND tip_utc IS NOT NULL"
        ).fetchall()
        tips_27 = {str(g): t for g, t in tips_rows}
    if snapshots is not None and snapshots.exists():
        parts.append(_load_snapshot_late_scratches_2027(db, repo_root, snapshots, tips_27))
    if injury_quarters is not None and injury_quarters.exists():
        parts.append(_load_injury_quarters_2027(db, repo_root, upstream, injury_quarters, tips_27))

    t0_status_df = pd.concat(parts, ignore_index=True).drop_duplicates(
        ["game", "team_id", "player_id"], keep="last"
    )
    if lineups is not None and lineups.exists():
        t0_lineups_df = _load_tipoff_lineups_2027(lineups, tips_27)
    else:
        t0_lineups_df = pd.DataFrame(columns=["game", "team_id", "player_id", "lu_role"])
    return t0_status_df, t0_lineups_df


def evaluate_rating_source(
    mins_eval: pd.DataFrame,
    gc: pd.DataFrame,
    ratings: pd.DataFrame,
    pub: pd.DataFrame,
) -> dict[str, Any]:
    """Select ridge strictly on 2022-24 DEV, then evaluate 2x2 factorial arms on 2024-27."""
    m = pd.merge_asof(
        mins_eval.sort_values("day").reset_index(drop=True),
        ratings.sort_values("day"),
        on="day",
        by="player_id",
        direction="backward",
        tolerance=14,
    )
    missing_min_share = float(m.loc[m["o"].isna(), "min_t30"].sum() / max(m["min_t30"].sum(), 1.0))
    m["o"] = m["o"].fillna(-2.0)
    m["d"] = m["d"].fillna(-0.5)
    m["tot"] = m["o"] + m["d"]
    for sc, default_val in SKILL_FALLBACKS.items():
        m[sc] = m[sc].fillna(default_val)
    m = m.merge(gc[["game", "home_id"]], on="game", how="inner")
    m["sign"] = np.where(m["team_id"] == m["home_id"], 1.0, -1.0)

    def _agg_games(min_col: str) -> pd.DataFrame:
        w = m["sign"] * m[min_col].fillna(0.0) / 48.0
        tmp = (
            pd.DataFrame(
                {
                    "game": m["game"],
                    "tot_diff": w * m["tot"],
                    "o_diff": w * m["o"],
                    "d_diff": w * m["d"],
                    "s_usg": w * m["p_usg"],
                    "s_tov": w * m["p_tov_100"],
                    "s_3pa": w * m["p_fg3a_100"],
                }
            )
            .groupby("game", as_index=False)
            .sum()
        )
        g = (
            gc.merge(tmp, on="game", how="inner")
            .sort_values(["season_end", "gd", "game"])
            .reset_index(drop=True)
        )
        g["team_resid"] = compute_causal_team_residual(g, prior_k=22.0, decay=0.96)
        g["causal_hca"] = compute_causal_hca(g)
        return g

    # Strict 2022-24 DEV selection for standardized ridge penalty (zero peeking at 2024-27!)
    g_dev = _agg_games("min_v3")
    dev_mask = g_dev["season_end"].isin([2022, 2023, 2024]).to_numpy()
    dev_scores: dict[str, float] = {}
    best_ridge = DEV_RIDGE_GRID[0]
    best_dev_rmse = float("inf")
    for lam in DEV_RIDGE_GRID:
        p_dev, _ = fit_predict_game_margin(
            g_dev,
            eval_seasons=(2022, 2023, 2024),
            core_cols=GAME_ENGINE_CORE_COLS,
            extra_cols=GAME_ENGINE_EXTRA_COLS,
            extra_ridge=lam,
        )
        r_dev = rmse(g_dev.loc[dev_mask, "y"].to_numpy(dtype=np.float64), p_dev[dev_mask])
        dev_scores[str(lam)] = round(r_dev, 4)
        if r_dev < best_dev_rmse:
            best_dev_rmse = r_dev
            best_ridge = lam

    g_dev_t0 = _agg_games("min_v3_t0")
    p_dev_t0, _ = fit_predict_game_margin(
        g_dev_t0,
        eval_seasons=(2022, 2023, 2024),
        core_cols=GAME_ENGINE_CORE_COLS,
        extra_cols=GAME_ENGINE_EXTRA_COLS,
        extra_ridge=best_ridge,
    )
    dev_t0_rmse = round(
        rmse(g_dev_t0.loc[dev_mask, "y"].to_numpy(dtype=np.float64), p_dev_t0[dev_mask]), 4
    )

    ev_base = pub.merge(gc[["game", "season_end", "gd"]], on="game", how="inner")
    results: dict[str, Any] = {
        "missing_o_rating_v2_min_share_panel": round(missing_min_share, 5),
        "dev_2022_24_ridge_selection": {
            "grid": dev_scores,
            "selected_ridge": best_ridge,
            "dev_t0_rmse": dev_t0_rmse,
        },
    }

    arms = [
        (
            "baseline_1wt_v2_t30",
            "min_t30",
            ("tot_diff", "court", "b2b_diff", "rest_diff", "home_alt"),
            (),
            0.0,
        ),
        (
            "baseline_1wt_v3_t30",
            "min_v3",
            ("tot_diff", "court", "b2b_diff", "rest_diff", "home_alt"),
            (),
            0.0,
        ),
        ("od_clean_v2_t30", "min_t30", GAME_ENGINE_CORE_COLS, (), 0.0),
        ("engine_v2_t30", "min_t30", GAME_ENGINE_CORE_COLS, GAME_ENGINE_EXTRA_COLS, best_ridge),
        ("engine_v3_t30", "min_v3", GAME_ENGINE_CORE_COLS, GAME_ENGINE_EXTRA_COLS, best_ridge),
        (
            "engine_v3_t0_late",
            "min_v3_t0",
            GAME_ENGINE_CORE_COLS,
            GAME_ENGINE_EXTRA_COLS,
            best_ridge,
        ),
    ]

    pred_store: dict[str, pd.DataFrame] = {}
    for arm_name, min_col, core_cols, extra_cols, extra_ridge in arms:
        g = _agg_games(min_col)
        preds, weights = fit_predict_game_margin(
            g,
            eval_seasons=(2025, 2026, 2027),
            core_cols=core_cols,
            extra_cols=extra_cols,
            extra_ridge=extra_ridge,
        )
        ev = ev_base.merge(pd.DataFrame({"game": g["game"], "pred": preds}), on="game", how="inner")
        pred_store[arm_name] = ev

        arm_out: dict[str, Any] = {"weights_2027": weights.get(2027, {})}
        base_ev = pred_store["baseline_1wt_v2_t30"]
        for tag, mask in [
            ("2024-25", ev["season_end"] == 2025),
            ("2025-26", ev["season_end"] == 2026),
            ("2026-27", ev["season_end"] == 2027),
            ("pooled_2024_27", ev["season_end"].isin([2025, 2026, 2027])),
        ]:
            z = ev[mask]
            zb = base_ev[mask]
            y = z["actual_home_margin"].to_numpy(dtype=np.float64)
            pr = z["pred"].to_numpy(dtype=np.float64)
            epm_p = z["epm_pred_home_margin_exact"].to_numpy(dtype=np.float64)
            b_pr = zb["pred"].to_numpy(dtype=np.float64)
            diff_e, lo_e, hi_e = weekly_bootstrap_rmse_diff(y, pr, epm_p, z["gd"])
            diff_b, lo_b, hi_b = weekly_bootstrap_rmse_diff(y, pr, b_pr, z["gd"])
            arm_out[tag] = {
                "games": int(len(z)),
                "rmse": round(rmse(y, pr), 4),
                "epm_pub_rmse": round(rmse(y, epm_p), 4),
                "vs_epm_pub": round(diff_e, 4),
                "ci95_vs_epm": [round(lo_e, 4), round(hi_e, 4)],
                "vs_baseline": round(diff_b, 4),
                "ci95_vs_baseline": [round(lo_b, 4), round(hi_b, 4)],
                "corr_epm_pub": round(float(np.corrcoef(pr, epm_p)[0, 1]), 4),
                "sd_diff_epm_pub": round(float(np.std(pr - epm_p)), 4),
            }
        results[arm_name] = arm_out

    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument(
        "--snapshots",
        type=Path,
        default=None,
        help="Optional availability-55 snapshots root for 2026-27 post-T-30 late scratches",
    )
    parser.add_argument(
        "--injury-quarters",
        type=Path,
        default=None,
        help="Optional injury-quarters/reports root for 15-min post-T-30 official PDFs",
    )
    parser.add_argument(
        "--lineups",
        type=Path,
        default=None,
        help="Optional tipoff/lineups root for pre-tip confirmed starters and inactives",
    )
    parser.add_argument("upstream", type=Path)
    parser.add_argument("run3", type=Path)
    parser.add_argument("forecasts", type=Path)
    parser.add_argument("out", type=Path)
    a = parser.parse_args()

    db = duckdb.connect()
    pub = pd.read_csv(
        a.forecasts,
        usecols=[
            "season",
            "game_id",
            "date_et",
            "actual_home_margin",
            "epm_pred_home_margin_exact",
            "apex_v3_pred_home_margin",
            "jalen_v1_pred_home_margin",
            "apex_jalen_blend_pred_home_margin",
        ],
    ).dropna(subset=["actual_home_margin", "epm_pred_home_margin_exact"])
    pub["game"] = pub["game_id"].astype(np.int64)

    logs = db.execute(f"""
        SELECT season_end, game_id::BIGINT AS game, game_date::DATE AS game_date,
               player_id::BIGINT AS player_id, is_playoffs, m::DOUBLE AS m
        FROM '{a.upstream}/logs_2027.parquet'
        WHERE season_end BETWEEN 2015 AND 2027 AND m > 0
        ORDER BY game_date, game_id
    """).df()
    cur_df, prior_df = build_causal_player_mpg_history(logs)

    avail_min_cols = {
        str(r[0])
        for r in db.execute(
            f"DESCRIBE SELECT * FROM '{a.upstream}/minutes_v2_2027.parquet'"
        ).fetchall()
    }
    extra_sel = [c for c in EXTRA_T30_MINUTES_V3_FEATURES if c in avail_min_cols]
    extra_sql = (", " + ", ".join(f"m.{c}" for c in extra_sel)) if extra_sel else ""

    mins = db.execute(f"""
        WITH tg AS (
            SELECT season_end, team_id::BIGINT AS team_id, game_id::BIGINT AS game,
                   row_number() OVER (PARTITION BY season_end, team_id ORDER BY game_date, game_id) AS team_gnum
            FROM (SELECT DISTINCT season_end, team_id, game_id, game_date
                  FROM '{a.upstream}/minutes_v2_2027.parquet' WHERE season_end BETWEEN 2017 AND 2027)
        )
        SELECT m.season_end, m.game_id::BIGINT AS game, m.game_date::DATE AS gd,
               m.team_id::BIGINT AS team_id, m.player_id::BIGINT AS player_id,
               tg.team_gnum, m.is_playoffs::INT AS is_po,
               m.coach_top5, m.coach_top7, m.shared_min,
               m.p_play, m.cond_min, m.p_start, m.min_t30,
               m.actual_min, m.actual_played,
               m.st_out, m.st_doubtful, m.st_questionable, m.has_report{extra_sql}
        FROM '{a.upstream}/minutes_v2_2027.parquet' m
        JOIN tg ON tg.season_end = m.season_end AND tg.team_id = m.team_id AND tg.game = m.game_id
        WHERE m.season_end BETWEEN 2017 AND 2027
    """).df()
    mins["day"] = (pd.to_datetime(mins["gd"]) - pd.Timestamp("1990-01-01")).dt.days.astype(np.int64)

    apex_daily = db.execute(f"""
        SELECT player_id::BIGINT AS player_id,
               date_diff('day', DATE '1990-01-01', game_date::DATE)::BIGINT AS day,
               o_rating::DOUBLE AS apex_o, d_rating::DOUBLE AS apex_d
        FROM '{a.upstream}/ratings_apex_daily_2027.parquet'
        WHERE season_end BETWEEN 2017 AND 2027
    """).df()

    pos_parts = [
        f"SELECT CAST(player_id AS BIGINT) AS player_id, "
        f"CASE WHEN UPPER(COALESCE(position, '')) IN ('C', 'C-F', 'F-C') THEN 2 "
        f"WHEN UPPER(COALESCE(position, '')) IN ('G', 'PG', 'SG') THEN 0 ELSE 1 END AS pos_g "
        f"FROM '{a.repo_root}/data/processed/nba-enrich-v2/player_index.parquet' "
        f"WHERE player_id IS NOT NULL"
    ]
    newcomers_players = a.repo_root / "data/processed/m15-newcomers-2027-v1/players.parquet"
    if newcomers_players.exists():
        pos_parts.append(
            f"SELECT CAST(player_id AS BIGINT) AS player_id, "
            f"CASE WHEN UPPER(COALESCE(position, '')) IN ('C', 'C-F', 'F-C') THEN 2 "
            f"WHEN UPPER(COALESCE(position, '')) IN ('G', 'PG', 'SG') THEN 0 ELSE 1 END AS pos_g "
            f"FROM '{newcomers_players}' WHERE player_id IS NOT NULL"
        )
    pos_df = db.execute(" UNION ALL ".join(pos_parts)).df().drop_duplicates("player_id")

    panel = attach_minutes_v3_features(mins, cur_df, prior_df, apex_daily, pos_df=pos_df)
    t0_late, t0_lineups = load_incremental_t0_late_scratches(
        db,
        a.repo_root,
        a.upstream,
        a.snapshots,
        a.injury_quarters,
        a.lineups,
    )
    scored_mins = fit_predict_minutes_v3(
        panel,
        eval_seasons=range(2020, 2028),
        t0_late_scratches=t0_late,
        t0_lineups=t0_lineups,
    )

    min_metrics: dict[str, Any] = {
        "loaded_late_t0_status_rows": int(len(t0_late)),
        "loaded_t0_lineup_rows": int(len(t0_lineups)),
        "newly_downgraded_t0_rows": int(scored_mins["t0_newly_downgraded"].sum()),
        "newly_upgraded_t0_rows": int(scored_mins["t0_newly_upgraded"].sum()),
        "confirmed_t0_starters": int(scored_mins["t0_confirmed_starters"].sum()),
        "confirmed_t0_inactives": int(scored_mins["t0_confirmed_inactives"].sum()),
    }
    real_log_games = set(logs["game"].astype(np.int64).unique())
    for s in (2025, 2026, 2027):
        z = scored_mins[
            (scored_mins["season_end"] == s)
            & scored_mins["actual_min"].notna()
            & scored_mins["game"].isin(real_log_games)
        ]
        ze = z[z["team_gnum"] <= 5]
        min_metrics[str(s)] = {
            "v2_rmse": round(rmse(z["actual_min"].to_numpy(), z["min_t30"].to_numpy()), 4),
            "v3_rmse": round(rmse(z["actual_min"].to_numpy(), z["min_v3"].to_numpy()), 4),
            "v3_t0_rmse": round(rmse(z["actual_min"].to_numpy(), z["min_v3_t0"].to_numpy()), 4),
            "v2_g1_5_rmse": round(rmse(ze["actual_min"].to_numpy(), ze["min_t30"].to_numpy()), 4),
            "v3_g1_5_rmse": round(rmse(ze["actual_min"].to_numpy(), ze["min_v3"].to_numpy()), 4),
        }

    gc = db.execute(f"""
        WITH g AS (
            SELECT game_id::BIGINT AS game, season + 1 AS season_end, game_date::DATE AS gd,
                   team_id::BIGINT AS team_id, designated_home::BOOL AS home,
                   coalesce(neutral_site, false)::INT AS neutral,
                   coalesce(covid_era, false)::INT AS covid,
                   coalesce(b2b, false)::INT AS b2b,
                   coalesce(rest_days, 2)::DOUBLE AS rest_days,
                   coalesce(denver_or_salt_lake, false)::INT AS alt,
                   coalesce(eliminated_by_wins_bound, false)::INT AS elim
            FROM '{a.upstream}/game_context.parquet' WHERE season BETWEEN 2019 AND 2026
        ),
        y AS (
            SELECT l.game_id::BIGINT AS game,
                   sum(CASE WHEN g.home THEN l.pts ELSE -l.pts END)::DOUBLE AS y
            FROM '{a.upstream}/logs_2027.parquet' l
            JOIN g ON g.game = l.game_id::BIGINT AND g.team_id = l.team_id::BIGINT
            WHERE l.season_end BETWEEN 2020 AND 2027
            GROUP BY 1
        )
        SELECT h.game, h.season_end, h.gd, h.team_id AS home_id, a.team_id AS away_id,
               1 - h.neutral AS court,
               (1 - h.neutral) * (1 - h.covid) AS court_clean,
               (1 - h.neutral) * h.covid AS court_covid,
               a.b2b - h.b2b AS b2b_diff,
               h.b2b::DOUBLE AS hb2b, a.b2b::DOUBLE AS ab2b,
               least(h.rest_days, 4) - least(a.rest_days, 4) AS rest_diff,
               h.alt * (1 - h.neutral) AS home_alt,
               a.elim - h.elim AS elim_diff, y.y
        FROM g h JOIN g a ON a.game = h.game AND NOT a.home JOIN y ON y.game = h.game WHERE h.home
    """).df()

    exp = (
        db.execute(
            f"SELECT nba_id::BIGINT AS player_id, day::BIGINT AS d, oepm AS o, depm AS d_rat, "
            f"{', '.join(SKILL_COLS)} FROM '{a.run3}/exports.parquet'"
        )
        .df()
        .rename(columns={"d": "day", "d_rat": "d"})
        .drop_duplicates(["player_id", "day"])
    )
    # Explicitly select o/d on 2027 (matching m15_epm_daily.py:824-828) and o_held/d_held on 2020-26!
    rep = (
        db.execute(
            f"SELECT nba_id::BIGINT AS player_id, day::BIGINT AS d, "
            f"CASE WHEN season = 2027 THEN o ELSE o_held END AS o, "
            f"CASE WHEN season = 2027 THEN d ELSE d_held END AS d_rat, "
            f"{', '.join(SKILL_COLS)} FROM '{a.run3}/daily.parquet'"
        )
        .df()
        .rename(columns={"d": "day", "d_rat": "d"})
        .drop_duplicates(["player_id", "day"])
    )

    mins20 = scored_mins[scored_mins["season_end"] >= 2020].copy()
    said: dict[str, Any] = {
        "minutes_accuracy": min_metrics,
        "actual_epm": evaluate_rating_source(mins20, gc, exp, pub),
        "opus_replica": evaluate_rating_source(mins20, gc, rep, pub),
    }
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(said, indent=2))
    print(json.dumps(said, indent=2))


if __name__ == "__main__":
    main()
