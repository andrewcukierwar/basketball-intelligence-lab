"""Diagnose the pinned 2017–18 #490 possession residual against an exposed 2018–19 reference."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb
from v3_corroboration import BENTES_DECISIVE_SQL

from bil.data.mirror_capture import sha256_path
from bil.data.pilot_check import DECISIVE_CONTROL
from bil.data.pilot_inputs import archive_rows, nba_game_id

PANELS = {
    "target": (
        "2017-18",
        "issue-490-v3v2-fouls-v1",
        "2cab6c95a7056dcdca0b7ccbb9385bd57649c3d7aad9b43159cc52d513ad37d8",
        "b7df4c826d425723db81de1af117fb3cd533d0c7df68e1612b59fd81bcd9fc60",
    ),
    "exposed_reference": (
        "2018-19",
        "issue-111-rule-v5",
        "9bf40c1fb92709f1f88d6f1e12e00cc5b848aaaa7979b914c97044a95e37e7fb",
        "3dddf8dd0731630f838b1375fc4f494e27cf8aecb4895618ba07154defdabfe1",
    ),
}
TABLES = ("game", "game_stream", "event", "possession", "score_allocation")
BENTES = {
    2017: ("eval-2017-18", "3a0dd22f0c45fa199af884b0bf9a41918f3c3661f5e19caeb6977b777125ecda"),
    2018: ("dev-2026-11-28", "0ab1e5e55ae28ac2ecb570b4447d62ea5f7d7bb31285f382fbb0529bf2897072"),
}

POSSESSIONS = """
select p.*, lag(offense_team_id) over w as previous_offense,
       lead(offense_team_id) over w as next_offense
from possession p
join game_stream s on s.game_id = p.game_id and s.revision = p.stream_revision
join game g on g.game_id = s.game_id and g.revision = s.official_game_revision
where g.season_type = 'regular' and s.quality = 'accepted' and s.complete
window w as (partition by p.game_id, p.stream_revision, p.period order by p.possession_seq)
"""

EVENTS = f"""
with feed as (
  select game_id, event_id, min(ord) as ord from dna_order group by all
  having count(distinct ord) = 1
), member as (
  select e.*, f.ord, a.category as administrator,
         coalesce({DECISIVE_CONTROL} and e.team_id is not null, false) as decisive
  from event e
  left join feed f on f.game_id = e.game_id and f.event_id = e.source_event_id
  left join administrative_ft a on a.game_id = e.game_id and a.event_id = e.source_event_id
                            and e.kind = 'free_throw'
)
select *, count(*) over clocks > 1 as shared_clock,
       min(seq) over clocks as clock_first, max(seq) over clocks as clock_last,
       count_if(kind = 'substitution') over clocks > 0
         and count_if(kind = 'free_throw' and administrator is null) over clocks > 0 as ft_sub_clock,
       count_if(administrator = 'technical') over clocks > 0 as technical_clock,
       count_if(administrator = 'flagrant') over clocks > 0 as flagrant_clock,
       ord < lag(ord) over sequence as order_descent
from member
window clocks as (partition by game_id, stream_revision, period, elapsed_ms),
       sequence as (partition by game_id, stream_revision, period order by seq)
"""

PATTERNS = """
with grouped as (
  select p.game_id, p.stream_revision, p.possession_seq, p.status, p.end_reason,
         p.offense_team_id, p.previous_offense, p.next_offense,
         p.period, p.start_seq, p.end_seq,
         bool_or(e.shared_clock) as shared_clock,
         bool_or((e.seq = p.start_seq and e.clock_first < p.start_seq)
           or (e.seq = p.end_seq - 1 and e.clock_last >= p.end_seq)) as shared_boundary_clock,
         bool_or(e.ft_sub_clock) as ft_sub_clock,
         bool_or(e.technical_clock) as technical_clock,
         bool_or(e.flagrant_clock) as flagrant_clock,
         bool_or(e.order_descent) as order_descent,
         count(distinct e.team_id) filter (
           where e.decisive and e.seq < p.end_seq
         ) as decisive_teams,
         min(e.team_id) filter (where e.decisive and e.seq < p.end_seq) as decisive_team
  from regular_possessions p
  join annotated_events e on e.game_id = p.game_id and e.stream_revision = p.stream_revision
     and e.period = p.period and e.seq between p.start_seq and p.end_seq
  group by all
)
select *,
       coalesce(offense_team_id in (previous_offense, next_offense), false) as repeated_offense,
       decisive_teams = 1 and decisive_team <> offense_team_id as owner_swap,
       decisive_teams = 1 and decisive_team <> offense_team_id
         and decisive_team is distinct from previous_offense
         and decisive_team is distinct from next_offense as swap_passes_neighbors
from grouped
"""

SUMMARY = """
select status, end_reason, count(*) as possessions, count(distinct game_id) as games,
       count_if(shared_clock) as shared_clock, count_if(ft_sub_clock) as ft_sub_clock,
       count_if(shared_boundary_clock) as shared_boundary_clock,
       count_if(technical_clock) as technical_clock, count_if(flagrant_clock) as flagrant_clock,
       count_if(order_descent) as order_descent, count_if(repeated_offense) as repeated_offense,
       count_if(ft_sub_clock or technical_clock or flagrant_clock or order_descent) as specific_flags,
       count_if(decisive_teams = 0) as no_decisive_team,
       count_if(decisive_teams = 2) as multiple_decisive_teams,
       count_if(owner_swap) as owner_swap,
       count_if(swap_passes_neighbors) as swap_passes_neighbors,
       count_if(swap_passes_neighbors and not score_conflict) as swap_passes_score_and_neighbors
from patterns
group by grouping sets ((status), (status, end_reason))
order by status, end_reason nulls first
"""

SWAP_CORROBORATION = f"""
with bentes_unique as (
  select * from ({BENTES_DECISIVE_SQL}) b qualify count(*) over (
    partition by game_id, period, clock_s, class
  ) = 1
), ours as (
  select e.*, remaining_ms // 1000 as clock_s,
         case when kind = 'turnover' then 'turnover'
              when home_delta + away_delta > 0 then 'made' else 'missed' end as class
  from annotated_events e
  where e.kind in ('shot', 'turnover')
  qualify count(*) over (partition by game_id, stream_revision, period, clock_s, class) = 1
)
select p.status, p.game_id, p.possession_seq, count(*) as compared,
       count_if(p.decisive_team = case b.off_team_abb
          when b.team_home then g.home_team_id when b.team_away then g.away_team_id end) as agrees_swap,
       count_if(p.offense_team_id = case b.off_team_abb
          when b.team_home then g.home_team_id when b.team_away then g.away_team_id end) as agrees_original
from patterns p
join ours e on p.game_id = e.game_id and p.stream_revision = e.stream_revision
     and e.seq >= p.start_seq and e.seq < p.end_seq and e.decisive
join bentes_unique b on b.game_id = e.game_id and b.period = e.period
     and b.clock_s = e.clock_s and b.class = e.class and b.off_team_abb in (b.team_home, b.team_away)
join game_stream s on s.game_id = p.game_id and s.revision = p.stream_revision
join game g on g.game_id = s.game_id and g.revision = s.official_game_revision
where p.swap_passes_neighbors and not p.score_conflict
group by all order by all
"""


def checked_json(path: Path, sha256: str) -> dict:
    if sha256_path(path) != sha256:
        raise ValueError(f"Manifest checksum differs from the registration: {path}")
    return json.loads(path.read_bytes())


def checked_file(root: Path, filename: str, pins: dict[str, dict]) -> Path:
    path = root / filename
    pin = pins[filename]
    if path.stat().st_size != pin["size_bytes"] or sha256_path(path) != pin["sha256"]:
        raise ValueError(f"Input checksum or byte count differs: {path}")
    return path


def stage_source_clocks(db: duckdb.DuckDBPyConnection, v3: Path, dna: Path) -> None:
    """Keep source event IDs and ordering evidence, including missed administrative attempts."""
    administrative = set()
    for row in archive_rows(v3):
        subtype = row["subType"].casefold()
        if row["actionType"] == "Free Throw":
            for category in ("technical", "flagrant"):
                if category in subtype:
                    administrative.add(
                        (nba_game_id(row["gameId"]), str(int(float(row["actionNumber"]))), category)
                    )
    db.execute(
        "create table administrative_ft(game_id varchar, event_id varchar, category varchar)"
    )
    if administrative:
        db.executemany("insert into administrative_ft values (?, ?, ?)", sorted(administrative))
    # DuckDB cannot directly scan the compressed single-member tar.
    db.execute("create table dna_order(game_id varchar, event_id varchar, ord bigint)")
    batch = []
    for row in archive_rows(dna):
        if row["evt"].isdigit() and row["ord"].isdigit():
            batch.append((nba_game_id(row["GAME_ID"]), str(int(row["evt"])), int(row["ord"])))
    if batch:
        columns = list(zip(*batch, strict=True))
        db.execute("insert into dna_order select unnest(?), unnest(?), unnest(?)", columns)


def diagnose(data: Path, panel: tuple[str, str, str, str]) -> dict:
    season, build_id, build_pin, snapshot_pin = panel
    build = data / "processed" / season / build_id
    snapshot = data / "raw" / season / "issue-25-v1"
    output = checked_json(build / "manifest.json", build_pin)
    inputs = checked_json(snapshot / "snapshot.json", snapshot_pin)
    year = output["season_start_year"]
    if inputs["season_start_year"] != year:
        raise ValueError("Build and source seasons differ")
    bentes_dir, bentes_pin = BENTES[year]
    bentes = (
        data / "raw" / "corroboration" / bentes_dir / "bentes" / f"pbp_regular_{year + 1}.parquet"
    )
    if sha256_path(bentes) != bentes_pin:
        raise ValueError(f"Bentes checksum differs from the registration: {bentes}")
    output_pins = {entry["filename"]: entry for entry in output["output_artifacts"]}
    raw_pins = {entry["name"]: entry for entry in inputs["artifacts"]}
    with duckdb.connect() as db:
        for table in TABLES:
            db.read_parquet(str(checked_file(build, f"{table}.parquet", output_pins))).create_view(
                table
            )
        stage_source_clocks(
            db,
            checked_file(snapshot, f"nbastatsv3_{year}.tar.xz", raw_pins),
            checked_file(snapshot, f"datanba_{year}.tar.xz", raw_pins),
        )
        db.execute(f"create temp table regular_possessions as {POSSESSIONS}")
        db.execute(f"create temp table annotated_events as {EVENTS}")
        db.execute(
            f"""create temp table patterns as
            select p.*, exists (
              select 1 from score_allocation a
               where a.game_id = p.game_id and a.stream_revision = p.stream_revision
                 and a.seq >= p.start_seq and a.seq < p.end_seq
                 and a.possession_reason <> 'unassigned_dead_ball'
                 and a.scoring_team_id <> p.decisive_team
            ) as score_conflict
            from ({PATTERNS}) p"""
        )
        if (
            db.execute("select count(*) from patterns").fetchone()
            != db.execute("select count(*) from regular_possessions").fetchone()
        ):
            raise ValueError("Possession cohort changed during event attribution")
        cursor = db.execute(SUMMARY)
        columns = [column[0] for column in cursor.description]
        rows = [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
        db.read_parquet(str(bentes)).create_view("bentes")
        cursor = db.execute(SWAP_CORROBORATION)
        columns = [column[0] for column in cursor.description]
        swaps = [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
    return {
        "build": build_id,
        "manifest_sha256": build_pin,
        "snapshot_sha256": snapshot_pin,
        "bentes_sha256": bentes_pin,
        "regular_season": rows,
        "swap_event_corroboration": swaps,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = {name: diagnose(args.data, panel) for name, panel in PANELS.items()}
    args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
