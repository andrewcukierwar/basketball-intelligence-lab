-- Reproduces the archived 160806Z build, including obsolete ESPN tips on four games.
-- See the M15 reschedule handoff for corrected availability. Do not validate new builds here.
-- Run after m15_historical_audit.sql. Project historical rows only from the archived build.
create temp table hist_m as
select game_id::bigint as gid, team_id, max(has_report) as reported,sum(min_t30) as mins,
 count(*)-count(distinct player_id) as duplicates,count(*)-count(min_t30) as missing_min
from 'artifacts/apex-upstream/2026-12-27/refresh-20261227T160806Z/minutes_v2_2027.parquet'
where season_end in (2025,2026) group by all;

create temp table historical_cutoffs as
with espn as (
 select nba_game_id, min(start_date::timestamptz) as tip
 from read_parquet(['data/raw/m12-sdv/crosswalk/nba_schedule_crosswalk_2025.parquet',
                    'data/raw/m12-sdv/crosswalk/nba_schedule_crosswalk_2026.parquet']) cw
 join read_parquet(['data/raw/m12-sdv/espn/nba_schedule_2025.parquet',
                    'data/raw/m12-sdv/espn/nba_schedule_2026.parquet']) e
 on cw.espn_game_id::bigint=e.game_id::bigint group by 1
), schedule as (
 select game_id, min(tip_utc::timestamptz) as tip
 from 'data/raw/stats-mirror-936-v3/schedule.parquet' where season_end in (2025,2026) group by 1
)
select g.game_id,g.yr,unnest([g.h,g.a]) as tid, coalesce(e.tip,s.tip) as tip,
       left(g.game_id,3)='004' as playoffs, r.game_id is not null as recovered
from games g left join repaired r using(game_id)
left join espn e on e.nba_game_id=g.game_id
left join schedule s on s.game_id=g.game_id
where g.yr in (2025,2026) and left(g.game_id,3) in ('002','004');

create temp table checked_minutes as
with first_report as (
 select game_id,team_id::bigint as tid,min(published_at) as published
 from 'data/processed/injury-unified-v1/submissions.parquet'
 where season_end in (2025,2026) and state='reported' group by 1,2
)
select c.*, m.*, f.published, coalesce(f.published<=tip-interval '30 minutes',false) as timely
from historical_cutoffs c left join first_report f using(game_id,tid)
left join hist_m m on c.game_id::bigint=m.gid and c.tid=m.team_id;

select yr,playoffs,count(*),sum(reported),sum(timely),countif(tip is null),
 countif(reported is distinct from timely::int),countif(gid is null)
from checked_minutes group by all order by 1,2;
select game_id,tid,tip,published from checked_minutes where recovered and not timely order by 1,2;

select case when (select count(*) from checked_minutes)=5258
 and (select count(*) from checked_minutes where recovered)=34
 and not exists (from checked_minutes where gid is null or tip is null or duplicates<>0
    or missing_min<>0 or not isfinite(mins) or abs(mins-240)>1e-6
    or reported is distinct from timely::int)
 then 'PASS historical allocations and report publication cutoffs' else error('Historical coverage regression') end;
