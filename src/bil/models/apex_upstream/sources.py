"""This season's players and game files that the frozen source tables of the builder lack (#1001, #1003).

    python -m bil.models.apex_upstream.sources newcomers DRAFT COMBINE ROSTER OUT
    python -m bil.models.apex_upstream.sources games CLONE OUT

``newcomers`` is made once: the 2026 draft class, its combine and, for players whom the player index
does not know, position and height. The builder joins it as it joins earlier classes.

``games`` runs every morning. The publisher's repository on GitHub gets last night's hustle box scores
and play-by-play at about 8:15 Eastern. This season's rows are built again from it by the code that made
the frozen tables, and every earlier season stays as it was. No NBA host is contacted.
"""

from __future__ import annotations

import argparse
import json
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb

from bil.data import hustle_games_946 as hustle_games
from bil.data import shot_clock_946 as shot_clock
from bil.data import stats_mirror as sm
from bil.data.mirror_capture import sha256_path

from .coaches import ET
from .config import ENRICH, HUSTLE, SHOTS

SEASON = 2027
FOLDERS = ("hustlestatsboxscore", "boxscoretraditionalv3", "playbyplayv3")


def _manifest(out: Path, names: tuple[str, ...], **more: Any) -> dict[str, Any]:
    made = {
        "available_at": datetime.now(UTC).isoformat(),
        **more,
        "outputs": {n: sha256_path(out / n) for n in names},
    }
    (out / "manifest.json").write_text(json.dumps(made, indent=2, sort_keys=True) + "\n")
    return made


def newcomers(root: Path, draft: Path, combine: Path, roster: Path, out: Path) -> dict[str, Any]:
    out.mkdir(parents=True)
    with duckdb.connect() as db:
        db.execute(
            f"""COPY (SELECT draft_year::INT draft_year, player_id::BIGINT player_id,
                overall_pick::INT overall_pick FROM read_parquet(?) ORDER BY overall_pick)
            TO '{out / "draft.parquet"}' (FORMAT parquet)""",
            [str(draft)],
        )
        # The publisher names a combine after the season that follows it, as the frozen table does.
        db.execute(
            f"""COPY (SELECT season::INT season_end, player_id::BIGINT player_id, height_wo_shoes,
                try_cast(weight AS DOUBLE) weight, wingspan, standing_reach, hand_length,
                max_vertical_leap, lane_agility_time, three_quarter_sprint
            FROM read_parquet(?) WHERE player_id IS NOT NULL ORDER BY player_id)
            TO '{out / "combine.parquet"}' (FORMAT parquet)""",
            [str(combine)],
        )
        db.execute(
            f"""COPY (SELECT DISTINCT player_id::BIGINT player_id, position,
                split_part(height, '-', 1)::INT * 12 + split_part(height, '-', 2)::INT height_in
            FROM read_parquet(?) WHERE season = {SEASON} AND player_id NOT IN
                (SELECT player_id FROM read_parquet(?)) ORDER BY player_id)
            TO '{out / "players.parquet"}' (FORMAT parquet)""",
            [str(roster), str(root / ENRICH / "player_index.parquet")],
        )
        names = ("draft.parquet", "combine.parquet", "players.parquet")
        rows = {}
        for name in names:
            n, ids = db.execute(
                "SELECT count(*), count(DISTINCT player_id) FROM read_parquet(?)", [str(out / name)]
            ).fetchall()[0]
            if not n or n != ids:
                raise ValueError(f"{name}: {n} rows for {ids} players")
            rows[name] = n
        years = db.execute(
            "SELECT DISTINCT draft_year FROM read_parquet(?)", [str(out / "draft.parquet")]
        ).fetchall()
        seasons = db.execute(
            "SELECT DISTINCT season_end FROM read_parquet(?)", [str(out / "combine.parquet")]
        ).fetchall()
    if years != [(SEASON - 1,)] or seasons != [(SEASON,)] or rows["draft.parquet"] != 60:
        raise ValueError(f"not the class before season end {SEASON}: {years}, {seasons}, {rows}")
    sources = {str(p): sha256_path(p) for p in (draft, combine, roster)}
    return _manifest(out, names, rows=rows, source_sha256=sources)


def check(folder: Path, day: date) -> dict[str, Any]:
    """The manifest of a source folder, if its bytes are unchanged and it was there before ``day``."""
    said: dict[str, Any] = json.loads((folder / "manifest.json").read_text())
    for name, digest in said["outputs"].items():
        if sha256_path(folder / name) != digest:
            raise ValueError(f"{folder / name} differs from its manifest")
    if datetime.fromisoformat(said["available_at"]).astimezone(ET).date() > day:
        raise ValueError(f"{folder} was not available on {day}")
    return said


def games(root: Path, clone: Path, out: Path) -> dict[str, Any]:
    """``hustle.parquet`` and ``shots.parquet``: the frozen tables with this season's rows made new."""
    out.parent.mkdir(parents=True, exist_ok=True)
    fetched = sm.fetch(clone, [*(f"{f}/{SEASON}" for f in FOLDERS), "scheduleleaguev2"])
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=f".{out.name}-") as name:
        work = Path(name)
        made = work / "made"
        made.mkdir()
        for table in ("hustle", "box", "schedule"):
            sm.build(clone, table, work / "tables", [SEASON])
        shot_clock.build(clone, work / "shots", [SEASON])
        with duckdb.connect() as db:
            for table in ("hustle", "box", "schedule"):
                sm.load(work / "tables", table, db)
            hustle_games.prepare(db, "hustle", "box", "schedule")
            report = hustle_games.reconcile(db, "hustle", "box")
            if report["games_not_in_table"] or report["feed_rows_without_box"]:
                raise ValueError(f"hustle rows are lost: {report}")
            season = f"substr(game_id, 4, 2)::INT = {SEASON - 2001}"
            for frozen, new, target, old in (
                (HUSTLE, "filled", "hustle.parquet", f"NOT ({season})"),
                (
                    SHOTS,
                    f"read_parquet('{work / 'shots/shots.parquet'}')",
                    "shots.parquet",
                    f"season_end <> {SEASON}",
                ),
            ):
                source = root / frozen
                db.execute(
                    f"COPY (SELECT * FROM read_parquet('{source}') WHERE {old} UNION ALL BY NAME "
                    f"SELECT * FROM {new}) TO '{made / target}' (FORMAT parquet, COMPRESSION zstd)"
                )
            counts = {
                table: db.execute(
                    f"SELECT count(DISTINCT game_id) FROM read_parquet(?) WHERE {season}",
                    [str(made / table)],
                ).fetchall()[0][0]
                for table in ("hustle.parquet", "shots.parquet")
            }
        said = _manifest(
            made, ("hustle.parquet", "shots.parquet"), games=counts, commit=fetched["commit"]
        )
        made.rename(out)
    return said


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[4])
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode, names in (
        ("newcomers", ("draft", "combine", "roster", "out")),
        ("games", ("clone", "out")),
    ):
        p = sub.add_parser(mode)
        for name in names:
            p.add_argument(name, type=Path)
    a = parser.parse_args()
    if a.mode == "newcomers":
        said = newcomers(a.repo_root, a.draft, a.combine, a.roster, a.out)
    else:
        said = games(a.repo_root, a.clone, a.out)
    print(json.dumps(said, indent=1))


if __name__ == "__main__":
    main()
