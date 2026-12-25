# Split possessions for every season since 1996-97

**Evidence class: Original.** Issue #943. The split ledgers (#494) and their free-throw-aware weights
(#628) now cover all 31 play-by-play seasons, 1996-97 to 2026-27, in one store:
`data/processed/stint-split-history-v1`.

| Folder | Contents |
| --- | --- |
| `v1/<season>` | The four ledgers of `stint-split-v1`. The 19 reviewed seasons are links. |
| `ftaware/<season>` | The same ledgers with `possession_weight_ftaware` |
| `reconciled.json` | Each season's possessions and points, equal to its build's |

```sh
uv run python -m bil.features.recovered splits --output NEW [--live SPLIT --live-build BUILD]
```

The command stops if a registered season is missing, or if any check in the first five rows fails.

| Check | Result |
| --- | --- |
| Same columns and types in every season | 31 of 31 |
| NaN, infinite or missing numbers in the decimal columns | 0 |
| Accepted possessions equal the build's | 31 of 31, 7,173,172 in total |
| Points equal the build's | 31 of 31 |
| Weights of a possession add up to one | Within 5 × 10⁻¹⁶ |
| Minutes against the box score, 776,491 player-games | None differs by more than 3.6 seconds |
| Plus-minus against the box score | 34 differences, all in 1996-97 |

The 34 differences are in 17 games of 1996-97, one to four players a game. The original box log's
plus-minus is impossible in those games. The [recovery](possession-recovery-m15.md) used the NBA's V3
box there, and this check still reads the old log. Against the V3 box, none of the 34 is left.

## Limits

- **1996-97 to 2002-03 are history only.** ADR-0045 and ADR-0068 still say which models may use them.
  1996-97 and 2002-03 miss the Gold limit for playoff games.
- 2026-27 ends on 23 December 2026 and comes from the `v3r5` recovery build. The live runner still
  makes its own split each night. That season has no pinned box score here, so its minutes and
  plus-minus were checked by the build only.
- `stint-split-v1-reviewed` is unchanged, and no model reads the new store yet.
