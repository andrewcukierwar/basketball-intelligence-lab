"""Cross-implementation corroboration of a pilot build (#133, ADR-0044 tier T2).

Compares one pilot build and its row set with two separate public reconstructions that share
NBA upstream lineage:

- **C1 lineup identity (Bill Mill ``game_rotations``).** NBA rotation intervals in game-elapsed
  seconds come from a different NBA endpoint than play-by-play substitutions. For every accepted
  single-lineup possession with positive duration, take its time midpoint. The players whose
  interval strictly contains that instant are the on-court set for each team. Both five-player
  lineups must equal the build's. Instants where either team does not have exactly five players
  are counted as ambiguous and are not compared. A possession's span runs from the previous
  possession's last event (or the period start) to its own last event.
- **C2 ownership and event lineups (Bentes ``pbp``).** Decisive events (made and missed field
  goals and turnovers) are keyed by game, period, whole-second clock and class, without team.
  Keys that are unique on both sides are compared: the build's possession offense against
  Bentes ``off_team_abb``, mapped to team IDs through each game's home and away teams, and the
  build's stint lineups against Bentes ``lineup_home`` and ``lineup_away``.

The output reports season totals, per-game disagreement counts, the games present in both
corroborating sources, and the possession keys to quarantine (each possession that a C1 or C2
comparison contradicts), so games and possessions can be tiered.
It reads no model rows, labels, predictions or EPM.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import duckdb

PLAYER_ID = r"(\d+) "

BUILD_VIEWS = ("event", "possession", "stint", "lineup", "game")

C1_SQL = """
with ended as (
    select d.*, (select elapsed_ms from event e where e.game_id = d.game_id
                   and e.stream_revision = d.stream_revision and e.seq = d.end_seq - 1) as t1
    from disposition_raw d
),
timed as (
    select *, coalesce(lag(t1) over (partition by game_id, stream_revision, period
                                      order by possession_seq),
                       case when period <= 4 then (period - 1) * 720000
                            else 2880000 + (period - 5) * 300000 end) as t0
    from ended
)
select t.game_id, t.possession_seq, (t.t0 + t.t1) / 2000.0 as midpoint,
       ol.team_id as offense_team, ol.player_ids as offense_players,
       dl.team_id as defense_team, dl.player_ids as defense_players
from timed t
join lineup ol on ol.game_id = t.game_id and ol.stream_revision = t.stream_revision
  and ol.lineup_id = t.offense_lineup_id
join lineup dl on dl.game_id = t.game_id and dl.stream_revision = t.stream_revision
  and dl.lineup_id = t.defense_lineup_id
where t.pilot_status = 'accepted' and t.lineup_pairs = 1 and t.t1 > t.t0
"""

C1_ROTATION_SQL = """
select c.game_id, c.possession_seq, r.team_id, list(r.player_id order by r.player_id) as players
from c1 c join rotation r on r.game_id = c.game_id
  and r.in_time < c.midpoint and r.out_time > c.midpoint
group by all
"""

BIL_DECISIVE_SQL = """
with decisive as (
    select e.game_id, e.stream_revision, e.seq, e.period, e.remaining_ms // 1000 as clock_s,
           case when e.kind = 'turnover' then 'turnover'
                when e.home_delta + e.away_delta > 0 then 'made' else 'missed' end as class
    from event e
    where e.kind in ('shot', 'turnover')
      and exists (select 1 from possession p where p.game_id = e.game_id)
)
select d.game_id, d.period, d.clock_s, d.class, d.seq,
       (select p.offense_team_id from possession p where p.game_id = d.game_id
          and p.stream_revision = d.stream_revision and p.start_seq <= d.seq
          and p.end_seq > d.seq and p.status = 'accepted') as offense,
       (select p.possession_seq from possession p where p.game_id = d.game_id
          and p.stream_revision = d.stream_revision and p.start_seq <= d.seq
          and p.end_seq > d.seq and p.status = 'accepted') as possession_seq,
       (select list_sort(h.player_ids) from stint s join game g on g.game_id = s.game_id
          join lineup h on h.game_id = s.game_id and h.stream_revision = s.stream_revision
            and h.lineup_id = s.home_lineup_id
          where s.game_id = d.game_id and s.stream_revision = d.stream_revision
            and s.start_seq <= d.seq and s.end_seq > d.seq limit 1) as home_players,
       (select list_sort(a.player_ids) from stint s
          join lineup a on a.game_id = s.game_id and a.stream_revision = s.stream_revision
            and a.lineup_id = s.away_lineup_id
          where s.game_id = d.game_id and s.stream_revision = d.stream_revision
            and s.start_seq <= d.seq and s.end_seq > d.seq limit 1) as away_players
    from decisive d
"""

BENTES_DECISIVE_SQL = f"""
select game_id, cast(period as integer) as period,
       cast(split_part(clock, ':', 1) as integer) * 60
         + cast(split_part(clock, ':', 2) as integer) as clock_s,
       case cast(msg_type as integer) when 1 then 'made' when 2 then 'missed'
            else 'turnover' end as class,
       off_team_abb, team_home, team_away,
       list_sort(regexp_extract_all(lineup_home, '{PLAYER_ID}', 1)) as home_players,
       list_sort(regexp_extract_all(lineup_away, '{PLAYER_ID}', 1)) as away_players
from bentes where cast(msg_type as integer) in (1, 2, 5)
"""


def _unique(rows: list[tuple[Any, ...]], width: int) -> dict[tuple[Any, ...], tuple[Any, ...]]:
    counts = Counter(row[:width] for row in rows)
    return {row[:width]: row[width:] for row in rows if counts[row[:width]] == 1}


def theirs_games(keys: dict[tuple[Any, ...], tuple[Any, ...]]) -> set[str]:
    return {key[0] for key in keys}


def corroborate(
    build: Path, rows: Path, rotations: list[Path], bentes: list[Path]
) -> dict[str, Any]:
    """Run C1 and C2 for one season build; see the module docstring."""
    per_game: dict[str, Counter[str]] = defaultdict(Counter)
    with duckdb.connect() as connection:
        for name in BUILD_VIEWS:
            connection.read_parquet(str(build / f"{name}.parquet")).create_view(name)
        connection.read_parquet(str(rows / "possession_disposition.parquet")).create_view(
            "disposition_raw"
        )
        connection.read_parquet([str(path) for path in rotations]).create_view("rotation")
        connection.read_parquet([str(path) for path in bentes]).create_view("bentes")
        connection.execute(f"create temp table c1 as {C1_SQL}")
        possessions = connection.execute(
            "select game_id, possession_seq, offense_team, list_sort(offense_players), "
            "defense_team, list_sort(defense_players) from c1"
        ).fetchall()
        on_court = {
            (game, seq, team): list(players)
            for game, seq, team, players in connection.execute(C1_ROTATION_SQL).fetchall()
        }
        rotation_games = {
            row[0] for row in connection.execute("select distinct game_id from rotation").fetchall()
        }
        homes = {
            game: (home, away)
            for game, home, away in connection.execute(
                "select game_id, home_team_id, away_team_id from game "
                "qualify row_number() over (partition by game_id order by revision desc) = 1"
            ).fetchall()
        }
        bil_events = connection.execute(BIL_DECISIVE_SQL).fetchall()
        bentes_events = connection.execute(BENTES_DECISIVE_SQL).fetchall()

    quarantine: set[tuple[str, int]] = set()
    c1: Counter[str] = Counter()
    for game, seq, offense, offense_players, defense, defense_players in possessions:
        if game not in rotation_games:
            c1["no_rotation_game"] += 1
            continue
        seen_offense = on_court.get((game, seq, offense), [])
        seen_defense = on_court.get((game, seq, defense), [])
        if len(seen_offense) != 5 or len(seen_defense) != 5:
            c1["ambiguous_instant"] += 1
            per_game[game]["c1_ambiguous"] += 1
            continue
        c1["compared"] += 1
        if seen_offense == list(offense_players) and seen_defense == list(defense_players):
            c1["agree"] += 1
        else:
            c1["disagree"] += 1
            per_game[game]["c1_disagree"] += 1
            quarantine.add((game, seq))

    c2: Counter[str] = Counter()
    ours = _unique(list(bil_events), 4)
    theirs = _unique(list(bentes_events), 4)
    for key, (_seq, offense, possession, home_players, away_players) in ours.items():
        game = key[0]
        match = theirs.get(key)
        if match is None or offense is None:
            c2["unmatched_or_unowned"] += 1
            continue
        off_abb, team_home, team_away, b_home, b_away = match
        home, away = homes[game]
        mapped = {team_home: home, team_away: away}.get(off_abb)
        c2["ownership_compared"] += 1
        if mapped == offense:
            c2["ownership_agree"] += 1
        else:
            c2["ownership_disagree"] += 1
            per_game[game]["c2_ownership_disagree"] += 1
            quarantine.add((game, possession))
        if home_players is None or away_players is None or len(b_home) != 5 or len(b_away) != 5:
            c2["lineup_not_comparable"] += 1
            continue
        c2["lineup_compared"] += 1
        if list(home_players) == list(b_home) and list(away_players) == list(b_away):
            c2["lineup_agree"] += 1
        else:
            c2["lineup_disagree"] += 1
            per_game[game]["c2_lineup_disagree"] += 1
            quarantine.add((game, possession))
    c2["bil_unique_keys"] = len(ours)
    c2["bentes_unique_keys"] = len(theirs)

    def share(counter: Counter[str], numerator: str, denominator: str) -> float | None:
        return counter[numerator] / counter[denominator] if counter[denominator] else None

    return {
        "c1": dict(c1) | {"agreement": share(c1, "agree", "compared")},
        "c2": dict(c2)
        | {
            "ownership_agreement": share(c2, "ownership_agree", "ownership_compared"),
            "lineup_agreement": share(c2, "lineup_agree", "lineup_compared"),
            "matched_share": c2["ownership_compared"] / len(ours) if ours else None,
        },
        "accepted_games": len(homes),
        "games_with_disagreement": len(per_game),
        "per_game": {game: dict(counts) for game, counts in sorted(per_game.items())},
        "quarantine": [[game, seq] for game, seq in sorted(quarantine)],
        "corroborated_games": sorted(rotation_games & set(theirs_games(theirs))),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("rows", type=Path)
    parser.add_argument("--rotations", type=Path, nargs="+", required=True)
    parser.add_argument("--bentes-pbp", type=Path, nargs="+", required=True)
    args = parser.parse_args()
    result = corroborate(args.build, args.rows, args.rotations, args.bentes_pbp)
    print(json.dumps(result, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
