---
name: extended-hours-movers
description: Find US stocks moving after the market close or before the open, and keep only those with both a good move (real trading at the new price) and a good catalyst (earnings, guidance, FDA, contract, deal). Use when the user asks for after-hours movers, pre-market movers or gappers, "what is moving after hours", "what is gapping this morning", or overnight movers with news. Needs a Finviz Elite key. Not for regular-session screens.
---

# Extended Hours Movers

Scan the liquid US market outside regular hours and rank stocks that pass two tests:

1. **Good move**: at least 4%, still held at the last trade, and traded repeatedly at the new price.
2. **Good catalyst**: fresh news that explains the move and points the same way.

Research only. This skill never places an order or gives an entry signal.

## When to Use

- After the close (4:00-8:00 PM ET): "what is moving after hours?"
- Before the open (4:00-9:30 AM ET): "any pre-market gappers with news?"
- To build a watchlist for the next open

For regular-session gaps or breakouts, use another screener.

## Prerequisites

- Python 3.10+, standard library only. Windows also needs `pip install tzdata`.
- `FINVIZ_API_KEY` (or `FINVIZ_AUTH`) for Finviz Elite. Never print it.
- Yahoo Finance public endpoints need no key. They are unofficial and can lag or refuse requests.

## Workflow

### Step 1: Run the scan

```bash
python3 skills/extended-hours-movers/scripts/scan_extended_hours.py --output-dir reports/
```

`--session auto` picks pre-market from 4:00 AM to 4:00 PM ET on weekdays and after-hours otherwise. Force one with `--session post` or `--session pre`. After-hours takes a few seconds; pre-market takes about a minute because it sweeps every liquid stock.

Defaults, all adjustable: `--min-move 4`, `--min-price 5`, `--min-avg-volume 300000`, `--min-ext-dollar-volume 500000` (after-hours only).

Exit codes: 0 done, 1 provider or data failure, 2 setup problem. On exit 1, report the failure. Never present it as "no movers".

### Step 2: Check the warnings

Read `warnings` and `coverage` first. Tell the user if the results are for an earlier date (weekend or holiday), if the sweep was partial, or if volume was unavailable.

### Step 3: Verify the catalysts

The script grades headline text only. For every `PASS_BOTH` and `CONFLICTED` stock, and every `MOVE_ONLY` stock with an `Unrated` headline:

1. Open the source, or search for the company's press release or 8-K.
2. Confirm that it is about this company, is new, and explains the direction.
3. Apply `references/catalyst_grading.md`. Move a stock up or down when the source disagrees with the script, and say that you did.

A market-wide or sector story (tariffs, crypto prices, a policy vote) is a theme, not a company catalyst. List those stocks together and name the theme.

If no cause can be confirmed, say "no clear news". Do not guess.

### Step 4: Report

Lead with stocks that pass both tests. For each give: direction and size, last price, extended-hours dollar volume (or "not available"), the catalyst in one plain sentence with a link, and the main risk. Then list buyouts, moves without news, and rejected names briefly. If nothing passes both tests, say so plainly.

### Step 5: Hand off

- `stockbee-episodic-pivot-analyzer`: after the next regular session has traded, for upside catalysts. Use that session's date as `event_date`.
- `earnings-trade-analyzer`, then `pead-screener`: earnings gaps, after the reaction day.
- `technical-analyst` and `position-sizer`: before any trade decision.

## Verdicts

| Verdict | Meaning |
|---|---|
| `PASS_BOTH` | Solid trading and a strong or moderate catalyst that matches the direction |
| `CONFLICTED` | Same, but other fresh news points the opposite way |
| `BUYOUT` | Deal headline with a 10%+ gain, or a SPAC. Price follows deal terms |
| `MOVE_ONLY` | Solid trading, no graded catalyst |
| `CATALYST_ONLY` | Catalyst, but trading is too thin to trust the price |
| `REJECT` | Faded, or a few stray prints without a catalyst |

`score` (0-100) only sorts the list. Its weights are judgment and have not been backtested.

## Limits

- Pre-market volume is not available from these sources, so the bar count is the only liquidity test. Check volume with the broker.
- Extended-hours spreads are wide, and many moves reverse at the open.
- Headlines can lag the move by several minutes. Run again later in the session.
- Stocks under the price or average-volume filter are never scanned, including new listings with no volume history.

## Output

- `extended_hours_movers_<post|pre>_YYYY-MM-DD_HHMMSS.md`: ranked tables
- `extended_hours_movers_<post|pre>_YYYY-MM-DD_HHMMSS.json`: every measured mover, with bars, flags and recent headlines

## Resources

- `references/catalyst_grading.md`: how to grade a catalyst and judge a move
- `scripts/scan_extended_hours.py`: the scanner
