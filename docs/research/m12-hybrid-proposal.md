# Proposal for a BIL Hybrid that uses today's price (#789)

**Status: proposal only.** It authorizes no code, no data collection and no use of odds. **Original** design.

## What it is

BIL Hybrid would combine a sealed BIL Pure forecast with the market price for **the same game**, taken before the
forecast time. It answers "how much does BIL add to today's price?". It does not test whether BIL is good on its own.

| Track | Prices it may use | Question |
| --- | --- | --- |
| BIL Pure | none | how well can basketball data alone forecast? |
| BIL Market-Aware (#784) | closing spreads of earlier, finished games | do past gaps to the market predict Pure's next miss? |
| **BIL Hybrid** | one quote for this game, timed at or before T−30 | does Pure add anything to today's price? |

## The quote

- Forecast time is T−30, the same as Pure. Use the latest quote whose own time **and** received time are both at or
  before T−30.
- Store the book or consensus name, market, value, quote time, received time and raw file hash.
- Set the oldest allowed quote age before the test starts. A quote older than that counts as missing.
- A quote with no time, a time after T−30, or two conflicting values counts as missing.
- **The closing line never stands in for a missing quote.** It can include news from after T−30.

The stored #671 history cannot support this. Its only source with quote times records the line at about tip, which is
after T−30. A real test needs new, forward-only capture.

## With no price

The Hybrid returns the Pure forecast unchanged and marks the game `no_price`. The game stays in every count. Results are
shown for all games and for games with a price.

## Fair comparison

All arms use the same games, the same T−30 clock and the same injury report:

1. **Price only:** the T−30 spread, adjusted only on earlier games.
2. **Pure only:** the sealed forecast.
3. **Hybrid:** a small blend of the two, with weights learned from earlier games only.

- The Hybrid must beat **price only**. Beating Pure proves nothing, since the price alone probably does that.
- The closing line is reported afterwards as a diagnostic, on its own clock.
- Rules, weights and the number of games are fixed before the first scored game. A gain over a sharp price is likely to
  be small, so the power calculation must come first and may show that one season is not enough.
- A better forecast error is not a betting edge. No such claim follows from this test.

## Keeping the tracks apart

- Separate package, folder, approved-source list and label (`current_price_hybrid`).
- It reads sealed Pure files and nothing from Market-Aware. Neither of the other tracks can read its files or quotes.
- No Hybrid result may be used to change Pure, Frontier or Market-Aware.
- Any display must say that the number uses the market price, and must never call it BIL Pure.

## Approvals needed before any work

| Approval | From |
| --- | --- |
| A quote source whose terms allow automated capture, storage and private modelling | maintainer, in a new ADR |
| Any cost | maintainer |
| Live capture at T−30, separate from the #489 evaluation-only store and existing jobs | maintainer |
| The test window, sample size and decision rule | maintainer, after independent review |

Approving #784 does not approve any of these.

**Recommendation:** wait. Decide #784 first, and return to this only if a source with real pregame quote times and clear
terms is found.
