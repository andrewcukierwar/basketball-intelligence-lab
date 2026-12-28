-- Retrospective diagnostics only. Do not add postgame identities to forecasts.
create temp table pool as
select season_end,game_id::bigint as gid,team_id::bigint as tid,player_id,actual_min
from 'artifacts/apex-upstream/2026-12-27/refresh-20261227T160806Z/minutes_v2_2027.parquet'
where season_end between 2022 and 2024;
create temp table omissions as
with players as (
 select season_end,game_id::bigint as gid, game_date, team_id::bigint as tid,player_id,started,
 240*minutes/sum(minutes) over(partition by game_id,team_id) as norm
 from 'data/processed/appearance-670/v2/appearances.parquet'
 where season_end between 2022 and 2024 and canonical_played and left(game_id,3) in ('002','004')
)
select a.*,e.kind, e.effective_at, e.available_at
from players a
anti join pool p using(gid,tid,player_id)
left join (from 'data/processed/roster-events-v2-2026-11-29/roster_events.parquet'
 where effective_at::date between '2021-07-01' and '2024-06-30') e
 on e.player_id=a.player_id and e.destination_team_id=a.tid
 and e.effective_at::date between a.game_date-30 and a.game_date
where exists(from pool b where b.gid=a.gid and b.tid=a.tid)
qualify row_number() over(partition by a.gid,a.tid,a.player_id order by effective_at desc nulls last)=1;
select kind,count(*),sum(norm),countif(started),countif(available_at::date<game_date)
from omissions group by kind;
select count(distinct (gid,tid)),count(*),sum(norm) from omissions;
-- Appearance minutes are rounded differently. Compare to within two seconds.
with g as (select gid,tid,240-sum(actual_min) as gap from pool group by all),
 m as (select gid,tid,sum(norm) as omitted from omissions group by all)
select case when count(*)=7886 and max(abs(gap-coalesce(omitted,0)))<2.0/60
 then 'PASS omitted minutes' else error('Missing player minutes disagree') end
from g left join m using(gid,tid);
