# Two-way, 10-day and G League ledger: protocol (#939)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Written before scoring.

**Question.** v10 projects minutes from recent games and drops players who are reported out. It does not know that a player is on a two-way or 10-day contract, or has just come back from
the G League. Does knowing that improve its minutes?

**Ledger.** One row per contract spell from the league's transaction log (July 2015 on): player, team, kind (`two_way`, `ten_day`, `standard`), first and last day, and how it ended. A signing, claim or conversion opens a
spell and closes the one before; a trade moves it; a waiver closes it. The log does not name the ends of contracts, so a 10-day contract ends after ten days and any other when something else happens. A two-way
contract is taken to end on June 30, which is wrong for two-year deals. Beside it stands one row per player and game day on which the official injury report puts him in the G League, as two-way or on assignment (2018-19 on).

**Check of the ledger.** Of the player-days that the reports call two-way, the share for which the ledger has an open two-way contract with that team, by season. Nothing is tuned on it.

**Clock.** The log has days, not hours, so an entry counts from the next day. The G League mark comes from the report on the team's **previous** game. Tonight's report is used only as v10 uses it: a player who is out gets no minutes.

**Players looked at**, if not out tonight, each in the first cell that fits:

| Cell | Contract | Mark on the team's previous game |
| --- | --- | --- |
| `two_way_back` | two-way | G League |
| `two_way_here` | two-way | none |
| `ten_day` | 10-day | any |
| `assigned_back` | other or unknown | G League |

**Arm `contract`.** Per cell, minutes = `a` + `b` × v10's minutes, never below zero, by least squares on earlier seasons only, with a prior of 200 player-games at `a` = 0, `b` = 1. A player v10 does not
project has 0. The team's other players are scaled so that the team keeps its total.

**Scoring.** Misplaced minutes per team game (half the sum of absolute errors), against v10, over every regular-season team game with at least one player in a cell. 2018-19 only trains. 2019-20 to 2022-23 judge.
2023-24 to 2025-26 are reported once. Intervals resample team-seasons 10,000 times, seed 535.

**Rule.** The arm is worth building into the minutes if its 99% interval is below zero in the judging seasons and the sign holds later. It then still needs its own test on margins and stat lines. Also reported, without a
rule: April games, and games in which three or more players with at least 15 projected minutes in their last game are out.
