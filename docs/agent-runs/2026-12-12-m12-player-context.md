# Agent run — M12 player lines and game context

- December 12, 2026 · #48 · codex/m12-player from 58fd820

## Objective and authorized scope

Integrate the independent historical studies. Preserve the M11 reference,
the delivery rehearsal and the gate on live enrollment.

## Work completed

- #557 reproduces all four 2024–25 #309 errors on the 38,405-row proxy
  panel. Keep neutral as the incumbent. Poisson log scores depend on the
  declared floor, especially for sparse three-point makes.
- #561 reconstructs the development stack, tests seven feature blocks
  with and without team and venue terms, and rejects stale schedule times.

## Key decisions and discoveries

- #561 keeps the back-to-back correction as a comparator. In a separate
  sensitivity check the richer schedule block changed margin RMSE by
  +0.017 on Gold and −0.012 on Silver. Both week intervals cross zero.
- Across the private player and team exports, 189,566 distinct player keys
  cover 12,300 team-games. All 12,280 oriented team rows agree on opponent,
  date and UTC instant. The 20 player-side team-games without a team budget
  are the ten neutral games outside #536. Keep those games visible in #558
  and #559 coverage. Use a labelled fallback when a team budget is missing.
- Mean absolute pace difference across the matched team-games is 1.17
  possessions per 48. Recompute both arms at a common pace before attributing
  a gain to allocation. The historical recent-team pool remains a proxy.
  Never use membership of a scored appearance file to infer who was eligible.

## Verification performed

For the cross-check, load #557 player-lines.csv.gz and #556
teamline-primary.csv from their study commands as DuckDB views named
`lines` and `team`, using `read_csv(..., all_varchar=true)`.

```sql
select count(*), count(distinct (game_id, team_id, player_id)) from lines;
with l as (
  select game_id, team_id, game_date, opp_team_id, origin_iso,
         sum(expected_minutes_39::double) as minutes,
         avg(projected_pace48::double) as pace
  from lines group by all
)
select count(l.team_id), count(team.team_id),
       count(*) filter (where abs(minutes - 240) > 1e-6),
       count(*) filter (where team.game_date <> l.game_date
                         or team.opp_team_id <> l.opp_team_id
                         or origin_iso::timestamptz <> cutoff_eastern_midnight::timestamptz),
       avg(abs(pace - pace48::double))
from team full outer join l using (game_id, team_id);
```

All projected team budgets sum to 240. A separate anti-join on both IDs
reproduced the #561 exclusion list.

Opus approved #557 at 9fdf1dd and #561 at 6e3bf12 after focused
rechecks. Commit 32b2523 clarifies the sample-pairing docstring in
#557. The #561 follow-up tested the four games with stale tip dates
(13 focused tests passed). The #557 follow-up added count scoring
and neutral clock flags (19 tests passed with the DARKO follow-ups).
Both replays used private pins. No generated outputs are tracked.

## Blockers and remaining risks

Historical membership and schedule clocks are proxies. Only four neutral
games have a reference margin across Gold and Silver. These comparisons
do not establish prospective performance.

## Next actions

Record the combined review, full suite and hosted checks on the PR.
Keep #558 and #559 dependent on the separate #546 skills work.
