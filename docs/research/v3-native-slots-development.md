# V3-native secondary players: development results

[#191](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/191), [#133](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/133), 2026-11-28. This is development evidence on exposed seasons, and nothing here is registered or adopted. It explores the maintainer's 2026-11-28 question: can V3-only reconstruction remove the liveData dependency without weakening the hard gates?

## Source

- **What it is (Original).** `--event-source v3native` (`bil.data.pilot_v3_native`, `v3-native-1`) keeps the frozen revision-2 adapter (`rebuild_game`) unchanged. It replaces liveData with liveData-shaped actions built from V3 text. The build reads neither V2 nor liveData (the data.nba cross-feed is still read where the season has it), so the liveData cross-checks (starters and period-defect adjudication) are absent as well, and every game carries the `no_livedata` stratum. The [schema inventory](v3-schema-inventory.md) shows V3 has no secondary-player IDs.

| Slot | V3 source | Rule when it cannot be resolved |
| --- | --- | --- |
| Steal, block | Their own V3 rows, which `rebuild_game` already reads | — |
| Substitution incoming | `SUB: X FOR Y` | Quarantine (`v3_native_unresolved`) |
| Jump ball | V3 actor (a box player of the actor's team), then `A vs. B: Tip to C` | Quarantine, including a blank description |
| Double-foul pair | `Double Personal - X (n PF), Y (n PF)` | Quarantine, unless exactly two distinct players resolve |
| Assister | `(X n AST)` | Slot left empty (rule D1) |
| Player who drew the foul | None. V3 foul text names only the referee | Always empty |

- **Name resolution.** A name resolves only to a player on that team's box roster for the game.
  - **Names learned.** Each player's name forms are learned from the season's V3 actions: `playerName`, `playerNameI`, the display form his own text opens with (`Jal. Williams`), and suffix-free variants.
  - **Matching.** Matching is accent-folded, because 2024–25 V3 names carry diacritics that descriptions drop.
  - **Fail closed.** A name must match exactly one roster player.

## Results on 2023–24 and 2024–25 (Experimental; reference: the revision-2 liveData builds `issue-133-v2`)

| | 2023–24 | 2024–25 |
| --- | --- | --- |
| Accepted, `v3native` (regular / playoffs) | 1,029 / 70 | 1,027 / 66 |
| Accepted, liveData reference | 1,220 / 81 | 1,199 / 84 |
| Shared accepted games: event, possession and stint tables identical | 1,099 of 1,099 | 1,092 of 1,092 |
| Assister conflicts with liveData (both filled, different) | 5 of 58,145 | 8 of 57,538 |
| Fouled player: empty, against filled in liveData | 41,115 | 40,719 |

The assister and fouled-player counts come from the earlier run with the liveData cross-feed, over its 1,100 and 1,092 shared games. The other rows are from the final run without it.

- **Without liveData cross-checks (Experimental).** An earlier run that still read the liveData cross-feed accepted 1,030 regular-season games in 2023–24. Without it, one game fails the V3 period-score check (`v3_period_score_mismatch`), which liveData had adjudicated. In 2024–25, one game moves from `player_plus_minus_mismatch` to `unresolved_starters`. Both fail closed.
- **Exactness.** On every game `v3native` accepts, the possessions, offenses, end reasons, lineups and stints match the liveData build exactly. The missing fouled player and the few assister differences do not reach reconstruction.
- **Assister conflicts are upstream (Documented on the 2023–24 cases).** In each one, the V3 description names a different assister from liveData's `assistPersonId`: `(Siakam 2 AST)` where liveData has Anunoby, for example. The text resolves to the player it names.
- **Rejected rule D2 (Experimental).** Leaving a blank jump ball's slots empty was tried and reverted. It changed possessions in 20 and 26 accepted games and added about 40 `unknown_possession_offense` quarantines per season. Jump-ball recovery drives ownership, so blank jump balls quarantine.
- **Remaining quarantines.**
  - Blank jump-ball descriptions: about 84 games in 2023–24 and 106 in 2024–25.
  - Bare surnames shared by two players on the same team: "Smith", "Williams", "Jackson" and "Jones" account for most of the rest.

## Reading (Inferred)

- **Not a replacement.** Regular-season coverage is about 84%, well below ADR-0022's 97%. `v3native` cannot replace liveData on its own.
- **A game-level fallback.** Where a game's liveData is missing, `v3native` can supply it, with the same hard checks. On games it accepts, it reproduces the liveData reconstruction exactly. Examples are the 25 late 2025–26 playoff games. Any such fallback needs its own registration (#165).
- **2025–26 playoffs.** Testing on those games first needs the heave mapping. They are development evidence only.
- **Possible gains.** Lineup-aware disambiguation could recover same-team surnames, for example only one "Williams" being off court at a substitution. That would be a new development step, checked the same way against liveData.
- **Before 2020.** `v3native` would also remove `v3v2`'s V2 dependency. Those seasons first need the vocabulary coding from the inventory.

## Reproduce (private data)

```sh
.venv/bin/python -m bil.data.pilot build data/raw/2023-24/issue-52-v1 OUT \
  --code-commit <commit> --event-source v3native
```

Compare `event`, `event_actor`, `possession` and `stint` with `data/processed/2023-24/issue-133-v2` by game, over shared accepted games.
