# Protocol: opponent, form and home court in the stat lines (#845)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Committed before any new version was scored. Already
seen: #792's and #837's results on every season.

## Versions

| Version | Extra inputs to each stat's weekly adjustment |
| --- | --- |
| `current` | none; #837's lines |
| `opponent` | how much of this stat the opponent has allowed |
| `form` | the player's last-10-game rate against his DARKO+ v2 rate |
| `all` | both, plus home court |

- **Opponent:** over the opponent's earlier games, the stat its opponents' players recorded, divided by what their pregame rates and
  actual minutes implied. Each game loses half its weight after 20 more games. Five average games are added, so early values stay near
  1. The input is that ratio minus the league's ratio on the same terms, times 10.
- **Form:** last-10-game rate over DARKO+ v2 rate, minus 1, kept between −1 and 1.
- **Home:** +0.5 at home, −0.5 away.
- Everything uses games finished before the game day. The adjustment is #792's weekly ridge, with its penalties and memory unchanged.

## What stays fixed

#837's `played` minutes, #792's rates, and the mean and range shape #792 chose for each stat.

## Decision

Same rule as #837. Choose on 2018-19 to 2022-23 by CRPS as a share of `current`'s, averaged over the eight stats, on players who
appeared. A version passes if the 99% interval of its change is below zero, its average RMSE change is below zero, and no single stat's CRPS is
worse with a 95% interval above zero. The lowest CRPS among those that pass wins. Later seasons are reported only. `current` must first
reproduce #837's scores. The simulator and anything live keep #837's lines until tested with a winner.
