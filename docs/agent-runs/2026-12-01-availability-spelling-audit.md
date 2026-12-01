# Availability report spelling replay

**Scope.** #282 and #170, base `179cac4`, branch `codex/availability-alias-audit`. Correct two evidenced PDF and roster spelling differences in the normal forecast path. Keep dated NBA-ID aliases as a development comparison pending a separate reviewed ledger.

- Replayed the original 33-game input sample using 43 verified reports and four digest-pinned alternate roster objects. Exact report matching yielded eight games with both teams usable. Dated alias candidates alone reached ten, normalization alone reached 15, and the combined development ceiling was 22 before movement reconciliation.
- The change folds combining marks and removes PDF spaces next to literal hyphens on roster and report player names for the same team. Roster collisions and repeated report identities retain the existing baseline fallback. Clocks, source eligibility, membership, statuses, and frozen evidence are unaffected.
- Independent review re-ran 39 focused tests and exercised same-name players on opposing teams. The code retains component order and punctuation other than illustrated spacing.
- The replay script and receipts are retained privately under `data/processed/availability-alias-development-v1`. Its source inputs are under `data/raw/bill-mill-roster-observations/alias-study-v1` and the existing #55 archive. See the [results and remaining gaps](../research/epm-roster-source-follow-up.md#report-spelling-and-remaining-coverage).

The remaining gaps are roster availability and movements through cutoff, explicit alias adoption, and one unbound page-boundary reason row. #170 and #240 remain blocked.
