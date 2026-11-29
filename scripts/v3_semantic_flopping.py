"""Check NBA flopping-rule semantics in a V3-event build (#133, ADR-0044).

From 2023–24 the NBA penalizes in-game flopping as a non-unsportsmanlike technical foul. The
opponent shoots one free throw and play resumes with the team that had control when the call
was made (Documented: league rule announcement). For every V3 ``('Foul', 'Flopping')`` action,
this script checks the semantic properties that matter for possessions:

- ``foul_event``: the action becomes one ``foul`` event, credited to the flopper's team.
- ``one_opponent_ft``: exactly one free throw by the opponent at the same game clock.
- ``dead_ball_points``: points from that free throw go to no possession
  (``unassigned_dead_ball``), the same as other non-unsportsmanlike technical free throws.
- ``control_retained``: the call adds no possession boundary. The possessions immediately
  before and after the call-and-free-throw cluster have the same offense, or the cluster sits
  inside one possession.
- ``no_stint_break``: no stint boundary falls inside the cluster except at a substitution.

``--subtype Bench`` applies the same checks to V3 ``('Foul', 'Bench')`` bench non-unsportsmanlike
technicals (revision 4, #191), which carry the same penalty: one opponent free throw, possession
retained.

Reads one build directory and its pinned V3 archives (regular season and playoffs). It opens no model rows, labels or EPM.
Run it on development seasons; for an evaluation season, its registered protocol runs it.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

import duckdb

from bil.data.pilot_v3_events import v3_actions


def flopping_actions(archive: Path, subtype: str = "Flopping") -> set[tuple[str, str]]:
    """Return ``(game_id, actionNumber)`` for every V3 foul of this subtype in an archive."""
    return {
        (game, str(action.number("actionNumber")))
        for game, actions in v3_actions(archive).items()
        for action in actions
        if action.fields.get("actionType", "").strip() == "Foul"
        and action.fields.get("subType", "").strip() == subtype
    }


CHECK_SQL = """
with flop as (
    select e.game_id, e.stream_revision, e.seq, e.period, e.elapsed_ms, e.kind, e.team_id
    from event e join keys k on k.game_id = e.game_id and k.number = e.source_event_id
),
ft as (
    select f.game_id, f.seq as flop_seq, e.seq, e.team_id
    from flop f join event e on e.game_id = f.game_id and e.stream_revision = f.stream_revision
      and e.period = f.period and e.elapsed_ms = f.elapsed_ms and e.kind = 'free_throw'
      and e.team_id <> f.team_id
),
cluster as (
    select f.game_id, f.stream_revision, f.seq as flop_seq,
           least(f.seq, coalesce(min(t.seq), f.seq)) as lo,
           greatest(f.seq, coalesce(max(t.seq), f.seq)) as hi,
           count(t.seq) as fts
    from flop f left join ft t on t.game_id = f.game_id and t.flop_seq = f.seq
    group by f.game_id, f.stream_revision, f.seq
),
alloc as (
    select c.game_id, c.flop_seq, count(a.seq) as allocations,
           count(a.seq) filter (a.possession_reason = 'unassigned_dead_ball') as dead_ball
    from cluster c join ft t on t.game_id = c.game_id and t.flop_seq = c.flop_seq
    left join score_allocation a on a.game_id = c.game_id and a.seq = t.seq
    group by all
),
around as (
    select c.game_id, c.flop_seq,
        (select offense_team_id from possession p where p.game_id = c.game_id
           and p.stream_revision = c.stream_revision and p.start_seq <= c.lo
           order by p.start_seq desc limit 1) as before_offense,
        (select offense_team_id from possession p where p.game_id = c.game_id
           and p.stream_revision = c.stream_revision and p.end_seq > c.hi
           order by p.start_seq limit 1) as after_offense,
        (select count(*) from possession p where p.game_id = c.game_id
           and p.stream_revision = c.stream_revision
           and p.start_seq > c.lo and p.start_seq <= c.hi) as boundaries_inside
    from cluster c
),
others as (
    select c.game_id, c.flop_seq,
           count(*) filter (e.kind = 'foul' and e.seq <> c.flop_seq) as other_fouls,
           count(*) filter (e.kind = 'replay') as replays
    from cluster c join flop f on f.game_id = c.game_id and f.seq = c.flop_seq
    join event e on e.game_id = f.game_id and e.stream_revision = f.stream_revision
      and e.period = f.period and e.elapsed_ms = f.elapsed_ms
    group by all
),
stints as (
    select c.game_id, c.flop_seq, count(s.stint_seq) as breaks
    from cluster c left join stint s on s.game_id = c.game_id
      and s.stream_revision = c.stream_revision and s.start_seq > c.lo and s.start_seq <= c.hi
      and not exists (select 1 from event x where x.game_id = s.game_id
          and x.stream_revision = s.stream_revision and x.seq = s.start_seq - 1
          and x.kind = 'substitution')
    group by all
)
select f.game_id, f.seq, f.kind, c.fts, coalesce(a.allocations, 0), coalesce(a.dead_ball, 0),
       r.before_offense, r.after_offense, r.boundaries_inside, st.breaks,
       o.other_fouls, o.replays
from flop f join cluster c on c.game_id = f.game_id and c.flop_seq = f.seq
join others o on o.game_id = f.game_id and o.flop_seq = f.seq
left join alloc a on a.game_id = f.game_id and a.flop_seq = f.seq
join around r on r.game_id = f.game_id and r.flop_seq = f.seq
join stints st on st.game_id = f.game_id and st.flop_seq = f.seq
order by 1, 2
"""


def check(build: Path, archives: list[Path], subtype: str = "Flopping") -> dict[str, Any]:
    """Check every foul of this subtype in the given V3 archives (regular season and playoffs)."""
    keys = sorted(set().union(*(flopping_actions(archive, subtype) for archive in archives)))
    with duckdb.connect() as connection:
        for table in ("event", "possession", "score_allocation", "stint"):
            connection.read_parquet(str(build / f"{table}.parquet")).create_view(table)
        connection.execute("create temp table keys (game_id varchar, number varchar)")
        if keys:
            connection.executemany("insert into keys values (?, ?)", keys)
        accepted = {
            row[0]
            for row in connection.execute("select distinct game_id from possession").fetchall()
        }
        # Only accepted games count: a flop is checked, and must be matched, there.
        rows = [row for row in connection.execute(CHECK_SQL).fetchall() if row[0] in accepted]
        matched = {
            (str(game), str(number))
            for game, number in connection.execute(
                "select distinct e.game_id, e.source_event_id from event e "
                "join keys k on k.game_id = e.game_id and k.number = e.source_event_id"
            ).fetchall()
        }
    failures: Counter[str] = Counter()
    classes: Counter[str] = Counter()
    examples: dict[str, list[str]] = {}
    for row in rows:
        game, seq, kind, fts, allocations, dead_ball, before, after, inside, breaks = row[:10]
        other_fouls, replays = row[10:]
        # Same-clock clusters: other fouls add their own free throws and may legitimately move
        # possession; a flop with no free throw is consistent with offsetting technicals or a
        # call changed on replay. Only the standard single-foul case must show every property.
        if fts == 0:
            label = "no_free_throw_offset_or_replay" if other_fouls or replays else "no_free_throw"
        elif other_fouls:
            label = "concurrent_foul"
        else:
            label = "standard"
        classes[label] += 1
        results = {"foul_event": kind == "foul"}
        if label == "standard":
            results |= {
                "one_opponent_ft": fts == 1,
                "dead_ball_points": allocations == dead_ball,
                "control_retained": before is not None and before == after and inside == 0,
                "no_stint_break": breaks == 0,
            }
        elif label == "concurrent_foul":
            results["some_dead_ball_or_missed_ft"] = dead_ball >= 1 or allocations < fts
        elif label == "no_free_throw":
            results["unexplained_missing_ft"] = False
        for name, passed in results.items():
            if not passed:
                failures[name] += 1
                examples.setdefault(name, []).append(f"{game}:{seq}")
    in_accepted = [key for key in keys if key[0] in accepted]
    unmatched = [
        f"{game}:{number}" for game, number in in_accepted if (game, number) not in matched
    ]
    return {
        "v3_flopping_actions": len(keys),
        "in_accepted_games": len(in_accepted),
        "matched_events": len(rows),
        "unmatched_in_accepted": unmatched,
        "classes": dict(classes),
        "failures": dict(failures),
        "examples": {name: values[:10] for name, values in examples.items()},
        "failed_games": sorted(
            {item.split(":")[0] for values in examples.values() for item in values}
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path, help="pilot build directory")
    parser.add_argument(
        "archives", type=Path, nargs="+", help="pinned nbastatsv3 archives, regular and playoffs"
    )
    parser.add_argument(
        "--subtype", default="Flopping", help="V3 foul subtype to check (default Flopping)"
    )
    args = parser.parse_args()
    print(json.dumps(check(args.build, args.archives, args.subtype), indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
