"""Build and atomically publish one upstream bundle from a completed live refresh."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb

from bil.data.mirror_capture import sha256_path
from bil.data.stint_split_ftaware import build_season
from bil.models.apex.runner import read_live_slate

from .coaches import ET, capture, prepare_context
from .config import CONTEXT, RAW, SPLIT, V4, BuildConfig
from .features import build_features
from .minutes import build_minutes
from .ratings import build_ratings
from .sources import check

RATINGS = (
    "ratings_apex_daily_2027.parquet",
    "team_apex_daily_2027.parquet",
    "gold_history_2027.parquet",
)


def check_refresh(refresh: Path, day: date) -> frozenset[str]:
    """Require the exact unplayed slate, paired finals and a matching trusted shared cache."""
    extension = refresh / "season/extension.json"
    meta = json.loads(extension.read_text())
    slate = meta.get("slate") or {}
    if (
        meta["season"] != "2026-27"
        or slate.get("day") != day.isoformat()
        or date.fromisoformat(meta["through"]) >= day
        or not date(2026, 10, 20) <= day <= date(2027, 4, 11)
    ):
        raise ValueError("Expected a 2026–27 refresh for the target ET date")
    gids, tips = read_live_slate(refresh)
    if not gids or len(gids) != len(slate["games"]) or gids != tips.keys():
        raise ValueError("Missing or duplicate slate games or tips")
    for gid, tip in tips.items():
        stamp = datetime.fromisoformat(tip)
        if (
            not re.fullmatch(r"00226[0-9]{5}", gid)
            or stamp.tzinfo is None
            or stamp.astimezone(ET).date() != day
        ):
            raise ValueError(f"Invalid regular-season game or tip {gid}")
    expected = {
        (str(g["game_id"]).zfill(10), int(g[side]), side == "home")
        for g in slate["games"]
        for side in ("home", "away")
    }
    with duckdb.connect() as db:
        db.execute(
            "CREATE TABLE teams AS SELECT * FROM read_parquet(?)",
            [str(refresh / RAW / "team_game_logs.parquet")],
        )
        rows = db.execute(
            "SELECT game_id,team_id::BIGINT,home FROM teams WHERE game_date::DATE=?", [day]
        ).fetchall()
        if set(rows) != expected or len(rows) != len(expected):
            raise ValueError("Stand-in team logs disagree with slate")
        # These invariants also catch in-progress boxes accidentally left in older refreshes.
        if db.execute(
            """
            SELECT game_id FROM teams GROUP BY game_id
            HAVING count(*)<>2 OR count(DISTINCT team_id)<>2
              OR count(game_date)<>2 OR count(DISTINCT game_date)<>1 OR max(game_date)::DATE>?
              OR (max(game_date)::DATE<? AND
                  (max(game_date)::DATE>? OR count(pts)<>2 OR min(pts)=max(pts)
                   OR count(min)<>2 OR min(min)<48 OR min(min)<>max(min) OR (min(min)-48)%5<>0))
        """,
            [day, day, date.fromisoformat(meta["through"])],
        ).fetchone():
            raise ValueError("Incomplete or future team box")
    receipt = json.loads((refresh / "shared-receipt.json").read_text())
    if receipt["inputs"]["extension"] != sha256_path(extension) or receipt["files"][
        "shared.pkl"
    ] != sha256_path(refresh / "shared.pkl"):
        raise ValueError("Shared minutes receipt mismatch")
    # The extension covers the original live inputs. The derived refresh view has
    # a separate digest for its coach-enriched context in upstream.json.
    for rel in (
        RAW / "player_game_logs.parquet",
        RAW / "team_game_logs.parquet",
        CONTEXT,
        Path("season/data/processed/player-age-v2-2026-11-29/player_age.parquet"),
        Path("season/data/processed/features-v2-1-audited/2026-27/shot.parquet"),
        Path("season/data/processed/features-v2-1-audited/2026-27/player_game.parquet"),
        Path("season/data/processed/stint-split-v1-reviewed/2026-27/attempt_ledger.parquet"),
        Path("season/data/processed/stint-split-v1-reviewed/2026-27/possession_segment.parquet"),
    ):
        if meta["files"].get(str(rel.relative_to("season/data"))) != sha256_path(refresh / rel):
            raise ValueError(f"Live input digest mismatch: {rel}")
    return frozenset(gids)


def check_context(cfg: BuildConfig) -> None:
    """A neutral venue may lack box home flags. Context still designates both sides."""
    with duckdb.connect() as db:
        db.read_parquet(str(cfg.context)).create_view("ctx")
        db.read_parquet(str(cfg.refresh / RAW / "team_game_logs.parquet")).create_view("teams")
        mismatch = db.execute("""
            WITH a AS (SELECT game_id,team_id,game_date::DATE d,designated_home,neutral_site
                      FROM ctx WHERE season=2026),
                 b AS (SELECT game_id,team_id::BIGINT team_id,game_date::DATE d,home
                      FROM teams WHERE game_id LIKE '002%')
            SELECT game_id FROM a FULL JOIN b USING(game_id,team_id,d)
            WHERE a.game_id IS NULL OR b.game_id IS NULL OR a.designated_home IS NULL
               OR CASE WHEN b.home IS NULL THEN a.neutral_site IS NOT TRUE
                       ELSE a.designated_home<>b.home END
        """).fetchone()
        if mismatch:
            raise ValueError(f"Live context disagrees with team logs for {mismatch[0]}")


def validate_bundle(cfg: BuildConfig, *, late: bool = False) -> dict[str, int]:
    """Check downstream join keys for every projected player, including both sides of the slate.

    With ``late``, players who joined today's slate after the ratings were made are counted, not refused.
    """
    with duckdb.connect() as db:
        db.execute("SET VARIABLE today = ?::DATE", [cfg.day])
        for table, name in (
            ("m", "minutes_v2"),
            ("r", "ratings_apex_daily"),
            ("t", "team_apex_daily"),
            ("e", "enrich_v2"),
        ):
            db.read_parquet(str(cfg.out / f"{name}_2027.parquet")).create_view(table)
        db.read_parquet(str(cfg.context)).create_view("ctx")
        if db.execute("""
            WITH sides AS (
              SELECT game_id,team_id,game_date::DATE d,season_end, sum(min_t30) mins,
                     count(*) n, count(DISTINCT player_id) players
              FROM m GROUP BY ALL
            ), expected AS (
              SELECT game_id,team_id,game_date::DATE d,season+1 season_end FROM ctx WHERE season>=2016
            )
            SELECT 1 FROM expected a FULL JOIN sides b USING(game_id,team_id,d,season_end)
            WHERE a.game_id IS NULL OR b.game_id IS NULL OR n<>players OR abs(mins-240)>1e-7
        """).fetchone():
            raise ValueError("Missing, duplicate or unbalanced T-30 minutes")
        if db.execute(
            """
            SELECT 1 FROM m WHERE min_t30 IS NULL OR NOT isfinite(min_t30) OR min_t30 NOT BETWEEN 0 AND 48
            OR (game_date::DATE=? AND (actual_min IS NOT NULL OR actual_played IS NOT NULL))
        """,
            [cfg.day],
        ).fetchone():
            raise ValueError("Invalid minutes or stand-in labels")
        for table in ("t", "r", "e"):
            measures = [
                k
                for k in db.table(table).columns
                if k not in {"season_end", "game_date", "team_id", "player_id"}
            ]
            invalid = " OR ".join(f'coalesce(isfinite("{k}"),false)=false' for k in measures)
            if db.execute(f"SELECT 1 FROM {table} WHERE {invalid} LIMIT 1").fetchone():
                raise ValueError(f"Non-finite {table} data")
        for table, key in (("t", "team_id"), ("r", "player_id"), ("e", "player_id")):
            allowed = "AND NOT (n IS NULL AND m.game_date::DATE=getvariable('today'))"
            if db.execute(f"""
                WITH keyed AS (SELECT season_end,game_date,{key},count(*) n FROM {table} GROUP BY ALL)
                SELECT 1 FROM m LEFT JOIN keyed USING(season_end,game_date,{key})
                WHERE n IS DISTINCT FROM 1 {allowed if late and table == "r" else ""}
            """).fetchone():
                raise ValueError(f"Missing or duplicate {table} join")
        row = db.execute("""SELECT count(DISTINCT game_id),count(DISTINCT coach_top5),
                        count(DISTINCT coach_top7) FROM m WHERE season_end=2027""").fetchone()
        if not row or min(row[1:]) < 2:
            raise ValueError("Constant coach features")
        unrated = db.execute(
            """SELECT count(*) FROM m ANTI JOIN r USING(season_end,game_date,player_id)
            WHERE min_t30>0"""
        ).fetchall()[0][0]
        names = ("games_2027", "distinct_top5", "distinct_top7", "players_without_rating")
        return dict(zip(names, (*row, unrated), strict=True))


def games_known(refresh: Path) -> str:
    """A digest of the completed games in a refresh. The day's copied stand-ins do not count."""
    with duckdb.connect() as db:
        rows = db.execute(
            """SELECT lpad(game_id::VARCHAR, 10, '0') g, team_id::BIGINT, sum(pts)::BIGINT,
                round(sum(min))::BIGINT
            FROM read_parquet(?) WHERE min > 0 GROUP BY ALL ORDER BY ALL""",
            [str(refresh / RAW / "player_game_logs.parquet")],
        ).fetchall()
    today = read_live_slate(refresh)[0]
    said = json.loads((refresh / "season/extension.json").read_text())
    split = said["files"][str((SPLIT / "possession_segment.parquet").relative_to("season/data"))]
    text = json.dumps([split, [r for r in rows if r[0] not in today]])
    return hashlib.sha256(text.encode()).hexdigest()


def reuse_ratings(cfg: BuildConfig, base: Path) -> dict[str, object]:
    """Take the ratings from this morning's bundle.

    Ratings need 24 minutes and change only with completed games. Minutes need 2 and change with
    every injury report. The record says whether a result has come in since the ratings were made.
    """
    said = json.loads((base / "upstream.json").read_text())
    if said["day"] != cfg.day.isoformat():
        raise ValueError(f"{base} is not a bundle for {cfg.day}")
    for name in RATINGS:
        shutil.copyfile(base / name, cfg.out / name)
        if sha256_path(cfg.out / name) != said["artifact_sha256"][name]:
            raise ValueError(f"{base / name} differs from its manifest")
    same = said["games_known"] == games_known(cfg.refresh)
    if not same:
        print(f"WARNING: a result came in after {base} was made")
    return {"ratings_from": str(base), "ratings_know_every_game": same}


def build(
    cfg: BuildConfig, cache: Path, *, offline: bool = False, base: Path | None = None
) -> None:
    """The whole bundle, or with ``base`` the same bundle around ratings that are already made."""
    target = cfg.out
    if target.exists():
        raise FileExistsError(target)
    if any("'" in str(p) for p in (cfg.root, cfg.refresh, cfg.out, cfg.panels, cfg.split)):
        raise ValueError("DuckDB artifact paths may not contain single quotes")
    for folder in (cfg.games, cfg.newcomers):
        if folder:
            check(folder, cfg.day)
    if cfg.standins != check_refresh(cfg.refresh, cfg.day):
        raise ValueError("Slates disagree")
    target.parent.mkdir(parents=True, exist_ok=True)
    if not offline:
        capture(cache)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=f".{target.name}-") as temp:
        cfg = replace(cfg, out=Path(temp))
        if cfg.ft_dir is None:
            build_season(cfg.refresh / SPLIT, cfg.split)
        coaches = prepare_context(cfg, cache)
        check_context(cfg)
        build_minutes(cfg)
        build_features(cfg)
        more: dict[str, object] = {}
        if base:
            more = reuse_ratings(cfg, base)
        else:
            build_ratings(cfg)
        finish(cfg, {**coaches, **more}, late=base is not None)
        cfg.out.rename(target)


def source_gaps(cfg: BuildConfig) -> dict[str, dict[str, object]]:
    """This season's completed games without hustle or shot-clock data (#1001).

    Enrichment turns what the files lack into zeros without a word.
    """
    out: dict[str, dict[str, object]] = {}
    with duckdb.connect() as db:
        for name, file, there in (
            ("hustle", cfg.hustle, "hus_deflections IS NOT NULL"),
            ("shot_clock", cfg.shots, "shot_clock IS NOT NULL"),
        ):
            games, missing, first = db.execute(
                f"""WITH g AS (SELECT DISTINCT game_id::BIGINT g, game_date::DATE d
                              FROM read_parquet(?) WHERE season_end=2027),
                         s AS (SELECT DISTINCT game_id::BIGINT g FROM read_parquet(?) WHERE {there})
                SELECT count(*), count(*) FILTER (s.g IS NULL), min(d) FILTER (s.g IS NULL)
                FROM g LEFT JOIN s USING(g)""",
                [str(cfg.out / "logs_2027.parquet"), str(file)],
            ).fetchall()[0]
            out[name] = {
                "games": games,
                "missing": missing,
                "first_missing": first.isoformat() if first else None,
            }
            if missing:
                print(f"WARNING: {name} lacks {missing} of {games} games, first on {first}")
    return out


def finish(cfg: BuildConfig, coaches: dict[str, object], *, late: bool = False) -> None:
    summary = validate_bundle(cfg, late=late)
    files = [
        cfg.root / V4,
        cfg.refresh / CONTEXT,
        cfg.refresh / "shared.pkl",
        cfg.refresh / "season/extension.json",
        cfg.split / "possession_segment.parquet",
        cfg.split / "attempt_ledger.parquet",
        cfg.hustle,
        cfg.shots,
    ]
    if cfg.newcomers:
        files.append(cfg.newcomers / "manifest.json")
    manifest = {
        "day": cfg.day.isoformat(),
        "created_utc": datetime.now(UTC).isoformat(),
        "games_known": games_known(cfg.refresh),
        "standins": sorted(cfg.standins),
        "live_refresh_dir": str(cfg.refresh),
        "snapshots": str(cfg.snapshots),
        "historical_panels": str(cfg.panels),
        **coaches,
        **summary,
        "source_gaps": source_gaps(cfg),
        "source_sha256": {str(p): sha256_path(p) for p in files if not p.is_relative_to(cfg.out)},
        "builder_sha256": {
            p.name: sha256_path(p) for p in sorted(Path(__file__).parent.glob("*.py"))
        },
        "artifact_sha256": {
            str(p.relative_to(cfg.out)): sha256_path(p)
            for p in sorted(cfg.out.rglob("*"))
            if p.is_file()
        },
    }
    (cfg.out / "upstream.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary))
