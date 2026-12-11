# 2017–18 accepted-game possession diagnosis (#500)

**Verdict.** The pinned V3-order build still has 542 unresolved possession
rows in 201 accepted regular-season games. A change confined to possession
owners, administrative free throws, or the specifically observed order
patterns cannot close the gap on this evidence. 2017–18 remains outside silver.

## Cohorts and measures

The diagnostic verifies the pinned pilot manifests, input snapshots, raw
archives, Bentes files, and the size and SHA-256 of every table it reads.
It joins possession rows to complete, accepted stream revisions and their
official regular-season game revisions. The denominator includes parser-excluded
possessions, as in #490. The exposed 2018–19 `issue-111-rule-v5` reference
uses V2-derived events with the build's registered retries. It provides a
check on whether each signature is specific to 2017–18, with source and
season effects still confounded. [#490 report](issue-490-historical-continuity.md)

A clock pattern can occur on any event within the possession or on the first
event after its exclusive end, within the same period. The boundary measure
requires a clock group to cross the start or end, where a reordering could
change the assignment. Technical and flagrant attempts are identified from
their archived V3 free-throw subtypes, including misses. An ordinary
free-throw and substitution clock requires a free-throw event without either
of those subtype markers. Order descents compare the data.nba `ord` keys for
adjacent normalized events with unambiguous source matches. They are evidence
of disagreement, with no claim that the alternative order is correct.

| Observed signature | 2017–18 unresolved | 2017–18 accepted | 2018–19 unresolved |
| --- | ---: | ---: | ---: |
| Possessions | 542 | 204,330 | 165 |
| Same offense immediately before or after | 539 | 24 | 164 |
| Any shared clock | 404 | 102,418 | 120 |
| Shared clock crossing a possession boundary | 132 | 25,720 | 28 |
| Ordinary free throw and substitution at one clock | 69 | 18,129 | 11 |
| Technical free-throw clock | 17 | 2,054 | 8 |
| Flagrant free-throw clock | 10 | 146 | 7 |
| Adjacent data.nba order descent | 89 | 2,069 | 5 |
| At least one of the free-throw/substitution, technical, flagrant or descent signatures | 159 | 21,276 | 29 |

The parser flags both members of consecutive same-offense pairs, subject to
its flagrant-foul exception. Several of the 539 rows can arise from a single
boundary problem. Normalization can also mark a row unresolved when
ownership or scoring conflicts with the parser.
The biggest end-reason strata are defensive rebound (174), made shot (143),
final free throw (120) and turnover (94). Shared clocks are common in
accepted rows too. The narrower signatures are leads for reviewing boundaries,
with overlapping counts and unknown causal direction. [Previous diagnosis](order-repair-v2-2017-18.md#residual-unresolved-possessions-diagnosis-not-fixed)

## Owner-only negative control

First apply the test to exposed 2018–19. Use the existing #138 evidence rule:
field-goal attempts and turnovers with a known team, excluding turnovers at
the same clock as an opponent free throw. Keep the interval fixed. A candidate
change needs unanimous decisive evidence for the other team, a different
offense from both within-period neighbors, and agreement with all
non-administrative scoring in the interval. This is a screen for an owner
change. A complete repair would also need interval and lineup corroboration.

- **2018–19 reference:** 12 of 165 unresolved rows have unanimous evidence
  for the other team. All 12 would repeat a neighboring offense.
- **2017–18 target:** 122 unresolved rows have no decisive team and 114 have
  evidence for both teams. Of the 37 with unanimous evidence for the other
  team, two pass the neighbor screen and one also passes the score screen.
  Bentes agrees with the proposed owner at the one uniquely matched event in
  that case. The same screen also flags an already accepted 2017–18
  possession, with a Bentes event agreeing with that alternative owner.
  A single-event match corroborates the team at the event. It leaves the
  full interval boundary and lineup unresolved.

At the fixed denominator of 207,199, a 0.1% ceiling allows at most 207
unresolved rows, so at least 335 need resolution. Even assigning every one
of the 159 rows with the four specific clock/order flags, plus the one
owner-only candidate, would leave at least 382 unresolved rows (0.184%)
within those candidate-local mechanisms. This is an optimistic accounting
bound for the measured signatures. A validated boundary repair could also
change neighboring intervals and the denominator, so any such repair would
need a separate preregistration and new event-level evidence.

Silver requires **at least 95% regular-season game coverage,
at most 0.1% regular-season unresolved possessions, and every hard
accounting check** on a registered run. The pinned build is 1,054 of
1,230 (85.69%) with 0.262% unresolved. Fixing ownership alone would leave
both failures. [ADR-0051](../DECISIONS.md#adr-0051--user-operated-local-data-collection-tiered-modern-admission-pragmatic-roster-reconciliation-and-scoped-r2-authorization)

## Reproduction

```sh
uv run python scripts/diagnose_unresolved_possessions.py --output /tmp/bil-500.json
uv run python -m bil.data.pilot check \
  data/processed/2017-18/issue-490-v3v2-fouls-v1 data/raw/2017-18/issue-25-v1
```

The aggregate receipt separates accepted, excluded and unresolved rows by
ending event. It records corroboration for the owner-only candidates. Future
boundary work should replay full intervals against a qualified separate
stream, start on exposed non-target games, and keep all score, minutes,
plus-minus, control and coverage checks intact.
