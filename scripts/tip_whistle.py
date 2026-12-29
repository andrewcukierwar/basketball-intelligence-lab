"""#1029: personal-foul timing reconciled to the player box, for historical labels."""

from __future__ import annotations

import argparse
from pathlib import Path

import duckdb
import pandas as pd  # type: ignore[import-untyped]
from tip_delay import event_folder

from bil.data.pilot_inputs import archive_rows
from bil.models.lebron.luck import _artifact

# Exclude technical, bench, delay, defense three seconds, and double fouls
# (slot 1 is not the only offender for the latter). Require box agreement in tip_trouble.
V2 = {"1", "2", "3", "4", "5", "6", "8", "9", "14", "15", "26", "27", "28", "29", "31"}
V3 = {
    "Shooting",
    "Personal",
    "Loose Ball",
    "Offensive",
    "Personal Take",
    "Offensive Charge",
    "Flagrant Type 1",
    "Flagrant Type 2",
    "Away From Play",
    "Transition Take",
    "Clear Path",
}


def personal(row: dict[str, str]) -> tuple[str, str] | None:
    if row.get("EVENTMSGTYPE") == "6" and row["EVENTMSGACTIONTYPE"] in V2:
        return row["GAME_ID"].zfill(10), row["EVENTNUM"]
    if row.get("actionType", "").lower() == "foul" and row["subType"] in V3:
        return row["gameId"].zfill(10), row["actionNumber"]
    return None


def fouls(db: duckdb.DuckDBPyConnection, root: Path, year: int) -> pd.DataFrame:
    folder = event_folder(root, year)
    for name in ("event", "event_actor", "game"):
        db.read_parquet(str(folder / (name + ".parquet"))).create_view(name, replace=True)
    refs = db.sql("""select distinct source_refs[1].artifact_id from event
                 where kind='foul' and game_id like '002%'""").fetchall()
    calls = set()
    for (pin,) in refs:
        for row in archive_rows(_artifact(root.parent / "raw", folder.parent.name, pin)):
            key = personal(row)
            if key and key[0].startswith("002"):
                calls.add((pin, *key))
    db.register(
        "pf_keys", pd.DataFrame(sorted(calls), columns=["pin", "game_id", "source_event_id"])
    )
    return db.sql("""
        select game_id::bigint gid,game_date::date as day,e.team_id::bigint team,
               player_id::bigint pid,count(*) n,countif(period=1) q1,countif(period<=2) half1
        from event e join event_actor a using(game_id,stream_revision,seq,team_id)
        join game using(game_id) join pf_keys using(game_id,source_event_id)
        where e.kind='foul' and a.slot=1 and season_type='regular' and e.source_refs[1].artifact_id=pin
        group by all order by gid,team,pid""").df()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with duckdb.connect(config={"threads": 2}) as db:
        parts = []
        for year in range(2007, 2027):
            frame = fouls(db, args.root, year)
            print(year, frame.gid.nunique(), frame.n.sum(), flush=True)
            if frame.gid.nunique() < 900:
                raise ValueError("foul coverage")
            parts.append(frame)
        pd.concat(parts).to_csv(args.output, index=False, mode="x")
