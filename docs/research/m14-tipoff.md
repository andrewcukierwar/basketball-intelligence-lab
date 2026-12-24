# Tip-off forecasts with announced starting fives (#915)

**Evidence: Experimental**, on exposed seasons through 2024-25. Nothing here is installed. It needs the maintainer's approval.

## Why

At T−30 the model guesses who starts. Teams announce it 15–30 minutes before tip. In the [M14 forensics](m14-forensics.md), using the five who did start cut game RMSE by about 0.016–0.019 points over 8,284 games (2018-19 to 2024-25). Among fixes that need no better ratings, this was the largest we found. The box score's starters stand in for the announced five, so a late change would make the real gain a little smaller.

## What was built

1. `python -m bil.data.tipoff_lineups --config FILE --lineups FOLDER` asks cdn.nba.com for the box score of each of today's games that tips within an hour. It writes `FOLDER/<day>.json` and keeps every raw answer. **Only the maintainer runs it** (ADR-0051).
2. `python -m bil.live.tipoff --config FILE --lineups FOLDER` asks no web site for anything. It puts the fives on the newest finished pass and writes one receipt per game, `OUTPUT/tipoff/<day>/<game>-<digest>.json`, with the T−30 and tip-off forecasts side by side.

The T−30 forecast stays the official one, and its files are never touched. A game gets a tip-off forecast only if:

- it is before its tip and at most 60 minutes away
- the lineups were seen in the last 20 minutes
- both teams have exactly five different starters

The minutes rule is `bil.models.starting_fives`. The odds that a regular starter left off the five still plays are learned from earlier games only, since 2017-18.

## What was checked

- Offline tests cover both commands, including one that feeds the collector's file to the forecast step.
- The first five on the floor matched the box score's starters on all 2,410 team-games of 2024-25.
- A dry run on the real pass of 2026-12-23, with **made-up lineups** and a scratch output, took 14 seconds. It wrote 8 receipts and skipped 7 games as too early. It tested the plumbing, not accuracy.

## What is not known

- No live answer has been captured. That the NBA file marks starters before tip, and how early, is **Inferred**. The first runs must confirm it. If it doesn't, any source that writes the same small file will do, such as ESPN's public JSON.
- It works with every model the live runner can refresh, but not `v10`.

## To turn it on (maintainer)

Run the two commands in that order every five minutes from 60 minutes before the first tip. Compare the receipts' two forecasts after a few weeks before showing the later one on the site.
