"""Audit 2017-18 through 2025-26 public defensive tracking against box exposure (issue #216).

Offline and aggregate-only. Reads private captures, runs the matchup join through
``bil.features.defensive_tracking`` and emits counts. It never touches a season after
2025-26 and never fetches anything.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import tarfile
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb

from bil.features.defensive_tracking import (
    CONTRACT_VERSION,
    Availability,
    BoxAppearance,
    Link,
    PairRow,
    aggregate_defender_games,
    join_defender_games,
)

END_YEARS = range(2018, 2027)  # 2017-18 .. 2025-26
TRAINING_END_YEARS = range(2018, 2024)  # 2017-18 .. 2022-23
TYPES = {
    "regular": ("002", "regular-season", "Regular Season"),
    "playoffs": ("004", "playoffs", "Playoffs"),
}
BANDS = (("lt10", 0.0, 10.0), ("10to20", 10.0, 20.0), ("20to30", 20.0, 30.0), ("ge30", 30.0, 99.0))
HUSTLE = ("contested_shots", "deflections", "charges_drawn", "loose_balls_recovered", "def_boxouts")
COMPARED = (
    "partial_possessions",
    "matchup_field_goals_made",
    "matchup_field_goals_attempted",
    "matchup_turnovers",
)
Report = dict[str, Any]


def season_label(end_year: int) -> str:
    return f"{end_year - 1}-{str(end_year)[2:]}"


def band_of(mpg: float) -> str:
    return next(name for name, low, high in BANDS if low <= mpg < high)


def find(dirs: list[Path], name: str) -> Path:
    for directory in dirs:
        if (directory / name).exists():
            return directory / name
    raise FileNotFoundError(name)


def load_box(db: duckdb.DuckDBPyConnection, path: Path, prefix: str) -> list[BoxAppearance]:
    rows = db.execute(
        """select lpad(cast(game_id as varchar), 10, '0'), cast(player_id as bigint),
                  cast(team_id as bigint), min
           from read_parquet(?) where min > 0 and starts_with(lpad(cast(game_id as varchar), 10, '0'), ?)""",
        [str(path), prefix],
    ).fetchall()
    return [BoxAppearance(*row) for row in rows]


def load_pairs(db: duckdb.DuckDBPyConnection, path: Path, prefix: str) -> list[PairRow]:
    rows = db.execute(
        f"""select lpad(game_id, 10, '0'), off_person_id, def_person_id, off_team_id, def_team_id,
                   {", ".join(COMPARED)}
            from read_parquet(?) where starts_with(lpad(game_id, 10, '0'), ?)""",
        [str(path), prefix],
    ).fetchall()
    return [PairRow(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8]) for r in rows]


def positions(db: duckdb.DuckDBPyConnection, path: Path, prefix: str) -> dict[int, str]:
    """Modal listed offensive position per player (ties break alphabetically); blank means never listed."""
    rows = db.execute(
        """select off_person_id, off_position, count(*) n from read_parquet(?)
           where starts_with(lpad(game_id, 10, '0'), ?) and off_position <> ''
           group by 1, 2""",
        [str(path), prefix],
    ).fetchall()
    best: dict[int, tuple[int, str]] = {}
    for player, position, n in rows:
        if player not in best or (n, position) > best[player]:
            best[player] = (n, position)
    return {player: value[1] for player, value in best.items()}


def tally(table: dict[str, Counter[str]], key: str, status: str) -> None:
    table[key][status] += 1
    table[key]["n"] += 1


def season_profile(
    db: duckdb.DuckDBPyConnection, dirs: list[Path], boxes: Path, end_year: int, kind: str
) -> Report:
    prefix, hustle_kind, dash_kind = TYPES[kind]
    box = load_box(db, boxes, prefix)
    pairs_path = find(dirs, f"game_matchups_{end_year}.parquet")
    pairs = load_pairs(db, pairs_path, prefix)
    games = aggregate_defender_games(pairs, {(a.game_id, a.player_id): a.team_id for a in box})
    joined = join_defender_games(box, games)
    pos = positions(db, pairs_path, prefix)

    minutes: dict[int, float] = defaultdict(float)
    appearances: Counter[int] = Counter()
    for appearance in box:
        minutes[appearance.player_id] += appearance.minutes
        appearances[appearance.player_id] += 1
    mpg = {p: minutes[p] / appearances[p] for p in minutes}

    availability: Counter[str] = Counter()
    by_band: dict[str, Counter[str]] = defaultdict(Counter)
    by_role: dict[str, Counter[str]] = defaultdict(Counter)
    positive_fga = 0
    for item in joined:
        status = item.link.value if item.link is not Link.LINKED else item.availability.value
        availability[status] += 1
        player = item.box.player_id
        tally(by_band, band_of(mpg[player]), status)
        tally(by_role, pos.get(player, "reserve_or_unlisted"), status)
        if (
            item.defender_game is not None
            and item.availability is Availability.OBSERVED
            and item.defender_game.field_goals_attempted > 0
        ):
            positive_fga += 1
    tracked_games = {key[0] for key in games}
    box_games = {a.game_id for a in box}

    result: Report = {
        "season": season_label(end_year),
        "season_type": kind,
        "box_games": len(box_games),
        "box_defender_games": len(box),
        "box_players": len(minutes),
        "matchup_games": len(tracked_games & box_games),
        "matchup_games_outside_box": len(tracked_games - box_games),
        "pair_rows": len(pairs),
        "matchup_defender_games_total": len(games),
        "joined_availability": dict(availability),
        "observed_with_positive_fga": positive_fga,
        "matchup_by_minutes_band": {k: dict(v) for k, v in sorted(by_band.items())},
        "matchup_by_role": {k: dict(v) for k, v in sorted(by_role.items())},
    }
    for family, name, filt in (
        ("hustle", f"leaguehustlestatsplayer_{hustle_kind}_totals_{end_year}.parquet", None),
        ("rim", f"player_tracking_defense_{end_year}.parquet", dash_kind),
    ):
        path = find(dirs, name)
        extra = " where season_type = ?" if filt else ""
        if family == "hustle":
            cols = ", ".join(HUSTLE[:2] + ("charges_drawn", "loose_balls_recovered", "def_boxouts"))
            sql = f"select player_id, min, g, {cols} from read_parquet(?){extra}"
        else:
            sql = f"select player_id, min, gp, def_rim_fgm, def_rim_fga from read_parquet(?){extra}"
        rows = db.execute(sql, [str(path), *([filt] if filt else [])]).fetchall()
        tracked = {row[0]: row for row in rows}
        if len(tracked) != len(rows):
            raise ValueError(f"Duplicate player rows in {name}")
        fam_band: dict[str, Counter[str]] = defaultdict(Counter)
        fam_role: dict[str, Counter[str]] = defaultdict(Counter)
        counts: Counter[str] = Counter()
        diffs: list[float] = []
        for player in minutes:
            row = tracked.get(player)
            if row is None:
                status = "missing"
            elif any(value is None or value != value for value in row[3:]):
                status = "null_counter"
            elif row[1] is None or row[1] != row[1]:
                status = "null_minutes"
            elif row[1] <= 0:
                status = "zero_minutes"
            else:
                status = "observed"
                diffs.append(abs(row[1] - minutes[player]) / minutes[player])
            counts[status] += 1
            tally(fam_band, band_of(mpg[player]), status)
            tally(fam_role, pos.get(player, "reserve_or_unlisted"), status)
        zero_counter_rows = 0
        if family == "hustle":
            zero_counter_rows = sum(1 for row in rows if row[3] == 0 and row[4] == 0)
        else:
            zero_counter_rows = sum(1 for row in rows if row[4] == 0)
        diffs.sort()
        result[family] = {
            "rows": len(rows),
            "box_player_seasons": len(minutes),
            "status": dict(counts),
            "rows_for_players_outside_box": len(set(tracked) - set(minutes)),
            "zero_observed_rows": zero_counter_rows,
            "median_relative_minutes_gap_vs_box": round(diffs[len(diffs) // 2], 4)
            if diffs
            else None,
            "by_minutes_band": {k: dict(v) for k, v in sorted(fam_band.items())},
            "by_role": {k: dict(v) for k, v in sorted(fam_role.items())},
        }
    return result


def schema_inventory(db: duckdb.DuckDBPyConnection, dirs: list[Path]) -> Report:
    families = {
        "matchups": "game_matchups_{y}.parquet",
        "hustle_regular": "leaguehustlestatsplayer_regular-season_totals_{y}.parquet",
        "hustle_playoffs": "leaguehustlestatsplayer_playoffs_totals_{y}.parquet",
        "rim": "player_tracking_defense_{y}.parquet",
    }
    out: Report = {}
    for family, pattern in families.items():
        baseline: list[str] | None = None
        entry: Report = {}
        for y in END_YEARS:
            path = find(dirs, pattern.format(y=y))
            columns = [
                row[0]
                for row in db.execute(
                    "describe select * from read_parquet(?)", [str(path)]
                ).fetchall()
            ]
            if baseline is None:
                baseline = columns
                entry["baseline_columns"] = columns
            entry[season_label(y)] = {
                "columns": len(columns),
                "added_vs_2017-18": sorted(set(columns) - set(baseline)),
                "removed_vs_2017-18": sorted(set(baseline) - set(columns)),
            }
        out[family] = entry
    return out


def load_shuf(db: duckdb.DuckDBPyConnection, archive: Path, table: str, scratch: Path) -> None:
    with TemporaryDirectory(dir=scratch) as directory, tarfile.open(archive, "r:xz") as source:
        files = [m for m in source.getmembers() if m.isfile() and m.name.endswith(".csv")]
        if len(files) != 1:
            raise ValueError(f"Expected one CSV in {archive.name}")
        content = source.extractfile(files[0])
        if content is None:
            raise ValueError(f"Missing CSV in {archive.name}")
        target = Path(directory) / "matchups.csv"
        with content, target.open("wb") as output:
            shutil.copyfileobj(content, output)
        db.execute(
            f"""
            create or replace temp table {table} as
            select lpad(game_id, 10, '0') as game_id, cast(person_id as bigint) as off_id,
                   cast(matchups_person_id as bigint) as def_id, cast(team_id as bigint) as off_team,
                   case when team_id = home_team_id then cast(away_team_id as bigint)
                        else cast(home_team_id as bigint) end as def_team,
                   {", ".join("cast(" + c + " as double) as " + c for c in COMPARED)}
            from read_csv(?, all_varchar=true)
            """,
            [str(target)],
        )


def mirror_agreement(
    db: duckdb.DuckDBPyConnection, refresh: Path, end_year: int, kind: str, scratch: Path
) -> Report:
    prefix = TYPES[kind][0]
    suffix = "_po" if kind == "playoffs" else ""
    load_shuf(db, refresh / f"matchups{suffix}_{end_year - 1}.tar.xz", "shuf", scratch)
    db.execute(
        """create or replace temp table sdv as
           select lpad(game_id, 10, '0') as game_id, off_person_id as off_id, def_person_id as def_id,
                  off_team_id as off_team, def_team_id as def_team, """
        + ", ".join(COMPARED)
        + " from read_parquet(?) where starts_with(lpad(game_id, 10, '0'), ?)",
        [str(refresh / f"game_matchups_{end_year}.parquet"), prefix],
    )
    same = " and ".join(f"a.{c} = b.{c}" for c in (*COMPARED, "off_team", "def_team"))
    row = db.execute(
        f"""select (select count(*) from shuf), (select count(*) from sdv),
                   count(*), count(*) filter (where {same}),
                   (select count(distinct game_id) from shuf), (select count(distinct game_id) from sdv),
                   (select count(*) from (select distinct game_id from sdv) s
                      where s.game_id not in (select game_id from shuf)),
                   (select count(*) from (select distinct game_id from shuf) s
                      where s.game_id not in (select game_id from sdv))
            from shuf a join sdv b using (game_id, off_id, def_id)"""
    ).fetchone()
    assert row is not None
    keys = (
        "shufinskiy_rows",
        "sdv_rows",
        "shared_keys",
        "same_values",
        "shufinskiy_games",
        "sdv_games",
        "sdv_only_games",
        "shufinskiy_only_games",
    )
    revision = db.execute(
        """
        with diffs as (select game_id,
            a.partial_possessions <> b.partial_possessions as dp,
            a.matchup_field_goals_made <> b.matchup_field_goals_made as dm,
            a.matchup_field_goals_attempted <> b.matchup_field_goals_attempted as da,
            a.matchup_turnovers <> b.matchup_turnovers as dt
            from shuf a join sdv b using (game_id, off_id, def_id)),
        only_shuf as (select game_id from shuf a anti join sdv b using (game_id, off_id, def_id)),
        only_sdv as (select game_id from sdv b anti join shuf a using (game_id, off_id, def_id))
        select
          (select count(distinct game_id) from diffs where dp or dm or da or dt),
          (select count(*) from diffs where dp), (select count(*) from diffs where dm),
          (select count(*) from diffs where da), (select count(*) from diffs where dt),
          (select max(abs(a.partial_possessions - b.partial_possessions))
             from shuf a join sdv b using (game_id, off_id, def_id)),
          (select max(abs(a.matchup_field_goals_attempted - b.matchup_field_goals_attempted))
             from shuf a join sdv b using (game_id, off_id, def_id)),
          (select count(*) from only_shuf), (select count(*) from only_sdv),
          (select count(*) from (select game_id from only_shuf union select game_id from only_sdv))
        """
    ).fetchone()
    assert revision is not None
    revision_keys = (
        "games_with_changed_values",
        "rows_changed_partial_possessions",
        "rows_changed_fgm",
        "rows_changed_fga",
        "rows_changed_turnovers",
        "max_abs_partial_possessions_change",
        "max_abs_fga_change",
        "keys_only_in_shufinskiy",
        "keys_only_in_sdv",
        "games_with_key_set_change",
    )
    return {
        "season": season_label(end_year),
        "season_type": kind,
        **dict(zip(keys, row, strict=True)),
        "revision": dict(zip(revision_keys, revision, strict=True)),
    }


def snapshot_history(
    db: duckdb.DuckDBPyConnection, refresh: Path, boxes: Path, commits: Path, scratch: Path
) -> Report:
    """Dated Shufinskiy snapshots of the 2025-26 regular-season matchup file."""
    history = json.loads(commits.read_text())
    dates = {c["sha"][:8]: c["commit"]["committer"]["date"] for c in history}
    latest = max(dates, key=lambda s: dates[s])
    files = {
        s: refresh / f"matchups_2025_at_{s}.tar.xz"
        for s in dates
        if (refresh / f"matchups_2025_at_{s}.tar.xz").exists()
    }
    files[latest] = refresh / "matchups_2025.tar.xz"
    order = sorted(files, key=lambda s: dates[s])
    game_dates = dict(
        db.execute(
            """select distinct lpad(cast(game_id as varchar), 10, '0'), game_date from read_parquet(?)
               where starts_with(lpad(cast(game_id as varchar), 10, '0'), '002')""",
            [str(boxes)],
        ).fetchall()
    )
    snapshots: list[Report] = []
    first_seen: dict[str, str] = {}
    previous: str | None = None
    for sha in order:
        load_shuf(db, files[sha], f"snap_{sha}", scratch)
        games = {r[0] for r in db.execute(f"select distinct game_id from snap_{sha}").fetchall()}
        row = db.execute(f"select count(*) from snap_{sha}").fetchone()
        assert row is not None
        entry: Report = {"commit": sha, "date": dates[sha], "games": len(games), "rows": row[0]}
        for game in games:
            first_seen.setdefault(game, sha)
        if previous is not None:
            same = " and ".join(f"a.{c} = b.{c}" for c in (*COMPARED, "off_team", "def_team"))
            changed = db.execute(
                f"""select count(distinct a.game_id), count(*)
                    from snap_{previous} a join snap_{sha} b using (game_id, off_id, def_id)
                    where not ({same})"""
            ).fetchone()
            dropped = db.execute(
                f"""select count(*) from snap_{previous} a
                    anti join snap_{sha} b using (game_id, off_id, def_id)"""
            ).fetchone()
            assert changed is not None and dropped is not None
            entry["vs_previous"] = {
                "games_with_changed_rows": changed[0],
                "changed_rows": changed[1],
                "rows_dropped": dropped[0],
            }
        snapshots.append(entry)
        previous = sha
    lags: list[int] = []
    from datetime import date

    for game, sha in first_seen.items():
        if game in game_dates:
            captured = date.fromisoformat(dates[sha][:10])
            lags.append((captured - game_dates[game]).days)
    lags.sort()
    return {
        "snapshots": snapshots,
        "games_first_seen_lag_days": {
            "n": len(lags),
            "min": lags[0],
            "median": lags[len(lags) // 2],
            "p90": lags[int(len(lags) * 0.9)],
            "max": lags[-1],
        },
    }


def file_digest(path: Path) -> tuple[int, str, str]:
    sha256, blob = hashlib.sha256(), hashlib.sha1(f"blob {path.stat().st_size}\0".encode())
    with path.open("rb") as handle:
        while chunk := handle.read(2**20):
            sha256.update(chunk)
            blob.update(chunk)
    return path.stat().st_size, sha256.hexdigest(), blob.hexdigest()


def local_name(url: str) -> str:
    parts = url.split("/")
    if "raw.githubusercontent.com" in parts[2] and parts[5] != "main":
        return f"matchups_2025_at_{parts[5][:8]}.tar.xz"
    return parts[-1]


def write_assets(refresh: Path, output: Path) -> None:
    releases = {
        "sdv-matchups": json.loads((refresh / "sdv-game-matchups-release.json").read_text()),
        "sdv-hustle": json.loads((refresh / "sdv-hustle-release.json").read_text()),
        "sdv-rim": json.loads((refresh / "sdv-leaguedash-release.json").read_text()),
    }
    tree = {
        t["path"]: t["sha"]
        for t in json.loads((refresh / "shuf-datasets-tree.json").read_text())["tree"]
    }
    with (
        (refresh / "request-log.tsv").open(newline="") as log,
        output.open("w", newline="", encoding="utf-8") as handle,
    ):
        writer = csv.writer(handle)
        writer.writerow(
            (
                "season",
                "feed",
                "provider",
                "file",
                "url",
                "revision",
                "publisher_timestamp",
                "bytes",
                "sha256",
            )
        )
        for row in csv.DictReader(log, delimiter="\t"):
            kind, url = row["kind"], row["url"]
            if kind not in {*releases, "shuf-matchups", "shuf-matchups-history"}:
                continue
            name = local_name(url)
            size, sha256, blob = file_digest(refresh / name)
            if kind in releases:
                asset = next(a for a in releases[kind]["assets"] if a["name"] == name)
                if asset["size"] != size:
                    raise ValueError(f"Size differs from release metadata for {name}")
                writer.writerow(
                    (
                        row["season"],
                        kind[4:],
                        "SportsDataverse",
                        name,
                        url,
                        f"release-asset:{asset['id']}",
                        asset["updated_at"],
                        size,
                        sha256,
                    )
                )
            else:
                if kind == "shuf-matchups" and tree.get(name) != blob:
                    raise ValueError(f"Blob differs from pinned tree for {name}")
                writer.writerow(
                    (
                        row["season"],
                        "matchups",
                        "Shufinskiy",
                        name,
                        url,
                        f"git-blob:{blob}",
                        "",
                        size,
                        sha256,
                    )
                )


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--refresh", type=Path, required=True, help="private 2026-11-29 capture directory"
    )
    cli.add_argument("--prior", type=Path, required=True, help="private #37 audit directory")
    cli.add_argument(
        "--box-dir",
        type=Path,
        required=True,
        help="Bill Mill player_game_logs_<end>.parquet through 2025",
    )
    cli.add_argument(
        "--box-2026", type=Path, required=True, help="2025-26 player_game_logs.parquet"
    )
    cli.add_argument(
        "--commits", type=Path, required=True, help="commit history JSON for matchups_2025"
    )
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--assets", type=Path, required=True)
    args = cli.parse_args()
    dirs = [args.refresh, args.prior]
    scratch = args.refresh
    with duckdb.connect(config={"threads": 2}) as db:
        seasons = []
        for y in END_YEARS:
            boxes = args.box_2026 if y == 2026 else args.box_dir / f"player_game_logs_{y}.parquet"
            for kind in TYPES:
                seasons.append(season_profile(db, dirs, boxes, y, kind))
        report: Report = {
            "contract_version": CONTRACT_VERSION,
            "seasons": seasons,
            "schema": schema_inventory(db, dirs),
            "mirror_agreement": [
                mirror_agreement(db, args.refresh, y, kind, scratch)
                for y in (2024, 2025, 2026)
                for kind in TYPES
            ],
            "snapshot_history_2025_26_regular": snapshot_history(
                db, args.refresh, args.box_2026, args.commits, scratch
            ),
        }
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, indent=1)
        handle.write("\n")
    write_assets(args.refresh, args.assets)


if __name__ == "__main__":
    main()
