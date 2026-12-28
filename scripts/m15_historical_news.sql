-- Publication-time diagnostic only. Run after m15_historical_audit.sql and m15_historical_minutes.sql.
-- A pre-tip publication timestamp is not proof of contemporaneous ingestion.
create temp table news as
select c.game_id,c.tid,c.playoffs,c.tip,s.published_at,s.source,p.printed_name,p.player_id,p.status,p.reason
from historical_cutoffs c join 'data/processed/injury-unified-v1/submissions.parquet' s
on s.game_id=c.game_id and s.team_id=c.tid and s.season_end in (2025,2026) and s.state='reported' and s.published_at < c.tip
left join 'data/processed/injury-unified-v1/players.parquet' p on p.game_id=s.game_id and p.team_id=s.team_id and p.source=s.source and p.published_at=s.published_at and p.season_end in (2025,2026);
create temp table late as select * from news where published_at>tip-interval '30 minutes' qualify dense_rank() over(partition by game_id,tid order by published_at desc,source='official_pdf' desc)=1;
create temp table early as select * from news where published_at<=tip-interval '30 minutes' qualify dense_rank() over(partition by game_id,tid order by published_at desc,source='official_pdf' desc)=1;

select count(distinct (game_id,tid)) as sides, count(distinct game_id) as games,
       count(printed_name) as names, countif(printed_name is not null and player_id is null) as unlinked,
       countif(printed_name is null) as unnamed_rows from late;
select yr,c.playoffs,count(*) as eligible,count(e.game_id) as early_n,count(l.game_id) as late_n,
 countif(e.game_id is not null and l.game_id is not null) as both_n,countif(l.names=0) as late_without_names
from historical_cutoffs c
left join (select distinct game_id,tid from early) e using(game_id,tid)
left join (select game_id,tid,count(printed_name) as names from late group by all) l using(game_id,tid)
group by all order by 1,2;
select s.state,count(*) from historical_cutoffs c join 'data/processed/injury-unified-v1/submissions.parquet' s
 on c.game_id=s.game_id and c.tid=s.team_id and s.season_end in (2025,2026)
 and s.published_at<c.tip and s.published_at>c.tip-interval '30 minutes' group by 1;
select case when not exists (
    select block, game_id,tid,player_id from (
      select 1 as block,* from early union all select 2 as block,* from late
    ) where player_id is not null group by all having count(*)>1
) then 'Unique player keys' else error('Ambiguous player status') end;

create temp table status_changes as
select l.game_id,l.tid,l.player_id,e.status as previous,l.status as latest
from early e join late l using(game_id,tid,player_id) where e.status<>l.status;
select previous,latest,count(*),count(distinct game_id) from status_changes group by all;
select count(*),count(distinct game_id) from status_changes;
-- Additions have no comparable earlier player status. Do not turn a disappearance into clearance.
select l.status,count(*),count(distinct l.game_id) from late l anti join early e using(game_id,tid,player_id)
where l.player_id is not null group by l.status;

with m as (select game_id::bigint as gid,team_id,player_id,min_t30,actual_min
 from 'artifacts/apex-upstream/2026-12-27/refresh-20261227T160806Z/minutes_v2_2027.parquet'
 where season_end in (2025,2026))
select l.latest,count(*),count(min_t30),round(sum(min_t30),2),round(sum(actual_min),2),countif(actual_min>0)
from status_changes l left join m on m.gid=l.game_id::bigint and m.team_id=l.tid and m.player_id=l.player_id
group by 1;

select status,count(*) from early where regexp_matches(lower(reason),'return to|recondition|conditioning') group by 1;
select count(*),countif(regexp_matches(lower(reason),'minute|restriction|limit(ed)? workload'))
from 'data/processed/injury-unified-v1/players.parquet' where season_end between 2019 and 2026;

-- Diagnostic intervention on the archived allocation, not a witnessed forecast.
-- Zero newly ruled-out candidates only. Leave every other relative weight intact
-- unless capped at 48. Evaluate all affected teams including new report entries.
create temp table scratches as
select l.game_id,l.tid,l.player_id
from late l left join early e using(game_id,tid,player_id)
where l.status='out' and l.player_id is not null and e.status is distinct from 'out';

create temp table revised as
with m as (
 select game_id::bigint gid,team_id,player_id,min_t30,actual_min
 from 'artifacts/apex-upstream/2026-12-27/refresh-20261227T160806Z/minutes_v2_2027.parquet'
 where season_end in (2025,2026)
), orig as (
 select s.game_id,s.tid,m.player_id,m.min_t30,m.actual_min,if(x.player_id is null,min_t30,0) as w
 from (select distinct game_id,tid from scratches) s
 join m on m.gid=s.game_id::bigint and m.team_id=s.tid
 left join scratches x on x.game_id=s.game_id and x.tid=s.tid and x.player_id=m.player_id
), ordered as (
 select *,row_number() over(partition by game_id,tid order by w desc,player_id)-1 as k,
 sum(w) over(partition by game_id,tid order by w desc,player_id rows between current row and unbounded following) as remaining
 from orig
), scales as (
 select game_id,tid,(240-48*k)/remaining as scale from ordered
 where k<5 and remaining>0 and (240-48*k)*w<=48*remaining+1e-8
 qualify row_number() over(partition by game_id,tid order by k)=1
)
select o.*,s.scale,least(48,w*s.scale) as revised_min from ordered o left join scales s using(game_id,tid);

select case when not exists (select game_id,tid from revised group by all
 having count(*)<>count(scale) or abs(sum(revised_min)-240)>1e-6 or min(revised_min)<0)
 and (select count(distinct (game_id,tid)) from scratches)=(select count(distinct (game_id,tid)) from revised)
 then 'Feasible' else error('Invalid minutes redistribution') end;

select count(*) as scratches,count(r.player_id) as projected,sum(actual_min),sum(min_t30)
from scratches s left join revised r using(game_id,tid,player_id);

with losses as (
 select game_id,tid,(sum(abs(min_t30-actual_min))+240-sum(actual_min))/2 as base,
 (sum(abs(revised_min-actual_min))+240-sum(actual_min))/2 as updated,
 sum(abs(revised_min-min_t30))/2 as moved
 from revised group by 1,2
)
select count(*),count(distinct game_id),countif(moved>1e-6),avg(base),avg(updated),
 avg(base) filter(moved>1e-6),avg(updated) filter(moved>1e-6),countif(updated<base-1e-6),countif(updated>base+1e-6) from losses;
