-- Run in a fresh DuckDB connection at repo root. Historical data only.
create temp table games as
select game_id, season+1 as yr, min(game_date) as d,
       max(team_id) filter(designated_home) as h,
       max(team_id) filter(not designated_home) as a
from 'data/processed/game-context-v4-coach-two-column-r3/game_context.parquet'
where season between 2021 and 2025 group by game_id, season;

create temp table repaired as
select g.*, m.game_id is null as missing
from games g left join (
  from 'data/raw/stats-mirror-936-v3/game.parquet' where season_end between 2025 and 2026
) m using(game_id)
where g.yr in (2025,2026) and left(g.game_id,3) in ('002','004')
and (m.home_team_id is null or m.away_team_id is null);

create temp table apps as
from 'data/processed/appearance-670/v2/appearances.parquet' where season_end between 2014 and 2026;

select 'schedule', missing, count(*), count(*) filter(h<>a and h in (select team_id from apps where game_id=r.game_id and canonical_played)
and a in (select team_id from apps where game_id=r.game_id and canonical_played))
from repaired r group by missing;

select 'inactive evidence', season_end<2019 as early, count(*), count(*) filter(n=0),sum(u)
from (select season_end, game_id, team_id, countif(listing='inactive_list') n,
countif(listing='absent_unverified' and status<>'unknown') u from apps group by all) group by early;

select 'reports', source, min(season_end), max(season_end), count(*)
from 'data/processed/injury-unified-v1/submissions.parquet'
where season_end between 2014 and 2026 group by source;

-- Evaluation only. Keep games with neither quote.
with quotes as (
 select game_id, market, bool_or(phase='open') op, bool_or(phase='close') cl
 from 'data/processed/market-eval-671/v2-38e2fde/lines.parquet'
 where season between '2021-22' and '2025-26' group by all
)
select yr,market,count(*),countif(op),countif(cl),countif(op and cl),
 min(d) filter(not coalesce(op,false)),max(d) filter(not coalesce(op,false))
from games cross join (values ('spread'),('total'),('moneyline')) m(market)
left join quotes using(game_id,market) group by all order by yr,market;

create temp table old_g as from 'data/processed/pre-nba-674/v2/gleague_player_game.parquet' where season_end<=2026;
create temp table new_g as from 'data/processed/pre-nba-674/v3/gleague_player_game.parquet' where season_end<=2026;
select 'lost rows',count(*) from (from old_g except all from new_g);
select 'new season',count(*),count(distinct game_id),count(distinct player_id),min(minutes),count(*)-count(distinct (game_id,player_id))
from new_g where season_end=2022 and season_type='regular-season';
select 'team minutes', min(m),max(m),countif(m<235) from (
 select game_id,team_id,sum(minutes) m from new_g where season_end=2022 and season_type='regular-season' group by all);

with debuts as (
 select player_id,min(game_date) d, min(season_end) yr from apps where canonical_played group by player_id having yr>=2016
), sources as (
 select player_id,game_date as d,'old' src from old_g union all
 select player_id,game_date,'new' from new_g union all
 select player_id,game_date,'euro' from 'data/processed/euroleague-939-v1/player_game.parquet' where season_end<=2026 union all
 select player_id,last_game_date,'ncaa' from 'data/processed/pre-nba-674/v3/ncaa_player_season.parquet' where ncaa_season_end<=2026
)
select 'debut',yr,count(distinct b.player_id),
 count(distinct b.player_id) filter(src='old'),count(distinct b.player_id) filter(src='new'),
 count(distinct b.player_id) filter(src='euro'),count(distinct b.player_id) filter(src='ncaa')
from debuts b left join sources s on s.player_id=b.player_id and s.d<b.d group by rollup(yr) order by yr;

-- Individual feeds may aggregate books. Show source counts separately.
select season, source_id, phase, count(distinct game_id) filter(home_spread is not null),
 count(distinct game_id) filter(total is not null),
 count(distinct game_id) filter(ml_home is not null and ml_away is not null)
from 'data/processed/market-eval-671/v2-38e2fde/quotes.parquet'
where season between '2021-22' and '2025-26' group by all order by 1,2,3;

-- These invariants apply to the archived inputs named above.
select case when
 (select count(distinct game_id) from repaired)=17
 and (select count(*) from repaired where missing)=6
 and not exists (select 1 from repaired r where h is null or a is null or h=a
   or (select count(distinct team_id) from apps where game_id=r.game_id and canonical_played and team_id in (r.h,r.a))<>2)
 and not exists (from repaired r where not exists (
    from 'data/raw/stats-mirror-936-v3/schedule.parquet' s
    where s.season_end between 2025 and 2026 and s.game_id=r.game_id
    and s.home_team_id=r.h and s.away_team_id=r.a))
 and not exists (select game_id,team_id from new_g where season_end=2022 and season_type='regular-season'
                 group by all having sum(minutes)<235)
 and not exists (from apps where listing='absent_unverified' and status is distinct from 'unknown')
 and not exists (from old_g except all from new_g)
 and (select count(*) from new_g)=(select count(*)+8555 from old_g)
 and (select count(distinct game_id) from new_g where season_end=2022 and season_type='regular-season')=453
 and not exists (select game_id,player_id from new_g group by all having count(*)>1)
 and not exists (select game_id from new_g where season_end=2022 and season_type='regular-season'
                 group by game_id having count(distinct team_id)<>2 or min(minutes)<0 or count(minutes)<>count(*))
 then 'PASS schedule, unverified absences and pinned recovery only' else error('Check historical schedule, missingness or G League recovery') end;
