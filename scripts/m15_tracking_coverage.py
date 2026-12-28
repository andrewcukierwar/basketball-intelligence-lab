"""Measure available tracking history for a forecast pool without altering APEX."""

import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path

import duckdb


def coverage(db: duckdb.DuckDBPyConnection, snapshot: Path, cutoff: datetime) -> None:
    """Join a single archived vintage to targets(game_id, team_id, player_id).

    A target is a query key only. The caller supplies the independent forecast
    cutoff for this batch. No retrospective per-game publication times assumed.
    """
    manifest = json.loads(snapshot.with_suffix(".manifest.json").read_text())
    available = datetime.fromisoformat(manifest["built_at"])
    if cutoff.utcoffset() is None or available.utcoffset() is None:
        raise ValueError("timezone required")
    with snapshot.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != manifest["output_sha256"]:
            raise ValueError("snapshot hash mismatch")
    db.execute("create temp table vintage as select * from read_parquet(?)", [str(snapshot)])
    if db.execute(
        """select count(*)<>? or count(*)<>count(distinct(game_id,player_id))
        or count(*)<>count(player_id) or count(*)<>count(game_id) or count(*)<>count(team_id)
        from vintage""",
        [manifest["rows"]],
    ).fetchone() != (False,):
        raise ValueError("invalid vintage keys or row count")
    if db.execute("""select count(*)<>count(distinct(game_id,team_id,player_id)) or
        count(*)<>count(game_id) or count(*)<>count(team_id) or count(*)<>count(player_id)
        from targets""").fetchone() != (False,):
        raise ValueError("invalid target keys")
    db.execute(
        """create temp table tracking_coverage as
        select t.game_id,t.team_id,t.player_id,? as snapshot_at,? as cutoff_at,
          count(v.game_id) as prior_games,
          count(*) filter(where v.touches>=0) as touch_games,
          count(*) filter(where v.passes>=0) as pass_games,
          count(*) filter(where v.distance>0 and v.speed>0) as movement_games,
          count(*) filter(where v.team_id<>t.team_id) as other_team_games
        from targets t left join vintage v
        on v.player_id=t.player_id and v.game_id<>t.game_id and v.filled
        and v.played_ms>0 and ?<=?
        group by t.game_id,t.team_id,t.player_id""",
        [available, cutoff, available, cutoff],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("pool", type=Path)
    parser.add_argument("day", help="ISO game date, using midnight UTC as conservative cutoff")
    args = parser.parse_args()
    cutoff = datetime.fromisoformat(args.day + "T00:00:00+00:00")
    with duckdb.connect() as db:
        db.execute(
            """create temp table targets as select game_id,team_id,player_id
            from read_parquet(?) where game_date::date=?""",
            [str(args.pool), cutoff.date()],
        )
        coverage(db, args.snapshot, cutoff)
        print(
            db.sql("""select count(*) as candidates,count(*) filter(where prior_games>0) as history,
            count(*) filter(where touch_games>0) as touches,count(*) filter(where pass_games>0) as passes,
            count(*) filter(where movement_games>0) as movement,count(*) filter(where other_team_games>0) as former_team
            from tracking_coverage""")
        )


if __name__ == "__main__":
    main()
