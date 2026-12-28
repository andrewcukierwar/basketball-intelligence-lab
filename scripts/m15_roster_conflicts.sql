-- Historical T-30 audit. Preserve candidates on both sides until eligibility is known.
-- Never use the actual team as a predictor. Set build to the Dec 27 upstream directory.
set timezone='UTC';
create temp table pool as
select season_end,game_id,game_date,team_id,player_id,min_t30,shared_min,actual_min,p_play,p_start,st_out
from read_parquet(getvariable('build') || '/minutes_v2_2027.parquet')
where season_end between 2022 and 2026;

select case when count(*)=count(distinct(game_id,team_id,player_id)) and
countif(min_t30>=0 and actual_min>=0)=count(*) and count(distinct season_end)=5
then 'unique candidate sides' else error('check minutes input') end from pool;

create temp table opposing as
select season_end,game_date,game_id,player_id,count(*) as sides,
 min(min_t30) as smaller_projection,
 countif(actual_min>0) as played_sides,
 max(team_id) filter(where actual_min>0) as played_team,
 countif(shared_min>0) as shared_sides,
 max(team_id) filter(where shared_min>0) as shared_team
from pool group by all having count(*)>1;

select case when min(sides)=2 and max(sides)=2 and max(played_sides)<=1
then 'opposing candidates' else error('check identities') end from opposing;

create temp table conflicts as
select o.*,r.team_id as last_team,r.last_seen,
 exists(select 1 from 'data/processed/roster-events-v2-2026-11-29/roster_events.parquet' e
        where e.player_id=o.player_id and e.destination_team_id is not null
        and e.available_at<o.game_date::date and e.effective_at<o.game_date::date
        and e.effective_at>=o.game_date::date-30) as recent_known_destination
from opposing o left join read_parquet(getvariable('build') || '/roster_2027.parquet') r
using(game_date,player_id)
where smaller_projection>0;

select case when count(*)=(select count(*) from opposing where smaller_projection>0)
 and countif(last_seen>=game_date)=0 then 'prior dates' else error('check roster dates') end
from conflicts;
select season_end,count(*),countif(smaller_projection>0),max(smaller_projection)
from opposing group by all order by 1;
select count(*),countif(recent_known_destination),countif(played_sides=1),
 countif(last_team=played_team),countif(shared_sides=1),
 countif(shared_sides=1 and shared_team=played_team) from conflicts;
select * from conflicts order by game_date,game_id,player_id;

-- Marginal expectations for mutually exclusive sides cannot sum above these limits.
select countif(play_sum>1+1e-8),countif(start_sum>1+1e-8),countif(min_sum>48+1e-8),
 max(play_sum),max(min_sum)
from (select game_id,player_id,sum(p_play) play_sum,sum(p_start) start_sum,sum(min_t30) min_sum
      from pool group by all having count(*)>1);
select count(*),sum(min_t30),countif(actual_min>0) from pool where st_out=1 and min_t30>0;
