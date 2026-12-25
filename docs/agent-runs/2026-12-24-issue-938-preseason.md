# Agent run: preseason box scores and opening-week minutes

- **Date:** 2026-12-24
- **Status:** Reviewed and approved
- **Related issues:** #938, #835, #837, #913, tracker #947
- **Branch:** `claude/issue-938-preseason`

## Objective and authorized scope

Fill the preseason box scores as far as admitted sources allow, and project opening-week minutes from them with a cutoff before tip. No NBA host
was contacted and nothing live was changed.

## Work completed

- `bil.data.stats_mirror` reads game dates (`game` and `schedule` tables), preseason included.
- `bil.evaluation.preseason_938` projects and scores opening-week minutes, under a protocol committed first. `opening_night` is the entry point for use.

## Key decisions and discoveries

- ADR-0129, with the numbers in [the results](../research/preseason-minutes-938.md).
- Usable preseason minutes start in 2005-06, not 2002-03. 2019-20 and 2026-27 are missing from every licensed source checked.
- An unlicensed GitHub copy has both missing preseasons and agrees with the licensed one in the 2022 preseason, the overlap that was checked.

## Verification performed

| Check | Actual result |
| --- | --- |
| Misplaced minutes, games 1 to 5, against v10 | −6.2 [−7.6, −4.7] choosing, −4.5 [−6.0, −3.0] later |
| Player stat line CRPS | −1.4% choosing, −0.8% later |
| First review (Astra 6.3, medium) | Four blockers: game order, a traded player's last team, undated games and short box scores. All fixed and scored again |

## Blockers and remaining risks

- 2019-20 and 2026-27 wait for the maintainer's decision on the unlicensed copy.
- A live run needs preseason box scores with dates by opening night. The mirror had none in 2026-27.

## Next actions

- After that decision, add the two preseasons and score 2019-20 again.
- Before October 2027, choose a source that delivers preseason boxes in time.
