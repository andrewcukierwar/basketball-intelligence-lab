# Refitting the simulator every season (#841)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Nothing live, sealed or enrolled changed.
[Protocol](m12-sim-refit-protocol.md), committed before scoring.

**Answer: not adopted.** Refitting the constants on the previous two seasons fixes the home and away correlation, so every #795 check passes
on 2024-25 and 2025-26 together. But it makes points + rebounds + assists slightly and clearly worse, which the rule set in advance does not
allow. [#839's simulator](m12-sim-minutes.md) stays.

## Home and away correlation

It must be within 0.05 of the real value.

| Season | Real | Fixed | Refit | Fixed check | Refit check |
| --- | ---: | ---: | ---: | --- | --- |
| Both | 0.276 | 0.336 | 0.299 | fail | pass |
| 2024-25 | 0.268 | 0.335 | 0.321 | fail | fail |
| 2025-26 | 0.284 | 0.338 | 0.278 | fail | pass |

In 2024-25 the refit still leans on 2022-23, before the real correlation fell, and just misses.

## Scores

CRPS change, refit minus fixed; lower is better.

| Season | Total | Margin | Points + rebounds + assists | Win log loss, fixed | Win log loss, refit |
| --- | --- | --- | --- | ---: | ---: |
| Both | −0.0020 [−0.0168, +0.0140] | −0.0084 [−0.0180, +0.0012] | +0.0022 [+0.0004, +0.0040] | 0.5792 | 0.5793 |
| 2024-25 | −0.0187 [−0.0360, +0.0001] | −0.0144 [−0.0277, −0.0013] | +0.0019 [−0.0008, +0.0048] | 0.5853 | 0.5839 |
| 2025-26 | +0.0147 [−0.0080, +0.0395] | −0.0025 [−0.0167, +0.0112] | +0.0025 [just above 0, +0.0050] | 0.5732 | 0.5747 |

- **The player loss is tiny:** 0.05% of a CRPS of 4.11. Its interval is just above zero, so the rule rejects it anyway.
- Total and margin show no clear change over both seasons, though margin is a little better in 2024-25. 80% ranges hold 80.7% and 79.8% of totals (fixed, refit) and 80.2% and 80.9% of margins.

## What to do with it

The refit is a candidate for a sealed test, alongside those in [m12-strength.md](m12-strength.md). It matters most where both teams' scores are
combined, as in same-game outcomes, and little for one player's line. Changing the rule now, after seeing the result, would not be a fair test.
