# Data contract for BIL Market-Aware (#784)

**Status: proposal, awaiting the maintainer's review.** Design only. No real odds were used to build or test it, no market-informed experiment
has run, and ADR-0084 is unchanged until the maintainer merges the approval PR (ADR-0093).
**Original** design unless labelled. Code: `src/bil/market_aware/contract.py`. The approved source list
in the code is empty and callers cannot widen it, so it rejects every real line today.

## What approving means

| Merging the approval PR does | It does not |
| --- | --- |
| accept this contract as the rules for #785–#788 | run any experiment |
| accept source option A and its rights position | add a source or forecast file to the code; both lists stay empty |
| add one narrow exception to ADR-0084: closing spreads of finished earlier games, in a separate Market-Aware model only | allow odds in Pure, Frontier, v10 or the trial, or change the evaluation-only stores |

The first real use needs its own reviewed PR in #785, which adds the importer, the source name and v10's file hash. To refuse, or
to pick another option, say so on the PR and it will be changed or closed.

## The question it would allow

Do closing spreads from **earlier** games help predict where BIL Pure will miss **next**, beyond what past results
already show? No price for the game being forecast is ever an input.

## Decision needed

ADR-0084 allows the stored odds for evaluation only. Training on them needs a new, explicit approval.

| Option | What it allows | For | Against |
| --- | --- | --- | --- |
| **A. One source (recommended)** | closing spread from the pinned Odds API consensus file, private research only | the only source with a real quote time; covers every scored season | the publisher says its open license does not cover the odds |
| B. All five stored sources | A plus SBR, Flashscore, Yahoo/BetMGM and ESPN copies | fills a few missing games | SBR's terms bar reuse without consent; no quote times |
| C. A paid source | licensed history | could give clearer rights | $99–$349 by the #671 survey; terms need checking |
| D. Live capture only | #489 lines from now on | received times are witnessed | no history to learn from by December 31 |
| E. Stop | nothing | no rights risk | #785–#788 close untested |

**Why A.** Counts of regular-season games with a closing spread and a quote time (**Documented**, from the #671
build; no line value was read):

| Season | Odds API consensus | Any other source with a quote time |
| --- | ---: | ---: |
| 2020-21 (warm-up) | 1,056 of 1,080 | 0 |
| 2021-22 | 1,225 of 1,230 | 0 |
| 2022-23 | 1,199 of 1,230 | 0 |
| 2023-24 | 1,222 of 1,230 | 0 |
| 2024-25 | 1,218 of 1,230 | 0 |
| 2025-26 | 1,216 of 1,230 | 0 |

**Rights, stated plainly.** The file's README says its CC BY license "doesn't cover betting lines or odds". The Odds
API's terms bar redistributing the data as a raw product ([#671 record](market-odds-history-671.md)). Private modelling
without redistribution is not clearly permitted or clearly barred. That is a judgment for the maintainer, not a finding.

## Rules if approved

### Source and storage

- Use only the closing spread. No totals, moneylines, opening lines or live prices.
- Copy the pinned bytes into a new store, `data/raw/external/market-aware/`, checked against the #671 SHA-256.
  The evaluation-only stores, their modules and their lineage tests stay unchanged and are never read.
- Keep it private and noncommercial. Publish aggregates only, never rows. Delete the store and everything built from
  it if the approval is withdrawn.

### What counts as known

A refresh runs once on the forecast day, in Eastern time, before that day's first tip. A line is usable only if:

| Check | Otherwise |
| --- | --- |
| its source is approved | rejected |
| its source labels it a closing line | rejected, including opening lines and the timed lines #783 would log |
| its game was on an earlier Eastern date | rejected, including every same-day and future game |
| that game is final with a known score before the refresh | rejected |
| every time has a timezone and the tip falls on the listed date | rejected as ambiguous |
| the quote is timed before that game's tip | rejected, including quotes with no time |
| only one value is in hand for the game | the game is rejected; identical copies collapse |

**Two tiers.** `witnessed` also needs the line in hand before the refresh, and ignores later revisions so that a replay
gives the same answer. `retrospective` accepts files downloaded later. All history is retrospective and earns no
prospective credit. **It cannot show whether a publisher corrected an old line before the file was downloaded.** The
file hash fixes which version was used, not when its values were set.

A game with no usable line stays missing. It is counted and never filled from another source.

### One direction only

1. Pure forecasts are sealed first: written once, read-only, named by their SHA-256.
2. Market-Aware reads that file and the eligible lines. It trains on each past game's own pregame forecast, never a
   refitted one.
3. Its output goes under a `market-aware` folder, labelled `market_informed`, with the hashes of the lines, Pure file
   and code, plus counts of used and rejected lines.
4. The Pure loader refuses anything with that label, and any file whose hash was not registered in review. The hash
   list is what stops a relabelled file. No other `bil` module may import the package or name its store.
5. Cache keys include the cutoff, tier, line set, Pure file, past results used and code, so a cache cannot cross days or tiers.

**Indirect feedback.** Code cannot stop a person from changing Pure after reading Market-Aware results. So:

- Pure stays frozen at v10 for this study, and its change budget is already spent (ADR-0092).
- No Market-Aware score, feature or finding may justify a Pure or Frontier change.
- Any later Pure proposal must state whether its author had seen Market-Aware results.

### Evaluation

- Every arm is scored on the same future games, with 2021-22 and 2022-23 deciding and later seasons reported.
- The gain that matters is over a model using past results alone, not over Pure alone.
- Market-Aware learns from the market, so its distance to the closing line is not independent evidence. Report it, if at
  all, after the decision.

## What the tests cover

`tests/test_market_aware_contract.py`, all on made-up games:

- same-day, future, unfinished, unclocked, post-tip, naive-time and out-of-range lines are rejected in both tiers;
- an opening, T−30 or unlabelled line is rejected, and cannot replace or conflict with the close;
- a late revision cannot change a witnessed replay, and conflicting values reject the game;
- changing today's price or result changes nothing;
- the join checks every line again and refuses refitted forecasts, unfinished games and a price filed under another game;
- times are compared in UTC, so the repeated hour when clocks change cannot let a late line in;
- finished games with no line, and lines with no Pure forecast, are counted;
- market-informed output cannot be loaded as Pure, even resealed under a real model's name (only files named `synthetic`, for tests, skip the hash list), and cache keys move with every input;
- no other module reaches the package, and the package imports only the standard library.

**Not covered:** no importer exists for the real file, and game times would come from the canonical schedule, whose own
start times were not audited here. Both would be reviewed in #785 before any score is read.

## What follows

- **A:** merge the approval PR and unblock #785. Its own reviewed PR adds the source to `APPROVED_SOURCES` and the v10 file's hash to `REGISTERED_PURE`
  before any real line is read. #786, #787 and #788 follow in that order.
- **B or C:** this PR is revised for the chosen source first.
- **D:** hold #785–#788 until enough games are captured.
- **E:** close #785–#788 as not pursued. #789 is a proposal and needs its own decision either way.
