# Live exports: files and fields (#865)

The [nightly runner](refresh.md#nightly-runner-for-2026-27-865) writes these files for the player dashboard (#797) and the
game dashboard (#798). Schema version **1.1**. All values are **Experimental**, `prospective_claim: false`, and use no betting data.
They are private: the source data allows noncommercial research only, and publishing needs the approval in #49.

## Finding the newest export

`<output>/latest.json` names the newest export and its manifest hash. An export folder is
`<output>/exports/<day>/<UTC time>-<nightly|refresh>/`. It appears all at once and never changes. Read `latest.json` first,
then only that folder.

`manifest.json` holds:

| Field | Meaning |
| --- | --- |
| `schema` | Version of this page. A new optional field or table raises the second number; any other change raises the first |
| `day`, `kind`, `as_of` | New York game day, run type, and the time whose information was used |
| `data_through` | Last day of finished games in the inputs |
| `model`, `shadows`, `totals` | Models behind the main, `shadow_` and total fields |
| `written_at`, `made_before_tip` | Real time of writing, and for each game whether that was before tip-off. Use this, not `as_of`, to tell a real forecast from a rebuilt one |
| `clock_given` | True when someone set the date or time by hand, as in a replay |
| `source_tree`, `steps` | Code version, and hashes of each step's receipt |
| `nightly`, `nightly_steps` | The night a refresh continued, and the hashes of its receipts |
| `reports` | Injury report captures used, newest report time, teams that had not submitted, reports that came too late for a game, and `clock`: which time decides whether a report was early enough |
| `config_sha256` | Hash of the settings copy the run used |
| `files` | Rows and SHA-256 of every file |

If outside timestamps are on, `manifest.tsr` is a signed receipt (RFC 3161) for the hash of `manifest.json`. A missing receipt does not affect the data.

Each table comes as JSON (a list of rows) and Parquet with the same rows. Ids: `game_id` is the NBA's ten characters; team and player ids are
the NBA's numbers. Percentile fields end in `_p05` to `_p95`; `_p10` to `_p90` is the 80% range.

## `games`: one row per game

| Fields | Meaning |
| --- | --- |
| `game_id`, `date`, `tip_utc`, `neutral` | Schedule |
| `home_team_id`, `home`, `away_team_id`, `away` | Teams and abbreviations |
| `model`, `margin`, `home_win_probability` | Main forecast. Margin is home minus away, in points; a betting spread for the home team is its negative |
| `margin_p05` … `margin_p95` | Margin percentiles, from the model's own earlier errors |
| `total`, `total_p05` … | Both teams' points |
| `home_points`, `away_points`, with percentiles | Total and margin split into teams |
| `pace` | Expected possessions per team in 48 minutes |
| `blowout_probability` | Chance of a margin of 20 or more. Known to run low: 18.9% against 21.0% real in 2023-24 to 2025-26 |
| `home_report_in`, `away_report_in`, `report_published_utc` | Whether each team's injury report was in, and the newest one used |
| `report_cutoff_utc`, `cutoff_passed` | 30 minutes before tip-off, and whether `as_of` is past it. Later reports are never used |
| `reports_current` | True when both teams' reports are in and the newest was at most two hours old at `as_of` or the cutoff, whichever came first. Normally false in the morning |
| `shadow_<model>_margin`, `shadow_<model>_home_win_probability` | The other models, for comparison only |

## `players`: one row per projected player

| Fields | Meaning |
| --- | --- |
| `game_id`, `team_id`, `player_id`, `player` | Who. A just-traded player can appear for two teams |
| `report_status` | `available`, `probable`, `questionable`, `doubtful`, `out`, or null when not listed |
| `minutes` | Expected minutes, allowing for the chance of not playing (#835) |
| `minutes_if_active` | Expected minutes if the player appears (#837) |
| `active_probability` | Share of simulated games in which the player appears |
| `<stat>_mean`, `<stat>_p10`, `_p25`, `_p50`, `_p75`, `_p90` | **Given that the player appears.** Stats: `pts`, `reb`, `ast`, `fg3m`, `stl`, `blk`, `tov`, `pf` |

For whole-number stats a range can hold more than 80%, because it must end on whole numbers.

## `simulation_games` and `simulation_players`

1,000 joint draws per game from the simulator (#795), with minutes from #839.

- **`simulation_games`:** `home_win_probability`, `overtime_probability`, `home_away_correlation`, and mean and percentiles of `total` and `margin`.
  `games` holds the main win probability. This one can differ slightly, and it is not the selected forecast.
- **`simulation_players`:** `stat` is `pra`, `pr`, `pa`, `ra` or `stocks`, with `sum_mean` and percentiles, given that the player appears.
  A player who appears in fewer than 50 of the 1,000 games has no rows. Join on `game_id`, `team_id` and `player_id`.
  These ranges ran 1–3 points too narrow in tests, and the simulator's home and away link was too strong (0.338 against 0.276).
  Do not price combined bets from them (#800).

## `availability`

Each player the official reports list for the day's games: `game_id`, `team_id`, `player_id`, `player`, `status`. Missing when no report is out yet.

## `ratings`: one row per rostered player

`rated` is false, and the values are null, for a player without a usable possession yet. BIL-Joint ratings before the day's games, per 100 possessions: `offense`, `defense` (higher is better), `net`, and standard errors
`offense_sd`, `defense_sd`, `net_sd`. `team_id` is the roster at the last capture, or null if two teams list the player. A nightly run makes them; injury reports do not change them.

## `impact`: hindsight, not a forecast

#794's season-to-date value: what each player's minutes were worth, raw and with shooting luck removed. Every value column starts with
`postgame_`, and forecast inputs refuse such names. Never show it as talent or as a prediction.

- `postgame_raw_off`, `_def`, `_net` per 100 possessions, the same for `adjusted_` and `luck_`, and `postgame_sd_net`.
- `postgame_raw_points`, `postgame_raw_points_over_replacement`, `postgame_adjusted_points`.

## `game_credit`: hindsight, one row per player and finished game

#794's credit for each game, by `game_id` and `player_id`: `postgame_wpa_total`, `_offense`, `_defense` (win probability added) and the same three for
`postgame_points_`. In each game the players' credit and a small unallocated part add up to the final result. Never use it as a forecast.

Only the nightly export has this table, because nothing in it changes during the day. A refresh names its night in `nightly`. A game is missing until its possessions
are accepted: on December 23, 2026 it covered 376 of 436 games.

## Freshness for readers

Show `as_of` and `data_through`. Hide or label the games when `day` is not today, and label a game while `reports_current` is false.
`python -m bil.live.run status` does the same checks for the operator.
