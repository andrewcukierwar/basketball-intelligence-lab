"""Vintage-checked season-total tracking and exact-ID combine features (#487)."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd  # type: ignore[import-untyped]

from bil.data.draft_history import draft_known_as_of
from bil.data.mirror_capture import sha256_path
from bil.models.lebron.luck import _box_paths, _quote

VERSION = "lagged-tracking-v1"
METRICS: dict[str, dict[str, str]] = {
    "player_tracking_drives": {"drives_36": "36 * drives / nullif(min,0)"},
    "player_tracking_passing": {
        "passes_36": "36 * passes_made / nullif(min,0)",
        "potential_ast_36": "36 * potential_ast / nullif(min,0)",
    },
    "player_tracking_possessions": {
        "touches_36": "36 * touches / nullif(min,0)",
        "time_per_touch": "avg_sec_per_touch",
    },
    "player_tracking_catchshoot": {
        "catch_fga_36": "36 * catch_shoot_fga / nullif(min,0)",
        "catch_fg_pct": "catch_shoot_fgm / nullif(catch_shoot_fga,0)",
    },
    "player_tracking_pullupshot": {
        "pullup_fga_36": "36 * pull_up_fga / nullif(min,0)",
        "pullup_fg_pct": "pull_up_fgm / nullif(pull_up_fga,0)",
    },
    "player_tracking_defense": {
        "rim_fga_36": "36 * def_rim_fga / nullif(min,0)",
        "rim_fg_pct": "def_rim_fgm / nullif(def_rim_fga,0)",
    },
    "leaguehustlestatsplayer_regular-season_totals": {
        "contests_36": "36 * contested_shots / nullif(min,0)",
        "deflections_36": "36 * deflections / nullif(min,0)",
        "charges_36": "36 * charges_drawn / nullif(min,0)",
    },
}
ANTHRO = (
    "height_wo_shoes",
    "wingspan",
    "standing_reach",
    "weight",
    "hand_length",
    "hand_width",
    "lane_agility_time",
    "three_quarter_sprint",
)


def checked_assets(raw: Path, tags: tuple[str, ...]) -> dict[str, dict[str, Any]]:
    assets = {}
    for tag in tags:
        manifest = json.loads((raw / f"{tag}-manifest.json").read_bytes())
        assets.update({item["name"]: item for item in manifest["assets"]})
    return assets


def checked_asset(raw: Path, assets: dict[str, dict[str, Any]], name: str) -> Path:
    path = raw / name
    if sha256_path(path) != assets[name]["sha256"]:
        raise ValueError(f"{name}: file differs from the verified receipt")
    return path


def season_frame(raw: Path, source_season: int, target_season: int) -> pd.DataFrame:
    if source_season >= target_season:
        raise ValueError("Season-total tracking requires source_season < target_season")
    assets = checked_assets(raw, ("nba_stats_leaguedash", "nba_stats_hustle"))
    columns = [name for fields in METRICS.values() for name in fields]
    frames = []
    with duckdb.connect() as db:
        for family, fields in METRICS.items():
            filename = f"{family}_{source_season + 1}.parquet"
            if filename not in assets:
                continue
            path = checked_asset(raw, assets, filename)
            db.read_parquet(str(path)).create_view("asset", replace=True)
            metrics = ", ".join(f"{expression} AS {field}" for field, expression in fields.items())
            frame = (
                db.sql(f"""
                SELECT player_id::BIGINT AS player_id, {metrics} FROM asset
                WHERE lower(replace(season_type, '-', ' ')) = 'regular season'
                  AND lower(per_mode) = 'totals' AND season::INTEGER = {source_season + 1}
                  AND min > 0 AND player_id > 0
            """)
                .df()
                .set_index("player_id")
            )
            if frame.index.has_duplicates:
                raise ValueError(f"{filename}: multiple regular-season totals per player")
            frames.append(frame)
    if not frames:
        return pd.DataFrame(columns=columns, index=pd.Index([], name="player_id"))
    return pd.concat(frames, axis=1).reindex(columns=columns)


def normalized_height(
    roster_inches: float | None, combine_inches: float | None, season: int
) -> float | None:
    """The pre-2019 roster offset never applies to directly measured barefoot heights."""
    if roster_inches is not None:
        return roster_inches - 0.575 if season < 2019 else roster_inches
    return combine_inches


def combine_history(raw: Path, known_ids: set[int]) -> tuple[pd.DataFrame, pd.DataFrame]:
    assets = checked_assets(raw, ("nba_stats_draft_combine",))
    with duckdb.connect() as db:
        paths = [str(checked_asset(raw, assets, name)) for name in sorted(assets)]
        values = ", ".join(f"try_cast({field} AS DOUBLE) AS {field}" for field in ANTHRO)
        data = db.execute(
            f"""SELECT season::INTEGER AS draft_year, player_id::BIGINT AS player_id,
                {values} FROM read_parquet(?,union_by_name=true)
                ORDER BY draft_year,player_id""",
            [paths],
        ).df()
    data["known_as_of"] = data["draft_year"].map(draft_known_as_of)
    matched = data["player_id"].isin(known_ids)
    duplicates = data.duplicated(["draft_year", "player_id"], keep=False)
    latest = data.loc[matched & ~duplicates].copy()
    quarantine = data.loc[~matched | duplicates].assign(
        reason=duplicates.map({True: "duplicate_player_year", False: "unlinked_nba_id"})
    )
    latest["ape_index"] = latest["wingspan"] - latest["height_wo_shoes"]
    return latest, quarantine


def combine_as_of(history: pd.DataFrame, cutoff: date) -> pd.DataFrame:
    eligible = history[history["known_as_of"] < cutoff]
    return (
        eligible.sort_values("known_as_of")
        .drop_duplicates("player_id", keep="last")
        .set_index("player_id")
    )


def roster_heights(
    roster_root: Path, season: int, history: pd.DataFrame, box: Path
) -> pd.DataFrame:
    """Normalize strictly lagged roster heights and fill only via exact combine IDs."""
    manifest = json.loads((roster_root / "manifest.json").read_bytes())
    items = [
        a
        for a in manifest["assets"]
        if a["kind"] == "roster_release" and a["season_end_year"] == season
    ]
    if len(items) != 1:
        raise ValueError(f"No unique roster pin for prior season {season - 1}")
    pin = items[0]
    path = roster_root / pin["path"]
    if sha256_path(path) != pin["sha256"]:
        raise ValueError(f"{path}: roster SHA-256 differs")
    with duckdb.connect() as db:
        db.read_parquet(str(path)).create_view("roster")
        roster = db.execute(
            """
            WITH parsed AS (
                SELECT player_id::BIGINT AS player_id,
                       12 * try_cast(split_part(height,'-',1) AS DOUBLE) +
                       try_cast(split_part(height,'-',2) AS DOUBLE) AS inches
                FROM roster WHERE player_id > 0
            )
            SELECT player_id, CASE WHEN count(DISTINCT inches)=1 THEN min(inches) END AS roster_inches,
                count(DISTINCT inches)>1 AS conflicting_roster_inches
            FROM (
                SELECT * FROM parsed
                UNION ALL
                SELECT DISTINCT player_id::BIGINT, NULL::DOUBLE FROM read_parquet(?)
                WHERE min > 0 AND left(lpad(game_id::VARCHAR,10,'0'),3) IN ('002','004','005')
            ) GROUP BY 1 ORDER BY 1
        """,
            [str(box)],
        ).df()
    combine = combine_as_of(history, date(season, 10, 1))
    result = roster.join(
        combine[["height_wo_shoes", "wingspan", "standing_reach", "known_as_of"]], on="player_id"
    )
    result["height_barefoot_in"] = [
        normalized_height(None if pd.isna(r) else r, None if pd.isna(c) else c, season - 1)
        for r, c in zip(result["roster_inches"], result["height_wo_shoes"], strict=True)
    ]
    result["ape_index"] = result.wingspan - result.height_wo_shoes
    return result.assign(
        source_season=season - 1,
        target_season=season,
        roster_sha256=pin["sha256"],
        height_universe_sha256=sha256_path(box),
    )


def audit(raw: Path) -> list[dict[str, Any]]:
    results = []
    assets = checked_assets(raw, ("nba_stats_leaguedash", "nba_stats_hustle"))
    with duckdb.connect() as db:
        for name, item in sorted(assets.items()):
            if name.startswith("standings_"):
                continue
            path = checked_asset(raw, assets, name)
            columns = {column for column, kind in item["columns"]}
            if not {"player_id", "min", "season_type", "per_mode"} <= columns:
                results.append(
                    {"file": name, "rows": item["rows"], "reason": "no player exposure schema"}
                )
                continue
            db.read_parquet(str(path)).create_view("asset", replace=True)
            count = db.sql("""
                SELECT season_type, per_mode, count(*), count(DISTINCT player_id),
                       count(*) FILTER (WHERE min IS NULL),
                       count(*) FILTER (WHERE min = 0)
                FROM asset GROUP BY 1,2 ORDER BY 1,2
            """).fetchall()
            fields = METRICS.get(name.rsplit("_", 1)[0], {})
            moments = (
                db.sql(
                    "SELECT "
                    + ", ".join(
                        f"count({expression}),avg({expression}),stddev_samp({expression})"
                        for expression in fields.values()
                    )
                    + " FROM asset WHERE lower(replace(season_type, '-', ' ')) = 'regular season' "
                    "AND lower(per_mode)='totals' AND min > 0"
                ).fetchall()[0]
                if fields
                else []
            )
            results.append(
                {
                    "file": name,
                    "rows": item["rows"],
                    "partitions": count,
                    "moments": dict(
                        zip(
                            fields,
                            (moments[i : i + 3] for i in range(0, len(moments), 3)),
                            strict=True,
                        )
                    ),
                }
            )
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=Path("data/raw/m12-sdv"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--official-ids", type=Path, nargs="+", required=True)
    parser.add_argument("--roster-root", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    with duckdb.connect() as db:
        ids = db.execute(
            "SELECT DISTINCT player_id::BIGINT FROM read_parquet(?,union_by_name=true) WHERE player_id > 0",
            [[str(path) for path in args.official_ids]],
        ).fetchall()
        history, quarantine = combine_history(args.raw, {int(row[0]) for row in ids})
        for name, frame in (("combine", history), ("combine_quarantine", quarantine)):
            db.register("frame", frame)
            db.execute(
                f"COPY (SELECT * FROM frame ORDER BY draft_year,player_id) TO {_quote(str(args.output / (name + '.parquet')))}"
            )
    for year in range(2013, 2026):
        frame = season_frame(args.raw, year, year + 1).sort_index()
        with duckdb.connect() as db:
            db.register(
                "frame", frame.assign(source_season=year, target_season=year + 1).reset_index()
            )
            dest = _quote(str(args.output / f"lagged_{year + 1}.parquet"))
            db.execute(f"COPY (SELECT * FROM frame ORDER BY player_id) TO {dest}")
    if args.roster_root:
        with duckdb.connect() as db:
            for year in range(2014, 2027):
                box, _ = _box_paths(args.raw.parent, year - 1)
                frame = roster_heights(args.roster_root, year, history, box)
                db.register("frame", frame)
                dest = _quote(str(args.output / f"height_{year}.parquet"))
                db.execute(f"COPY (SELECT * FROM frame ORDER BY player_id) TO {dest}")
    (args.output / "audit.json").write_text(json.dumps(audit(args.raw), indent=2) + "\n")
    receipt = {
        "version": VERSION,
        "tier": "retrospective",
        "official_id_input_sha256": {
            str(path): sha256_path(path) for path in sorted(args.official_ids)
        },
        "raw_manifest_sha256": {
            f"{tag}-manifest.json": sha256_path(args.raw / f"{tag}-manifest.json")
            for tag in ("nba_stats_leaguedash", "nba_stats_hustle", "nba_stats_draft_combine")
        },
        "roster_manifest_sha256": (
            sha256_path(args.roster_root / "manifest.json") if args.roster_root else None
        ),
        "outputs": {path.name: sha256_path(path) for path in sorted(args.output.iterdir())},
    }
    (args.output / "manifest.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
