# Agent run: player values from margins, and minutes after injury

- **Date:** 2026-12-29
- **Status:** Awaiting maintainer decision
- **Related issues:** #1038, #1002
- **Branch:** `claude/issue-1038-game-values`

## Objective and authorized scope

The maintainer approved a game-margin experiment around the label-based prior, and step 1 of the injury-report study on saved reports. If the first did not beat APEX alone, a clearly different next hypothesis was to be proposed. 2024–26 stays sealed, the January 1 trial untouched, no new source or live job.

## Work completed

- `src/bil/models/game_values_1038.py`, `scripts/m15_game_values.py`, `tests/test_game_values_1038.py`. [Results](../research/m15-game-values.md).
- `scripts/m15_injury_minutes.py`, `tests/test_injury_minutes_1002.py`. [Results](../research/m15-injury-minutes.md).

## Key decisions and discoveries

- Margins do not get the prior past APEX: +0.101 on 2021–24, +0.074 on 2018–21, no gain in a blend. Joint decision with GPT-6.3 Astra: nothing is adopted.
- Players on their first chance back play as long as projected if they play, but play more often than projected.
- The injury test was changed once before any outcome was seen: `minutes_v2` forecasts medians, so a mean error against zero would have flagged everyone.

## Verification performed

| Check | Actual result |
| --- | --- |
| `pytest`, in six parallel parts | 5,616 passed, 6 skipped |
| `ruff check`, `ruff format --check`, `mypy src` | Pass |
| Filter against a direct solution | Equal to 1e-8 |
| Later results shuffled | Earlier ratings unchanged |

## Blockers and remaining risks

- Both windows had been scored for earlier designs, and APEX was developed on them.
- The injury reports carry published times only.

## Next actions

For the maintainer:
1. Register and run the [forward-looking prior](../research/m15-game-values.md#proposed-next-hypothesis-a-prior-that-looks-ahead)? Claude and Astra recommend it over Stage 3 conditioning.
2. Test a better chance of playing for the first game back, as a small feature outside the trial?
