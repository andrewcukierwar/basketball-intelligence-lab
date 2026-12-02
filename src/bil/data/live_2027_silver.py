"""Build accounting-checked 2026–27 silver_preliminary RAPM possessions from Mac mini captures (#167).

Reads the latest verified ``postgame_github`` capture manifest in ``<store>``, checks every
Parquet SHA-256 on disk, extracts exact 10-man NBA ``player_id`` lineups from Bentes
``possessions_regular_YYYY.parquet``, reconciles game scoring against ``pbp_regular_YYYY.parquet``,
quarantines any failing game or malformed possession, and atomically writes:
* ``model_row_2026_27.parquet`` — canonical-compatible RAPM possession rows (points per 100 poss,
  10 distinct player IDs, pre-possession home/margin/period/elapsed_ms covariates)
* ``game_reconciliation.parquet`` — per-game disposition, score reconciliation, and possession counts
* ``silver_2026_27_manifest.json`` — content-addressed manifest binding all input/output digests.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb

VERSION = "live-2027-silver-adr-0051-v1"
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
CLOCK_RE = re.compile(r"^(\d+):(\d+(?:\.\d+)?)$")
PLAYER_TOKEN_RE = re.compile(r"^\s*(\d+)\b")
MAX_TECH_FT_POINT_DIFF = 2.0


class LiveSilverError(RuntimeError):
    """Raised when live capture manifests or Parquets fail verification."""


def parse_lineup_ids(raw: Any) -> tuple[int, ...] | None:
    """Extract 5 sorted distinct positive NBA player IDs from a Bentes lineup string."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    ids: list[int] = []
    for part in raw.split(","):
        m = PLAYER_TOKEN_RE.match(part)
        if not m:
            return None
        pid = int(m.group(1))
        if pid <= 0:
            return None
        ids.append(pid)
    if len(ids) != 5 or len(set(ids)) != 5:
        return None
    return tuple(sorted(ids))


def clock_to_elapsed_ms(period: int, start_time: Any) -> float:
    """Convert ``(period, 'MM:SS.ss')`` remaining clock into elapsed game milliseconds."""
    if period < 1:
        raise LiveSilverError(f"invalid period: {period}")
    if period <= 4:
        period_start_s = (period - 1) * 720.0
        period_len_s = 720.0
    else:
        period_start_s = 2880.0 + (period - 5) * 300.0
        period_len_s = 300.0
    if not isinstance(start_time, str):
        return period_start_s * 1000.0
    m = CLOCK_RE.match(start_time.strip())
    if not m:
        return period_start_s * 1000.0
    rem_s = float(m.group(1)) * 60.0 + float(m.group(2))
    elapsed_in_period = max(0.0, min(period_len_s, period_len_s - rem_s))
    return (period_start_s + elapsed_in_period) * 1000.0


def latest_postgame_github_manifest(store: Path) -> Path:
    """Return the latest ``captures/postgame_github/*/manifest.json`` in ``store``."""
    base = store / "captures" / "postgame_github"
    if not base.exists():
        raise LiveSilverError(f"no postgame_github captures under {base}")
    manifests = sorted(base.glob("*/manifest.json"))
    if not manifests:
        raise LiveSilverError(f"no postgame_github manifest.json files under {base}")
    return manifests[-1]


def _verified_parquet(store: Path, entry: Mapping[str, Any]) -> tuple[Path, str]:
    if not entry.get("ok"):
        raise LiveSilverError(f"capture entry {entry.get('key')!r} failed: {entry.get('error')}")
    digest = str(entry.get("sha256", ""))
    if not DIGEST_RE.fullmatch(digest):
        raise LiveSilverError(f"invalid SHA-256 for {entry.get('key')!r}: {digest!r}")
    rel = str(entry.get("object_relpath", ""))
    path = (store / rel).resolve()
    if not path.is_relative_to(store.resolve()) or not path.is_file():
        raise LiveSilverError(f"missing or invalid captured Parquet: {path}")
    if sha256(path.read_bytes()).hexdigest() != digest:
        raise LiveSilverError(f"SHA-256 mismatch on captured Parquet: {path}")
    return path, digest


def _write_parquet_atomic(
    path: Path, rows: Sequence[Mapping[str, Any]], columns: Sequence[tuple[str, str]]
) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    schema = ", ".join(f'"{col}" {dtype}' for col, dtype in columns)
    try:
        with duckdb.connect() as conn:
            conn.execute(f"CREATE TABLE out_tbl ({schema})")
            if rows:
                col_names = [col for col, _ in columns]
                placeholders = ", ".join("?" for _ in col_names)
                col_list = ", ".join(f'"{col}"' for col in col_names)
                conn.executemany(
                    f"INSERT INTO out_tbl ({col_list}) VALUES ({placeholders})",
                    [[r[c] for c in col_names] for r in rows],
                )
            escaped = str(tmp).replace("'", "''")
            conn.execute(f"COPY out_tbl TO '{escaped}' (FORMAT PARQUET, COMPRESSION ZSTD)")
        digest = sha256(tmp.read_bytes()).hexdigest()
        os.replace(tmp, path)
        return digest
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _write_json_atomic(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


MODEL_ROW_COLUMNS: tuple[tuple[str, str], ...] = (
    ("season_start_year", "INTEGER"),
    ("playoff", "BOOLEAN"),
    ("game_id", "VARCHAR"),
    ("game_date", "DATE"),
    ("possession_seq", "INTEGER"),
    ("period", "INTEGER"),
    ("elapsed_ms", "DOUBLE"),
    ("offense_home", "BOOLEAN"),
    ("score_margin", "DOUBLE"),
    ("model_points", "DOUBLE"),
    ("weight", "DOUBLE"),
    ("o1", "BIGINT"),
    ("o2", "BIGINT"),
    ("o3", "BIGINT"),
    ("o4", "BIGINT"),
    ("o5", "BIGINT"),
    ("d1", "BIGINT"),
    ("d2", "BIGINT"),
    ("d3", "BIGINT"),
    ("d4", "BIGINT"),
    ("d5", "BIGINT"),
)

RECON_COLUMNS: tuple[tuple[str, str], ...] = (
    ("game_id", "VARCHAR"),
    ("game_date", "DATE"),
    ("accepted", "BOOLEAN"),
    ("reason", "VARCHAR"),
    ("final_home", "DOUBLE"),
    ("final_away", "DOUBLE"),
    ("poss_home", "DOUBLE"),
    ("poss_away", "DOUBLE"),
    ("total_pts_diff", "DOUBLE"),
    ("total_possessions", "INTEGER"),
    ("eligible_possessions", "INTEGER"),
    ("dropped_lineup_possessions", "INTEGER"),
)


def build_live_2027_silver(
    store: Path,
    output_dir: Path,
    *,
    manifest_path: Path | None = None,
    max_tech_ft_diff: float = MAX_TECH_FT_POINT_DIFF,
) -> dict[str, Any]:
    """Build accounting-checked 2026–27 ``silver_preliminary`` RAPM rows from ``store``."""
    mpath = manifest_path or latest_postgame_github_manifest(store)
    capture_manifest = json.loads(mpath.read_text(encoding="utf-8"))
    by_key = {str(e["key"]): e for e in capture_manifest.get("entries", [])}

    for req in ("bentes_pbp_regular", "bentes_possessions_regular"):
        if req not in by_key:
            raise LiveSilverError(f"capture manifest missing required key {req!r}")

    pbp_path, pbp_sha = _verified_parquet(store, by_key["bentes_pbp_regular"])
    poss_path, poss_sha = _verified_parquet(store, by_key["bentes_possessions_regular"])
    season_end_year = int(capture_manifest.get("season_end_year", 2027))
    season_start_year = season_end_year - 1

    with duckdb.connect() as conn:
        game_meta = {
            str(r[0]): (r[1], str(r[2]), str(r[3]), float(r[4] or 0.0), float(r[5] or 0.0))
            for r in conn.execute(
                "SELECT game_id, min(game_date), any_value(team_home), any_value(team_away), "
                "max(hs), max(vs) FROM read_parquet(?) GROUP BY game_id ORDER BY game_id",
                [str(pbp_path)],
            ).fetchall()
        }
        raw_poss = conn.execute(
            "SELECT game_id, period, start_time, score_team_start, score_opp_start, "
            "team_poss, opp, pts_poss, lineup_team, lineup_opp, poss_num_team "
            "FROM read_parquet(?) ORDER BY game_id, period, team_poss, poss_num_team",
            [str(poss_path)],
        ).fetchall()

    by_game: dict[str, list[tuple[Any, ...]]] = {}
    for row in raw_poss:
        by_game.setdefault(str(row[0]), []).append(row)

    model_rows: list[dict[str, Any]] = []
    recon_rows: list[dict[str, Any]] = []
    accepted_games = 0
    exact_score_games = 0

    for gid in sorted(game_meta):
        gdate, team_home, team_away, final_home, final_away = game_meta[gid]
        g_poss = by_game.get(gid, [])
        if not g_poss:
            recon_rows.append(
                {
                    "game_id": gid,
                    "game_date": gdate,
                    "accepted": False,
                    "reason": "no_possessions",
                    "final_home": final_home,
                    "final_away": final_away,
                    "poss_home": 0.0,
                    "poss_away": 0.0,
                    "total_pts_diff": final_home + final_away,
                    "total_possessions": 0,
                    "eligible_possessions": 0,
                    "dropped_lineup_possessions": 0,
                }
            )
            continue

        # Sort possessions deterministically in chronological order before assigning seq.
        ordered_poss = sorted(
            g_poss,
            key=lambda r: (
                int(round(float(r[1] or 1))),
                clock_to_elapsed_ms(int(round(float(r[1] or 1))), r[2]),
                str(r[5]),
                int(r[10] or 0),
            ),
        )

        poss_home = 0.0
        poss_away = 0.0
        game_model_rows: list[dict[str, Any]] = []
        dropped_lineup = 0

        for seq, row in enumerate(ordered_poss, start=1):
            _, period_raw, start_time, s_team, s_opp, team_poss, _, pts_raw, l_off, l_def, _ = row
            pts = float(pts_raw or 0.0)
            t_poss = str(team_poss)
            if t_poss == team_home:
                offense_home = True
            elif t_poss == team_away:
                offense_home = False
            else:
                dropped_lineup += 1
                continue

            off_ids = parse_lineup_ids(l_off)
            def_ids = parse_lineup_ids(l_def)
            if off_ids is None or def_ids is None or (set(off_ids) & set(def_ids)):
                dropped_lineup += 1
                continue

            if offense_home:
                poss_home += pts
            else:
                poss_away += pts

            period = int(round(float(period_raw or 1)))
            score_margin = float(s_team or 0.0) - float(s_opp or 0.0)
            game_model_rows.append(
                {
                    "season_start_year": season_start_year,
                    "playoff": gid.startswith("004"),
                    "game_id": gid,
                    "game_date": gdate,
                    "possession_seq": seq,
                    "period": period,
                    "elapsed_ms": clock_to_elapsed_ms(period, start_time),
                    "offense_home": offense_home,
                    "score_margin": score_margin,
                    "model_points": pts * 100.0,
                    "weight": 1.0,
                    "o1": off_ids[0],
                    "o2": off_ids[1],
                    "o3": off_ids[2],
                    "o4": off_ids[3],
                    "o5": off_ids[4],
                    "d1": def_ids[0],
                    "d2": def_ids[1],
                    "d3": def_ids[2],
                    "d4": def_ids[3],
                    "d5": def_ids[4],
                }
            )

        total_diff = abs(poss_home - final_home) + abs(poss_away - final_away)
        accepted = (total_diff <= max_tech_ft_diff) and len(game_model_rows) > 0
        if not game_model_rows:
            reason = "no_eligible_possessions"
        elif accepted:
            reason = "ok"
        else:
            reason = f"score_diff_{total_diff:.1f}"
        if accepted:
            accepted_games += 1
            if total_diff == 0.0:
                exact_score_games += 1
            model_rows.extend(game_model_rows)

        recon_rows.append(
            {
                "game_id": gid,
                "game_date": gdate,
                "accepted": accepted,
                "reason": reason,
                "final_home": final_home,
                "final_away": final_away,
                "poss_home": poss_home,
                "poss_away": poss_away,
                "total_pts_diff": total_diff,
                "total_possessions": len(g_poss),
                "eligible_possessions": len(game_model_rows) if accepted else 0,
                "dropped_lineup_possessions": dropped_lineup,
            }
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    rows_name = f"model_row_{season_start_year}_{season_end_year % 100:02d}.parquet"
    rows_sha = _write_parquet_atomic(output_dir / rows_name, model_rows, MODEL_ROW_COLUMNS)
    recon_sha = _write_parquet_atomic(
        output_dir / "game_reconciliation.parquet", recon_rows, RECON_COLUMNS
    )

    total_games = len(game_meta)
    coverage = accepted_games / total_games if total_games else 0.0
    manifest = {
        "version": VERSION,
        "tier": "silver_preliminary",
        "adr": "ADR-0051",
        "season_start_year": season_start_year,
        "season_end_year": season_end_year,
        "built_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "capture_manifest": str(mpath),
        "inputs": {
            "bentes_pbp_regular_sha256": pbp_sha,
            "bentes_possessions_regular_sha256": poss_sha,
        },
        "total_games": total_games,
        "accepted_games": accepted_games,
        "exact_score_games": exact_score_games,
        "quarantined_games": total_games - accepted_games,
        "coverage_rate": coverage,
        "passes_silver_95_floor": coverage >= 0.95,
        "eligible_possessions": len(model_rows),
        "outputs": {
            rows_name: {"sha256": rows_sha, "rows": len(model_rows)},
            "game_reconciliation.parquet": {"sha256": recon_sha, "rows": len(recon_rows)},
        },
    }
    manifest_name = f"silver_{season_start_year}_{season_end_year % 100:02d}_manifest.json"
    _write_json_atomic(output_dir / manifest_name, manifest)
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build 2026-27 silver_preliminary RAPM possessions from Mac mini captures"
    )
    parser.add_argument("store", type=Path, help="Path to local_capture store")
    parser.add_argument("output_dir", type=Path, help="Output directory")
    args = parser.parse_args(argv)
    m = build_live_2027_silver(args.store, args.output_dir)
    print(
        json.dumps(
            {
                "season": f"{m['season_start_year']}-{m['season_end_year'] % 100:02d}",
                "tier": m["tier"],
                "accepted_games": m["accepted_games"],
                "total_games": m["total_games"],
                "exact_score_games": m["exact_score_games"],
                "coverage_rate": round(m["coverage_rate"], 4),
                "passes_silver_95_floor": m["passes_silver_95_floor"],
                "eligible_possessions": m["eligible_possessions"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
