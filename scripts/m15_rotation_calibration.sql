-- #1005, #1006. Archived T-30 candidate forecasts only, no fitting.
create temp table candidates as
select season_end, game_id,team_id,player_id,is_playoffs,game_date,actual_played,
       p_play,p_start,min_t30,actual_min,has_report
from 'artifacts/apex-upstream/2026-12-27/refresh-20261227T160806Z/minutes_v2_2027.parquet'
where season_end between 2022 and 2024;

create temp table starters as
select game_id,team_id,player_id,true as started
from 'data/processed/appearance-670/v2/appearances.parquet'
where season_end between 2022 and 2024 and started and left(game_id,3) in ('002','004');

select case when (select count(*)=174826 and count(distinct(game_id,team_id,player_id))=count(*)
 and countif(p_play between 0 and 1 and p_start between 0 and 1 and actual_played in (0,1)
 and actual_min>=0 and min_t30>=0)=count(*) from candidates)
 and not exists (select game_id,team_id from candidates group by all
  having abs(sum(min_t30)-240)>1e-8 or sum(actual_min)>240+1e-8)
 and (select count(*)=7886 and min(n)=5 and max(n)=5 from (
 select game_id,team_id,count(distinct player_id) n from starters group by all))
 and (select count(*)=39430 from starters)
 and (select count(*)=7886 from (select distinct game_id,team_id from candidates)
 inner join (select distinct game_id,team_id from starters) using(game_id,team_id))
 and (select count(distinct(game_id,team_id))=7886 from candidates)
 then 'Historical candidates and five starters per side verified' else error('Check keys and labels') end;

create temp table bins as
with scored as (
 select season_end,is_playoffs,unnest(['play','start']) as target,
 unnest([p_play,p_start]) as p,unnest([actual_played,coalesce(started,false)::int]) as y
 from candidates left join starters using(game_id,team_id,player_id)
)
select season_end,is_playoffs,target,least(9,floor(p*10)) as bin,count(*) as n,
 sum(p) as predicted,sum(y) as observed,sum((p-y)^2) as squared_error
from scored group by all;
select is_playoffs,target,sum(n),sum(predicted)/sum(n),sum(observed)/sum(n),
 sum(squared_error)/sum(n) as brier,sum(abs(predicted-observed))/sum(n) as stratified_gap
from bins group by all order by 1,2;
select * from bins order by 1,2,3,4;
select is_playoffs,count(*) as omitted_starters from starters s anti join candidates using(game_id,team_id,player_id)
join (select distinct game_id,is_playoffs from candidates) using(game_id) group by all;

-- Add minutes of omitted players, whose forecasts were zero, before halving L1.
with teams as (
 select season_end,is_playoffs,game_id,team_id,month(game_date)=4 as april,
 row_number() over(partition by team_id,season_end order by game_date,game_id)<=10 as early,
 (sum(abs(min_t30-actual_min))+240-sum(actual_min))/2 as error_minutes
 from candidates group by season_end,is_playoffs,game_id,team_id,game_date
)
select season_end,is_playoffs,early,april,count(*),avg(error_minutes) from teams group by all order by 1,2,3,4;

-- The nearest pair under equal squared loss is the midpoint on violations.
-- No parameters fitted. This constraint alone cannot ensure five expected starters.
with adjusted as (
 select *, (p_play+p_start)/2 as mid, p_start>p_play as violation,
 coalesce(started,false)::int as actual_start
 from candidates left join starters using(game_id,team_id,player_id)
)
select season_end,is_playoffs,count(*),countif(violation),countif(p_start-p_play>0.05),
 countif(p_start-p_play>0.2),max(p_start-p_play),
 avg((if(violation,mid,p_play)-actual_played)^2-(p_play-actual_played)^2) as play_brier_delta,
 avg((if(violation,mid,p_start)-actual_start)^2-(p_start-actual_start)^2) as start_brier_delta,
 countif(actual_start>actual_played) as label_conflicts
from adjusted group by all order by 1,2;
select countif(abs(expected-5)>1),min(expected),max(expected)
from (select game_id,team_id,sum(p_start) as expected from candidates group by all);
