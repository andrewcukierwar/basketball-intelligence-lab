# PBP and shot-chart feature contract v2.1 (#485)

This additive feature store covers the 19 pinned Gold/Silver seasons used by
the LEBRON/ARC cohort. Each Parquet snapshot reports its version, source
pilot manifest digest, strict observation cutoff, xFG training digests,
coverage and output hashes. The default R4 feature pack remains gated on
pre-2023 predictive validation.

## Observation rules

Each game uses the highest stream revision with `observed_date < cutoff`.
It enters the snapshot only if that revision is complete and accepted.
For historical streams, the canonical observed date is the registered
retrospective date proxy. The original archive retrieval timestamp applies
to the artifact, and historical replay does not establish prospective feed
latency. Source joins use canonical game, stream and sequence IDs, and the
raw PBP lookup also verifies the archive digest and source event ID.

## Tables

Identifiers are VARCHAR except integer stream revisions, event and
possession sequences. Dates are DATE. Shot and foul context labels are
VARCHAR. Counts and numerators use the units below. Each physical event
or lineup appears at most once at its stated key.

| Table | Key after game ID and stream revision | Payload |
| --- | --- | --- |
| `shot` | event sequence | Player and team IDs, game and observation dates, season type, shot class, period and possession age in ms, transition flag, chart x/y in tenths of feet, distance in feet, zone, raw action type, make and three indicators, physical home/away lineup IDs, shooting side and expected make probability `xfg`. |
| `foul` | event sequence | Game and observation dates, season type, committing team, player credited with drawing the foul, source-supported foul type and linked rim-contest flag. |
| `turnover` | event sequence | Observation date, team ID, canonical first actor and live/dead/unknown ball state. |
| `possession_context` | possession sequence | Canonical period, sequence bounds, teams, end reason and status, game/observation dates, season type, previous canonical possession's status, end reason, sequence, offense and turnover state, timeout flag, first-action delay in ms, origin and pace labels. |
| `player_game` | player ID | Team, dates and season type. FGA, mapped FGA, xFG-covered FGA and xFG sum. Matched fouls drawn by shooting/non-shooting status, opponent foul count and actor coverage. Linked turnovers by live/dead subtype. |
| `lineup_game` | lineup ID | Team, player IDs, dates and season type. For and against FGA, xFG-covered FGA and sums of make probabilities. |
| `zone_player_game` | player ID and zone | Game and observation dates and exact chart-matched attempt count, for regular season only. |

Tabular zone share uses zone attempts divided by the player's total mapped
regular-season attempts. xFG created/allowed is the corresponding sum of
probabilities divided by xFG-covered attempts. The expected points for a
specific shot uses its chart value (2 or 3) times its make probability.
The shot, player, and physical-lineup tables carry expected points alongside
the make probabilities. The fit uses historical observations with a
one-year recency half-life. Period starts use the `period_start` origin
and unknown pace. Flagrant and offensive draws have separate counters.
Technical, double, and flopping fouls have no credited drawn player.
For a per-100
possession rate, join physical lineup IDs and dates to the matching
[split-exposure table](stint-split-possession-spec.md) and use the appropriate
sum of offense or defense possession weights. Publish chart coverage beside
rates. A zero denominator gives a missing rate.

## Parquet schema

Types use DuckDB’s Parquet reader representation. Nullable columns are covered by
the observation and missingness rules above.

**`foul`**

```text
game_id str, stream_revision i32, seq i32, game_date date, observed_date date,
season_type str, committing_team_id str, drawn_player_id str, foul_type str,
rim_contest_linked bool
```

**`lineup_game`**

```text
game_id str, stream_revision i32, lineup_id str, team_id str, player_ids str[],
game_date date, observed_date date, season_type str, fga_for i64, fga_against i64,
xfg_fga_for i64, xfg_fga_against i64, xfg_sum_for f64, xfg_sum_against f64,
xpts_sum_for f64, xpts_sum_against f64
```

**`player_game`**

```text
game_id str, stream_revision i32, team_id str, player_id str, game_date date,
observed_date date, season_type str, fga i64, mapped_fga i64, xfg_fga i64, xfg_sum f64, xpts_sum f64,
fouls_drawn_matched i64, shooting_fouls_drawn f64, nonshooting_fouls_drawn f64,
offensive_fouls_drawn f64, flagrant_fouls_drawn f64,
take_fouls_drawn f64, off_ball_fouls_drawn f64, rim_contest_fouls_drawn f64,
opponent_fouls i64, opponent_fouls_linked i64, turnovers_linked i64,
live_ball_turnovers f64, dead_ball_turnovers f64
```

**`possession_context`**

```text
game_id str, stream_revision i32, possession_seq i32, period i16, start_seq i32,
end_seq i32, offense_team_id str, defense_team_id str, end_reason str, status str,
game_date date, observed_date date, season_type str, prior_end_reason str,
prior_end_seq i32, prior_offense str, prior_status str, prior_turnover_state str,
after_timeout bool, first_action_delay_ms i32, possession_origin str, pace_context str
```

**`shot`**

```text
game_id str, stream_revision i32, seq i32, game_date date, observed_date date,
season_type str, player_id str, team_id str, shot_class str, period_ms i32,
possession_ms i32, transition i32, x i64, y i64, distance f64, zone str, action_type str,
made i64, three i64, home_lineup_id str, away_lineup_id str, home_shot bool, xfg f64, xpts f64
```

**`turnover`**

```text
game_id str, stream_revision i32, seq i32, observed_date date, team_id str, player_id str,
ball_state str
```

**`zone_player_game`**

```text
game_id str, stream_revision i32, player_id str, game_date date, observed_date date,
zone str, attempts i64
```

## Missingness, labels and drift

- A chart match requires matching event ID, shooter and team. Team heaves
  are separate and carry no player zone share or xFG. A location placeholder
  `(±223, 2)` leaves distance and xFG absent. Keep unmatched and team
  attempts visible by class. Use a fixed zone vocabulary for fitting.
- Foul credit requires a known opposing canonical slot-two actor. The
  source-supported type uses V2 action codes and all three descriptions or
  V3 subtype and description. It distinguishes shooting, personal, loose/off-ball,
  reach-in, explicit bonus, take, clear path, offensive, flagrant, technical, double,
  flopping and unknown. Neutral double, technical and flopping events do
  not contribute actor credit. A rim link requires a matched restricted-area
  shot by the drawn player at or before the foul at the same clock in the
  same period. It measures observed links only. Generic personal descriptions
  leave reach-in and bonus attribution unresolved. Compare linked counts
  against official box `pfd` only where the box reports it.
- A credited steal or explicit steal text indicates live-ball turnover.
  Recognized whistles or boundary violations indicate dead ball. Ambiguous
  rows keep an unknown state. Pace uses the first recorded shot, turnover
  or foul after a change of control. A seven-second or shorter delay after a
  made shot, defensive rebound or live-ball turnover marks transition.
  A prior dead-ball turnover, a timeout before the first action, or a longer
  delay after a known change marks half court. The other cases stay unknown. An intervening nonaccepted possession
  makes the next origin and pace unknown.
  The clock variables measure period time and elapsed time since the prior
  control ended. The archives do not supply a uniform shot-clock field.
- Historical pull-up labels are sparse before 2010. Cutting becomes an
  explicit action subtype in 2015–16. Flopping labels change in 2023–24.
  V3 team heaves have separate handling in 2025–26. Preserve raw shot labels
  for audit, use location and broad chart zones for xFG, and keep the
  affected tags out of the R4 default until demonstrated robust. Low actor
  coverage is a diagnostic even when box totals exist. A nominally non-null
  box `pfd` column can be incomplete, as in 2004–05.

## Development gates

The xFG head uses coordinates, distance, broad chart zone, shot value, period
clock, possession age and transition context. For each target season, train
on up to three prior canonical regular seasons strictly before July 1 of
the target year, capped at July 1, 2023. Report pre-2023 out-of-season Brier and log
loss on located regular-season shots against the training-period 2P/3P mean make rates,
along with the calibration-in-the-large gap. The first canonical season
has no earlier parent and therefore no xFG estimates.

The lift screen fits matched ridge models using all 13 box-v1 features,
then adds the full PBP block or one feature family. Features are regular
season aggregates preceding the target year. Targets are frozen-row
single-season regular-season RAPM fits, with at least 500 recorded
offense and defense opportunities per target player. Train on earlier
targets and score 2021–22 and 2022–23 with paired 95% player-clustered
intervals. A family needs an interval entirely below zero on its intended
role and acceptable source coverage to enter the default pack. Individual
foul and origin labels remain diagnostics where the family gate fails.

```sh
features=data/processed/features-v2-1-rebuild
uv run --locked --extra openrapm --extra rapm --extra pilot python -m bil.features.pbp \
  --output "$features" --cutoff 2026-07-01
uv run --locked --extra openrapm --extra rapm --extra pilot python scripts/features_v2_validate.py \
  --features "$features" --split data/processed/stint-split-v1-reviewed \
  --output /tmp/features-v2-lift.json
```

Add `--coverage` to the validation command for per-season chart, foul and
box reconciliation.
