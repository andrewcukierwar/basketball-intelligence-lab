-- Dec 27 operational reconciliation (#1000, #1001, #1003). No outcomes or scoring.
-- Set build and refresh to upstream and live refresh paths. Provide panel_ids(gid)
-- from panels/2026.npz. See the Dec 28 handoff. Use a fresh DuckDB connection.
create temp table slate as
select game_id_str as game_id, game_date, is_standin, v1_margin is null as missing_v1
from read_parquet(getvariable('build') || '-replay/apex_v3_forecasts_2027.parquet')
where season_end=2027;

create temp table sides as
with context as (
 select *, max(game_date::date) filter(apex_coach_source <> 'missing')
 over(partition by team_id order by game_date,game_id rows unbounded preceding) as observed
 from read_parquet(getvariable('build') || '/game_context.parquet')
)
select s.*, c.team_id, designated_home, head_coach_id, apex_coach_source,
       c.game_date::date-observed as carry_days, roster_date,
       rest_days, travel_miles, timezone_change_hours, venue_elevation_city_ft,
       p.gid is not null as has_panel
from slate s join context c using(game_id,game_date)
left join (select distinct gid from panel_ids) p on s.game_id::bigint=p.gid;

create temp table players as
select l.game_id,l.game_date,l.team_id,l.player_id,l.fga,
       r.team_id as prior_team,r.last_seen,m.player_id is not null as in_pool,
       t.filled,t.touches,h.trk_touches,h.hus_deflections
from read_parquet(getvariable('build') || '/logs_2027.parquet') l
join slate s on l.game_id::bigint=s.game_id::bigint and not s.is_standin
left join read_parquet(getvariable('build') || '/roster_2027.parquet') r
  on l.game_date=r.game_date and l.player_id=r.player_id
left join read_parquet(getvariable('build') || '/minutes_v2_2027.parquet') m
  on s.game_id=m.game_id and l.team_id=m.team_id and l.player_id=m.player_id
left join 'data/raw/stats-mirror-936-v3/tracking.parquet' t
  on s.game_id=t.game_id and l.team_id=t.team_id and l.player_id=t.player_id
left join 'data/processed/boxscore-tracking-672/mirror-v3/player_game.parquet' h
  on s.game_id=h.game_id and l.player_id=h.person_id and l.team_id=h.team_id
where l.season_end=2027 and l.m>0;

select case when (select count(*)=477 and count(distinct game_id)=477 from slate)
 and (select count(*)=954 and count(distinct(game_id,team_id))=954 and count(head_coach_id)=954 from sides)
 and not exists (select game_id from sides group by game_id having count(*)<>2 or countif(designated_home)<>1)
 and (select count(*)=10240 and count(distinct(game_id,team_id,player_id))=10240
      and countif(last_seen>=game_date)=0 from players)
 then 'Dec 27 cardinalities and prior dates verified' else error('Unexpected snapshot or join') end;

select is_standin,apex_coach_source,count(*),min(carry_days),median(carry_days),max(carry_days),
 count(rest_days),count(travel_miles),count(timezone_change_hours),count(venue_elevation_city_ft)
from sides group by all order by 1,2;

select distinct game_id,game_date,has_panel,missing_v1 from sides
where not is_standin and (not has_panel or missing_v1) order by game_date,game_id;

select case when prior_team is null then 'absent' when prior_team<>team_id then 'different' else 'same' end as prior,
 count(*),count(distinct player_id),countif(not in_pool) from players group by all order by prior;

select filled,count(*),count(distinct game_id),count(touches),countif(touches>0),
 count(trk_touches),count(hus_deflections) from players group by all order by filled;

-- Row ratios only. A game join cannot establish shot identity or availability at tip.
select count(*) as reports,count(distinct game_id),countif(defender_player_id>0 and contest_distance>=0),
 count(exp_fg_pct),count(shot_clock),(select sum(fga) from players) as all_fga,
 (select sum(fga) from players where game_id::bigint in
    (select game_id::bigint from 'data/raw/shot-report-936-2026-12-24/game_report_shots_2027.parquet')) as matched_game_fga
from 'data/raw/shot-report-936-2026-12-24/game_report_shots_2027.parquet'
join slate using(game_id) where not is_standin;

create temp table disposition as
select distinct s.game_id,s.has_panel,r.accepted,r.quarantine_reason
from sides s left join read_parquet(getvariable('refresh') ||
 '/season/data/processed/2026-27/issue-861-v3r4-rows/game_reconciliation.parquet') r using(game_id)
where not s.is_standin;
select case when count(*)=465 and countif(accepted is distinct from has_panel)=0
 and countif(not has_panel and nullif(quarantine_reason,'') is null)=0
 then 'Panel matches review decisions' else error('Unexplained panel coverage') end
from disposition;
select game_id,quarantine_reason from disposition where not has_panel order by game_id;
select game_id,team_id,player_id,prior_team,last_seen from players
where not in_pool order by game_id,team_id,player_id;
