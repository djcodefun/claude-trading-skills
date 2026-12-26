# Grading an Extended-Hours Move

## Test 1: Is the move real?

Extended-hours quotes are thin, so a large percentage can be one odd trade. The script counts **support bars**: 5-minute bars that traded at least halfway to the threshold, in the direction of the move.

| Tape | Rule | Read it as |
|---|---|---|
| `SOLID` | 6 or more support bars (fewer early in a live session, never under 2) and the move still holds | Real trading |
| `THIN` | 2 or more bars, but below the requirement | Recheck later |
| `SINGLE_PRINT` | 1 bar or none | Treat as noise |
| `FADED` | The last trade is back under the threshold, or has reversed | The move is over |

High after-hours volume alone proves nothing. Closing-auction and block prints are reported after the close at the closing price, so a stock can show millions of dollars of volume with no trading at the new price. Require both volume and support bars.

## Test 2: Is the catalyst good?

Ask four questions of the source document:

1. **New?** Published after the last regular close, not a repeat.
2. **Specific?** About this company, with numbers.
3. **Material?** Changes expected revenue, earnings, survival or ownership.
4. **Aligned?** Points the same way as the price.

| Grade | Examples | Passes |
|---|---|---|
| `STRONG` | Guidance change, clear beat or miss, FDA decision, pivotal trial data, large contract, signed deal, share offering, restatement | Yes |
| `MODERATE` | Earnings report with no clear verdict, index addition, partnership, buyback, activist stake | Yes |
| `WEAK` | Analyst rating or price-target change | No |
| `NONE` | No fresh news, or only articles that describe the price move | No |

## Common corrections to the script's labels

- **Contract size:** compare it with annual revenue. "Up to" values and framework awards are ceilings. A small contract is `WEAK`.
- **Beat with a weak outlook:** guidance usually matters more than the past quarter.
- **Acquirer or target:** the target jumps toward the offer price. The acquirer often falls.
- **Shelf registration:** permission to sell shares later. A priced offering is a sale now and is more serious.
- **Theme moves:** several stocks in one industry moving together usually share one policy or commodity story.
- **Old news in a new article:** check the date of the event, not the article.

## Known limits

The bar counts, thresholds and weights are practical defaults chosen for readability. They have not been backtested. Record outcomes before treating any verdict as an edge.
