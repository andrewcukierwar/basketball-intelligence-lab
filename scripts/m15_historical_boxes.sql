-- Run after m15_historical_audit.sql in the same session.
create temp table supplemented as
from 'data/processed/pre-nba-674/v4/gleague_player_game.parquet' where season_end<=2026;
create temp table additional as from supplemented except all from new_g;
select case when not exists (from new_g except all from supplemented)
 and (select count(*) from additional)=96
 and (select count(distinct game_id) from additional)=5
 and not exists (from additional where season_end<>2022 or season_type<>'regular-season'
    or minutes is null or minutes<0)
 and not exists (select game_id,player_id from supplemented group by all having count(*)<>1)
 and not exists (select game_id,team_id from additional group by all having sum(minutes) not between 235 and 245)
 and (select count(distinct game_id) from supplemented where season_end=2022 and season_type='regular-season')=458
 then 'PASS historical supplement' else error('Supplement regression') end;
