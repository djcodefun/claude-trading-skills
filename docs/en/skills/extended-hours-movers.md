---
layout: default
title: "Extended Hours Movers"
grand_parent: English
parent: Skill Guides
nav_order: 34
lang_peer: /ja/skills/extended-hours-movers/
permalink: /en/skills/extended-hours-movers/
generated: true
---

# Extended Hours Movers
{: .no_toc }

Find US stocks moving after the market close or before the open, and keep only those with both a good move (real trading at the new price) and a good catalyst (earnings, guidance, FDA, contract, deal). Use when the user asks for after-hours movers, pre-market movers or gappers, "what is moving after hours", "what is gapping this morning", or overnight movers with news. Needs a Finviz Elite key. Not for regular-session screens.
{: .fs-6 .fw-300 }

<span class="badge badge-api">FINVIZ Required</span>

[Download Skill Package (.skill)](https://github.com/tradermonty/claude-trading-skills/raw/main/skill-packages/extended-hours-movers.skill){: .btn .btn-primary .fs-5 .mb-4 .mb-md-0 .mr-2 }
[View Source on GitHub](https://github.com/tradermonty/claude-trading-skills/tree/main/skills/extended-hours-movers){: .btn .fs-5 .mb-4 .mb-md-0 }

<details open markdown="block">
  <summary>Table of Contents</summary>
  {: .text-delta }
- TOC
{:toc}
</details>

---

## 1. Overview

# Extended Hours Movers

---

## 2. When to Use

- After the close (4:00-8:00 PM ET): "what is moving after hours?"
- Before the open (4:00-9:30 AM ET): "any pre-market gappers with news?"
- To build a watchlist for the next open

For regular-session gaps or breakouts, use another screener.

---

## 3. Prerequisites

- Python 3.10+, standard library only. Windows also needs `pip install tzdata`.
- `FINVIZ_API_KEY` (or `FINVIZ_AUTH`) for Finviz Elite. Never print it.
- Yahoo Finance public endpoints need no key. They are unofficial and can lag or refuse requests.

---

## 4. Quick Start

```bash
python3 skills/extended-hours-movers/scripts/scan_extended_hours.py --output-dir reports/
```

---

## 5. Workflow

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

---

## 6. Resources

**References:**

- `skills/extended-hours-movers/references/catalyst_grading.md`

**Scripts:**

- `skills/extended-hours-movers/scripts/scan_extended_hours.py`
