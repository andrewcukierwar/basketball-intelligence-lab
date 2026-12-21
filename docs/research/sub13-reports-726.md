# Historical pregame availability for #723

At T−30, the [#669 ledger](injury-backfill-669.md) supplied usable statuses for
**12,189 of 12,300 team-games (99.10%)**. Both teams had coverage in **6,051 of
6,150 games (98.39%)**. These are historical coverage measurements for
[#726](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/726).
They establish neither receipt before tip nor predictive accuracy.

## Selection rule (Original)

`bil.data.sub13_reports.load_reports` verifies the manifest and all four Parquet
files against SHA-256 pins for the private `full-v6` build. It uses the NBA game
ID and regular-season label for linkage and scope only. It reads no results,
ESPN tip, final time, postponement indicator or market data.

1. Fix the game's origin at the first printed Eastern tip minus 30 minutes.
   Run the same rule at minus 90 minutes for the timing sensitivity.
2. Select the last **whole PDF listing that game** with printed publication time
   at or before the origin. Keep its game date and matchup. A visible tip revision,
   even one later reversed, a conflicting date or matchup, an invalid publication
   or a tied publication clock in the eligible history blocks both sides.
   Later reports cannot change the choice. Never backfill a missing block from
   an older report.
3. Validate each team's submission separately. Missing, unsubmitted, invalid
   or ambiguous blocks give `None` with a reason. Reject an ID mapped to both
   teams. An explicit `no_injuries` marker gives an empty mapping.
4. Keep #170 lowercase statuses only for `team` and `team_folded` identities.
   Count unresolved or league-only rows without adjusting them. Empty mappings
   with unresolved names provide no usable player signal. Apply a status only
   to players already in the independently constructed pregame pool.

Callers left-join the integer game ID, verify `report.day` and use the expected
NBA team ID string with `team_statuses`, `reason` and `unmatched`. A game without
a usable first printed tip has no entry. Record `missing_game` and retain the
unadjusted forecast in the denominator. The only absent key was the documented
#669 omission on 2023-10-25. A report with `published is None` carries a
game-wide fallback. All returned clocks are aware UTC times.

**Limitations (Inferred).** Historical PDFs lack a witnessed receipt. Printed
time approximates publication and the first printed tip approximates the
schedule known at forecast time. T−90 measures sensitivity to earlier information.
It cannot establish the actual delivery lag. The retrospective identity pools
can misidentify players. Neither absence from a report nor a name in a pool
establishes availability or roster membership. Keep this evidence separate
from the live #544 trial.

## Coverage audit (Documented, 2026-12-19)

Each season has 1,230 regular-season games. A covered team has at least one
resolved status or an explicit no-injuries marker, before intersection with the
forecast roster. The columns for both, one and neither count games.

| Season | T−30 teams | Both | One | Neither | T−90 teams | Both | One | Neither |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2021–22 | 2,441 | 1,212 | 17 | 1 | 2,438 | 1,209 | 20 | 1 |
| 2022–23 | 2,437 | 1,208 | 21 | 1 | 2,436 | 1,207 | 22 | 1 |
| 2023–24 | 2,426 | 1,198 | 30 | 2 | 2,425 | 1,197 | 31 | 2 |
| 2024–25 | 2,443 | 1,216 | 11 | 3 | 2,442 | 1,215 | 12 | 3 |
| 2025–26 | 2,442 | 1,217 | 8 | 5 | 2,441 | 1,216 | 9 | 5 |
| All | 12,189 | 6,051 | 87 | 12 | 12,182 | 6,044 | 94 | 12 |

At both leads, 11 games had tip revisions and one game was absent. Missing
team blocks account for all other fallbacks, 87 at T−30 and 94 at T−90.
T−30 retained 63,789 player statuses and skipped 1,054 unresolved rows.
T−90 retained 63,024 and skipped 1,021. No outcome data was used.

## Reproduction

Run from the repository root with the locked pilot, RAPM and development
environment and private #669 and SDV files. The schedule supplies only the
denominator. Keep the ledger and report rows private.

```sh
uv run --no-sync python - <<'PY'
from collections import Counter
from pathlib import Path
import duckdb
from bil.data.sub13_reports import load_reports

root = Path("data")
sdv = root / "raw/m12-sdv"
ledger = root / "processed/injury-ledger-669/full-v6"
schedule = {}
with duckdb.connect() as db:
    for end_year in range(2022, 2027):
        path = sdv / f"nba_schedule_{end_year}.parquet"
        ids = db.execute("SELECT game_id FROM read_parquet(?) WHERE season_type='regular-season'",
                         [str(path)]).fetchall()
        schedule[end_year - 1] = {int(gid) for (gid,) in ids}
        assert len(ids) == len(schedule[end_year - 1]) == 1230
for lead in (30, 90):
    reports = load_reports(ledger, lead_minutes=lead)
    all_ids = set.union(*schedule.values())
    assert len(all_ids) == 6150 and all_ids - reports.keys() == {22300065}
    assert not reports.keys() - all_ids
    for year, ids in [*schedule.items(), ("total", all_ids)]:
        coverage, reasons = Counter(), Counter()
        mapped = unresolved = 0
        for game_id in ids:
            game = reports.get(game_id)
            count = 0
            if game is None:
                reasons["missing_game"] += 2
            else:
                assert game.published is None or game.published <= game.origin
                for team in game.teams:
                    statuses = game.team_statuses(team)
                    count += bool(statuses) or game.reason(team) == "no_injuries"
                    reasons[game.reason(team)] += 1
                    mapped += len(statuses or {})
                    unresolved += game.unmatched(team)
            coverage[count] += 1
        print(lead, year, coverage[2] * 2 + coverage[1], coverage, reasons, mapped, unresolved)
PY
```
