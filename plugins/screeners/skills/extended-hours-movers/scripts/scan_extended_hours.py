#!/usr/bin/env python3
"""Find after-hours and pre-market US stock movers that have BOTH a real move and a catalyst.

post  Finviz Elite supplies after-hours price, change and volume for the market.
pre   Yahoo 5-minute bars are swept for every liquid stock in the Finviz universe.

Yahoo bars then test whether trading really happened at the new price, and headlines
published since the last regular close are graded as catalysts. Research only: this
script never places an order.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    NY = ZoneInfo("America/New_York")
except ZoneInfoNotFoundError:
    print("ERROR: time zone data is missing. Run: pip install tzdata", file=sys.stderr)
    sys.exit(2)
TIMEOUT = 30
BUCKET = 300
SPARK_MAX = 20
FULL_SUPPORT_BARS = 6
MIN_UNIVERSE_ROWS = 1000
MIN_COVERAGE = 0.90
FINVIZ_COLUMNS = "1,2,3,4,6,63,65,66,67,68,71,72,135,136,137,141"
FINVIZ_REQUIRED = {"Ticker", "Price", "Average Volume"}
FINVIZ_POST_REQUIRED = {"After-Hours Close", "After-Hours Change", "After-Hours Volume"}


class ScanError(Exception):
    """A provider or data failure that makes the result unusable."""


# ---------------------------------------------------------------- providers


def http_get(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return response.read().decode("utf-8", "replace")


def describe_error(exc: Exception) -> str:
    """Error text without the URL, which carries the Finviz key."""
    code = getattr(exc, "code", None)
    return f"{type(exc).__name__}{f' HTTP {code}' if code else ''}"


def number(value: Any) -> float | None:
    text = str(value or "").replace("%", "").replace(",", "").strip()
    try:
        return float(text)
    except ValueError:
        return None


def fetch_finviz(key: str, get: Callable[[str], str] = http_get) -> list[dict[str, str]]:
    query = urllib.parse.urlencode(
        {"v": "152", "f": "ind_stocksonly", "c": FINVIZ_COLUMNS, "auth": key}
    )
    try:
        text = get(f"https://elite.finviz.com/export.ashx?{query}")
    except (urllib.error.URLError, OSError) as exc:
        raise ScanError(f"Finviz Elite export failed: {describe_error(exc)}") from None
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows or not FINVIZ_REQUIRED <= set(rows[0]):
        raise ScanError("Finviz did not return the expected table; check the Elite key")
    return rows


def liquid_universe(
    rows: list[dict[str, str]], min_price: float, min_avg_volume: float
) -> list[dict[str, str]]:
    keep = []
    for row in rows:
        price = number(row.get("Price"))
        average = number(row.get("Average Volume"))  # Finviz exports thousands
        if price is None or average is None:
            continue
        if price >= min_price and average * 1000 >= min_avg_volume:
            keep.append(row)
    return keep


def parse_series(result: dict[str, Any]) -> dict[str, Any]:
    """One Yahoo chart or spark result -> meta plus (timestamp, close) points."""
    stamps = result.get("timestamp") or []
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    closes = quote.get("close") or []
    return {
        "meta": result.get("meta") or {},
        "points": [(int(t), float(c)) for t, c in zip(stamps, closes) if c is not None],
    }


def fetch_chart(symbol: str, get: Callable[[str], str] = http_get) -> dict[str, Any] | None:
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}"
        "?range=5d&interval=5m&includePrePost=true"
    )
    try:
        return parse_series(json.loads(get(url))["chart"]["result"][0])
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError, IndexError):
        return None


def fetch_spark(
    symbols: list[str], get: Callable[[str], str] = http_get, pause: float = 0.1
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    failures = 0
    for start in range(0, len(symbols), SPARK_MAX):
        batch = symbols[start : start + SPARK_MAX]
        url = (
            "https://query1.finance.yahoo.com/v7/finance/spark?symbols="
            f"{urllib.parse.quote(','.join(batch))}&range=1d&interval=5m&includePrePost=true"
        )
        try:
            results = json.loads(get(url))["spark"]["result"] or []
            failures = 0
        except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as exc:
            failures += 1
            print(f"WARN: price batch failed: {describe_error(exc)}", file=sys.stderr)
            if failures >= 3:
                print("WARN: three failed batches in a row; stopping the sweep", file=sys.stderr)
                break
            continue
        for item in results:
            response = (item.get("response") or [None])[0]
            if response:
                out[item["symbol"]] = parse_series(response)
        time.sleep(pause)
    return out


def fetch_yahoo_news(
    symbol: str, get: Callable[[str], str] = http_get
) -> list[dict[str, Any]] | None:
    """Headlines tagged with this ticker. None means the lookup itself failed."""
    url = (
        "https://query1.finance.yahoo.com/v1/finance/search?"
        f"q={urllib.parse.quote(symbol)}&newsCount=20&quotesCount=0"
    )
    try:
        items = json.loads(get(url)).get("news") or []
    except (urllib.error.URLError, OSError, ValueError, AttributeError):
        return None
    out = []
    for item in items:
        tickers = item.get("relatedTickers") or []
        if symbol not in tickers or not item.get("providerPublishTime"):
            continue
        out.append(
            {
                "title": str(item.get("title") or ""),
                "source": str(item.get("publisher") or "Yahoo"),
                "url": str(item.get("link") or ""),
                "time": datetime.fromtimestamp(item["providerPublishTime"], NY),
                "ticker_count": len(tickers),
            }
        )
    return out


def finviz_news(row: dict[str, str]) -> list[dict[str, Any]]:
    title = (row.get("News Title") or "").strip()
    try:
        stamp = datetime.strptime(row.get("News Time") or "", "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return []
    if not title:
        return []
    return [
        {
            "title": title,
            "source": "Finviz",
            "url": row.get("News URL") or "",
            "time": stamp.replace(tzinfo=NY),
            "ticker_count": 1,
        }
    ]


# ------------------------------------------------------------------- session


def ny(stamp: int) -> datetime:
    return datetime.fromtimestamp(stamp, NY)


def resolve_session(choice: str, now: datetime) -> str:
    if choice != "auto":
        return choice
    minutes = now.hour * 60 + now.minute
    return "pre" if now.weekday() < 5 and 240 <= minutes < 960 else "post"


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=NY)


def post_window(series: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    """Latest finished regular session: base close and the after-hours window.

    regularMarketTime is the real closing time, so 1:00 PM early closes work.
    """
    meta = series["meta"]
    price, stamp = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    if not price or not stamp:
        return None
    close_time = ny(int(stamp)).replace(second=0, microsecond=0)
    if close_time.hour < 13 or close_time > now:
        return None
    if close_time.hour < 16 and now < close_time + timedelta(minutes=15):
        return None  # a mid-session quote, not an early close
    return {
        "date": close_time.date(),
        "base": float(price),
        "start": close_time,
        "end": at(close_time.date(), 20),
        "news_from": close_time - timedelta(hours=1),
    }


def pre_window(series: dict[str, Any], day: date) -> dict[str, Any] | None:
    """Pre-market window for `day`, measured from the last regular close before it."""
    meta = series["meta"]
    price, stamp = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    start = at(day, 4)
    if price and stamp and ny(int(stamp)) < start:
        base = float(price)  # the market has not opened yet today
    else:
        base = float(meta.get("chartPreviousClose") or meta.get("previousClose") or 0)
    if base <= 0:
        return None
    return {"date": day, "base": base, "start": start, "end": at(day, 9, 30)}


def required_bars(window: dict[str, Any], now: datetime) -> int:
    """Bars at the new price needed for a SOLID tape, relaxed early in a live session."""
    elapsed = (min(now, window["end"]) - window["start"]).total_seconds() / BUCKET
    return min(FULL_SUPPORT_BARS, max(2, math.ceil(elapsed * 0.5)))


def measure_move(
    series: dict[str, Any], window: dict[str, Any], min_move: float, now: datetime
) -> dict[str, Any] | None:
    lo, hi = window["start"].timestamp(), min(window["end"], now).timestamp()
    points = [(t, c) for t, c in series["points"] if lo <= t < hi]
    if not points:
        return None
    base = window["base"]
    changes = [(t, (c / base - 1) * 100) for t, c in points]
    last = changes[-1][1]
    peak = max((c for _, c in changes), key=abs)
    sign = 1 if peak >= 0 else -1
    support = len({t // BUCKET for t, c in changes if c * sign >= min_move / 2})
    need = required_bars(window, now)
    if abs(last) < min_move or last * peak < 0:
        tape = "FADED"
    elif support >= need:
        tape = "SOLID"
    elif support >= 2:
        tape = "THIN"
    else:
        tape = "SINGLE_PRINT"
    return {
        "base_close": round(base, 4),
        "last_price": round(points[-1][1], 4),
        "move_pct": round(last, 2),
        "peak_move_pct": round(peak, 2),
        "support_bars": support,
        "required_bars": need,
        "last_trade": ny(points[-1][0]).isoformat(),
        "tape": tape,
    }


# ------------------------------------------------------------------ catalyst

# (label, grade, polarity, pattern). First match wins, so specific rules come first.
# polarity: 1 good news, -1 bad news, 0 the headline does not say.
RULES: list[tuple[str, str, int, str]] = [
    (
        "GUIDANCE_CUT",
        "STRONG",
        -1,
        r"\b(cuts?|lowers?|slash(es)?|withdraws?|weak|soft|disappointing)\b.{0,40}"
        r"\b(guidance|outlook|forecast)\b|\bprofit warning\b|\bwarns\b",
    ),
    (
        "GUIDANCE_RAISE",
        "STRONG",
        1,
        r"\b(raises?|lifts?|boosts?|hikes?|upbeat|strong)\b.{0,40}\b(guidance|outlook|forecast)\b",
    ),
    (
        "EARNINGS_MISS",
        "STRONG",
        -1,
        r"\b(miss(es)?|falls? short|below)\b.{0,40}\b(estimates?|expectations|consensus|earnings|revenue)\b"
        r"|\b(earnings|revenue|eps|profit)\b.{0,40}\b(miss(es)?|falls? short|below)\b",
    ),
    (
        "EARNINGS_BEAT",
        "STRONG",
        1,
        r"\b(beats?|tops?|surpass(es)?|exceeds?|above|record)\b.{0,40}"
        r"\b(estimates?|expectations|consensus|earnings|revenue|results)\b"
        r"|\b(earnings|revenue|eps|profit)\b.{0,40}\b(beats?|tops?|surpass(es)?|exceeds?)\b",
    ),
    (
        "FDA_NEGATIVE",
        "STRONG",
        -1,
        r"\bcomplete response letter\b|\bclinical hold\b|\bfda\b.{0,40}\b(rejects?|declines?)\b"
        r"|\b(trial|study|phase [123])\b.{0,60}\b(fails?|failed|misse[sd]|halt(s|ed)?|discontinue[sd]?)\b",
    ),
    (
        "FDA_POSITIVE",
        "STRONG",
        1,
        r"\bfda\b.{0,40}\b(approv(es|al|ed)|clear(s|ance)|grants?)\b"
        r"|\b(trial|study|phase [23])\b.{0,60}\b(met|meets|positive|success(ful)?)\b"
        r"|\bpositive\b.{0,40}\b(phase [23]|topline|top-line|trial|data)\b",
    ),
    (
        "OFFERING",
        "STRONG",
        -1,
        r"\b(public|registered direct|secondary|share|stock|convertible)\b.{0,30}\boffering\b"
        r"|\bpric(es|ing)\b.{0,40}\boffering\b|\bshelf registration\b|\bat-the-market\b",
    ),
    (
        "LEGAL_OR_ACCOUNTING",
        "STRONG",
        -1,
        r"\brestat(e|es|ement)\b|\bbankruptcy\b|\bchapter 11\b|\bgoing concern\b"
        r"|\b(sec|doj)\b.{0,30}\b(probe|investigation|charges)\b|\bshort[- ]seller\b|\bdelist",
    ),
    (
        "DEAL",
        "STRONG",
        1,
        r"\bto be acquired\b|\bacquired by\b|\bto acquire\b|\bacquires\b|\bbuyout\b|\btakeover\b"
        r"|\bmerger\b|\btake[- ]private\b|\bto buy\b.{0,50}\b(deal|billion|million)\b|\ball-cash\b",
    ),
    (
        "CONTRACT",
        "STRONG",
        1,
        r"\b(awarded|wins?|secures?|lands?|signs?|receives?)\b.{0,60}\b(contract|order|agreement|deal|award)\b"
        r"|\b(contract|order)\b.{0,30}\b(worth|valued)\b",
    ),
    (
        "INDEX_ADD",
        "MODERATE",
        1,
        r"\b(join|joins|added to|to replace|inclusion)\b.{0,40}\b(s&p|nasdaq-100|russell|index)\b",
    ),
    (
        "EARNINGS_REPORT",
        "MODERATE",
        0,
        r"\b(q[1-4]|quarter(ly)?|fiscal)\b.{0,50}\b(results|earnings|revenue|sales|eps|loss|profit)\b"
        r"|\b(earnings|results)\b.{0,40}\b(q[1-4]|quarter|snapshot|call)\b|\breports\b.{0,30}\bresults\b",
    ),
    (
        "PARTNERSHIP_OR_PRODUCT",
        "MODERATE",
        1,
        r"\b(partnership|partners with|collaboration|launches|unveils|strategic investment)\b",
    ),
    (
        "CAPITAL_RETURN",
        "MODERATE",
        1,
        r"\b(buyback|repurchase|special dividend|activist)\b",
    ),
    (
        "ANALYST_DOWN",
        "WEAK",
        -1,
        r"\bdowngrad(e|es|ed)\b|\b(cuts?|lowers?)\b.{0,30}\bprice target\b",
    ),
    (
        "ANALYST_UP",
        "WEAK",
        1,
        r"\bupgrad(e|es|ed)\b|\binitiat(es|ed)\b|\b(raises?|lifts?)\b.{0,30}\bprice target\b",
    ),
]
COMPILED = [(label, grade, pol, re.compile(p, re.I)) for label, grade, pol, p in RULES]
# Recaps describe a price move; they are not its cause.
RECAP = re.compile(
    r"\bwhy\b.{0,60}\b(stock|shares)\b|\bmovers\b|\bgainers\b|\bdecliners\b|\blosers\b"
    r"|\bstock market today\b|\bstocks? to (buy|watch)\b|\bshould you\b|\bbuy, hold\b"
    r"|\bbargain or trap\b|\bsector update\b|\btop midday\b|\bprice target\b.{0,30}\bvs\b",
    re.I,
)
GRADE_RANK = {"STRONG": 3, "MODERATE": 2, "WEAK": 1, "NONE": 0}
GRADE_POINTS = {"STRONG": 50, "MODERATE": 35, "WEAK": 15, "NONE": 0}


def classify_headline(title: str) -> tuple[str, str, int] | None:
    if RECAP.search(title):
        return None
    for label, grade, polarity, pattern in COMPILED:
        if pattern.search(title):
            return label, grade, polarity
    return None


def parse_earnings(value: str | None) -> datetime | None:
    text = (value or "").strip()
    for pattern in ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, pattern).replace(tzinfo=NY)
        except ValueError:
            continue
    return None


def judge_catalyst(
    news: list[dict[str, Any]],
    move_pct: float,
    news_from: datetime,
    until: datetime,
    earnings: datetime | None = None,
) -> dict[str, Any]:
    """Grade the best headline inside the window. Older news never counts as the cause."""
    direction = 1 if move_pct > 0 else -1
    fresh = [n for n in news if news_from <= n["time"] <= until]
    matching, conflicting = [], []
    for item in fresh:
        found = classify_headline(item["title"])
        if not found:
            continue
        label, grade, polarity = found
        if item["ticker_count"] > 3 and grade == "STRONG":
            grade = "MODERATE"  # a round-up may be about another company
        entry = {
            "label": label,
            "grade": grade,
            "headline": item["title"],
            "source": item["source"],
            "url": item["url"],
            "time": item["time"].isoformat(),
        }
        (matching if polarity in (0, direction) else conflicting).append(entry)

    def rank(entry: dict[str, Any]) -> int:
        return GRADE_RANK[entry["grade"]]

    result: dict[str, Any] = {
        "label": "NO_CLEAR_NEWS",
        "grade": "NONE",
        "headline": None,
        "source": None,
        "url": None,
        "time": None,
    }
    if matching:
        result = max(matching, key=rank)
    elif earnings and news_from.date() <= earnings.date() <= until.date():
        result.update(label="EARNINGS_SCHEDULED", grade="MODERATE", source="Finviz earnings date")
    result["conflicting"] = max(conflicting, key=rank) if conflicting else None
    result["fresh_headlines"] = [
        {"title": n["title"], "source": n["source"], "url": n["url"], "time": n["time"].isoformat()}
        for n in sorted(fresh, key=lambda n: n["time"], reverse=True)[:5]
    ]
    return result


# ------------------------------------------------------------------- verdict


def decide(
    move: dict[str, Any],
    catalyst: dict[str, Any],
    dollar_volume: float | None,
    min_dollar_volume: float,
    industry: str | None = None,
) -> tuple[str, list[str]]:
    flags = []
    if dollar_volume is None:
        flags.append("VOLUME_NOT_AVAILABLE")
    elif dollar_volume < min_dollar_volume:
        flags.append("LOW_EXTENDED_VOLUME")
    if move["tape"] != "SOLID":
        flags.append(f"TAPE_{move['tape']}")
    if catalyst["conflicting"]:
        flags.append("CONFLICTING_NEWS")
    if catalyst.get("lookup_failed"):
        flags.append("NEWS_LOOKUP_FAILED")
    good_move = move["tape"] == "SOLID" and "LOW_EXTENDED_VOLUME" not in flags
    good_catalyst = catalyst["grade"] in ("STRONG", "MODERATE")
    if industry == "Shell Companies" and good_move:
        return "BUYOUT", [*flags, "SPAC"]
    if catalyst["label"] == "DEAL" and move["move_pct"] >= 10 and good_move:
        return "BUYOUT", flags
    if good_move and good_catalyst:
        return ("CONFLICTED" if catalyst["conflicting"] else "PASS_BOTH"), flags
    if good_move:
        return "MOVE_ONLY", flags
    if good_catalyst and move["tape"] != "FADED":
        return "CATALYST_ONLY", flags
    return "REJECT", flags


def score(move: dict[str, Any], catalyst: dict[str, Any], dollar_volume: float | None) -> int:
    """0-100 sort key: 50 for the move, 50 for the catalyst. Judgment weights, not a forecast."""
    size = min(abs(move["move_pct"]) / 15, 1) * 20
    tape = min(move["support_bars"] / FULL_SUPPORT_BARS, 1) * 15
    volume = 0.0
    if dollar_volume and dollar_volume > 0:
        volume = min(max(math.log10(dollar_volume / 100_000), 0) / 2, 1) * 15
    return round(size + tape + volume + GRADE_POINTS[catalyst["grade"]])


VERDICTS = ["PASS_BOTH", "CONFLICTED", "BUYOUT", "MOVE_ONLY", "CATALYST_ONLY", "REJECT"]


# ------------------------------------------------------------------ pipeline


def scan(args: argparse.Namespace, key: str, now: datetime, get=http_get) -> dict[str, Any]:
    session = resolve_session(args.session, now)
    rows = fetch_finviz(key, get)
    if len(rows) < args.min_universe_rows:
        raise ScanError(f"Finviz returned only {len(rows)} stocks; refusing a partial scan")
    universe = liquid_universe(rows, args.min_price, args.min_avg_volume)
    if not universe:
        raise ScanError("no stock passed the price and average-volume filters")
    by_symbol = {row["Ticker"]: row for row in universe}
    warnings: list[str] = []
    if "News Title" not in rows[0]:
        warnings.append("Finviz sent no news columns; headlines come from Yahoo only")
    measured: list[tuple[str, dict[str, Any], dict[str, Any], float | None]] = []
    coverage: dict[str, Any] = {"finviz_rows": len(rows), "liquid_universe": len(universe)}

    if session == "post":
        if not FINVIZ_POST_REQUIRED <= set(rows[0]):
            raise ScanError("Finviz export has no after-hours columns; an Elite key is required")
        quoted = [r for r in universe if number(r["After-Hours Change"]) is not None]
        coverage["with_after_hours_quote"] = len(quoted)
        if not quoted:
            raise ScanError("Finviz has no after-hours quotes right now")
        nominated = [r for r in quoted if abs(number(r["After-Hours Change"])) >= args.min_move]
        nominated.sort(key=lambda r: -abs(number(r["After-Hours Change"])))
        no_bars = []
        for row in nominated:
            symbol = row["Ticker"]
            series = fetch_chart(symbol, get)
            window = post_window(series, now) if series else None
            move = measure_move(series, window, args.min_move, now) if window else None
            if not move:
                no_bars.append(symbol)
                continue
            price = number(row["After-Hours Close"])
            shares = number(row["After-Hours Volume"])
            dollars = price * shares if price and shares is not None else None
            measured.append((symbol, move, window, dollars))
        coverage["nominated"] = len(nominated)
        coverage["unverified_no_bars"] = no_bars
        if nominated and len(no_bars) / len(nominated) > 1 - MIN_COVERAGE:
            warnings.append(
                f"{len(no_bars)} of {len(nominated)} movers had no Yahoo bars to verify"
            )
    else:
        symbols = list(by_symbol)
        sweep = fetch_spark(symbols, get)
        coverage["priced"] = len(sweep)
        share = len(sweep) / len(symbols)
        if share < 0.5:
            raise ScanError(f"only {len(sweep)} of {len(symbols)} stocks were priced")
        if share < MIN_COVERAGE:
            warnings.append(f"partial sweep: {len(sweep)} of {len(symbols)} stocks priced")
        days = [ny(p[0]).date() for s in sweep.values() for p in s["points"][-1:]]
        if not days:
            raise ScanError("Yahoo returned no extended-hours bars")
        day = max(set(days), key=days.count)
        nominated_count = 0
        for symbol, series in sweep.items():
            window = pre_window(series, day)
            move = measure_move(series, window, args.min_move, now) if window else None
            if not move or max(abs(move["move_pct"]), abs(move["peak_move_pct"])) < args.min_move:
                continue
            nominated_count += 1
            measured.append((symbol, move, window, None))
        coverage["nominated"] = nominated_count
        warnings.append(
            "pre-market volume is not available; the bar count is the only liquidity test"
        )

    session_date = max((w["date"] for _, _, w, _ in measured), default=None)
    if session_date and session_date != now.date():
        warnings.append(f"results are for {session_date}, not today ({now.date()})")

    # Only names that still hold their move need a news lookup, biggest move first.
    measured.sort(key=lambda m: (m[1]["tape"] == "FADED", -abs(m[1]["move_pct"])))
    results = []
    skipped_news = []
    for index, (symbol, move, window, dollars) in enumerate(measured):
        row = by_symbol[symbol]
        news = finviz_news(row)
        lookup_failed = False
        if move["tape"] != "FADED":
            if index < args.max_news:
                found = fetch_yahoo_news(symbol, get)
                lookup_failed = found is None
                news += found or []
            else:
                skipped_news.append(symbol)
        news_from = window.get("news_from") or previous_close_time(window["date"])
        until = min(now, window["end"])
        catalyst = judge_catalyst(
            news, move["move_pct"], news_from, until, parse_earnings(row.get("Earnings Date"))
        )
        catalyst["lookup_failed"] = lookup_failed
        verdict, flags = decide(
            move, catalyst, dollars, args.min_ext_dollar_volume, row.get("Industry")
        )
        results.append(
            {
                "symbol": symbol,
                "company": row.get("Company"),
                "sector": row.get("Sector"),
                "industry": row.get("Industry"),
                "market_cap_musd": number(row.get("Market Cap")),
                "direction": "UP" if move["move_pct"] > 0 else "DOWN",
                "extended_dollar_volume": round(dollars) if dollars is not None else None,
                **move,
                "catalyst": catalyst,
                "verdict": verdict,
                "score": score(move, catalyst, dollars),
                "flags": flags,
            }
        )
    if skipped_news:
        warnings.append(f"news not checked beyond --max-news for: {', '.join(skipped_news)}")
    results.sort(key=lambda r: (VERDICTS.index(r["verdict"]), -r["score"]))
    return {
        "schema_version": "1.0",
        "source_skill": "extended-hours-movers",
        "generated_at": now.isoformat(),
        "session": session,
        "session_date": str(session_date) if session_date else None,
        "filters": {
            "min_move_pct": args.min_move,
            "min_price": args.min_price,
            "min_avg_volume": args.min_avg_volume,
            "min_ext_dollar_volume": args.min_ext_dollar_volume if session == "post" else None,
        },
        "coverage": coverage,
        "warnings": warnings,
        "movers": results,
    }


def previous_close_time(day: date) -> datetime:
    """3 PM ET on the previous weekday. A holiday only makes the news window shorter."""
    previous = day - timedelta(days=1)
    while previous.weekday() >= 5:
        previous -= timedelta(days=1)
    return at(previous, 15)


# -------------------------------------------------------------------- report

TITLES = {
    "PASS_BOTH": "Good move AND good catalyst",
    "CONFLICTED": "Good move, but the news points both ways",
    "BUYOUT": "Buyouts and SPACs (price tied to deal terms)",
    "MOVE_ONLY": "Good move, no good catalyst found",
    "CATALYST_ONLY": "Catalyst, but trading is too thin to trust the price",
}


def cell(text: Any) -> str:
    return str(text or "").replace("|", "/").replace("\n", " ").strip()


def money(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"${value / 1e6:.1f}M" if value >= 1e6 else f"${value / 1e3:.0f}K"


def render(report: dict[str, Any]) -> str:
    name = "After-hours" if report["session"] == "post" else "Pre-market"
    lines = [f"# {name} movers: {report['session_date'] or 'no movers'}", ""]
    lines.append(f"Generated {report['generated_at'][:16].replace('T', ' ')} ET. Research only.")
    lines += [f"- WARNING: {w}" for w in report["warnings"]]
    coverage = ", ".join(f"{k}: {v}" for k, v in report["coverage"].items() if v != [])
    lines += [f"- Coverage: {coverage}", ""]
    for verdict, title in TITLES.items():
        group = [m for m in report["movers"] if m["verdict"] == verdict]
        lines.append(f"## {title} ({len(group)})")
        if not group:
            lines += ["None.", ""]
            continue
        lines += [
            "| Stock | Move | Price | Ext. $ volume | Bars | Catalyst | Headline | Score | Flags |",
            "|---|---:|---:|---:|---:|---|---|---:|---|",
        ]
        for m in group:
            c = m["catalyst"]
            shown, prefix = c, ""
            if not c["headline"] and c["fresh_headlines"]:
                newest = c["fresh_headlines"][0]
                shown, prefix = {"headline": newest["title"], "url": newest["url"]}, "Unrated: "
            headline = cell(shown["headline"]).replace("[", "(").replace("]", ")") or "-"
            if shown["url"] and shown["headline"]:
                headline = f"{prefix}[{headline}]({shown['url']})"
            lines.append(
                f"| {m['symbol']} | {m['move_pct']:+.1f}% | {m['last_price']:.2f} "
                f"| {money(m['extended_dollar_volume'])} | {m['support_bars']} "
                f"| {c['label']} ({c['grade']}) | {headline} | {m['score']} "
                f"| {', '.join(m['flags']) or '-'} |"
            )
        lines.append("")
    rejected = [m for m in report["movers"] if m["verdict"] == "REJECT"]
    names = ", ".join(f"{m['symbol']} ({m['tape']})" for m in rejected) or "None"
    lines += [f"## Rejected ({len(rejected)})", names, ""]
    lines += [
        "Catalyst labels come from headline text. Open the source before relying on one.",
        "",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--session", choices=["auto", "post", "pre"], default="auto")
    parser.add_argument("--min-move", type=float, default=4.0, help="percent, either direction")
    parser.add_argument("--min-price", type=float, default=5.0)
    parser.add_argument("--min-avg-volume", type=float, default=300_000, help="shares a day")
    parser.add_argument(
        "--min-ext-dollar-volume", type=float, default=500_000, help="after-hours only"
    )
    parser.add_argument("--max-news", type=int, default=40, help="movers to look up news for")
    parser.add_argument("--output-dir", default="reports/")
    parser.add_argument("--min-universe-rows", type=int, default=MIN_UNIVERSE_ROWS)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.min_move <= 0:
        print("ERROR: --min-move must be above 0", file=sys.stderr)
        return 2
    key = os.environ.get("FINVIZ_API_KEY") or os.environ.get("FINVIZ_AUTH")
    if not key:
        print("ERROR: set FINVIZ_API_KEY (Finviz Elite) first", file=sys.stderr)
        return 2
    now = datetime.now(NY)
    try:
        report = scan(args, key, now)
    except ScanError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"extended_hours_movers_{report['session']}_{now:%Y-%m-%d_%H%M%S}"
    (out / f"{stem}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out / f"{stem}.md").write_text(render(report), encoding="utf-8")
    for warning in report["warnings"]:
        print(f"WARN: {warning}", file=sys.stderr)
    counts = {v: sum(m["verdict"] == v for m in report["movers"]) for v in VERDICTS}
    print(json.dumps({"session": report["session"], "date": report["session_date"], **counts}))
    print(f"Wrote {out / stem}.md and .json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
